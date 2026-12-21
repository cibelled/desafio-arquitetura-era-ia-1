"""Métrica de acoplamento (Main Sequence) de um pacote Python.

Uso:
    python metrics/measure.py <caminho para app/helpdesk> --name <nome>

Grava metrics/results/<nome>.csv (cabeçalho `component,ca,ce,i,a,d`) e
metrics/results/<nome>.png (gráfico A × I com a Main Sequence).

Régua (fixa, requisito 3 do desafio):

- Componente: cada arquivo .py dentro da pasta passada, recursivamente, exceto
  `__init__.py`. É identificado pelo caminho relativo com pontos
  (ex.: `adapters/gateway.py` -> `adapters.gateway`).
- Dependência: um import, relativo ou absoluto, que resolve para OUTRO
  componente. O nome do pacote raiz é o nome da pasta passada. Contam como
  conjunto (sem duplicar) e sem auto-import. Imports em qualquer ponto do
  módulo contam (dentro de funções inclusive). Biblioteca padrão, bibliotecas
  externas e pacotes (pastas, mesmo com `__init__.py`) não contam.
- Ca: quantos componentes importam este. Ce: quantos este importa.
- I = Ce / (Ce + Ca), ou 0 quando os dois são zero.
- A = classes abstratas / total de classes do módulo (todas as ClassDef, também
  as aninhadas), ou 0 sem classes. Abstrata é a classe que tem entre as bases
  `Protocol` ou `ABC`, em qualquer grafia: `Protocol`, `typing.Protocol`,
  `Protocol[T]`, `ABC`, `abc.ABC`.
- D = |A + I - 1|. I, A e D são arredondados para 2 casas no fim.

Imports tratados (exemplos com o pacote raiz `helpdesk`):

- `from . import config, llm`: cada nome que é um componente conta.
- `from .schemas import X`: conta `schemas` (X não é componente).
- `from ..ports import Gateway`: o nível relativo sobe a partir do pacote do
  módulo atual; subir além da raiz não resolve para nada.
- `from helpdesk import config`, `from helpdesk.adapters.gateway import X`.
- `import helpdesk.config` (também com `as`).
"""

import argparse
import ast
import csv
from pathlib import Path

ABSTRACT_BASES = {"Protocol", "ABC"}
HEADER = ["component", "ca", "ce", "i", "a", "d"]
RESULTS_DIR = Path(__file__).resolve().parent / "results"


def find_components(root: Path) -> dict[str, Path]:
    components = {}
    for path in sorted(root.rglob("*.py")):
        if path.name == "__init__.py":
            continue
        parts = path.relative_to(root).with_suffix("").parts
        components[".".join(parts)] = path
    return components


def resolve_from(node: ast.ImportFrom, package: list[str], root_name: str) -> list[str] | None:
    """Partes (relativas à raiz) do módulo em `from <módulo> import ...`, ou None se fora do pacote."""
    module = node.module.split(".") if node.module else []
    if node.level == 0:
        if not module or module[0] != root_name:
            return None
        return module[1:]
    up = node.level - 1
    if up > len(package):
        return None
    return package[:len(package) - up] + module


def dependencies(name: str, tree: ast.Module, components: dict[str, Path], root_name: str) -> set[str]:
    package = name.split(".")[:-1]
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            base = resolve_from(node, package, root_name)
            if base is None:
                continue
            for alias in node.names:
                candidate = ".".join(base + [alias.name])
                if candidate in components:
                    found.add(candidate)
                elif ".".join(base) in components:
                    found.add(".".join(base))
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split(".")
                if parts[0] == root_name and ".".join(parts[1:]) in components:
                    found.add(".".join(parts[1:]))
    found.discard(name)
    return found


def base_name(base: ast.expr) -> str | None:
    if isinstance(base, ast.Subscript):
        base = base.value
    if isinstance(base, ast.Name):
        return base.id
    if isinstance(base, ast.Attribute):
        return base.attr
    return None


def abstractness(tree: ast.Module) -> float:
    classes = [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]
    if not classes:
        return 0.0
    abstract = [c for c in classes if any(base_name(b) in ABSTRACT_BASES for b in c.bases)]
    return len(abstract) / len(classes)


def measure(root: Path) -> list[dict]:
    root = root.resolve()
    components = find_components(root)
    trees = {name: ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
             for name, path in components.items()}
    deps = {name: dependencies(name, tree, components, root.name) for name, tree in trees.items()}

    rows = []
    for name in sorted(components):
        ce = len(deps[name])
        ca = sum(1 for other in components if name in deps[other])
        i = ce / (ce + ca) if ce + ca else 0.0
        a = abstractness(trees[name])
        d = abs(a + i - 1)
        rows.append({"component": name, "ca": ca, "ce": ce,
                     "i": round(i, 2), "a": round(a, 2), "d": round(d, 2)})
    return rows


def write_csv(rows: list[dict], path: Path) -> None:
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=HEADER, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def label_positions(rows: list[dict], min_gap: float = 0.045) -> list[tuple[float, float]]:
    """Posição de cada rótulo: ao lado do ponto, empurrada para cima se colidir com outro."""
    placed: list[tuple[float, float]] = []
    for row in rows:
        x, y = row["i"] + 0.02, row["a"] + 0.02
        while any(abs(x - px) < 0.25 and abs(y - py) < min_gap for px, py in placed):
            y += min_gap
        placed.append((x, y))
    return placed


def plot(rows: list[dict], name: str, path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    fig, ax = plt.subplots(figsize=(8, 8))
    # Zonas pela régua dos critérios: D >= 0,5 com A e I do mesmo lado de 0,5.
    ax.fill([0, 0.5, 0], [0, 0, 0.5], color="tab:red", alpha=0.15)
    ax.fill([1, 0.5, 1], [1, 1, 0.5], color="tab:orange", alpha=0.15)
    ax.text(0.02, 0.36, "Zona de dor", color="tab:red", fontsize=11, weight="bold")
    ax.text(0.72, 0.93, "Zona de inutilidade", color="tab:orange", fontsize=11, weight="bold")
    ax.plot([0, 1], [1, 0], color="tab:gray", linestyle="--", label="Main Sequence (A + I = 1)")

    ax.scatter([r["i"] for r in rows], [r["a"] for r in rows], color="tab:blue", zorder=3)
    for row, (lx, ly) in zip(rows, label_positions(rows)):
        ax.annotate(row["component"], xy=(row["i"], row["a"]), xytext=(lx, ly), fontsize=9,
                    arrowprops={"arrowstyle": "-", "color": "tab:gray", "lw": 0.5})

    ax.set_xlim(-0.02, 1.05)
    ax.set_ylim(-0.02, 1.05)
    ax.set_xlabel("I (instabilidade)")
    ax.set_ylabel("A (abstração)")
    ax.set_title(f"A × I: {name}")
    ax.grid(True, alpha=0.3)
    ax.legend(loc="upper center")
    fig.savefig(path, dpi=120, bbox_inches="tight", metadata={"Software": None})
    plt.close(fig)


def main() -> None:
    parser = argparse.ArgumentParser(description="Mede Ca, Ce, I, A e D por componente.")
    parser.add_argument("path", type=Path, help="pasta do pacote (ex.: app/helpdesk)")
    parser.add_argument("--name", required=True, help="nome da medição (ex.: v1-coupled)")
    parser.add_argument("--out", type=Path, default=RESULTS_DIR, help="pasta de saída")
    args = parser.parse_args()

    if not args.path.is_dir():
        parser.error(f"pasta não encontrada: {args.path}")
    rows = measure(args.path)
    args.out.mkdir(parents=True, exist_ok=True)
    write_csv(rows, args.out / f"{args.name}.csv")
    plot(rows, args.name, args.out / f"{args.name}.png")
    for row in rows:
        print(",".join(str(row[h]) for h in HEADER))


if __name__ == "__main__":
    main()
