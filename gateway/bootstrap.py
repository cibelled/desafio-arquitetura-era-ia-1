"""Entrypoint do serviço gateway: sobe o LiteLLM Proxy e garante as chaves virtuais.

1. Inicia `litellm <args>` como processo filho (os args vêm do `command` do compose).
2. Espera o proxy ficar pronto com o banco conectado (GET /health/readiness).
3. Garante cada chave de KEYS_FILE (a da aplicação e as de demonstração de governança),
   cujo valor vem da variável de ambiente `key_env`: cria com /key/generate se não
   existir; se existir, manda para /key/update só os campos que divergem do arquivo.
   Reenviar `budget_duration` recalcula o fim do período do orçamento, então um
   reinício que reaplicasse tudo adiaria o reset do gasto para sempre. Reiniciar o
   gateway não falha, não duplica chaves e não mexe no gasto acumulado.
4. Grava READY_FILE, que o healthcheck do compose exige: o gateway só fica saudável
   depois que as chaves existem.
5. Fica esperando o filho e repassa SIGTERM/SIGINT para ele.

Só biblioteca padrão (roda com o Python da própria imagem do LiteLLM).
"""

import json
import os
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.request

BASE_URL = "http://127.0.0.1:4000"
READY_FILE = "/tmp/helpdesk-key-ready"
KEYS_FILE = "/gateway/keys.json"
# Campos de política que o arquivo controla; ausente no arquivo = sem limite (None).
POLICY_FIELDS = ("key_alias", "models", "max_budget", "budget_duration", "rpm_limit")
# O próprio LiteLLM dá até 600 s para preparar o Prisma na primeira subida.
STARTUP_TIMEOUT_S = 660


def log(message: str) -> None:
    print(f"[bootstrap] {time.strftime('%H:%M:%S')} {message}", flush=True)


def request(method: str, path: str, body: dict | None = None) -> tuple[int, dict]:
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(BASE_URL + path, data=data, method=method, headers={
        "Authorization": f"Bearer {os.environ['LITELLM_MASTER_KEY']}",
        "Content-Type": "application/json",
    })
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")


def wait_until_ready(proxy: subprocess.Popen) -> None:
    deadline = time.monotonic() + STARTUP_TIMEOUT_S
    while time.monotonic() < deadline:
        if proxy.poll() is not None:
            sys.exit(f"[bootstrap] litellm saiu com código {proxy.returncode} antes de ficar pronto")
        try:
            status, body = request("GET", "/health/readiness")
            if status == 200 and body.get("db") == "connected":
                return
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(2)
    proxy.terminate()
    sys.exit(f"[bootstrap] litellm não ficou pronto em {STARTUP_TIMEOUT_S} s")


def ensure_key(spec: dict) -> None:
    key = os.environ[spec["key_env"]]
    desired = {field: spec.get(field) for field in POLICY_FIELDS}
    status, body = request("GET", f"/key/info?key={key}")
    if status == 200:
        current = body.get("info", {})
        changed = {field: value for field, value in desired.items()
                   if not same(field, current.get(field), value)}
        if changed:
            status, body = request("POST", "/key/update", {"key": key, **changed})
            action = f"atualizada ({', '.join(changed)})"
        else:
            action = "já conforme"
    else:
        status, body = request("POST", "/key/generate",
                               {"key": key, **{f: v for f, v in desired.items() if v is not None}})
        action = "criada"
    if status != 200:
        raise RuntimeError(f"falha ao garantir a chave {desired['key_alias']}: HTTP {status} {body}")
    log(f"chave {desired['key_alias']} {action}: {desired}")


def same(field: str, current, desired) -> bool:
    if field == "models":
        return sorted(current or []) == sorted(desired or [])
    return current == desired


def main() -> None:
    log("iniciando litellm")
    proxy = subprocess.Popen(["litellm", *sys.argv[1:]])
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda signum, _frame: proxy.send_signal(signum))

    try:
        os.remove(READY_FILE)
    except FileNotFoundError:
        pass
    wait_until_ready(proxy)
    log("litellm pronto, banco conectado")
    try:
        with open(KEYS_FILE, encoding="utf-8") as file:
            for spec in json.load(file):
                ensure_key(spec)
    except Exception as error:  # sem as chaves o gateway não deve ficar saudável
        log(str(error))
        proxy.terminate()
        proxy.wait()
        sys.exit(1)
    with open(READY_FILE, "w") as file:
        file.write("ok\n")
    sys.exit(proxy.wait())


if __name__ == "__main__":
    main()
