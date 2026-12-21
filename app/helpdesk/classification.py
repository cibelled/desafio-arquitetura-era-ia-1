import json

from .ports import LanguageModel, ModelOutputError
from .schemas import Classification, TicketInput

CAPABILITY = "ticket-classifier"
CATEGORIES = {"delivery", "payment", "exchange_return", "product_defect", "other"}
PRIORITIES = {"low", "medium", "high"}


def classify(ticket: TicketInput, model: LanguageModel) -> Classification:
    text = model.complete(CAPABILITY, "classify", ticket.text)
    data = json.loads(text)
    if data.get("category") not in CATEGORIES or data.get("priority") not in PRIORITIES:
        raise ModelOutputError("Classificação fora dos valores permitidos")
    return Classification(ticket_id=ticket.ticket_id, **data)
