"""Requisitos de experiência dos fluxos de chamada, medidos pela borda (BASE_URL).

Falhas provocadas no provider simulado (PROVIDER_URL), resetado no início e no fim de
cada teste.
"""

import json
from pathlib import Path

import httpx
import pytest

from flows_support import BASE_URL, PROVIDER_URL, TIMEOUT_S, Provider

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
def ticket_input():
    with TICKETS_FILE.open(encoding="utf-8") as file:
        tickets = {row["id"]: row for row in map(json.loads, file)}

    def build(ticket_id: str) -> dict:
        return {"ticket_id": ticket_id, "text": tickets[ticket_id]["text"]}
    return build
