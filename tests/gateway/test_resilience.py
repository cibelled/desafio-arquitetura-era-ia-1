"""Fallback técnico, modelo fraco, timeout e retry com backoff, provados em /admin/calls."""

import time

import pytest

from gateway_support import APP_KEY, call_feature, gap_s

OPENAI_LARGE = ("openai", "gpt-fake-large")
ANTHROPIC_LARGE = ("anthropic", "claude-fake-large")
OPENAI_MINI = ("openai", "gpt-fake-mini")
ONE_DAY = {"start": "2026-08-01", "end": "2026-08-01"}  # 137 tickets: um lote

# Tentativas máximas declaradas em gateway/config.yaml.
PRIMARY_ATTEMPTS = 2
UNAVAILABLE = {"detail": "Serviço de IA indisponível no momento"}

FEATURES = {
    "F1": ("/tickets/classification", "classify", OPENAI_LARGE, ANTHROPIC_LARGE),
    "F4": ("/tickets/extraction", "extract", OPENAI_LARGE, ANTHROPIC_LARGE),
    "F2": ("/tickets/reply-suggestion", "suggest", ANTHROPIC_LARGE, OPENAI_LARGE),
    "F3": ("/reports/topics", "topics", ANTHROPIC_LARGE, OPENAI_LARGE),
}


def body_for(route, ticket_input):
    return ONE_DAY if route == "/reports/topics" else ticket_input("TK-00002")


def destination(call):
    return call["provider"], call["model"]


@pytest.mark.parametrize("feature", FEATURES)
def test_primario_em_500_cai_no_fallback_tecnico(feature, edge, provider, ticket_input):
    route, task, primary, fallback = FEATURES[feature]
    provider.fail(primary[0], "error_500", primary[1])

    response = call_feature(edge, route, body_for(route, ticket_input))

    assert response.status_code == 200
    calls = provider.calls()
    assert [destination(c) for c in calls] == [primary] * PRIMARY_ATTEMPTS + [fallback]
    assert [c["status"] for c in calls] == [500] * PRIMARY_ATTEMPTS + [200]
    assert all(c["task"] == task for c in calls)
    assert gap_s(calls[0], calls[1]) >= 0.5  # backoff entre as tentativas no mesmo destino


def test_dois_large_fora_usa_o_mini_e_a_extracao_falha_explicitamente(edge, provider, ticket_input):
    provider.fail("openai", "error_500", "gpt-fake-large")
    provider.fail("anthropic", "error_500", "claude-fake-large")

    for feature in ("F1", "F2", "F3"):
        route, task, _, _ = FEATURES[feature]
        response = call_feature(edge, route, body_for(route, ticket_input))
        assert response.status_code == 200, feature
        served = [c for c in provider.calls() if c["task"] == task and c["status"] == 200]
        assert [destination(c) for c in served] == [OPENAI_MINI], feature

    response = edge.post("/tickets/extraction", json=ticket_input("TK-00002"))
    assert response.status_code == 503
    assert response.json() == UNAVAILABLE
    extract_calls = [c for c in provider.calls() if c["task"] == "extract"]
    assert [destination(c) for c in extract_calls] == [OPENAI_LARGE] * PRIMARY_ATTEMPTS + [ANTHROPIC_LARGE]
    assert not any("mini" in c["model"] for c in extract_calls)


def test_classificacao_com_primario_em_timeout_responde_em_ate_15_s(edge, provider, ticket_input):
    provider.fail("openai", "timeout", "gpt-fake-large")

    start = time.monotonic()
    response = edge.post("/tickets/classification", json=ticket_input("TK-00002"))
    elapsed = time.monotonic() - start

    assert response.status_code == 200
    assert elapsed <= 15
    calls = provider.calls()
    # Timeout não repete no mesmo destino: uma tentativa travada e o fallback.
    assert [destination(c) for c in calls] == [OPENAI_LARGE, ANTHROPIC_LARGE]
    assert calls[1]["status"] == 200


def test_429_no_primario_respeita_retry_after_antes_do_fallback(edge, provider, ticket_input):
    provider.fail("openai", "error_429", "gpt-fake-large")

    response = edge.post("/tickets/classification", json=ticket_input("TK-00002"))

    assert response.status_code == 200
    calls = provider.calls()
    assert [destination(c) for c in calls] == [OPENAI_LARGE] * PRIMARY_ATTEMPTS + [ANTHROPIC_LARGE]
    assert [c["status"] for c in calls] == [429] * PRIMARY_ATTEMPTS + [200]
    assert gap_s(calls[0], calls[1]) >= 2.0  # Retry-After: 2 do provider


# A F2 também: sem nenhum trecho gerado, o SSE nem abre e o erro é o mesmo JSON.
@pytest.mark.parametrize("route", ["/tickets/classification", "/tickets/extraction", "/tickets/reply-suggestion"])
def test_dois_providers_fora_dao_erro_explicito_rapido(route, edge, provider, ticket_input):
    provider.fail("openai", "error_500")
    provider.fail("anthropic", "error_500")

    start = time.monotonic()
    response = edge.post(route, json=ticket_input("TK-00002"))
    elapsed = time.monotonic() - start

    assert response.status_code == 503
    assert response.json() == UNAVAILABLE
    assert elapsed < 8


@pytest.mark.parametrize("group", ["ticket-classifier-fallback", "ticket-classifier-weak", "order-extractor-fallback"])
def test_chave_da_app_nao_chama_os_grupos_internos(group, gateway, provider):
    response = gateway.post("/v1/chat/completions", headers={"Authorization": f"Bearer {APP_KEY}"},
                            json={"model": group, "messages": [{"role": "user", "content": "TASK: classify\nx"}]})

    assert response.status_code == 403
    assert provider.calls() == []
