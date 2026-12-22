"""Endereços, acesso ao provider simulado e leitores dos fluxos SSE e assíncrono."""

import json
import os
import time

import httpx

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")
TIMEOUT_S = 60


class Provider:
    def __init__(self, client: httpx.Client):
        self._client = client

    def reset(self) -> None:
        self._client.post("/admin/reset").raise_for_status()

    def fail(self, provider: str, mode: str, model: str | None = None) -> None:
        body = {"provider": provider, "mode": mode, **({"model": model} if model else {})}
        self._client.post("/admin/failures", json=body).raise_for_status()

    def calls(self) -> list[dict]:
        """Chamadas recebidas pelo provider, da mais antiga para a mais recente."""
        return list(reversed(self._client.get("/admin/calls", params={"last": 500}).json()))


class TimedEvent:
    def __init__(self, at_s: float, event: str | None, data: dict):
        self.at_s, self.event, self.data = at_s, event, data


def read_sse(response: httpx.Response, start: float) -> list[TimedEvent]:
    """Eventos SSE com o instante (desde `start`) em que cada um chegou."""
    events, event = [], None
    for line in response.iter_lines():
        if line.startswith("event: "):
            event = line.removeprefix("event: ")
        elif line.startswith("data: "):
            events.append(TimedEvent(time.monotonic() - start, event, json.loads(line.removeprefix("data: "))))
            event = None
    return events


def poll_until_final(edge: httpx.Client, status_url: str, timeout_s: float) -> httpx.Response:
    """Consulta o status até 303 (pronto) ou failed; falha se passar de timeout_s."""
    deadline = time.monotonic() + timeout_s
    while True:
        status = edge.get(status_url)
        assert status.status_code in (200, 303), status.text
        if status.status_code == 303 or status.json()["state"] == "failed":
            return status
        assert time.monotonic() < deadline, f"tarefa ainda em {status.json()} depois de {timeout_s} s"
        time.sleep(0.5)
