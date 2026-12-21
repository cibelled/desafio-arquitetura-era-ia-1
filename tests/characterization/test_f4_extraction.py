"""F4 Extrair dados do pedido: POST /tickets/extraction."""

import pytest

ROUTE = "/tickets/extraction"


@pytest.mark.parametrize("ticket_id, order_number, product", [
    # nota fiscal 530720 antes do pedido #605065: o pedido é o número certo
    ("TK-00002", "#605065", None),
    # nota fiscal 719371 antes do pedido 650818 (sem #), com produto citado
    ("TK-00138", "#650818", "mochila executiva"),
    # pedido sem nota fiscal, com produto citado
    ("TK-00068", "#279185", "panela de pressão"),
    # nenhum pedido citado
    ("TK-00001", None, None),
])
def test_extrai_pedido_e_produto(client, ticket_input, ticket_id, order_number, product):
    response = client.post(ROUTE, json=ticket_input(ticket_id))

    assert response.status_code == 200
    assert response.json() == {"ticket_id": ticket_id, "order_number": order_number, "product": product}


def test_sem_text_e_recusado(client):
    response = client.post(ROUTE, json={"ticket_id": "TK-00002"})

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["type"] == "missing"
    assert error["loc"] == ["body", "text"]
