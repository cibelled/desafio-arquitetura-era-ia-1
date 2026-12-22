from collections.abc import Generator

from .ports import LanguageModel
from .schemas import TicketInput

CAPABILITY = "reply-writer"


def suggest(ticket: TicketInput, model: LanguageModel) -> Generator[str, None, None]:
    """Trechos da sugestão de resposta, à medida que o modelo os gera."""
    return model.stream(CAPABILITY, "suggest", ticket.text)
