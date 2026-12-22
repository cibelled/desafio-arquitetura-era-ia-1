from collections.abc import Generator
from datetime import date
from typing import Protocol


class LanguageModel(Protocol):
    """Completa uma tarefa numa capacidade lógica; quem escolhe o modelo físico é o gateway."""

    def complete(self, capability: str, task: str, content: str) -> str: ...

    def stream(self, capability: str, task: str, content: str) -> Generator[str, None, None]:
        """Trechos do texto à medida que são gerados.

        ModelUnavailableError antes do primeiro trecho: nenhum destino respondeu.
        Depois dele: a geração foi interrompida no meio.
        Quem parar de consumir no meio chama close(): a geração para e deixa de custar.
        """
        ...


class TicketSource(Protocol):
    """Tickets criados entre start e end, inclusive."""

    def in_period(self, start: date, end: date) -> list[dict]: ...


class ModelOutputError(Exception):
    """O modelo respondeu, mas fora do contrato da feature."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class ModelUnavailableError(Exception):
    """Nenhuma resposta do modelo: destinos esgotados, tempo esgotado, limite ou orçamento."""

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail
