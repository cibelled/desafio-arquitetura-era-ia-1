# Evidência: resiliência e governança no gateway (Etapa 5)

O gateway (LiteLLM Proxy `v1.102.1`, configuração em `gateway/config.yaml` e chaves em `gateway/keys.json`) assume retry, fallback, troca de modelo, orçamento e limites. A aplicação só traduz o que o gateway não conseguiu resolver num erro explícito (`503 {"detail": ...}`).

Toda afirmação abaixo está provada em `GET localhost:8090/admin/calls`, sempre com `POST /admin/reset` antes. As saídas foram capturadas em 2026-12-21 (UTC), com o compose no ar, pelo Git Bash. Os testes automatizados das mesmas afirmações estão em `tests/gateway/` (ver "Como rodar" no README).

## 1. Capacidades

| Capacidade (feature) | Primário | Fallback técnico | Modelo fraco | Timeout por destino (primário / fallback / fraco) | Tentativas máximas por destino | Timeout do cliente na app |
|---|---|---|---|---|---|---|
| `ticket-classifier` (F1) | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | `openai/gpt-fake-mini` | 2,0 s / 2,0 s / 1,2 s | 2 / 1 / 1 | 14 s |
| `order-extractor` (F4) | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | **nenhum** (falha explícita) | 2,0 s / 2,0 s / — | 2 / 1 / — | 14 s |
| `reply-writer` (F2) | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | `openai/gpt-fake-mini` | streaming: 3 s / 3 s / 2 s até o 1º byte e entre trechos (Etapa 6; antes 20 / 20 / 5 s) | 2 / 1 / 1 | 20 s por leitura (Etapa 6; antes 27 s) |
| `topic-summarizer` (F3) | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | `openai/gpt-fake-mini` | 14 s / 14 s / 5 s | 2 / 1 / 1 | 60 s por lote, em segundo plano (Etapa 6; antes 27 s) |

As linhas de F2 e F3 mudaram na Etapa 6 (seção 7). As seções 2 a 6 registram a Etapa 5, quando as duas ainda eram síncronas.

- **Modelo**: cada destino é um grupo próprio no `model_list` (`<capacidade>`, `<capacidade>-fallback`, `<capacidade>-weak`), ligados por `router_settings.fallbacks`. Assim cada destino tem seu timeout e seu preço. Os nomes físicos só existem em `gateway/config.yaml`.
- **Modelo fraco = `gpt-fake-mini` nas três capacidades que admitem degradação**: os dois mini dão a mesma saída em `classify`, `suggest` e `topics` (`docs/evidence/mini-vs-large.md`), e o `gpt-fake-mini` é o mais barato (US$ 0,15 / 0,60 por 1M tokens, contra 0,80 / 4,00 do `claude-fake-mini`). Ele só é chamado quando os dois `large` já falharam.
- **F4 sem modelo fraco**: o mini troca a nota fiscal pelo pedido e zera `product`, e a F4 alimenta uma automação de troca sem revisão humana. Com os dois `large` fora, a F4 responde `503` sem chamar mini (prova 3).
- **Retry**: só no primário, `1` retry para `500`, `503` e `429` (`model_group_retry_policy`); `num_retries: 0` nos demais grupos. **Timeout não repete no mesmo destino**: a tentativa travada já consumiu a maior fatia do orçamento de latência, e um destino travado tende a continuar travado; o próximo passo útil é trocar de destino.
- **Backoff** (do LiteLLM, conferido no código da imagem, `litellm/utils.py::_calculate_retry_after`): se o provider manda `Retry-After` (o `429` do provider-fake manda `2`), espera esse valor; senão `0,5 s × 2^n`; sempre com até 0,75 s de jitter.
- **Cooldown desligado** (`disable_cooldowns: true`): com um destino por grupo, cooldown só tiraria o primário de rota por alguns segundos e faria o número de tentativas depender de requisições anteriores. O comportamento por requisição fica o declarado na tabela.
- **Preços**: os quatro modelos têm `input_cost_per_token` e `output_cost_per_token` declarados (tabela do `provider-fake/README.md`). Conferido no spend log: uma classificação com 16 tokens de entrada e 13 de saída custou US$ 0,00017 (16 × 2,5e-6 + 13 × 1e-5).

## 2. Orçamento de latência

O pior caso de um destino com 2 tentativas é `2 × timeout + 2 × backoff`: cada tentativa pode falhar perto do timeout, e o LiteLLM dorme um backoff também **depois** da última tentativa, antes de passar ao fallback (limitação L1). O backoff máximo é 2,75 s (`Retry-After: 2` + 0,75 de jitter).

| Capacidade | Primário | Fallback | Fraco | Pior caso no gateway | Timeout da app | Cabe? |
|---|---|---|---|---|---|---|
| F1 | 2 × 2,0 + 2 × 2,75 = 9,5 s | 2,0 s | 1,2 s | **12,7 s** | 14 s | sim: app > gateway, resposta ≤ 15 s |
| F4 | 9,5 s | 2,0 s | — | **11,5 s** | 14 s | sim |
| F2 | 2 × 20 + 5,5 = 45,5 s | 20 s | 5 s | 70,5 s | 27 s | **não** (L3) |
| F3 (por lote) | 2 × 14 + 5,5 = 33,5 s | 14 s | 5 s | 52,5 s | 27 s | **não** no pior caso estrito |

Os timeouts dos `large` de F1/F4 (2,0 s) dão ~1,8× de folga sobre a chamada medida (~1,1 s no provider); o do mini, 1,2 s sobre ~0,4 s. Com 2,5 s e 1,5 s (primeira versão), o pior caso da F1 dava 14,5 s, colado nos 15 s; foi a L1 que obrigou a reduzir.

Para F2 e F3, duas gerações `large` síncronas seguidas não cabem nos 30 s da borda (a F2 sozinha leva ~16 s). Os cenários de falha que acontecem de fato cabem, com exceção de um:

| Cenário | F2 | F3 (1 lote) |
|---|---|---|
| Primário em `500` | ~2,5 s + 16 s → **18,2 s medido** | ~2,7 s + 9,8 s → **12,6 s medido** |
| Primário em `429` | ~5,5 s + 16 s ≈ 21,5 s | ~5,5 s + 9,8 s ≈ 15,3 s |
| Dois `large` em `500` | **3,9 s medido** (mini) | **5,7 s medido** (mini) |
| Primário em `timeout` | 20 s + 16 s = 36 s → **não cabe: `503` em 27,0 s** (L3) | 14 s + 9,8 s → **23,9 s medido** |

O `timeout` da F2 com resposta via fallback técnico é resolvido pela Etapa 6 (streaming: o timeout passa a ser até o primeiro token, e não até o fim de 16 s de geração).

## 3. O que o LiteLLM fez e o que não fez

**Fez como esperado** (provas abaixo): retry só no primário e só para os erros declarados; `Retry-After` respeitado; fallback técnico entre providers; degradação para o mini; F4 sem mini; timeout por destino; troca de modelo físico com restart só do gateway; preço por token; orçamento e `rpm_limit` por chave, recusados antes de chegar ao provider; chave restrita às 4 capacidades com os fallbacks funcionando.

**Limitações encontradas e onde foram resolvidas:**

| # | Limitação | Evidência | Onde foi resolvida |
|---|---|---|---|
| L1 | Depois da **última** tentativa falhar, o router ainda dorme um backoff antes de ir para o fallback (`router.py::async_function_with_retries`: o `sleep` fica dentro do `except` de cada retry). Um backoff a mais por destino com retry. | Prova 2: +1,19 s a +1,74 s entre a 2ª tentativa e o fallback com `500`; prova 5: +2,40 s com `429`. | No orçamento (seção 2): timeouts de F1/F4 reduzidos para caber 12,7 s com essa espera. |
| L2 | Orçamento estourado é recusado com **`429`** e `type: "budget_exceeded"`, não `400`. | Prova 7a. | Na aplicação: o adaptador olha o `type` antes do status para dar o `detail` certo (`app/helpdesk/adapters/gateway.py::_detail`). |
| L3 | Sem streaming, o gateway **não cancela** o trabalho quando o cliente desiste (o monitor de desconexão do proxy só existe no caminho de streaming). Na F2 com o primário em `timeout`, a app responde `503` em 27 s e o gateway ainda conclui o fallback técnico, ~13 s depois, para ninguém. | Prova 4b: chamada `gpt-fake-large suggest` com `status=None` no momento do `503` e `200` 12 s depois. | Documentado. Custo limitado a uma geração (~US$ 0,006 no `gpt-fake-large`). Não há timeout de app que resolva: ele teria de ser > 36 s e a borda corta em 30 s. A Etapa 6 resolve com streaming. |
| L4 | O gasto aparece em `/key/info` e `/spend/logs` só depois da escrita em lote no banco. | Medido: 11,7 s em `/key/info`, 12,0 s em `/spend/logs`. | Não afeta a recusa (contador em memória, imediato; prova 7a). No roteiro: esperar ~15 s antes de **ler** o gasto. Com mais de uma réplica do gateway, o contador em memória não é compartilhado e seria preciso Redis. |
| L5 | `/key/update` com `budget_duration` recalcula o fim do período do orçamento. Reaplicar a política a cada subida adiaria o reset do gasto para sempre. | Código: `key_management_endpoints.py` (`budget_reset_at = get_budget_reset_time(...)` sempre que `budget_duration` vem no update). | No `gateway/bootstrap.py`: só manda os campos que divergem de `gateway/keys.json`. Reinício loga "já conforme". |
| L6 | Com `general_settings.enforce_fallback_model_access: true`, o router pula todo fallback que a chave não poderia chamar diretamente. | Código: `proxy/auth/fallback_model_access.py`. | Mantido o padrão (`false`), explícito no config. A chave continua restrita: chamar `-fallback`/`-weak` diretamente dá `403` (prova 3b). Trade-off: a proteção é a lista de modelos da chave, não a checagem por fallback. |
| L7 | Quando tudo falha, a mensagem de erro do LiteLLM expõe nomes internos (`Available Model Group Fallbacks=['order-extractor-fallback']`). | Chamada direta ao gateway com os dois `large` em `500`. | Na aplicação: o adaptador nunca repassa a mensagem do gateway; o cliente recebe só o `detail` da app. |

## 4. Erro explícito na aplicação

O adaptador (`app/helpdesk/adapters/gateway.py`) traduz toda falha do gateway em `ports.ModelUnavailableError(detail)`, e o `main` responde `503 {"detail": ...}`. O SDK continua com `max_retries=0`.

| Causa | Resposta do gateway | `detail` da app |
|---|---|---|
| Todos os destinos falharam | `500` | `Serviço de IA indisponível no momento` |
| Tempo do cliente esgotado | (nenhuma) | `O serviço de IA não respondeu a tempo` |
| Orçamento da chave | `429` `budget_exceeded` | `Orçamento do serviço de IA esgotado` |
| Limite de requisições da chave | `429` `throttling_error` | `Limite de requisições ao serviço de IA atingido; tente novamente em instantes` |
| Chave inválida, gateway fora do ar | `401` / conexão recusada | `Serviço de IA indisponível no momento` |

**Por que `503` também para o limite da chave, e não `429`**: o limite é da chave da aplicação, compartilhada por todos os atendentes; nenhum cliente HTTP individual passou do limite dele. Para quem chama, o serviço de IA está temporariamente indisponível. Um `429` sugeriria ao cliente que ele, especificamente, está sendo limitado.

Tradução conferida com o adaptador real dentro do container `app`, contra o gateway, usando as chaves de demonstração:

```
orçamento #1: ok {"category": "product_defect", "priority": "medium"}
orçamento #2: ModelUnavailableError('Orçamento do serviço de IA esgotado') <- gateway HTTP 429 budget_exceeded
limite rpm #1: ok {"category": "product_defect", "priority": "medium"}
limite rpm #2: ModelUnavailableError('Limite de requisições ao serviço de IA atingido; tente novamente em instantes') <- gateway HTTP 429 throttling_error
chave inválida #1: ModelUnavailableError('Serviço de IA indisponível no momento') <- gateway HTTP 401 token_not_found_in_db
```

## 5. Governança

Chaves em `gateway/keys.json`, garantidas pelo `gateway/bootstrap.py` a cada subida (cria se falta; atualiza só o que diverge):

| Chave (`key_alias`) | Capacidades | Orçamento | Limite |
|---|---|---|---|
| `helpdesk-app` | as 4 | US$ 100 a cada 30 dias | 300 req/min |
| `demo-budget` | `ticket-classifier` | US$ 0,0001 (sem período) | — |
| `demo-rpm` | `ticket-classifier` | — | 1 req/min |

Dimensionamento da chave da aplicação:

- **Orçamento**: com os preços declarados, um ticket que passa por F1, F2 e F4 custa ~US$ 0,0097 (a F2 no `claude-fake-large` é quase tudo), e o relatório do mês ~US$ 0,85. Os 5.000 tickets de um mês dão ~US$ 49; US$ 100 por 30 dias dá margem de ~2× sem deixar um defeito (loop, fallback em cascata) gastar sem limite.
- **Requisições**: a Etapa 6 vai rodar os 34 lotes do relatório mensal em paralelo limitado. Com 4 a 8 lotes simultâneos de ~10 s, um relatório faz 34 requisições em ~45 a 90 s, ou seja, até ~45 req/min. O limite conta requisições da chave, não as tentativas internas (retries e fallbacks não consomem). 300 req/min cobrem alguns relatórios simultâneos mais o uso das features por atendentes, com folga.

**Atraso até o gasto contar**: nenhum para a recusa. A 2ª chamada logo depois da 1ª (sem espera) já é recusada; foi assim em 7 de 7 tentativas com esperas de 0 a 11 s. O gasto só aparece para **leitura** em `/key/info` depois de ~12 s (L4). No roteiro, não é preciso esperar entre as chamadas; para ver o gasto em `/key/info`, espere 15 s.

## 6. Provas

Funções usadas nos comandos (Git Bash, na raiz do repositório):

```bash
reset() { curl -s -X POST localhost:8090/admin/reset >/dev/null; }
fail()  { curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d "$1" >/dev/null; }
calls() { curl -s "localhost:8090/admin/calls?last=50" | python -c '
import json, sys
from datetime import datetime
prev = None
for c in reversed(json.load(sys.stdin)):
    ts = datetime.fromisoformat(c["ts"])
    gap = "+%.2fs" % (ts - prev).total_seconds() if prev else ""
    prev = ts
    print("%s %7s %-9s %-17s %-8s status=%s duration_ms=%s" % (c["ts"][11:23], gap, c["provider"], c["model"], c["task"], c["status"], c["duration_ms"]))'; }
post()  { curl -s -w '\nHTTP %{http_code} em %{time_total}s\n' -X POST "localhost:8000/$1" -H "Content-Type: application/json" --data-binary @- <<<"$2" | cut -c1-160; }
gw()    { curl -s -w '\nHTTP %{http_code} em %{time_total}s\n' localhost:4000/v1/chat/completions -H "Authorization: Bearer $1" -H "Content-Type: application/json" -d '{"model": "ticket-classifier", "messages": [{"role": "user", "content": "TASK: classify\nO produto veio quebrado, pedido #605065."}]}' | cut -c1-260; }
TK2='{"ticket_id": "TK-00002", "text": "Tenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}'
DAY='{"start": "2026-08-01", "end": "2026-08-01"}'
```

`calls` lista da chamada mais antiga para a mais recente; a coluna `+Ns` é o intervalo desde a chamada anterior. O corpo é cortado em 160 caracteres.

### Prova 1: troca de modelo sem reiniciar a aplicação

```bash
docker inspect -f '{{.State.StartedAt}}' $(docker compose ps -q app)
reset; post tickets/classification "$TK2"; calls
sed -i '/model_name: ticket-classifier$/{n;s/\*gpt-large/*claude-large/}' gateway/config.yaml
docker compose restart gateway && docker compose up -d --wait gateway
reset; post tickets/classification "$TK2"; calls
docker inspect -f '{{.State.StartedAt}}' $(docker compose ps -q app)
git checkout -- gateway/config.yaml && docker compose restart gateway && docker compose up -d --wait gateway
```

Saída resumida (as mesmas requisições, com a resposta e a linha de `/admin/calls` de cada passo; na execução, o `config.yaml` foi revertido a partir de uma cópia, porque a mudança ainda não estava commitada):

```
app StartedAt antes: 2026-12-21T20:31:33.708810003Z
antes:   HTTP 200 em 1,39 s  | 20:34:48.348 openai    gpt-fake-large    classify status=200 duration_ms=1125
troca:   48c48
         <     litellm_params: {<<: *gpt-large, timeout: 2.0}
         >     litellm_params: {<<: *claude-large, timeout: 2.0}
         restart do gateway até saudável: 17 s
depois:  HTTP 200 em 1,44 s  | 20:35:08.726 anthropic claude-fake-large classify status=200 duration_ms=1126
app StartedAt depois: 2026-12-21T20:31:33.708810003Z
revertido: HTTP 200 em 1,62 s | 20:35:29.730 openai   gpt-fake-large    classify status=200 duration_ms=1126
app StartedAt no fim: 2026-12-21T20:31:33.708810003Z
```

O modelo físico da F1 mudou com um restart só do gateway (17 s até ficar saudável), sem rebuild nem restart da aplicação: o `StartedAt` do `app` é o mesmo nos três momentos. Comparar com a dor 4 do README (troca exigia rebuild da imagem da aplicação).

### Prova 2: primário em `500`, fallback técnico em cada capacidade

```bash
reset; fail '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_500"}'; post tickets/classification "$TK2"; calls
reset; fail '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_500"}'; post tickets/extraction "$TK2"; calls
reset; fail '{"provider": "anthropic", "model": "claude-fake-large", "mode": "error_500"}'; post tickets/reply-suggestion "$TK2"; calls
reset; fail '{"provider": "anthropic", "model": "claude-fake-large", "mode": "error_500"}'; post reports/topics "$DAY"; calls
```

```
### F1
{"ticket_id":"TK-00002","category":"product_defect","priority":"medium"}
HTTP 200 em 3.832621s
20:39:40.289         openai    gpt-fake-large    classify status=500 duration_ms=0
20:39:41.220  +0.93s openai    gpt-fake-large    classify status=500 duration_ms=0
20:39:42.964  +1.74s anthropic claude-fake-large classify status=200 duration_ms=1126
### F4
{"ticket_id":"TK-00002","order_number":"#605065","product":null}
HTTP 200 em 3.530835s
20:39:44.805         openai    gpt-fake-large    extract  status=500 duration_ms=0
20:39:46.046  +1.24s openai    gpt-fake-large    extract  status=500 duration_ms=0
20:39:47.234  +1.19s anthropic claude-fake-large extract  status=200 duration_ms=1077
### F2
{"ticket_id":"TK-00002","suggestion":"Olá! Lamento muito que o produto tenha apresentado problema.\n\nConfirmado o defeito, você escolhe entre a troca por um 
HTTP 200 em 18.153332s
20:39:49.095         anthropic claude-fake-large suggest  status=500 duration_ms=0
20:39:49.814  +0.72s anthropic claude-fake-large suggest  status=500 duration_ms=0
20:39:51.101  +1.29s openai    gpt-fake-large    suggest  status=200 duration_ms=16126
### F3
{"start":"2026-08-01","end":"2026-08-01","total_tickets":137,"topics":[{"topic":"Problema no rastreio","count":20,"examples":["TK-00001","TK-00007","TK-00008"]}
HTTP 200 em 12.572574s
20:40:07.894         anthropic claude-fake-large topics   status=500 duration_ms=1
20:40:08.970  +1.08s anthropic claude-fake-large topics   status=500 duration_ms=2
20:40:10.589  +1.62s openai    gpt-fake-large    topics   status=200 duration_ms=9802
```

Em todas: **2 tentativas no primário** (o máximo declarado), com backoff de 0,72 s a 1,24 s entre elas (0,5 s + jitter), e **sucesso no outro provider** na primeira tentativa. As respostas são as mesmas do `large` primário (os dois `large` são equivalentes). O intervalo entre a 2ª tentativa e o fallback é a L1.

### Prova 3: os dois `large` em `500`, minis normais

```bash
reset
fail '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_500"}'
fail '{"provider": "anthropic", "model": "claude-fake-large", "mode": "error_500"}'
post tickets/classification "$TK2"; post tickets/reply-suggestion "$TK2"; post reports/topics "$DAY"; post tickets/extraction "$TK2"
calls
```

```
{"ticket_id":"TK-00002","category":"product_defect","priority":"medium"}
HTTP 200 em 3.264519s
{"ticket_id":"TK-00002","suggestion":"Olá! Lamento muito que o produto tenha apresentado problema.\n\nConfirmado o defeito, você escolhe entre a troca por um 
HTTP 200 em 3.895808s
{"start":"2026-08-01","end":"2026-08-01","total_tickets":137,"topics":[{"topic":"Problema no rastreio","count":20,"examples":["TK-00001","TK-00007","TK-00008"]}
HTTP 200 em 5.700119s
{"detail":"Serviço de IA indisponível no momento"}
HTTP 503 em 2.405920s
20:40:21.440         openai    gpt-fake-large    classify status=500 duration_ms=0
20:40:22.682  +1.24s openai    gpt-fake-large    classify status=500 duration_ms=0
20:40:24.273  +1.59s anthropic claude-fake-large classify status=500 duration_ms=0
20:40:24.287  +0.01s openai    gpt-fake-mini     classify status=200 duration_ms=388
20:40:24.846  +0.56s anthropic claude-fake-large suggest  status=500 duration_ms=0
20:40:25.516  +0.67s anthropic claude-fake-large suggest  status=500 duration_ms=0
20:40:26.572  +1.06s openai    gpt-fake-large    suggest  status=500 duration_ms=0
20:40:26.583  +0.01s openai    gpt-fake-mini     suggest  status=200 duration_ms=2135
20:40:28.906  +2.32s anthropic claude-fake-large topics   status=500 duration_ms=1
20:40:30.075  +1.17s anthropic claude-fake-large topics   status=500 duration_ms=1
20:40:31.793  +1.72s openai    gpt-fake-large    topics   status=500 duration_ms=3
20:40:31.821  +0.03s openai    gpt-fake-mini     topics   status=200 duration_ms=2702
20:40:34.653  +2.83s openai    gpt-fake-large    extract  status=500 duration_ms=0
20:40:35.635  +0.98s openai    gpt-fake-large    extract  status=500 duration_ms=0
20:40:36.986  +1.35s anthropic claude-fake-large extract  status=500 duration_ms=0
```

F1, F2 e F3 respondem `200` pelo `gpt-fake-mini` (2 tentativas no primário, 1 no fallback, sucesso no fraco). A F2 pelo mini é a sugestão mais curta prevista na evidência mini × large (rascunho que o atendente edita). **A F4 responde `503` com corpo explícito em 2,4 s e não há nenhuma chamada `extract` a um mini.**

**3b. A chave da aplicação não chama os grupos internos**:

```bash
reset
curl -s -w '\nHTTP %{http_code}\n' localhost:4000/v1/chat/completions -H "Authorization: Bearer sk-helpdesk-app-0001" -H "Content-Type: application/json" \
  -d '{"model": "ticket-classifier-weak", "messages": [{"role": "user", "content": "TASK: classify\nx"}]}'
calls
```

```
{"error":{"message":"key not allowed to access model. This key can only access models=['ticket-classifier', 'reply-writer', 'topic-summarizer', 'order-extractor']. Tried to access ticket-classifier-weak","type":"key_model_access_denied","param":"model","code":
HTTP 403
(nenhuma chamada)
```

### Prova 4: primário da F1 em `timeout`

```bash
reset; fail '{"provider": "openai", "model": "gpt-fake-large", "mode": "timeout"}'
time post tickets/classification "$TK2"
calls
```

```
{"ticket_id":"TK-00002","category":"product_defect","priority":"medium"}
HTTP 200 em 3.188307s
real	0m3.319s
20:40:37.900         openai    gpt-fake-large    classify status=504 duration_ms=None
20:40:39.935  +2.04s anthropic claude-fake-large classify status=200 duration_ms=1126
```

`200` em **3,3 s** (limite: 15 s), sem `504`. Uma única tentativa no primário (timeout não repete), abandonada em 2,0 s (`duration_ms=None`: o provider segura a conexão por 300 s), e sucesso no fallback.

**4b. F2 e F3 com o primário em `timeout`** (limitação L3):

```bash
reset; fail '{"provider": "anthropic", "model": "claude-fake-large", "mode": "timeout"}'
post tickets/reply-suggestion "$TK2"; calls; sleep 12; calls
reset; fail '{"provider": "anthropic", "model": "claude-fake-large", "mode": "timeout"}'
post reports/topics "$DAY"; calls
```

```
{"detail":"O serviço de IA não respondeu a tempo"}
HTTP 503 em 27.027943s
20:40:54.992         anthropic claude-fake-large suggest  status=504 duration_ms=None
20:41:15.011 +20.02s openai    gpt-fake-large    suggest  status=None duration_ms=None
--- 12 s depois:
20:40:54.992         anthropic claude-fake-large suggest  status=504 duration_ms=None
20:41:15.011 +20.02s openai    gpt-fake-large    suggest  status=200 duration_ms=16126
### F3
{"start":"2026-08-01","end":"2026-08-01","total_tickets":137,"topics":[{"topic":"Problema no rastreio","count":20,"examples":["TK-00001","TK-00007","TK-00008"]}
HTTP 200 em 23.935247s
20:41:35.142         anthropic claude-fake-large topics   status=504 duration_ms=None
20:41:49.157 +14.02s openai    gpt-fake-large    topics   status=200 duration_ms=9802
```

F2: `503` explícito em 27,0 s, antes da borda (sem `504`); o fallback técnico começou aos 20 s e terminou depois que a app desistiu. F3: cabe (14 s + 9,8 s) e responde `200` em 23,9 s.

### Prova 5: `429` no primário

```bash
reset; fail '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_429"}'
post tickets/classification "$TK2"; calls
```

```
{"ticket_id":"TK-00002","category":"product_defect","priority":"medium"}
HTTP 200 em 6.025364s
20:40:41.950         openai    gpt-fake-large    classify status=429 duration_ms=0
20:40:44.391  +2.44s openai    gpt-fake-large    classify status=429 duration_ms=0
20:40:46.793  +2.40s anthropic claude-fake-large classify status=200 duration_ms=1127
```

O retry esperou **2,44 s**: o `Retry-After: 2` do provider mais jitter (o backoff exponencial sem header seria ~0,5 s). Com o primário ainda em `429`, caiu no fallback e respondeu `200` em 6,0 s.

### Prova 6: os dois providers inteiros em `500`

```bash
reset; fail '{"provider": "openai", "mode": "error_500"}'; fail '{"provider": "anthropic", "mode": "error_500"}'
post tickets/classification "$TK2"; post tickets/extraction "$TK2"; calls
```

```
{"detail":"Serviço de IA indisponível no momento"}
HTTP 503 em 2.498799s
{"detail":"Serviço de IA indisponível no momento"}
HTTP 503 em 2.667441s
20:40:48.866         openai    gpt-fake-large    classify status=500 duration_ms=0
20:40:49.909  +1.04s openai    gpt-fake-large    classify status=500 duration_ms=0
20:40:51.292  +1.38s anthropic claude-fake-large classify status=500 duration_ms=0
20:40:51.303  +0.01s openai    gpt-fake-mini     classify status=500 duration_ms=0
20:40:51.489  +0.19s openai    gpt-fake-large    extract  status=500 duration_ms=0
20:40:52.329  +0.84s openai    gpt-fake-large    extract  status=500 duration_ms=0
20:40:54.093  +1.76s anthropic claude-fake-large extract  status=500 duration_ms=0
```

Erro explícito em ~2,5 s nas duas, sem `500` genérico nem `504`. A F1 esgota os três destinos (4 chamadas); a F4, os dois (3 chamadas).

### Prova 7: governança

**7a. Orçamento** (o `/key/update` com a master key zera o gasto da chave de demonstração, para a prova ser repetível):

```bash
reset
curl -s localhost:4000/key/update -H "Authorization: Bearer sk-litellm-master-0001" -H "Content-Type: application/json" -d '{"key": "sk-demo-budget-0001", "spend": 0}'
gw sk-demo-budget-0001; gw sk-demo-budget-0001; gw sk-demo-budget-0001
calls
```

```
{"id":"chatcmpl-b45ce083af664d5cb5616e78","created":1797885719,"model":"ticket-classifier","object":"chat.completion","choices":[{"finish_reason":"stop","index":0,"message":{"content":"{\"category\": \"product_defect\", \"priority\": \"medium\"}","role":"assis
HTTP 200 em 1.150753s
{"error":{"message":"Budget has been exceeded! Key=demo-budget (sk-...0001) Current cost: 0.000164999999999989, Max budget: 0.0001","type":"budget_exceeded","param":null,"code":"429"}}
HTTP 429 em 0.011775s
{"error":{"message":"Budget has been exceeded! Key=demo-budget (sk-...0001) Current cost: 0.000164999999999989, Max budget: 0.0001","type":"budget_exceeded","param":null,"code":"429"}}
HTTP 429 em 0.010308s
20:41:59.927         openai    gpt-fake-large    classify status=200 duration_ms=1126
```

1ª chamada `200` (custo US$ 0,000165 > orçamento de US$ 0,0001); as seguintes recusadas pelo gateway em ~10 ms, **sem espera** entre elas. `/admin/calls` tem só 1 chamada: as recusas não chegam ao provider.

**7b. Limite de requisições**:

```bash
reset
gw sk-demo-rpm-0001; gw sk-demo-rpm-0001; gw sk-demo-rpm-0001
calls
```

```
{"id":"chatcmpl-3215b01c28c44091996d79d4","created":1797885722,"model":"ticket-classifier","object":"chat.completion","choices":[{"finish_reason":"stop","index":0,"message":{"content":"{\"category\": \"product_defect\", \"priority\": \"medium\"}","role":"assis
HTTP 200 em 1.155620s
{"error":{"message":"Rate limit exceeded for api_key: ca2cb264dc8baa348f888a350f002f8481c4d880a5361ad4ecef728cb8f28b13. Limit type: requests. Current limit: 1, Remaining: 0. Limit resets at: 2026-12-21 20:43:03 UTC","type":"throttling_error","param":null,"code
HTTP 429 em 0.032544s
{"error":{"message":"Rate limit exceeded for api_key: ca2cb264dc8baa348f888a350f002f8481c4d880a5361ad4ecef728cb8f28b13. Limit type: requests. Current limit: 1, Remaining: 0. Limit resets at: 2026-12-21 20:43:03 UTC","type":"throttling_error","param":null,"code
HTTP 429 em 0.018233s
20:42:02.162         openai    gpt-fake-large    classify status=200 duration_ms=1126
```

2ª e 3ª no mesmo minuto recusadas com `429` (`Retry-After: 60`); `/admin/calls` continua com 1 chamada. Se a 1ª já vier `429`, a janela de um minuto ainda está ocupada por uma execução anterior: espere ~60 s.

**7c. Atraso do gasto**: depois de zerar o gasto e esperar 15 s para escritas pendentes, uma chamada; a recusa da seguinte é imediata, mas `/key/info` mostrou `spend=0.000165` só após **11,7 s** e `/spend/logs` após **12,0 s** (L4).

## 7. Etapa 6: o que mudou com streaming (F2) e assíncrono (F3)

**F2 (`reply-writer`) em streaming.** A app pede `stream=True` ao gateway. O LiteLLM usa `stream_timeout` (no lugar de `timeout`) para chamadas em streaming, e ele vale até o primeiro byte e entre dois trechos, não para a geração inteira. Com o primeiro token em ~0,8 s no large e ~0,3 s no mini, ficou `stream_timeout` 3 s / 3 s / 2 s (primário / fallback / fraco). O `timeout` de 20 / 20 / 5 s continua no config só para uma chamada sem streaming, que a app não faz mais.

| | Pior caso até o 1º trecho | Timeout da app (por leitura) | Cabe na borda? |
|---|---|---|---|
| F2 | 2 × 3 + 2 × 2,75 + 3 + 2 = **16,5 s** | 20 s | sim: a borda só conta o tempo sem bytes (30 s), e depois do 1º trecho chega um a cada ~25 ms |

- **L3 resolvida no caminho de streaming.** Com o primário em `timeout`, o fallback técnico começa aos 3 s e o primeiro trecho chega à borda em 3,94 s; o texto completo, em 19,85 s (`docs/evidence/flows.md`). Na Etapa 5 a app respondia `503` aos 27 s e o fallback terminava para ninguém.
- **Desistência do cliente propaga até o provider.** O monitor de desconexão do LiteLLM (que só existe em streaming) cancela a chamada ao provider quando a app fecha a conexão: cliente desistindo aos 4 s, chamada ao provider encerrada em 4,0 s (`flows.md`, "Cliente desiste no meio"). Para isso a app precisou fechar o stream explicitamente quando a borda desconecta (primeira versão rejeitada lá).
- **Mid-stream fallback.** O router do LiteLLM v1.102.1 só faz fallback de um stream se o erro vier antes de qualquer conteúdo gerado; depois disso relança o erro (`router.py`, `stream_with_fallbacks`). Sem emenda de dois modelos no mesmo texto: com `midstream_error` no primário há uma única chamada em `/admin/calls` e o cliente recebe `event: error`. Nada a desligar; registrado como decisão em `flows.md`.
- **Falha antes do primeiro trecho continua igual a F1/F4.** O LiteLLM segura o primeiro trecho antes de responder, então o esgotamento de primário, fallback e fraco chega à app como status HTTP; a app responde `503` JSON sem abrir o SSE (`flows.md`, "Os dois providers em 500").

**F3 (`topic-summarizer`) em segundo plano.** Os lotes não passam mais pela borda: a app aceita o pedido com `202` e processa os lotes numa thread própria. O timeout do cliente por lote passou de 27 s para **60 s**, acima do pior caso do gateway para a capacidade (2 × 14 + 2 × 2,75 + 14 + 5 = **52,5 s**, seção 2). A app nunca desiste de um lote que o gateway ainda pode resolver. Os timeouts do gateway para o `topic-summarizer` não mudaram.

**Chave da aplicação.** Os 10 lotes simultâneos do relatório (`MAX_PARALLEL_BATCHES` em `app/helpdesk/main.py`) dão ~60 req/min, dentro do `rpm_limit` de 300 dimensionado na seção 5. Medido: 34 chamadas `topics` no mês, pico de 10 simultâneas, pronto em ~41 s, sem nenhum `429` da chave.
