# Evidência: fluxos de chamada (Etapa 6)

Cada feature tem o modo de execução que a experiência pede:

| Feature | Modo | Contrato pela borda |
|---|---|---|
| F1 classificação | síncrona | igual à v1: `200` JSON |
| F4 extração | síncrona | igual à v1: `200` JSON |
| F2 sugestão | streaming SSE | `200 text/event-stream`: `data: {"chunk": "..."}`…, fim com `event: end` + `data: {"ticket_id": "..."}`; erro no meio com `event: error` + `data: {"ticket_id": "...", "message": "A geração foi interrompida"}`. Se nenhum destino gerar o primeiro trecho, `503` JSON como F1/F4 |
| F3 relatório | Asynchronous Request-Reply | `POST` → `202` + `Location: /reports/topics/status/{id}` + `Retry-After: 5`; status `200 {"state", "progress"}` / `200 {"state": "failed", "reason"}` / `303` para `/reports/topics/{id}`; resultado `200` com o corpo da v1 |

Todas as saídas abaixo foram capturadas pela borda (`localhost:8000`) em 2026-12-21 (UTC), no Git Bash, com `bash docs/evidence/flows.sh <caso>` (o script tem as funções `reset`, `fail`, `calls`, `sse`, `post` e `report` e reseta o provider no início e no fim). Os testes automatizados dos mesmos requisitos estão em `tests/flows/`.

O comando `curl` de cada fluxo (o resto do script é formatação da saída):

```bash
# F1 / F4
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" --data-binary @- <<<"$TK2"
# F2: -N desliga o buffer do curl; -D - mostra os headers
curl -sN -D - -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" --data-binary @- <<<"$TK2"
# F3
curl -s -D - -X POST localhost:8000/reports/topics -H "Content-Type: application/json" -d '{"start": "2026-08-01", "end": "2026-08-31"}'
curl -s -D - localhost:8000/reports/topics/status/<id>      # repetido a cada 1 s até 303 ou failed
curl -s localhost:8000/reports/topics/<id>
```

`$TK2` é o ticket TK-00002; as falhas são provocadas com `POST localhost:8090/admin/failures` (ver o script).

## Requisitos de experiência

| Requisito | Medido | Teste |
|---|---|---|
| F1 ≤ 3 s | **1,18 s** | `tests/flows::test_f1_responde_em_ate_3_s` |
| F1 com primário em `timeout` ≤ 15 s | **3,19 s** | `test_f1_com_primario_em_timeout_responde_em_ate_15_s` |
| F2 primeiro trecho ≤ 1,5 s | **0,94 s** (aquecido; 1,41 s na primeira chamada depois de reiniciar o gateway) | `test_f2_primeiro_trecho_cedo_e_texto_ate_o_fim` |
| F2 primeiro trecho < metade do total | 0,94 s de **16,83 s** | idem |
| F2 texto continua até completar | 613 trechos, um a cada ~25 ms, até 16,83 s; `event: end` | idem |
| F2 `midstream_error` → `event: error` | `event: error` em 4,92 s, no formato do contrato | `test_f2_com_erro_no_meio_do_stream_termina_com_event_error` |
| F3 mês inteiro: `202` ≤ 1 s | **0,007 s**, com `Location` e `Retry-After: 5` | `test_f3_mes_inteiro_aceito_em_ate_1_s_e_pronto_depois` |
| F3 mês inteiro pronto | **41,5 s** até o `303`; `total_tickets` 5000; 34 chamadas `topics` | idem |
| F3 com os dois providers em `500` → failed ≤ 60 s | **failed em < 3,94 s** (consulta de 1 em 1 s) | `test_f3_com_os_dois_providers_fora_chega_a_failed_em_ate_60_s` |
| Nenhum `504` | nenhum em todos os cenários abaixo | todos |

## F1 e F4: síncronas, sem mudança

```
$ bash docs/evidence/flows.sh f1
{"ticket_id":"TK-00002","category":"product_defect","priority":"medium"}
HTTP 200 em 1.177246s
{"ticket_id":"TK-00002","category":"product_defect","priority":"medium"}       <- primário (gpt-fake-large) em timeout
HTTP 200 em 3.187540s
21:54:24.344 openai    gpt-fake-large    classify stream=False status=504 duration_ms=None
21:54:26.374 anthropic claude-fake-large classify stream=False status=200 duration_ms=1125

$ bash docs/evidence/flows.sh f4
{"ticket_id":"TK-00002","order_number":"#605065","product":null}
HTTP 200 em 1.108985s
21:54:28.239 openai    gpt-fake-large    extract  stream=False status=200 duration_ms=1076
```

## F2: streaming SSE

A rota pega o primeiro trecho antes de abrir o SSE (`app/helpdesk/main.py::suggest_reply`): por isso os headers chegam junto com ele. A coluna da esquerda é o tempo desde o envio, carimbado na chegada de cada linha (`curl -N`); o script mostra as 3 primeiras linhas de evento, uma a cada 150 e as 2 últimas.

### Normal

```
$ bash docs/evidence/flows.sh f2
  0.94s  HTTP/1.1 200 OK
  0.94s  Content-Type: text/event-stream
  0.94s  data: {"chunk": "Olá!"}
  0.95s  data: {"chunk": " Lam"}
  0.98s  data: {"chunk": "ento"}
   ...
  4.82s  data: {"chunk": "onta"}
  8.70s  data: {"chunk": "oble"}
 12.58s  data: {"chunk": "çand"}
 16.46s  data: {"chunk": "uer "}
 16.83s  event: end
 16.83s  data: {"ticket_id": "TK-00002"}
(615 linhas de evento)
21:54:30.149 anthropic claude-fake-large suggest  stream=True status=200 duration_ms=16669
```

Primeiro trecho em 0,94 s; os trechos chegam a ~40 por segundo, sem blocos, até o `event: end` em 16,83 s (613 trechos + `end`). Os trechos juntos são o texto da v1 byte a byte (`tests/characterization/test_f2_reply_suggestion.py`).

**Buffer em cada peça** (o requisito pede `X-Accel-Buffering: no`; o `edge/nginx.conf` não desliga `proxy_buffering`):

- **App**: `StreamingResponse` com um gerador; cada trecho é escrito assim que o gateway o entrega. Headers: `Content-Type: text/event-stream`, `Cache-Control: no-cache`, `X-Accel-Buffering: no`. O nginx consome o `X-Accel-Buffering` (não aparece na borda) e repassa `cache-control: no-cache`.
- **Gateway**: o LiteLLM segura só o primeiro trecho (para poder responder com status de erro se nenhum destino gerar nada) e depois repassa trecho a trecho. Direto no gateway, o primeiro conteúdo chegou em 1,04 s (mediana de 4), contra ~1,08 s pela borda: app + nginx somam ~0,04 s.
- **Borda**: experimento com o header retirado (rebuild temporário, desfeito em seguida): o stream continuou chegando aos poucos (primeiro trecho em 1,05 s, os mesmos intervalos de ~25 ms). Nesta versão do nginx, com cliente rápido, o `proxy_buffering` não acumulou; o buffer só entra em jogo quando o cliente lê mais devagar que o upstream escreve. O header fica: é o que garante o streaming sem depender dessa heurística.

### `midstream_error` no primário

```
$ bash docs/evidence/flows.sh f2mid
  0.93s  HTTP/1.1 200 OK
  0.93s  Content-Type: text/event-stream
  0.93s  data: {"chunk": "Olá!"}
  0.95s  data: {"chunk": " Lam"}
  0.98s  data: {"chunk": "ento"}
   ...
  4.79s  data: {"chunk": "onta"}
  4.92s  event: error
  4.92s  data: {"ticket_id": "TK-00002", "message": "A geração foi interrompida"}
(155 linhas de evento)
21:54:47.835 anthropic claude-fake-large suggest  stream=True status=500 duration_ms=4741
```

O provider mandou ~um quarto do texto (153 trechos) e interrompeu; o cliente recebe o `event: error` no formato do contrato e o stream termina. **Uma única chamada em `/admin/calls`: não houve fallback no meio do stream.**

**Mid-stream fallback do LiteLLM v1.102.1**: o router tem (`router.py`, `stream_with_fallbacks`), mas, no caminho de chat completions, ele **só faz fallback se o erro vier antes de qualquer conteúdo gerado**. Se já houve texto, ele relança o erro original (`if not e.is_pre_first_chunk and (e.generated_content or ...): raise e.original_exception`). Antes do primeiro trecho, o fallback é o mesmo da tabela da F2 (provas abaixo); depois dele, nunca há emenda de dois modelos. Não houve o que desligar: o comportamento padrão já é o que a F2 precisa, e a prova acima confirma (só `claude-fake-large` em `/admin/calls`). Fica registrado como decisão: a F2 não recupera um erro no meio da geração; o atendente recebe o `event: error` com o texto parcial e pede de novo.

### Primário em `timeout`

```
$ bash docs/evidence/flows.sh f2timeout
  3.94s  HTTP/1.1 200 OK
  3.94s  Content-Type: text/event-stream
  3.94s  data: {"chunk": "Olá!"}
  ...
 19.85s  event: end
 19.85s  data: {"ticket_id": "TK-00002"}
(615 linhas de evento)
21:54:53.560 anthropic claude-fake-large suggest  stream=True status=504 duration_ms=None
21:54:56.579 openai    gpt-fake-large    suggest  stream=True status=200 duration_ms=16688
```

Com `stream_timeout: 3` no primário do `reply-writer`, o fallback técnico começou 3,0 s depois e o primeiro trecho chegou em **3,94 s** (na Etapa 5, sem streaming, o fallback só começava aos 20 s e a app respondia `503` aos 27 s). O texto completo chega em 19,85 s, sem nenhum intervalo perto dos 30 s da borda. A L3 de `docs/evidence/resilience.md` não acontece mais neste caminho: o fallback termina para um cliente que está recebendo.

### Os dois `large` em `500` (mini)

```
$ bash docs/evidence/flows.sh f2mini
  3.17s  HTTP/1.1 200 OK
  3.17s  Content-Type: text/event-stream
  3.17s  data: {"chunk": "Olá!"}
  ...
  5.27s  event: end
  5.27s  data: {"ticket_id": "TK-00002"}
(277 linhas de evento)
21:55:14.437 anthropic claude-fake-large suggest  stream=True status=500 duration_ms=0
21:55:15.530 anthropic claude-fake-large suggest  stream=True status=500 duration_ms=0
21:55:17.122 openai    gpt-fake-large    suggest  stream=True status=500 duration_ms=0
21:55:17.149 openai    gpt-fake-mini     suggest  stream=True status=200 duration_ms=2388
```

Mesma tabela de fallback da Etapa 5 (2 tentativas no primário, 1 no fallback, sucesso no fraco), agora em streaming: a sugestão curta do mini (275 trechos) termina em 5,27 s.

### Os dois providers em `500`: `503` antes de abrir o SSE

```
$ bash docs/evidence/flows.sh f2down
HTTP/1.1 503 Service Unavailable
Content-Type: application/json
{"detail":"Serviço de IA indisponível no momento"}
HTTP 503 em 1.843382s
21:55:20.499 anthropic claude-fake-large suggest  stream=True status=500 duration_ms=0
21:55:21.085 anthropic claude-fake-large suggest  stream=True status=500 duration_ms=1
21:55:22.247 openai    gpt-fake-large    suggest  stream=True status=500 duration_ms=0
21:55:22.265 openai    gpt-fake-mini     suggest  stream=True status=500 duration_ms=0
```

### Cliente desiste no meio: a geração para

```
$ bash docs/evidence/flows.sh f2cancel      # curl -sN --max-time 4 ...
cliente desistiu: 4.001167s, 3078 bytes recebidos
--- logo depois:
21:55:23.082 anthropic claude-fake-large suggest  stream=True status=200 duration_ms=4000
--- 15 s depois:
21:55:23.082 anthropic claude-fake-large suggest  stream=True status=200 duration_ms=4000
```

A chamada ao provider terminou em 4,0 s, junto com o cliente, em vez de gerar os 16,7 s para ninguém. **Primeira versão rejeitada**: com o gerador síncrono entregue direto ao `StreamingResponse`, a mesma prova mostrava a chamada indo até `duration_ms=16655`. O Starlette para de pedir trechos quando o cliente desconecta, mas não fecha o gerador, e a conexão da app com o gateway ficava aberta. O gateway em si cancelava certo (cliente desistindo direto no gateway: `duration_ms=3986`). Correção: a porta passou a devolver um `Generator` com o contrato "quem parar no meio chama `close()`", e o SSE do `main` itera por um gerador assíncrono que fecha o stream num `finally`.

## F3: Asynchronous Request-Reply

Tarefas e estado em memória no componente `report_jobs` (sem fila, worker ou banco). Os lotes de todas as tarefas dividem um pool de **10 threads**:

- **Dimensionamento**: 10 lotes simultâneos de ~10 s são ~60 req/min, um quinto do `rpm_limit` de 300 da chave da app (retries e fallbacks do gateway não contam na chave). Sobra limite para F1, F2 e F4 e para um segundo relatório (que espera vaga no mesmo pool, em vez de dobrar a carga). O mês (34 lotes) sai em 4 rodadas, ~40 s.
- **Junção na ordem dos lotes**: as respostas são guardadas por índice e juntadas na ordem dos lotes, nunca na de término (os exemplos são cortados em 3; os testes de caracterização de 1 e 2 lotes passam com o corpo da v1).
- **Timeout do cliente por lote: 60 s.** Sem a borda no caminho, ele pode ser maior que o pior caso do gateway para o `topic-summarizer`: 2 × 14 + 2 × 2,75 + 14 + 5 = **52,5 s** (`docs/evidence/resilience.md`, seção 2). Assim a aplicação nunca desiste de um lote enquanto o gateway ainda pode resolvê-lo.
- **Falha**: a primeira falha definitiva de um lote (`ModelUnavailableError`, que o adaptador só levanta depois de o gateway esgotar primário, fallback e fraco) cancela os lotes que ainda não começaram; os que já estão em andamento terminam e são descartados (no máximo 10 chamadas).
- **Watchdog**: prazo de 300 s por tarefa (4 rodadas no pior caso de 60 s por lote, mais folga). A thread da tarefa espera os lotes com esse prazo e marca `failed` com "Prazo máximo do relatório excedido"; além disso, a consulta de status marca `failed` se encontrar a tarefa em andamento 5 s depois do prazo (caso a thread da tarefa tenha morrido). Erro inesperado na thread também vira `failed`.
- **Estados**: `pending` (aceita, lendo os tickets; progresso `0/?`), `running` (`n/total` lotes), `done` (status responde `303`), `failed` (`reason`). `GET /reports/topics/{id}`: `200` quando pronto; **`409`** antes disso (`"O relatório ainda não está pronto"`) ou se falhou (`"O relatório falhou: <motivo>"`); `404` para id desconhecido. Tarefas terminadas ficam 1 h em memória.

### Mês inteiro

```
$ bash docs/evidence/flows.sh f3month
POST -> HTTP 202 em 0.007001s
location: /reports/topics/status/dd6b8e3bd5824b1596e1350581672dbe
retry-after: 5
{"id":"dd6b8e3bd5824b1596e1350581672dbe","state":"pending"}
  1.12s  GET status -> 200 {"state":"running","progress":"0/34"}
 10.61s  GET status -> 200 {"state":"running","progress":"10/34"}
 20.19s  GET status -> 200 {"state":"running","progress":"11/34"}
 21.72s  GET status -> 200 {"state":"running","progress":"20/34"}
 29.92s  GET status -> 200 {"state":"running","progress":"21/34"}
 31.51s  GET status -> 200 {"state":"running","progress":"30/34"}
 39.76s  GET status -> 200 {"state":"running","progress":"32/34"}
 41.52s  GET status -> 303 location: /reports/topics/dd6b8e3bd5824b1596e1350581672dbe
{"start":"2026-08-01","end":"2026-08-31","total_tickets":5000,"topics":[{"topic":"Atraso na entrega","count":570,"examples":["TK-00010","TK-00025","TK-00028"]},{"topic":"Pedido extraviado","count":512
HTTP 200
 34 x anthropic claude-fake-large topics   status=200
```

`202` em 7 ms; o progresso anda em rodadas de 10 lotes (0 → 10 → 20 → 30 → 34); pronto em **41,5 s** (contra os ~5,5 min sequenciais da v1, que terminavam em `504` aos 30 s). Numa execução com `/admin/calls` analisado por sobreposição de intervalos, o pico foi de **10 chamadas `topics` simultâneas**, todas `claude-fake-large` `200`.

### Os dois `large` em `500` (mini)

```
$ bash docs/evidence/flows.sh f3mini
POST -> HTTP 202 em 0.022543s
...
 21.60s  GET status -> 303 location: /reports/topics/d4ec75126b704423a8d5c1d288a162b5
{"start":"2026-08-01","end":"2026-08-31","total_tickets":5000,"topics":[{"topic":"Atraso na entrega","count":570,"examples":["TK-00010","TK-00025","TK-00028"]},{"topic":"Pedido extraviado","count":512
HTTP 200
 68 x anthropic claude-fake-large topics   status=500
 34 x openai    gpt-fake-large    topics   status=500
 34 x openai    gpt-fake-mini     topics   status=200
```

Cada lote: 2 tentativas no primário, 1 no fallback, sucesso no mini. O mês fica pronto em 21,6 s (o mini é mais rápido) e com o mesmo resultado (o mini dá a mesma saída em `topics`).

### Os dois providers em `500`: failed

```
$ bash docs/evidence/flows.sh f3down
POST -> HTTP 202 em 0.005461s
location: /reports/topics/status/e68660ad46ca48e693b7977355357b7a
retry-after: 5
{"id":"e68660ad46ca48e693b7977355357b7a","state":"pending"}
  1.07s  GET status -> 200 {"state":"running","progress":"0/34"}
  3.94s  GET status -> 200 {"state":"failed","reason":"Serviço de IA indisponível no momento (lote 10 de 34)"}
 22 x anthropic claude-fake-large topics   status=500
 11 x openai    gpt-fake-large    topics   status=500
 11 x openai    gpt-fake-mini     topics   status=500
{"detail":"O relatório falhou: Serviço de IA indisponível no momento (lote 10 de 34)"}
HTTP 409
```

`failed` com motivo em **menos de 3,94 s** (limite: 60 s). Só 11 dos 34 lotes chegaram ao provider (os 10 da primeira rodada e 1 que pegou vaga antes do cancelamento); os outros 23 foram cancelados sem chamada. Numa sondagem com consulta a cada 0,5 s, o `failed` apareceu em 2,64 s.

### Erros de entrada e estados

```
$ bash docs/evidence/flows.sh f3errors
{"detail":"A data inicial é posterior à data final"} HTTP 422     <- start > end: mesmo corpo da v1, antes de criar tarefa
{"detail":"Relatório não encontrado"} HTTP 404                    <- status de id desconhecido
{"detail":"Relatório não encontrado"} HTTP 404                    <- resultado de id desconhecido
{"detail":"O relatório ainda não está pronto"} HTTP 409           <- resultado logo depois do 202
depois de pronto: HTTP 200
```
