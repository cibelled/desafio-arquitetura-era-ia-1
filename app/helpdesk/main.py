import os

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from . import classification, extraction, report, suggestion
from .adapters.gateway import GatewayLanguageModel
from .ports import ModelOutputError, ModelUnavailableError
from .schemas import (Classification, OrderData, PeriodInput, ReplySuggestion, TicketInput,
                      TopicsReport)
from .tickets import JsonlTicketSource

# Ponto de composição: único lugar que lê o ambiente e conhece as implementações.
# Timeout do cliente por capacidade (cálculo em docs/evidence/resilience.md): acima do
# pior caso do gateway onde ele cabe, e sempre abaixo dos 30 s da borda.
GATEWAY_TIMEOUTS_S = {
    classification.CAPABILITY: 14.0,  # pior caso do gateway: 12,7 s
    extraction.CAPABILITY: 14.0,      # pior caso do gateway: 11,5 s
    suggestion.CAPABILITY: 27.0,      # sem streaming, o pior caso não cabe na borda (Etapa 6)
    report.CAPABILITY: 27.0,          # por lote
}
MAX_OUTPUT_TOKENS = 2000
TICKETS_FILE = "/data/tickets.jsonl"
TICKETS_PER_CALL = 150

app = FastAPI(title="Helpdesk")

language_model = GatewayLanguageModel(
    base_url=os.environ["GATEWAY_URL"],
    api_key=os.environ["GATEWAY_KEY"],
    timeouts_s=GATEWAY_TIMEOUTS_S,
    max_output_tokens=MAX_OUTPUT_TOKENS,
)
ticket_source = JsonlTicketSource(TICKETS_FILE)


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
def suggest_reply(ticket: TicketInput) -> ReplySuggestion:
    return suggestion.suggest(ticket, language_model)


@app.post("/tickets/extraction")
def extract_order_data(ticket: TicketInput) -> OrderData:
    return extraction.extract(ticket, language_model)


@app.post("/reports/topics")
def topics_report(period: PeriodInput) -> TopicsReport:
    # Validação da entrada da rota, como as do pydantic: não chega ao relatório.
    if period.start > period.end:
        raise HTTPException(status_code=422, detail="A data inicial é posterior à data final")
    return report.topics(period, language_model, ticket_source, TICKETS_PER_CALL)
