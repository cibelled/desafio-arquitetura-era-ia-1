import json
import os
from collections.abc import AsyncIterator, Generator

from fastapi import FastAPI, HTTPException, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, RedirectResponse, StreamingResponse

from . import classification, extraction, report, suggestion
from .adapters.gateway import GatewayLanguageModel
from .ports import ModelOutputError, ModelUnavailableError
from .report_jobs import DONE, FAILED, TopicsReportJobs
from .schemas import Classification, OrderData, PeriodInput, TicketInput, TopicsReport
from .tickets import JsonlTicketSource

# Ponto de composição: único lugar que lê o ambiente e conhece as implementações.
# Timeout do cliente por capacidade (cálculo em docs/evidence/resilience.md): acima do
# pior caso do gateway para a capacidade, e abaixo dos 30 s da borda onde ela está no caminho.
GATEWAY_TIMEOUTS_S = {
    classification.CAPABILITY: 14.0,  # síncrona; pior caso do gateway: 12,7 s
    extraction.CAPABILITY: 14.0,      # síncrona; pior caso do gateway: 11,5 s
    suggestion.CAPABILITY: 20.0,      # streaming, por leitura; pior caso até o 1º trecho: 16,5 s
    report.CAPABILITY: 60.0,          # por lote, em segundo plano (sem a borda); pior caso: 52,5 s
}
MAX_OUTPUT_TOKENS = 2000
TICKETS_FILE = "/data/tickets.jsonl"
TICKETS_PER_CALL = 150
# 10 lotes de ~10 s em paralelo: ~60 req/min, um quinto do rpm_limit (300) da chave da app.
# O mês inteiro (34 lotes) sai em 4 rodadas, ~40 s.
MAX_PARALLEL_BATCHES = 10
# Watchdog: 4 rodadas no pior caso do cliente por lote (4 x 60 s) mais folga.
REPORT_DEADLINE_S = 300.0
REPORT_RETENTION_S = 3600.0
STATUS_RETRY_AFTER_S = "5"
GENERATION_INTERRUPTED = "A geração foi interrompida"

app = FastAPI(title="Helpdesk")

language_model = GatewayLanguageModel(
    base_url=os.environ["GATEWAY_URL"],
    api_key=os.environ["GATEWAY_KEY"],
    timeouts_s=GATEWAY_TIMEOUTS_S,
    max_output_tokens=MAX_OUTPUT_TOKENS,
)
report_jobs = TopicsReportJobs(
    model=language_model,
    source=JsonlTicketSource(TICKETS_FILE),
    tickets_per_call=TICKETS_PER_CALL,
    max_parallel_batches=MAX_PARALLEL_BATCHES,
    deadline_s=REPORT_DEADLINE_S,
    retention_s=REPORT_RETENTION_S,
)


@app.exception_handler(ModelOutputError)
def model_output_error(request: Request, error: ModelOutputError) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": error.detail})


@app.exception_handler(ModelUnavailableError)
def model_unavailable_error(request: Request, error: ModelUnavailableError) -> JSONResponse:
    return JSONResponse(status_code=503, content={"detail": error.detail})


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/tickets/classification")
def classify_ticket(ticket: TicketInput) -> Classification:
    return classification.classify(ticket, language_model)


@app.post("/tickets/reply-suggestion")
def suggest_reply(ticket: TicketInput) -> StreamingResponse:
    chunks = suggestion.suggest(ticket, language_model)
    # O primeiro trecho vem antes de abrir o SSE: se nenhum destino gerou texto, a
    # ModelUnavailableError vira o mesmo 503 JSON de F1/F4.
    first = next(chunks, None)
    return StreamingResponse(
        _sse_events(ticket.ticket_id, first, chunks),
        # Sem charset e sem buffer: a borda (nginx) acumula a resposta se não for avisada.
        headers={"Content-Type": "text/event-stream", "Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _sse_events(ticket_id: str, first: str | None, chunks: Generator[str, None, None]) -> AsyncIterator[str]:
    try:
        try:
            chunk = first
            while chunk is not None:
                yield _sse({"chunk": chunk})
                chunk = await run_in_threadpool(next, chunks, None)
        except Exception:  # depois do primeiro trecho, qualquer falha encerra o stream com event: error
            yield _sse({"ticket_id": ticket_id, "message": GENERATION_INTERRUPTED}, event="error")
            return
        yield _sse({"ticket_id": ticket_id}, event="end")
    finally:
        # Também quando o cliente desiste no meio (a borda fecha a conexão e o Starlette
        # cancela este gerador): fechar o stream fecha a conexão com o gateway, que para
        # de gerar. Sem isso, a geração ia até o fim para ninguém.
        chunks.close()


def _sse(data: dict, event: str | None = None) -> str:
    head = f"event: {event}\n" if event else ""
    return f"{head}data: {json.dumps(data, ensure_ascii=False)}\n\n"


@app.post("/tickets/extraction")
def extract_order_data(ticket: TicketInput) -> OrderData:
    return extraction.extract(ticket, language_model)


@app.post("/reports/topics", status_code=202)
def topics_report(period: PeriodInput) -> JSONResponse:
    # Validação da entrada da rota, como as do pydantic: não chega ao relatório.
    if period.start > period.end:
        raise HTTPException(status_code=422, detail="A data inicial é posterior à data final")
    job = report_jobs.submit(period)
    return JSONResponse(
        status_code=202,
        content={"id": job.id, "state": job.state},
        headers={"Location": f"/reports/topics/status/{job.id}", "Retry-After": STATUS_RETRY_AFTER_S},
    )


@app.get("/reports/topics/status/{job_id}")
def topics_report_status(job_id: str):
    job = report_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Relatório não encontrado")
    if job.state == DONE:
        return RedirectResponse(f"/reports/topics/{job.id}", status_code=303)
    if job.state == FAILED:
        return {"state": job.state, "reason": job.reason}
    return JSONResponse({"state": job.state, "progress": job.progress}, headers={"Retry-After": STATUS_RETRY_AFTER_S})


@app.get("/reports/topics/{job_id}")
def topics_report_result(job_id: str) -> TopicsReport:
    job = report_jobs.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Relatório não encontrado")
    if job.state == FAILED:
        raise HTTPException(status_code=409, detail=f"O relatório falhou: {job.reason}")
    if job.state != DONE:
        raise HTTPException(status_code=409, detail="O relatório ainda não está pronto")
    return job.result
