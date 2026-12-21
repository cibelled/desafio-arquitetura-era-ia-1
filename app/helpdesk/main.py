from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import classification, config, extraction, report, suggestion
from .adapters.gateway import GatewayLanguageModel
from .ports import ModelOutputError
from .schemas import (Classification, OrderData, PeriodInput, ReplySuggestion, TicketInput,
                      TopicsReport)

app = FastAPI(title="Helpdesk")

language_model = GatewayLanguageModel(
    base_url=config.GATEWAY_URL,
    api_key=config.GATEWAY_KEY,
    timeout_s=config.GATEWAY_TIMEOUT_S,
    max_output_tokens=config.MAX_OUTPUT_TOKENS,
)


@app.exception_handler(ModelOutputError)
def model_output_error(request: Request, error: ModelOutputError) -> JSONResponse:
    return JSONResponse(status_code=502, content={"detail": error.detail})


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
    return report.topics(period)
