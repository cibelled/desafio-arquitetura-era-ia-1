"""F1 e F4 síncronas, F2 em streaming SSE, F3 em Asynchronous Request-Reply.

Nenhum destes cenários pode terminar em 504 da borda: cada teste confere o status
esperado de toda resposta que recebe.
"""

import time

from flows_support import poll_until_final, read_sse

MONTH = {"start": "2026-08-01", "end": "2026-08-31"}


def test_f1_responde_em_ate_3_s(edge, provider, ticket_input):
    start = time.monotonic()
    response = edge.post("/tickets/classification", json=ticket_input("TK-00002"))
    elapsed = time.monotonic() - start

    assert response.status_code == 200
    assert elapsed <= 3


def test_f1_com_primario_em_timeout_responde_em_ate_15_s(edge, provider, ticket_input):
    provider.fail("openai", "timeout", "gpt-fake-large")

    start = time.monotonic()
    response = edge.post("/tickets/classification", json=ticket_input("TK-00002"))
    elapsed = time.monotonic() - start

    assert response.status_code == 200
    assert elapsed <= 15


def test_f2_primeiro_trecho_cedo_e_texto_ate_o_fim(edge, provider, ticket_input):
    start = time.monotonic()
    with edge.stream("POST", "/tickets/reply-suggestion", json=ticket_input("TK-00002")) as response:
        assert response.status_code == 200
        assert response.headers["content-type"] == "text/event-stream"
        events = read_sse(response, start)
    total = time.monotonic() - start

    *chunks, last = events
    assert all(e.event is None and set(e.data) == {"chunk"} for e in chunks)
    first = chunks[0].at_s
    assert first <= 1.5
    assert first < total / 2
    # O texto continua chegando aos poucos até completar, sem acumular num bloco.
    assert chunks[len(chunks) // 2].at_s > total / 4
    assert max(b.at_s - a.at_s for a, b in zip(chunks, chunks[1:])) < 1
    assert last.event == "end" and last.data == {"ticket_id": "TK-00002"}


def test_f2_com_erro_no_meio_do_stream_termina_com_event_error(edge, provider, ticket_input):
    provider.fail("anthropic", "midstream_error", "claude-fake-large")

    start = time.monotonic()
    with edge.stream("POST", "/tickets/reply-suggestion", json=ticket_input("TK-00002")) as response:
        assert response.status_code == 200
        events = read_sse(response, start)

    *chunks, last = events
    assert chunks and all(e.event is None for e in chunks)
    assert last.event == "error"
    assert last.data == {"ticket_id": "TK-00002", "message": "A geração foi interrompida"}
    # Sem fallback no meio do stream: o texto não vira uma emenda de dois modelos.
    assert {(c["provider"], c["model"]) for c in provider.calls()} == {("anthropic", "claude-fake-large")}


def test_f3_mes_inteiro_aceito_em_ate_1_s_e_pronto_depois(edge, provider):
    start = time.monotonic()
    accepted = edge.post("/reports/topics", json=MONTH)
    elapsed = time.monotonic() - start

    assert accepted.status_code == 202
    assert elapsed <= 1
    job_id = accepted.json()["id"]
    assert accepted.headers["location"] == f"/reports/topics/status/{job_id}"
    assert accepted.headers["retry-after"] == "5"

    status = poll_until_final(edge, accepted.headers["location"], timeout_s=180)
    assert status.status_code == 303
    assert status.headers["location"] == f"/reports/topics/{job_id}"

    result = edge.get(status.headers["location"])
    assert result.status_code == 200
    assert result.json()["total_tickets"] == 5000
    topics_calls = [c for c in provider.calls() if c["task"] == "topics"]
    assert len(topics_calls) == 34  # 5000 tickets / 150 por lote
    assert all(c["status"] == 200 for c in topics_calls)


def test_f3_com_os_dois_providers_fora_chega_a_failed_em_ate_60_s(edge, provider):
    provider.fail("openai", "error_500")
    provider.fail("anthropic", "error_500")

    start = time.monotonic()
    accepted = edge.post("/reports/topics", json=MONTH)
    assert accepted.status_code == 202

    status = poll_until_final(edge, accepted.headers["location"], timeout_s=60)
    assert status.status_code == 200
    body = status.json()
    assert body["state"] == "failed"
    assert body["reason"]
    assert time.monotonic() - start <= 60

    result = edge.get(f"/reports/topics/{accepted.json()['id']}")
    assert result.status_code == 409
