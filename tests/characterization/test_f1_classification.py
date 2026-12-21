"""F1 Classificar ticket: POST /tickets/classification."""

import pytest

ROUTE = "/tickets/classification"


@pytest.mark.parametrize("ticket_id, category, priority", [
    # nota fiscal + "quebrado" -> defeito, sem palavra de urgência
    ("TK-00002", "product_defect", "medium"),
    # "cobrança duplicada" -> pagamento com prioridade alta
    ("TK-00395", "payment", "high"),
    # cupom não aplicado -> nenhuma categoria específica
    ("TK-00004", "other", "medium"),
])
def test_classifica_ticket_real(client, ticket_input, ticket_id, category, priority):
    response = client.post(ROUTE, json=ticket_input(ticket_id))

    assert response.status_code == 200
    assert response.json() == {"ticket_id": ticket_id, "category": category, "priority": priority}


def test_text_vazio_e_recusado(client):
    response = client.post(ROUTE, json={"ticket_id": "TK-00002", "text": ""})

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["type"] == "string_too_short"
    assert error["loc"] == ["body", "text"]
