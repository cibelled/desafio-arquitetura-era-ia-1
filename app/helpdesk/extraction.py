import json
import re

from .ports import LanguageModel, ModelOutputError
from .schemas import OrderData, TicketInput

CAPABILITY = "order-extractor"
ORDER_FORMAT = re.compile(r"^#\d{6}$")


def extract(ticket: TicketInput, model: LanguageModel) -> OrderData:
    text = model.complete(CAPABILITY, "extract", ticket.text)
    data = json.loads(text)
    order_number = data.get("order_number")
    if order_number is not None and not ORDER_FORMAT.match(order_number):
        raise ModelOutputError("Número de pedido em formato inválido")
    return OrderData(ticket_id=ticket.ticket_id, order_number=order_number, product=data.get("product"))
