"""Testes de caracterização: fixam o comportamento observado da v1-coupled.

Sempre pela borda (BASE_URL, padrão http://localhost:8000), com o provider simulado
no modo normal. O provider é determinístico, então os corpos esperados são exatos.
"""

import json
import os
from pathlib import Path

import httpx
import pytest

BASE_URL = os.environ.get("BASE_URL", "http://localhost:8000")
TICKETS_FILE = Path(__file__).resolve().parents[2] / "data" / "tickets.jsonl"

# Folgado de propósito: na v1, a F2 leva ~16 s e a F3 ~10 s por lote de 150 tickets.
TIMEOUT_S = 60


@pytest.fixture(scope="session")
def client():
    with httpx.Client(base_url=BASE_URL, timeout=TIMEOUT_S) as c:
        yield c


@pytest.fixture(scope="session")
def tickets() -> dict[str, dict]:
    with TICKETS_FILE.open(encoding="utf-8") as file:
        rows = (json.loads(line) for line in file)
        return {row["id"]: row for row in rows}


@pytest.fixture(scope="session")
def ticket_input(tickets):
    """Monta a entrada {ticket_id, text} das features a partir de um ticket real."""
    def build(ticket_id: str) -> dict:
        return {"ticket_id": ticket_id, "text": tickets[ticket_id]["text"]}
    return build
