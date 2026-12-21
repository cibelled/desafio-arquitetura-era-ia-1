"""Entrypoint do serviço gateway: sobe o LiteLLM Proxy e garante a chave virtual da aplicação.

1. Inicia `litellm <args>` como processo filho (os args vêm do `command` do compose).
2. Espera o proxy ficar pronto com o banco conectado (GET /health/readiness).
3. Garante a chave virtual da aplicação (HELPDESK_APP_KEY), restrita às capacidades
   lógicas de HELPDESK_APP_MODELS: cria com /key/generate se não existir, ou
   reaplica a lista de modelos com /key/update se já existir. Reiniciar o gateway
   não falha nem duplica a chave.
4. Grava READY_FILE, que o healthcheck do compose exige: o gateway só fica saudável
   depois que a chave existe.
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


def ensure_app_key() -> None:
    key = os.environ["HELPDESK_APP_KEY"]
    models = os.environ["HELPDESK_APP_MODELS"].split(",")
    status, _ = request("GET", f"/key/info?key={key}")
    if status == 200:
        status, body = request("POST", "/key/update", {"key": key, "models": models})
        action = "atualizada"
    else:
        status, body = request("POST", "/key/generate",
                               {"key": key, "key_alias": "helpdesk-app", "models": models})
        action = "criada"
    if status != 200:
        raise RuntimeError(f"falha ao garantir a chave da aplicação: HTTP {status} {body}")
    log(f"chave da aplicação {action}, restrita a {models}")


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
        ensure_app_key()
    except Exception as error:  # sem a chave o gateway não deve ficar saudável
        log(str(error))
        proxy.terminate()
        proxy.wait()
        sys.exit(1)
    with open(READY_FILE, "w") as file:
        file.write("ok\n")
    sys.exit(proxy.wait())


if __name__ == "__main__":
    main()
