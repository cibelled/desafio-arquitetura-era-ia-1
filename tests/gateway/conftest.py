"""Testes de resiliência e governança do gateway.

Pela borda (BASE_URL, padrão http://localhost:8000) para as features, e direto no
gateway (GATEWAY_URL, padrão http://localhost:4000) para as chaves. As falhas são
provocadas no provider simulado (PROVIDER_URL, padrão http://localhost:8090) e toda
afirmação é conferida em /admin/calls. O provider é resetado no início e no fim de
cada teste.
"""

import json
from pathlib import Path

import httpx
import pytest

from gateway_support import BASE_URL, GATEWAY_URL, PROVIDER_URL, TIMEOUT_S, Provider

TICKETS_FILE = Path(__file__).resolve().parents[2] / "data" / "tickets.jsonl"


@pytest.fixture
def provider():
    with httpx.Client(base_url=PROVIDER_URL, timeout=TIMEOUT_S) as client:
        fake = Provider(client)
        fake.reset()
        yield fake
        fake.reset()


@pytest.fixture(scope="session")
def edge():
    with httpx.Client(base_url=BASE_URL, timeout=TIMEOUT_S) as client:
        yield client


@pytest.fixture(scope="session")
def gateway():
    with httpx.Client(base_url=GATEWAY_URL, timeout=TIMEOUT_S) as client:
        yield client


@pytest.fixture(scope="session")
def tickets() -> dict[str, dict]:
    with TICKETS_FILE.open(encoding="utf-8") as file:
        rows = (json.loads(line) for line in file)
        return {row["id"]: row for row in rows}


@pytest.fixture(scope="session")
def ticket_input(tickets):
    def build(ticket_id: str) -> dict:
        return {"ticket_id": ticket_id, "text": tickets[ticket_id]["text"]}
    return build
