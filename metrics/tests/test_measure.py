"""Testes da régua de metrics/measure.py sobre um pacote de exemplo."""

import subprocess
import sys
from pathlib import Path
from textwrap import dedent

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import measure  # noqa: E402

FILES = {
    "__init__.py": "",
    # Protocol, Protocol[T] e uma classe concreta: A = 2/3. Sem imports internos.
    "base.py": """
        from typing import Protocol, TypeVar
        T = TypeVar("T")

        class Repo(Protocol[T]):
            def get(self) -> T: ...

        class Port(Protocol):
            def send(self) -> None: ...

        class Impl:
            pass
    """,
    # ABC por abc.ABC e por ABC: A = 1.
    "abstrato.py": """
        import abc
        from abc import ABC

        class Um(abc.ABC):
            pass

        class Dois(ABC):
            pass
    """,
    # Sem classes e sem imports internos: componente isolado.
    "isolado.py": """
        import os
        VALOR = os.sep
    """,
    "adapters/__init__.py": "",
    # Subpasta: relativo de nível 2 e de nível 1 dentro do subpacote.
    "adapters/gateway.py": """
        import json
        from ..base import Port
        from . import http
    """,
    # `import pacote.x`
    "adapters/http.py": """
        import pacote.abstrato
    """,
    "service.py": """
        from . import adapters
        from . import service
        from .base import Repo, Port
        from pacote import base
        from pacote.adapters.gateway import Gateway
        from .adapters import http
        import pacote.adapters

        def depois():
            from . import abstrato
    """,
}

EXPECTED = [
    {"component": "abstrato", "ca": 2, "ce": 0, "i": 0.0, "a": 1.0, "d": 0.0},
    {"component": "adapters.gateway", "ca": 1, "ce": 2, "i": 0.67, "a": 0.0, "d": 0.33},
    {"component": "adapters.http", "ca": 2, "ce": 1, "i": 0.33, "a": 0.0, "d": 0.67},
    {"component": "base", "ca": 2, "ce": 0, "i": 0.0, "a": 0.67, "d": 0.33},
    {"component": "isolado", "ca": 0, "ce": 0, "i": 0.0, "a": 0.0, "d": 1.0},
    {"component": "service", "ca": 0, "ce": 4, "i": 1.0, "a": 0.0, "d": 0.0},
]


@pytest.fixture
def pacote(tmp_path) -> Path:
    root = tmp_path / "pacote"
    for name, source in FILES.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dedent(source), encoding="utf-8")
    return root


def by_name(rows):
    return {row["component"]: row for row in rows}


def test_mede_o_pacote_de_exemplo(pacote):
    assert measure.measure(pacote) == EXPECTED


def test_subpasta_vira_nome_com_ponto_e_init_nao_e_componente(pacote):
    assert set(measure.find_components(pacote)) == {
        "abstrato", "adapters.gateway", "adapters.http", "base", "isolado", "service"}


def test_relativo_de_nivel_1_e_2(pacote):
    rows = by_name(measure.measure(pacote))
    # gateway: `from ..base import Port` (nível 2) e `from . import http` (nível 1)
    assert rows["adapters.gateway"]["ce"] == 2


def test_import_de_pacote_nao_conta_e_auto_import_nao_conta(pacote):
    # service importa `adapters` (pacote), `pacote.adapters` (pacote) e a si mesmo:
    # nada disso conta; sobram base, adapters.gateway, adapters.http e abstrato.
    tree = measure.ast.parse((pacote / "service.py").read_text(encoding="utf-8"))
    deps = measure.dependencies("service", tree, measure.find_components(pacote), "pacote")
    assert deps == {"base", "adapters.gateway", "adapters.http", "abstrato"}


def test_relativo_alem_da_raiz_nao_resolve(pacote):
    (pacote / "fora.py").write_text("from .. import base\n", encoding="utf-8")
    assert by_name(measure.measure(pacote))["fora"]["ce"] == 0


def test_componente_isolado_tem_i_zero(pacote):
    assert by_name(measure.measure(pacote))["isolado"]["i"] == 0.0


def test_cli_grava_csv_com_lf_e_grafico(pacote, tmp_path):
    out = tmp_path / "results"
    script = Path(measure.__file__)
    subprocess.run([sys.executable, str(script), str(pacote), "--name", "exemplo", "--out", str(out)],
                   check=True, capture_output=True)

    content = (out / "exemplo.csv").read_bytes()
    assert b"\r\n" not in content
    assert content.decode("utf-8").splitlines() == [
        "component,ca,ce,i,a,d",
        "abstrato,2,0,0.0,1.0,0.0",
        "adapters.gateway,1,2,0.67,0.0,0.33",
        "adapters.http,2,1,0.33,0.0,0.67",
        "base,2,0,0.0,0.67,0.33",
        "isolado,0,0,0.0,0.0,1.0",
        "service,0,4,1.0,0.0,0.0",
    ]
    assert (out / "exemplo.png").read_bytes().startswith(b"\x89PNG")
