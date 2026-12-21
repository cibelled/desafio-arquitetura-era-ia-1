from datetime import date
from typing import Protocol


class LanguageModel(Protocol):
    """Completa uma tarefa numa capacidade lógica; quem escolhe o modelo físico é o gateway."""

    def complete(self, capability: str, task: str, content: str) -> str: ...


class TicketSource(Protocol):
    """Tickets criados entre start e end, inclusive."""

    def in_period(self, start: date, end: date) -> list[dict]: ...


class ModelOutputError(Exception):
    """O modelo respondeu, mas fora do contrato da feature."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail
