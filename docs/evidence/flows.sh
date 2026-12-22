#!/usr/bin/env bash
# Provas dos fluxos de chamada pela borda (docs/evidence/flows.md).
# Uso, na raiz do repositório com o compose no ar: bash docs/evidence/flows.sh <caso>
# Casos: f1 f4 f2 f2mid f2timeout f2mini f2down f2cancel f3month f3mini f3down f3errors
# Precisa de curl e python no PATH (Git Bash no Windows). Reseta o provider no início e no fim.
reset() { curl -s -X POST localhost:8090/admin/reset >/dev/null; }
fail()  { curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d "$1" >/dev/null; }
calls() { curl -s "localhost:8090/admin/calls?last=${1:-50}" | python -c '
import json, sys
calls = list(reversed(json.load(sys.stdin)))
if len(calls) > 12:
    from collections import Counter
    for (p, m, t, s), n in sorted(Counter((c["provider"], c["model"], c["task"], c["status"]) for c in calls).items(), key=str):
        print("%3d x %-9s %-17s %-8s status=%s" % (n, p, m, t, s))
else:
    for c in calls:
        print("%s %-9s %-17s %-8s stream=%s status=%s duration_ms=%s" % (c["ts"][11:23], c["provider"], c["model"], c["task"], c["stream"], c["status"], c["duration_ms"]))'; }
# Carimba cada linha do SSE com o tempo desde o envio; mostra as 3 primeiras, uma a cada 150 e as 2 últimas.
stamp() { python -u -c '
import sys, time
t0 = float(sys.argv[1]); lines = []
for line in iter(sys.stdin.readline, ""):
    line = line.rstrip()
    if line.startswith(("HTTP/", "Content-Type", "Cache-Control", "X-Accel")):
        print("%6.2fs  %s" % (time.time() - t0, line))
    elif line.startswith(("data:", "event:")):
        lines.append("%6.2fs  %s" % (time.time() - t0, line[:110]))
for i, l in enumerate(lines):
    if i < 3 or i % 150 == 0 or i >= len(lines) - 2:
        print(l)
    elif i == 3:
        print("   ...")
print("(%d linhas de evento)" % len(lines))' "$1"; }
sse() { local t0=$(date +%s.%N); curl -sN -D - -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" --data-binary @- <<<"$1" | stamp "$t0"; }
post() { curl -s -w '\nHTTP %{http_code} em %{time_total}s\n' -X POST "localhost:8000/$1" -H "Content-Type: application/json" --data-binary @- <<<"$2" | cut -c1-160; }
# F3: POST, polling do status a cada 1 s (mostra só as mudanças) e GET do resultado.
report() {
  local t0=$(date +%s.%N)
  curl -s -D /tmp/f3h -o /tmp/f3b -w 'POST -> HTTP %{http_code} em %{time_total}s\n' -X POST localhost:8000/reports/topics -H "Content-Type: application/json" -d "$1"
  grep -iE '^(location|retry-after)' /tmp/f3h | tr -d '\r'; cat /tmp/f3b; echo
  local loc=$(grep -i '^location' /tmp/f3h | tr -d '\r' | cut -d' ' -f2) last="" line
  while true; do
    line=$(curl -s -D /tmp/f3sh -o /tmp/f3s -w '%{http_code}' "localhost:8000$loc"); [ "$line" = 303 ] && line="303 $(grep -i '^location' /tmp/f3sh | tr -d '\r')"
    line="$line $(cat /tmp/f3s)"
    if [ "$line" != "$last" ]; then python -c 'import sys,time; print("%6.2fs  GET status -> %s" % (time.time() - float(sys.argv[1]), sys.argv[2]))' "$t0" "$line"; last="$line"; fi
    case "$line" in 303*|*failed*) break;; esac
    sleep 1
  done
  case "$line" in 303*) curl -s -w '\nHTTP %{http_code}\n' "localhost:8000${loc/status\//}" | cut -c1-200;; esac
}
TK2='{"ticket_id": "TK-00002", "text": "Tenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}'
DAY='{"start": "2026-08-01", "end": "2026-08-01"}'
MONTH='{"start": "2026-08-01", "end": "2026-08-31"}'

case "$1" in
f1) reset; post tickets/classification "$TK2"; reset; fail '{"provider": "openai", "model": "gpt-fake-large", "mode": "timeout"}'; post tickets/classification "$TK2"; calls ;;
f4) reset; post tickets/extraction "$TK2"; calls ;;
f2) reset; sse "$TK2"; calls ;;
f2mid) reset; fail '{"provider": "anthropic", "model": "claude-fake-large", "mode": "midstream_error"}'; sse "$TK2"; calls ;;
f2timeout) reset; fail '{"provider": "anthropic", "model": "claude-fake-large", "mode": "timeout"}'; sse "$TK2"; calls ;;
f2mini) reset; fail '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_500"}'; fail '{"provider": "anthropic", "model": "claude-fake-large", "mode": "error_500"}'; sse "$TK2"; calls ;;
f2down) reset; fail '{"provider": "openai", "mode": "error_500"}'; fail '{"provider": "anthropic", "mode": "error_500"}'; curl -s -D - -w '\nHTTP %{http_code} em %{time_total}s\n' -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" --data-binary @- <<<"$TK2" | grep -iE "^(HTTP|content-type)|detail"; calls ;;
f2cancel) reset; curl -sN --max-time 4 -o /dev/null -w 'cliente desistiu: %{time_total}s, %{size_download} bytes recebidos\n' -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" --data-binary @- <<<"$TK2"; echo "--- logo depois:"; calls; sleep 15; echo "--- 15 s depois:"; calls ;;
f3month) reset; report "$MONTH"; calls 100 ;;
f3mini) reset; fail '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_500"}'; fail '{"provider": "anthropic", "model": "claude-fake-large", "mode": "error_500"}'; report "$MONTH"; calls 500 ;;
f3down) reset; fail '{"provider": "openai", "mode": "error_500"}'; fail '{"provider": "anthropic", "mode": "error_500"}'; report "$MONTH"; sleep 3; calls 500; curl -s -w '\nHTTP %{http_code}\n' localhost:8000/reports/topics/$(sed -E 's/.*"id":"([^"]+)".*/\1/' /tmp/f3b) ;;
f3errors) reset; curl -s -w ' HTTP %{http_code}\n' -X POST localhost:8000/reports/topics -H "Content-Type: application/json" -d '{"start": "2026-08-31", "end": "2026-08-01"}'; curl -s -w ' HTTP %{http_code}\n' localhost:8000/reports/topics/status/nao-existe; curl -s -w ' HTTP %{http_code}\n' localhost:8000/reports/topics/nao-existe
   curl -s -D /tmp/f3h -o /tmp/f3b -X POST localhost:8000/reports/topics -H "Content-Type: application/json" -d "$DAY"; id=$(sed -E 's/.*"id":"([^"]+)".*/\1/' /tmp/f3b); curl -s -w ' HTTP %{http_code}\n' localhost:8000/reports/topics/$id; sleep 12; curl -s -o /dev/null -w 'depois de pronto: HTTP %{http_code}\n' localhost:8000/reports/topics/$id ;;
esac
reset
