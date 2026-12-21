"""Orçamento e limite de requisições por chave: recusados no gateway, sem chegar ao provider."""

import time

import pytest

from gateway_support import DEMO_BUDGET_KEY, DEMO_RPM_KEY, MASTER_KEY

CLASSIFY = {"model": "ticket-classifier",
            "messages": [{"role": "user", "content": "TASK: classify\nO produto veio quebrado, pedido #605065."}]}


def call(gateway, key):
    return gateway.post("/v1/chat/completions", headers={"Authorization": f"Bearer {key}"}, json=CLASSIFY)


@pytest.fixture
def fresh_budget_key(gateway):
    """Zera o gasto da chave de demonstração; o orçamento dela cabe em uma chamada."""
    response = gateway.post("/key/update", headers={"Authorization": f"Bearer {MASTER_KEY}"},
                            json={"key": DEMO_BUDGET_KEY, "spend": 0})
    response.raise_for_status()
    return DEMO_BUDGET_KEY


def test_orcamento_estourado_recusa_a_chamada_seguinte(gateway, provider, fresh_budget_key):
    first = call(gateway, fresh_budget_key)
    assert first.status_code == 200
    assert len(provider.calls()) == 1

    # Sem espera: o gateway soma o gasto em memória ao fim da chamada.
    refused = call(gateway, fresh_budget_key)

    assert refused.status_code == 429
    assert refused.json()["error"]["type"] == "budget_exceeded"
    assert len(provider.calls()) == 1


def test_limite_de_requisicoes_recusa_a_segunda_no_mesmo_minuto(gateway, provider):
    # rpm_limit 1: se uma execução anterior ainda ocupa a janela, espera ela liberar.
    deadline = time.monotonic() + 70
    first = call(gateway, DEMO_RPM_KEY)
    while first.status_code == 429 and time.monotonic() < deadline:
        time.sleep(min(float(first.headers.get("retry-after", 5)), 10))
        first = call(gateway, DEMO_RPM_KEY)
    assert first.status_code == 200
    assert len(provider.calls()) == 1

    refused = call(gateway, DEMO_RPM_KEY)

    assert refused.status_code == 429
    assert refused.json()["error"]["type"] == "throttling_error"
    assert len(provider.calls()) == 1
