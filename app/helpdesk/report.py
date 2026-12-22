import json

from .ports import LanguageModel, TicketSource
from .schemas import PeriodInput, Topic, TopicsReport

CAPABILITY = "topic-summarizer"


def split(period: PeriodInput, source: TicketSource, tickets_per_call: int) -> tuple[int, list[str]]:
    """Total de tickets do período e o conteúdo de cada lote: o mês inteiro não cabe numa chamada."""
    selected = source.in_period(period.start, period.end)
    batches = [selected[first:first + tickets_per_call] for first in range(0, len(selected), tickets_per_call)]
    return len(selected), ["\n".join(f"[{t['id']}] {t['text']}" for t in batch) for batch in batches]


def summarize(content: str, model: LanguageModel) -> list[dict]:
    """Temas de um lote."""
    return json.loads(model.complete(CAPABILITY, "topics", content))["topics"]


def merge(period: PeriodInput, total_tickets: int, answers: list[list[dict]]) -> TopicsReport:
    """Junta os temas dos lotes. `answers` vem na ordem dos lotes: os exemplos de cada
    tema são cortados em 3, então a ordem de junção decide quais ficam."""
    totals: dict[str, dict] = {}
    for answer in answers:
        for item in answer:
            current = totals.setdefault(item["topic"], {"count": 0, "examples": []})
            current["count"] += item["count"]
            current["examples"] = (current["examples"] + item["examples"])[:3]

    items = [Topic(topic=name, **data) for name, data in totals.items()]
    items.sort(key=lambda t: (-t.count, t.topic))
    return TopicsReport(start=period.start, end=period.end, total_tickets=total_tickets, topics=items)
