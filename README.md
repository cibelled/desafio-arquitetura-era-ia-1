# Helpdesk com IA: da integração frágil à arquitetura resiliente

Fork de [devfullcycle/desafio-arquitetura-era-ia-1](https://github.com/devfullcycle/desafio-arquitetura-era-ia-1). O enunciado completo continua no repositório base.

## Diagnóstico da v1

Todas as medições foram feitas pela borda (`localhost:8000`), com o compose recém-subido (`cp .env.example .env && docker compose up -d --build --wait`), no Git Bash, e com `curl -s -X POST localhost:8090/admin/reset` antes de cada dor. Os horários do `/admin/calls` estão em UTC.

> No Git Bash do Windows, o `curl` corrompe argumentos com acento passados na linha de comando. Por isso, os corpos com texto em português vão por stdin (`--data-binary @-`).

```bash
TK42='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
```

A comparação direta entre os modelos `large` e `mini` no provider, que sustenta a futura política de fallback, está em [docs/evidence/mini-vs-large.md](docs/evidence/mini-vs-large.md).

### Dor 1: o relatório do mês não chega

**Comando**

```bash
time curl -s -w '\nHTTP %{http_code} em %{time_total}s\n' -X POST localhost:8000/reports/topics \
  -H "Content-Type: application/json" -d '{"start": "2026-08-01", "end": "2026-08-31"}'
# em paralelo, a cada 10 s por ~7 min:
curl -s 'localhost:8090/admin/calls?last=5000'
```

**Observado**

- `HTTP 504` da borda (página `504 Gateway Time-out` do nginx) em **30,03 s** (`real 0m30.227s`).
- `/admin/calls` registrou **34 chamadas** `anthropic / claude-fake-large / topics`, todas `200`, uma depois da outra, cada uma com ~6.650 tokens de entrada e ~9,8 s de duração:

| # | Início (relativo à 1ª) | Horário | Status | Duração |
|---|---|---|---|---|
| 1 | +0,0 s | 16:46:30 | 200 | 9.829 ms |
| 2 | +9,8 s | 16:46:39 | 200 | 9.828 ms |
| 3 | +19,7 s | 16:46:49 | 200 | 9.828 ms |
| 4 | +29,5 s | 16:46:59 | 200 | 9.230 ms |
| — | **504 da borda em +30 s** | 16:47:00 | | |
| 5 | +38,7 s | 16:47:08 | 200 | 9.728 ms |
| … | … | … | … | … |
| 34 | +322,9 s | 16:51:52 | 200 | 8.677 ms |

- **30 das 34 chamadas começaram depois do 504**: a aplicação continuou chamando o provider por mais **~5 min** (até 16:52:01, ~331 s depois do pedido) para um cliente que já tinha recebido erro. Essas 30 chamadas consumiram 195.483 tokens de entrada e 10.742 de saída, cerca de **US$ 0,75** pelo preço do `claude-fake-large` (de US$ 0,85 do relatório inteiro), pagos por um resultado que ninguém recebe.
- O relatório completo leva ~5,5 min (5.000 tickets / 150 = 34 lotes × ~9,8 s), 11 vezes a paciência da borda.

**Causa em `app/`**

- `app/helpdesk/report.py:15-18`: loop sequencial sobre os lotes de 150 tickets (`config.TICKETS_PER_CALL`), uma chamada ao modelo por vez, sem timeout nem orçamento de tempo. O tempo total cresce linearmente com o período.
- `app/helpdesk/main.py:30-32`: rota síncrona (`def topics_report`), que só envia o primeiro byte quando o relatório inteiro termina. A borda (`edge/nginx.conf`, `proxy_read_timeout 30s`) corta antes.
- Desistir não é cancelar: a rota `def` roda no threadpool do FastAPI, e nada liga a desconexão do cliente ao loop de `report.py`. O loop continua até o fim.

### Dor 2: a sugestão de resposta deixa o atendente olhando uma tela parada

**Comando**

```bash
time (curl -N -s -w '\nHTTP %{http_code} | primeiro byte em %{time_starttransfer}s | total %{time_total}s\n' \
  -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" --data-binary @- <<<"$TK42" \
  | while IFS= read -r line; do printf '[%s] %.120s\n' "$(date +%H:%M:%S.%N | cut -c1-12)" "$line"; done)
```

**Observado**

```
[13:54:26.237] {"ticket_id":"TK-00042","suggestion":"Olá! Sinto muito pelo transtorno com a entrega do seu pedido.\n\nCaso o pedido se
[13:54:26.513] HTTP 200 | primeiro byte em 15.962588s | total 15.962643s
real	0m16.576s
```

- Mesmo com `curl -N` (sem buffer no cliente), **nada aparece durante ~16 s**: o primeiro byte chega em 15,96 s e a resposta inteira em 15,96 s. Primeiro byte = fim.
- `/admin/calls`: 1 chamada `anthropic / claude-fake-large / suggest`, `stream: false`, `200`, 613 tokens de saída (a 40 tokens/s, ~15 s de geração depois de 0,8 s até o primeiro token).

**Causa em `app/`**

- `app/helpdesk/llm.py:21-25`: `anthropic_client.messages.create(...)` sem `stream=True`. O provider gera aos poucos, mas o SDK só devolve a mensagem completa.
- `app/helpdesk/suggestion.py:6-7` e `app/helpdesk/main.py:20-22`: a feature monta um `ReplySuggestion` com o texto inteiro, e a rota síncrona serializa um único JSON no fim.

### Dor 3: com um provider fora do ar ou travado, parte do helpdesk para

**(a) Anthropic em `error_500`**

```bash
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "anthropic", "mode": "error_500"}'
for route in tickets/classification tickets/reply-suggestion tickets/extraction; do
  curl -s -w '\nHTTP %{http_code} em %{time_total}s\n' -X POST localhost:8000/$route -H "Content-Type: application/json" --data-binary @- <<<"$TK42"
done
curl -s -w '\nHTTP %{http_code} em %{time_total}s\n' -X POST localhost:8000/reports/topics -H "Content-Type: application/json" -d '{"start": "2026-08-01", "end": "2026-08-01"}'
curl -s 'localhost:8090/admin/calls?last=50'
```

| Feature | Provider | Status pela borda | Tempo | Chamadas em `/admin/calls` |
|---|---|---|---|---|
| F1 classificação | openai | **200** `{"category":"delivery","priority":"high"}` | 1,23 s | 1 (`gpt-fake-large classify 200`) |
| F2 sugestão | anthropic | **500** `Internal Server Error` | 1,22 s | **3** (`claude-fake-large suggest 500` às 16:54:28.883, 29.304, 30.099) |
| F4 extração | openai | **200** `{"order_number":"#481516","product":null}` | 1,10 s | 1 (`gpt-fake-large extract 200`) |
| F3 relatório (1 dia) | anthropic | **500** `Internal Server Error` | 1,42 s | **3** (`claude-fake-large topics 500` às 16:54:32.227, 32.644, 33.431) |

- Cada requisição de F2 e F3 gerou **3 chamadas** ao provider: a original e 2 retries automáticos do SDK, com backoff de ~0,4 s e ~0,8 s. Nenhuma tentou outro provider.
- O log do `app` mostra a exceção sem tratamento: `anthropic.InternalServerError: Error code: 500 - {... 'message': 'Falha simulada no provider.'}`, que vira um `500` genérico em texto puro.
- F1 e F4, que usam a OpenAI, continuam respondendo: metade do helpdesk parou junto com um provider.

**(b) Anthropic em `timeout`**

```bash
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "anthropic", "mode": "timeout"}'
curl -s -w '\nHTTP %{http_code} | primeiro byte em %{time_starttransfer}s | total %{time_total}s\n' \
  -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" --data-binary @- <<<"$TK42"
```

- F2: **`HTTP 504` da borda em 30,02 s**. A aplicação não respondeu nada, nem erro.
- `/admin/calls`: 1 chamada `claude-fake-large suggest` com `duration_ms: null` (em andamento). **30 s depois do 504, continuava em andamento.** A F1, chamada logo em seguida, respondeu `200` em 1,09 s.
- O provider em `timeout` segura a conexão por 300 s e depois responde `504`, que o SDK trata como retentável. Com os padrões abaixo, a thread da aplicação pode ficar presa até ~3 × 300 s ≈ 15 min por requisição. Isso é dedução dos padrões; não acompanhei até o fim.

**Padrões dos SDKs** (no pacote instalado no container)

```bash
docker compose exec -T app python -c "
import openai, anthropic
from openai._constants import DEFAULT_TIMEOUT as OT, DEFAULT_MAX_RETRIES as OR, INITIAL_RETRY_DELAY as OI, MAX_RETRY_DELAY as OM
from anthropic._constants import DEFAULT_TIMEOUT as AT, DEFAULT_MAX_RETRIES as AR, INITIAL_RETRY_DELAY as AI, MAX_RETRY_DELAY as AM
print('openai', openai.__version__, OT, OR, OI, OM)
print('anthropic', anthropic.__version__, AT, AR, AI, AM)
from helpdesk import llm
print(llm.openai_client.timeout, llm.openai_client.max_retries, llm.anthropic_client.timeout, llm.anthropic_client.max_retries)
"
```

| SDK | Versão | `DEFAULT_TIMEOUT` | `DEFAULT_MAX_RETRIES` | Backoff entre retries |
|---|---|---|---|---|
| `openai` | 3.19.0 | `Timeout(connect=5.0, read=600, write=600, pool=600)` | 2 | 0,5 s a 8,0 s |
| `anthropic` | 1.8.0 | `Timeout(connect=5.0, read=600, write=600, pool=600)` | 2 | 0,5 s a 8,0 s |

Os clientes de `app/` usam exatamente esses valores (`llm.openai_client.timeout` e `max_retries` confirmados acima). O timeout de leitura de **600 s por tentativa, com até 3 tentativas**, é 20 vezes os **30 s** da borda: a borda sempre desiste primeiro, e a aplicação nunca.

**Causa em `app/`**

- `app/helpdesk/llm.py:8-9`: `OpenAI(...)` e `Anthropic(...)` criados sem `timeout` nem `max_retries`, então valem os padrões acima.
- `app/helpdesk/config.py:9-13`: cada feature está amarrada a um único provider e modelo (F1/F4 → `gpt-fake-large`, F2/F3 → `claude-fake-large`). Não existe destino alternativo.
- `app/helpdesk/suggestion.py:6`, `report.py:18`, `classification.py:11` e `extraction.py:12` chamam `llm.call_anthropic`/`llm.call_openai` direto. Nenhuma camada trata erro ou faz fallback, e `main.py` não tem tratamento de exceção (vira `500` genérico).

### Dor 4: trocar o modelo exige mudar código e reconstruir

**Comando** (alteração temporária, desfeita em seguida)

```bash
f1() {
  curl -s -X POST localhost:8090/admin/reset >/dev/null
  curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" --data-binary @- <<<"$TK42"; echo
  curl -s 'localhost:8090/admin/calls?last=1'
}
f1                                                   # antes
sed -i 's/^CLASSIFICATION_MODEL = "gpt-fake-large"/CLASSIFICATION_MODEL = "gpt-fake-mini"/' app/helpdesk/config.py
f1                                                   # sem rebuild
docker compose restart app && docker compose up -d --wait app && f1   # reinício sem rebuild
docker compose up -d --build --wait app && f1        # com rebuild
git checkout -- app/helpdesk/config.py && docker compose up -d --build --wait app && f1   # desfaz
```

**Observado** (modelo registrado em `/admin/calls` para a F1)

| Passo | Modelo chamado |
|---|---|
| Antes | `gpt-fake-large` |
| `config.py` alterado, sem rebuild | `gpt-fake-large` (nada muda) |
| `docker compose restart app` | `gpt-fake-large` (nada muda) |
| `docker compose up -d --build app` (13 s de rebuild e reinício) | **`gpt-fake-mini`** |
| Alteração desfeita e rebuild | `gpt-fake-large` (`git diff a1aedd7 -- app/` vazio) |

A resposta da F1 foi a mesma nos quatro passos (`delivery`/`high`): a classificação é igual nos dois tamanhos (ver a evidência mini × large). Só o `/admin/calls` mostra a troca.

**Causa em `app/`**

- `app/helpdesk/config.py:10-13`: os nomes dos modelos físicos (`gpt-fake-large`, `claude-fake-large`) são constantes no código. `config.py:3-7` também tem os nomes das variáveis das chaves dos providers e as base URLs fixas.
- `app/Dockerfile:6` (`COPY helpdesk ./helpdesk`): o código é copiado para dentro da imagem, sem volume. Mudar o arquivo ou reiniciar o container não muda nada; só uma nova imagem muda. Trocar modelo é, portanto, deploy.

## Como rodar

Subida (na raiz do repositório):

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -s localhost:8000/health
```

Todas as suítes rodam contra o compose no ar (as de produto, pela borda):

```bash
pip install -r tests/requirements.txt
pytest tests/characterization -q   # contrato das 4 features: F1/F4 síncronas, F2 em SSE, F3 assíncrona (~65 s)
pytest tests/flows -q              # requisitos de experiência: tempos, SSE, 202/303, failed em <= 60 s (~70 s)
pytest tests/gateway -q            # resiliência e governança do gateway (~80 s)

pip install -r metrics/requirements.txt
pytest metrics/tests -q            # script da métrica (não precisa do compose)
```

- `tests/flows` e `tests/gateway` provocam falhas no provider simulado e conferem `/admin/calls`, com reset do provider no início e no fim de cada teste. Rode uma suíte por vez: elas dividem o mesmo provider.
- `tests/characterization` precisa do provider em modo normal; se ele ficou em algum modo de falha, rode `curl -s -X POST localhost:8090/admin/reset` antes.
- `tests/gateway` pode levar até ~1 min a mais se a janela do limite de 1 req/min da chave de demonstração ainda estiver ocupada por uma execução anterior.
- Endereços e chaves por variável de ambiente, com os padrões do `.env.example`: `BASE_URL` (`http://localhost:8000`), `PROVIDER_URL` (`http://localhost:8090`), `GATEWAY_URL` (`http://localhost:4000`), `LITELLM_MASTER_KEY`, `HELPDESK_APP_KEY`, `DEMO_BUDGET_KEY`, `DEMO_RPM_KEY`.

Medição de acoplamento: `python metrics/measure.py app/helpdesk --name <nome>` (resultados em `metrics/results/`).

Provas manuais com comandos e saídas: resiliência e governança em [docs/evidence/resilience.md](docs/evidence/resilience.md); fluxos de chamada (SSE, assíncrono) em [docs/evidence/flows.md](docs/evidence/flows.md), reproduzíveis com `bash docs/evidence/flows.sh <caso>`.
