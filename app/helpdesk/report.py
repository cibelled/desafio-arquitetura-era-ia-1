import json

from .ports import LanguageModel, TicketSource
from .schemas import PeriodInput, Topic, TopicsReport

CAPABILITY = "topic-summarizer"


def topics(period: PeriodInput, model: LanguageModel, source: TicketSource, tickets_per_call: int) -> TopicsReport:
    selected = source.in_period(period.start, period.end)

    # O mês inteiro não cabe numa chamada: processa em lotes, um depois do outro.
    totals: dict[str, dict] = {}
    for first in range(0, len(selected), tickets_per_call):
        batch = selected[first:first + tickets_per_call]
        content = "\n".join(f"[{t['id']}] {t['text']}" for t in batch)
        answer = json.loads(model.complete(CAPABILITY, "topics", content))
        for item in answer["topics"]:
            current = totals.setdefault(item["topic"], {"count": 0, "examples": []})
            current["count"] += item["count"]
            current["examples"] = (current["examples"] + item["examples"])[:3]

    items = [Topic(topic=name, **data) for name, data in totals.items()]
    items.sort(key=lambda t: (-t.count, t.topic))
    return TopicsReport(start=period.start, end=period.end, total_tickets=len(selected), topics=items)
