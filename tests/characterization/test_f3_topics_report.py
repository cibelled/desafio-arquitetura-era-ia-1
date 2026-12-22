"""F3 Relatório de temas: Asynchronous Request-Reply desde a Etapa 6.

POST /reports/topics responde 202 com Location (status) e Retry-After; o status
responde 303 para o resultado quando a tarefa termina; o resultado tem o mesmo corpo
que a v1 devolvia de forma síncrona. Os corpos esperados são os da v1-coupled.
Usa períodos de um único dia; o mês inteiro fica em tests/flows/.
"""

import time

ROUTE = "/reports/topics"
POLL_TIMEOUT_S = 120


def run_report(client, period: dict):
    accepted = client.post(ROUTE, json=period)
    assert accepted.status_code == 202
    job_id = accepted.json()["id"]
    assert accepted.headers["location"] == f"/reports/topics/status/{job_id}"
    assert accepted.headers["retry-after"] == "5"

    deadline = time.monotonic() + POLL_TIMEOUT_S
    while True:
        status = client.get(accepted.headers["location"])
        if status.status_code == 303:
            break
        assert status.status_code == 200
        assert status.json()["state"] in ("pending", "running")
        assert time.monotonic() < deadline
        time.sleep(0.5)

    assert status.headers["location"] == f"/reports/topics/{job_id}"
    return client.get(status.headers["location"])


def test_relatorio_de_um_dia_em_um_lote(client):
    # 137 tickets: cabe num único lote de 150.
    response = run_report(client, {"start": "2026-08-01", "end": "2026-08-01"})

    assert response.status_code == 200
    assert response.json() == {
        "start": "2026-08-01",
        "end": "2026-08-01",
        "total_tickets": 137,
        "topics": [
            {"topic": "Problema no rastreio", "count": 20, "examples": ["TK-00001", "TK-00007", "TK-00008"]},
            {"topic": "Pedido extraviado", "count": 15, "examples": ["TK-00005", "TK-00006", "TK-00009"]},
            {"topic": "Troca por tamanho", "count": 11, "examples": ["TK-00015", "TK-00039", "TK-00045"]},
            {"topic": "Arrependimento de compra", "count": 9, "examples": ["TK-00022", "TK-00034", "TK-00044"]},
            {"topic": "Estorno pendente", "count": 9, "examples": ["TK-00024", "TK-00033", "TK-00046"]},
            {"topic": "Outros assuntos", "count": 9, "examples": ["TK-00003", "TK-00011", "TK-00017"]},
            {"topic": "Pix não reconhecido", "count": 9, "examples": ["TK-00021", "TK-00023", "TK-00050"]},
            {"topic": "Problema com boleto", "count": 9, "examples": ["TK-00020", "TK-00027", "TK-00029"]},
            {"topic": "Atraso na entrega", "count": 8, "examples": ["TK-00010", "TK-00025", "TK-00028"]},
            {"topic": "Defeito de fabricação", "count": 8, "examples": ["TK-00035", "TK-00041", "TK-00071"]},
            {"topic": "Produto não liga", "count": 8, "examples": ["TK-00018", "TK-00030", "TK-00036"]},
            {"topic": "Cobrança duplicada", "count": 6, "examples": ["TK-00058", "TK-00099", "TK-00102"]},
            {"topic": "Produto danificado", "count": 6, "examples": ["TK-00002", "TK-00040", "TK-00048"]},
            {"topic": "Acesso à conta", "count": 5, "examples": ["TK-00012", "TK-00014", "TK-00072"]},
            {"topic": "Cupom de desconto", "count": 5, "examples": ["TK-00004", "TK-00107", "TK-00108"]},
        ],
    }


def test_relatorio_de_um_dia_em_dois_lotes(client):
    # 169 tickets: dois lotes (150 + 19), fixa a soma das contagens e o corte em 3 exemplos.
    response = run_report(client, {"start": "2026-08-03", "end": "2026-08-03"})

    assert response.status_code == 200
    assert response.json() == {
        "start": "2026-08-03",
        "end": "2026-08-03",
        "total_tickets": 169,
        "topics": [
            {"topic": "Atraso na entrega", "count": 18, "examples": ["TK-00283", "TK-00285", "TK-00293"]},
            {"topic": "Pedido extraviado", "count": 17, "examples": ["TK-00289", "TK-00290", "TK-00295"]},
            {"topic": "Problema no rastreio", "count": 16, "examples": ["TK-00280", "TK-00284", "TK-00300"]},
            {"topic": "Acesso à conta", "count": 14, "examples": ["TK-00281", "TK-00291", "TK-00294"]},
            {"topic": "Estorno pendente", "count": 14, "examples": ["TK-00276", "TK-00287", "TK-00335"]},
            {"topic": "Pix não reconhecido", "count": 13, "examples": ["TK-00282", "TK-00311", "TK-00316"]},
            {"topic": "Arrependimento de compra", "count": 11, "examples": ["TK-00275", "TK-00286", "TK-00310"]},
            {"topic": "Defeito de fabricação", "count": 11, "examples": ["TK-00277", "TK-00298", "TK-00317"]},
            {"topic": "Produto danificado", "count": 11, "examples": ["TK-00279", "TK-00292", "TK-00315"]},
            {"topic": "Troca por tamanho", "count": 10, "examples": ["TK-00306", "TK-00329", "TK-00350"]},
            {"topic": "Outros assuntos", "count": 9, "examples": ["TK-00288", "TK-00307", "TK-00353"]},
            {"topic": "Problema com boleto", "count": 8, "examples": ["TK-00312", "TK-00325", "TK-00336"]},
            {"topic": "Cobrança duplicada", "count": 6, "examples": ["TK-00296", "TK-00309", "TK-00323"]},
            {"topic": "Produto não liga", "count": 6, "examples": ["TK-00278", "TK-00308", "TK-00375"]},
            {"topic": "Cupom de desconto", "count": 5, "examples": ["TK-00303", "TK-00314", "TK-00333"]},
        ],
    }


def test_inicio_depois_do_fim_e_recusado(client):
    response = client.post(ROUTE, json={"start": "2026-08-31", "end": "2026-08-01"})

    assert response.status_code == 422
    assert response.json() == {"detail": "A data inicial é posterior à data final"}


def test_data_invalida_e_recusada(client):
    response = client.post(ROUTE, json={"start": "2026-08-32", "end": "2026-08-31"})

    assert response.status_code == 422
    [error] = response.json()["detail"]
    assert error["loc"] == ["body", "start"]
