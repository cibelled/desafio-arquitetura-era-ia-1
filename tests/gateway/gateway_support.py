"""Endereços, chaves e acesso ao provider simulado, compartilhados pelos testes do gateway."""

import os
import time
from datetime import datetime

import httpx

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000")
PROVIDER_URL = os.environ.get("PROVIDER_URL", "http://localhost:8090")
GATEWAY_URL = os.environ.get("GATEWAY_URL", "http://localhost:4000")
MASTER_KEY = os.environ.get("LITELLM_MASTER_KEY", "sk-litellm-master-0001")
APP_KEY = os.environ.get("HELPDESK_APP_KEY", "sk-helpdesk-app-0001")
DEMO_BUDGET_KEY = os.environ.get("DEMO_BUDGET_KEY", "sk-demo-budget-0001")
DEMO_RPM_KEY = os.environ.get("DEMO_RPM_KEY", "sk-demo-rpm-0001")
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
        calls = self._client.get("/admin/calls", params={"last": 500}).json()
        return list(reversed(calls))


def call_feature(edge: httpx.Client, route: str, body: dict) -> httpx.Response:
    """Chama a feature pela borda e devolve a resposta final.

    F3 é assíncrona: faz o polling do status e devolve o GET do resultado (200) ou o
    status com a tarefa em failed. F2 é SSE: a resposta vem com o stream inteiro lido.
    """
    response = edge.post(route, json=body)
    if route != "/reports/topics" or response.status_code != 202:
        return response
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        status = edge.get(response.headers["location"])
        if status.status_code == 303:
            return edge.get(status.headers["location"])
        if status.json()["state"] == "failed":
            return status
        time.sleep(0.5)
    raise AssertionError("relatório não terminou em 120 s")


def gap_s(first: dict, second: dict) -> float:
    return (datetime.fromisoformat(second["ts"]) - datetime.fromisoformat(first["ts"])).total_seconds()
