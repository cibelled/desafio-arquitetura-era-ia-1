"""F2 Sugerir resposta: POST /tickets/reply-suggestion.

Desde a Etapa 6 a resposta é um stream SSE: eventos `data: {"chunk": "..."}` e, no fim,
`event: end` com `data: {"ticket_id": "..."}`. Os trechos juntos são o mesmo texto que a
v1 devolvia inteiro, capturado da v1-coupled em expected_suggestions.json.
"""

import json
from pathlib import Path

import pytest

ROUTE = "/tickets/reply-suggestion"
EXPECTED = json.loads((Path(__file__).parent / "expected_suggestions.json").read_text(encoding="utf-8"))


def read_events(response) -> list[tuple[str | None, dict]]:
    events, event = [], None
    for line in response.iter_lines():
        if line.startswith("event: "):
            event = line.removeprefix("event: ")
        elif line.startswith("data: "):
            events.append((event, json.loads(line.removeprefix("data: "))))
            event = None
    return events


@pytest.mark.parametrize("ticket_id", [
    "TK-00002",  # defeito: abertura e passos de product_defect
    "TK-00001",  # rastreio: abertura e passos de delivery
])
def test_sugere_resposta_completa_em_stream(client, ticket_input, ticket_id):
    with client.stream("POST", ROUTE, json=ticket_input(ticket_id)) as response:
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/event-stream"
        events = read_events(response)

    *chunks, last = events
    assert all(event is None for event, _ in chunks)
    assert "".join(data["chunk"] for _, data in chunks) == EXPECTED[ticket_id]
    assert last == ("end", {"ticket_id": ticket_id})


def test_ticket_id_vazio_e_recusado(client):
    response = client.post(ROUTE, json={"ticket_id": "", "text": "Meu pedido não chegou"})

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["type"] == "string_too_short"
    assert error["loc"] == ["body", "ticket_id"]
