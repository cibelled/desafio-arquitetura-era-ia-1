"""F2 Sugerir resposta: POST /tickets/reply-suggestion.

Na v1 a resposta é síncrona, com o texto inteiro no corpo (~16 s por chamada).
Os textos esperados estão em expected_suggestions.json, capturados da v1-coupled.
"""

import json
from pathlib import Path

import pytest

ROUTE = "/tickets/reply-suggestion"
EXPECTED = json.loads((Path(__file__).parent / "expected_suggestions.json").read_text(encoding="utf-8"))


@pytest.mark.parametrize("ticket_id", [
    "TK-00002",  # defeito: abertura e passos de product_defect
    "TK-00001",  # rastreio: abertura e passos de delivery
])
def test_sugere_resposta_completa(client, ticket_input, ticket_id):
    response = client.post(ROUTE, json=ticket_input(ticket_id))

    assert response.status_code == 200
    assert response.json() == {"ticket_id": ticket_id, "suggestion": EXPECTED[ticket_id]}


def test_ticket_id_vazio_e_recusado(client):
    response = client.post(ROUTE, json={"ticket_id": "", "text": "Meu pedido não chegou"})

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["type"] == "string_too_short"
    assert error["loc"] == ["body", "ticket_id"]
