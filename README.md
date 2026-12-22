# Helpdesk com IA: da integração frágil à arquitetura resiliente

Fork de [devfullcycle/desafio-arquitetura-era-ia-1](https://github.com/devfullcycle/desafio-arquitetura-era-ia-1). O enunciado completo continua no repositório base.

## Visão geral

O helpdesk (FastAPI, serviço `app`) não conhece mais nenhum provider, modelo físico nem credencial. Ele pede **capacidades lógicas** (`ticket-classifier`, `reply-writer`, `topic-summarizer`, `order-extractor`) a um AI Gateway self-hosted, o LiteLLM Proxy `v1.102.1` no serviço `gateway`, com Postgres no serviço `db`. O gateway decide o modelo físico e concentra:

- timeout por destino;
- retry com backoff só para falhas transitórias;
- fallback técnico para o outro provider;
- modelo fraco onde a feature admite;
- preço por token, orçamento e limite de requisições por chave.

Na aplicação, o código que fala com o gateway mora em um único componente (`adapters.gateway`). Cada feature roda no modo que o contrato dela pede:

- F1 (classificação) e F4 (extração): síncronas;
- F2 (sugestão): streaming SSE, com o primeiro trecho em ~1 s;
- F3 (relatório): Asynchronous Request-Reply, com `202` imediato, polling do status e resultado depois.

**Quando um provider cai**, o gateway tenta o primário no máximo 2 vezes e passa ao modelo equivalente do outro provider. As quatro features continuam respondendo normalmente: a borda só vê alguns segundos a mais.

**Quando os dois modelos `large` caem**:

- F1, F2 e F3 respondem pelo `gpt-fake-mini`. A sugestão da F2 sai mais curta; a classificação e o relatório são idênticos aos do `large`.
- A F4 falha explicitamente com `503`, porque o mini troca a nota fiscal pelo número do pedido e ela alimenta uma automação sem revisão humana.

**Quando os dois providers inteiros caem**, F1, F2 e F4 respondem `503 {"detail": ...}` em ~2,5 s, e o relatório da F3 chega a `failed` com motivo em poucos segundos. Nenhum fluxo termina em `504` da borda. As decisões estão nos ADRs (mapa no fim).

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

Todos os comandos deste README são para bash (no Windows, Git Bash), na raiz do repositório. Corpos com acento vão por stdin (`--data-binary @-`).

### Subida

```bash
cp .env.example .env
docker compose up -d --build --wait
curl -s localhost:8000/health        # {"status":"ok"}
```

Com as imagens já baixadas, a subida do zero levou de 34 s a ~2 min nas medições desta entrega: o gateway roda as migrações do banco e cria as chaves virtuais (`gateway/bootstrap.py`). O `--wait` só retorna com os cinco serviços prontos.

Para começar do zero, apagando chaves e gasto do gateway: `docker compose down -v` e a subida de novo.

### Testes

As três suítes rodam contra o compose no ar, pela borda (`localhost:8000`):

```bash
pip install -r tests/requirements.txt
pytest tests/characterization -q   # contrato das 4 features: F1/F4 síncronas, F2 em SSE, F3 assíncrona (~65 s)
pytest tests/gateway -q            # resiliência e governança do gateway (~75 s)
pytest tests/flows -q              # requisitos de experiência: tempos, SSE, 202/303, failed em <= 60 s (~70 s)
```

> **Atenção**: `tests/gateway` e `tests/flows` provocam falhas no provider simulado (`POST localhost:8090/admin/failures`) e fazem `POST /admin/reset` no início e no fim de cada teste. Rode **uma suíte por vez**: elas dividem o mesmo provider, e uma execução em paralelo derruba a outra.

- `tests/characterization` precisa do provider em modo normal. Se ele ficou em algum modo de falha, rode `curl -s -X POST localhost:8090/admin/reset` antes.
- `tests/gateway` pode levar até ~1 min a mais se a janela de 1 minuto da chave de demonstração `demo-rpm` ainda estiver ocupada por uma execução anterior.
- Endereços e chaves vêm de variáveis de ambiente, com os padrões do `.env.example`: `BASE_URL` (`http://localhost:8000`), `PROVIDER_URL` (`http://localhost:8090`), `GATEWAY_URL` (`http://localhost:4000`), `LITELLM_MASTER_KEY`, `HELPDESK_APP_KEY`, `DEMO_BUDGET_KEY`, `DEMO_RPM_KEY`.

### Métrica de acoplamento

```bash
pip install -r metrics/requirements.txt
pytest metrics/tests -q                              # testes da régua (não precisa do compose, ~4 s)
python metrics/measure.py app/helpdesk --name main   # grava metrics/results/main.csv e main.png
```

Para medir uma tag sem sair da `main`, use uma cópia de trabalho temporária. `--out` evita sobrescrever os resultados versionados:

```bash
git worktree add ../helpdesk-v1 v1-coupled
python metrics/measure.py ../helpdesk-v1/app/helpdesk --name v1-coupled --out ../medicao
diff ../medicao/v1-coupled.csv metrics/results/v1-coupled.csv && echo "igual ao versionado"
git worktree remove ../helpdesk-v1
```

O mesmo vale para a `v2-decoupled`.

Provas manuais, com comandos e saídas:

- resiliência e governança em [docs/evidence/resilience.md](docs/evidence/resilience.md);
- fluxos de chamada em [docs/evidence/flows.md](docs/evidence/flows.md), reproduzíveis com `bash docs/evidence/flows.sh <caso>`;
- comparação `large` × `mini` em [docs/evidence/mini-vs-large.md](docs/evidence/mini-vs-large.md).

## Métrica

A régua é a do requisito 3 (`metrics/measure.py`):

- componente = cada módulo de `app/helpdesk/`;
- I = Ce / (Ca + Ce); A = classes `Protocol`/`ABC` ÷ classes; D = |A + I − 1|.

Zona de dor: A < 0,5, I < 0,5 e D ≥ 0,5. Leitura completa e justificativa da exceção na [ADR 0010](docs/adr/0010-leitura-da-metrica.md).

| v1-coupled | v2-decoupled | main |
|---|---|---|
| ![v1-coupled](metrics/results/v1-coupled.png) | ![v2-decoupled](metrics/results/v2-decoupled.png) | ![main](metrics/results/main.png) |

**v1 → v2: o acoplamento ao provider sai da aplicação.**

- Na v1, três componentes estavam na zona de dor:
  - `config` (D 1,0): nomes de modelos físicos, chaves e URLs, importado por seis componentes;
  - `llm` (D 0,8): os dois SDKs instanciados na importação, usados por quatro features;
  - `schemas` (D 1,0).
- Na v2, `config` e `llm` **deixaram de existir**:
  - `llm` virou `adapters.gateway`, que implementa a porta `ports.LanguageModel` (inversão de dependência);
  - a leitura do ambiente foi para o `main` (revisão R1 do plano);
  - modelos físicos e chaves foram para o gateway.
- Nasceram `ports` (Ca 7, I 0, A 0,67: estável e abstrato, onde a Main Sequence pede) e `adapters.gateway` (I 0,5).
- As quatro features passaram de D 0,25 (0,2 no `report`) para 0,33: perderam as dependências concretas e voláteis (`config`, `llm`) e dependem só de `ports` e `schemas`. A fórmula lê isso como afastamento da Main Sequence; estruturalmente, é a melhora pretendida.

**v2 → main: modos de execução sem nova zona de dor.**

- Nasceu `report_jobs` (I 0,75, D 0,25): orquestra as tarefas da F3. É o componente que mais vai mudar, e está onde componentes voláteis devem estar, instável e concreto.
- `report` ficou só com o domínio do relatório e foi à fronteira (I 0,5): ganhou um dependente (`report_jobs`).
- `ports` foi a A 0,5 com a segunda exceção do contrato (`ModelUnavailableError`, R5): na fronteira, fora da zona.
- `main` foi a Ce 9.

**Exceção declarada**: só `schemas` (Ca 6, Ce 0, D 1,0), **estável por natureza**. São os tipos pydantic do contrato HTTP das quatro features, fixado no enunciado e pela suíte de caracterização; só mudam se o contrato externo mudar.

**Componente que chama o gateway: `adapters.gateway`** (`app/helpdesk/adapters/gateway.py`). É o único com o SDK `openai`. **Nenhuma feature o importa**: só o ponto de composição, `main.py` (`grep -rn "adapters" app/helpdesk` encontra apenas `main.py`).

## Tabela de capacidades

Configuração em `gateway/config.yaml`. A chave da aplicação só enxerga os quatro nomes lógicos ([ADR 0005](docs/adr/0005-capacidades-logicas.md)). Retry só no primário: 1 retry para `500`, `503` e `429`, e timeout não repete. Backoff: `Retry-After` ou 0,5 s × 2^n, mais até 0,75 s de jitter ([ADR 0008](docs/adr/0008-resiliencia-timeouts-retries-e-orcamento-de-latencia.md)).

| Capacidade lógica | Feature | Primário | Fallback técnico | Modelo fraco (política) | Timeout por destino (primário / fallback / fraco) | Máximo de tentativas por destino (primário / fallback / fraco) |
|---|---|---|---|---|---|---|
| `ticket-classifier` | F1 | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | `openai/gpt-fake-mini` (saída idêntica ao `large`) | 2,0 s / 2,0 s / 1,2 s | 2 / 1 / 1 |
| `reply-writer` | F2 | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | `openai/gpt-fake-mini` (rascunho válido e mais curto, revisado pelo atendente) | `stream_timeout` (até o 1º byte e entre trechos) 3 s / 3 s / 2 s | 2 / 1 / 1 |
| `topic-summarizer` | F3 (por lote) | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | `openai/gpt-fake-mini` (saída idêntica ao `large`) | 14 s / 14 s / 5 s | 2 / 1 / 1 |
| `order-extractor` | F4 | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | **nenhum**: falha explícita (o mini troca nota fiscal por pedido) | 2,0 s / 2,0 s / — | 2 / 1 / — |

Timeout do cliente na aplicação (`GATEWAY_TIMEOUTS_S` em `app/helpdesk/main.py`), sempre acima do pior caso do gateway para a capacidade:

| Feature | Timeout | Pior caso do gateway |
|---|---|---|
| F1 | 14 s | 12,7 s |
| F4 | 14 s | 11,5 s |
| F2 | 20 s por leitura | 16,5 s até o 1º trecho |
| F3 | 60 s por lote | 52,5 s |

## Tabela de fallback

O que acontece **sem nenhum modelo `large`** (os dois em `error_500`, minis normais). Conferido em 2026-12-22 pela borda:

| Feature | O que acontece | Status | Corpo / resposta | Chamadas em `/admin/calls` |
|---|---|---|---|---|
| F1 | Responde pelo modelo fraco, com a mesma classificação do `large` | `200` (2,65 s) | `{"ticket_id":"TK-00002","category":"product_defect","priority":"medium"}` | 2× `gpt-fake-large` 500, 1× `claude-fake-large` 500, 1× `gpt-fake-mini` 200 |
| F2 | Stream SSE pelo modelo fraco: sugestão mais curta (275 trechos, ~1.100 caracteres, contra 613 trechos e ~2.450 caracteres do `large`) | `200` `text/event-stream` (1º trecho em 2,06 s, fim em 4,18 s) | `data: {"chunk": ...}` × 275, `event: end`, `data: {"ticket_id": "TK-00002"}` | 2× `claude-fake-large` 500, 1× `gpt-fake-large` 500, 1× `gpt-fake-mini` 200 |
| F3 | Cada lote cai no modelo fraco; a tarefa chega a `done`, com o mesmo relatório do `large` | `202`, status `303` (1 dia: 5,2 s), resultado `200` | `{"start":"2026-08-01","end":"2026-08-01","total_tickets":137,"topics":[...]}`; o mês inteiro fica pronto em ~22 s com `total_tickets` 5000 ([flows.md](docs/evidence/flows.md#os-dois-large-em-500-mini-1)) | por lote: 2× `claude-fake-large` 500, 1× `gpt-fake-large` 500, 1× `gpt-fake-mini` 200 |
| F4 | **Falha explícita**: não chama o mini | `503` (2,02 s) | `{"detail":"Serviço de IA indisponível no momento"}` | 2× `gpt-fake-large` 500, 1× `claude-fake-large` 500, **nenhum** `extract` em mini |

Para reproduzir:

```bash
curl -s -X POST localhost:8090/admin/reset
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "openai", "model": "gpt-fake-large", "mode": "error_500"}'
curl -s -X POST localhost:8090/admin/failures -H "Content-Type: application/json" -d '{"provider": "anthropic", "model": "claude-fake-large", "mode": "error_500"}'
# ... chamadas da seção Fluxos ...
curl -s 'localhost:8090/admin/calls?last=50'
curl -s -X POST localhost:8090/admin/reset
```

Com os **dois providers inteiros** em `error_500` (`{"provider": "openai", "mode": "error_500"}` e o mesmo para `anthropic`):

- F1, F2 e F4 respondem `503 {"detail":"Serviço de IA indisponível no momento"}` em ~2,5 s. Na F2, o SSE nem abre.
- A F3 chega a `failed` com motivo em 2,6 s a 3,9 s ([flows.md](docs/evidence/flows.md#os-dois-providers-em-500-failed)).

## Fluxos

Decisão e árvore de cada feature na [ADR 0006](docs/adr/0006-modo-de-execucao-por-feature.md). Os exemplos usam o ticket da seção de diagnóstico:

```bash
TK42='{"ticket_id": "TK-00042", "text": "Meu pedido #481516 não chegou e já passou do prazo, urgente"}'
```

### F1 Classificar ticket: síncrona

```bash
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" --data-binary @- <<<"$TK42"
# 200 {"ticket_id":"TK-00042","category":"delivery","priority":"high"}
```

### F4 Extrair dados do pedido: síncrona

```bash
curl -s -X POST localhost:8000/tickets/extraction -H "Content-Type: application/json" --data-binary @- <<<"$TK42"
# 200 {"ticket_id":"TK-00042","order_number":"#481516","product":null}
```

### F2 Sugerir resposta: streaming SSE

`-N` desliga o buffer do curl; os trechos aparecem à medida que são gerados (primeiro em ~0,9 s, fim em ~17 s):

```bash
curl -N -s -X POST localhost:8000/tickets/reply-suggestion -H "Content-Type: application/json" --data-binary @- <<<"$TK42"
```

```
data: {"chunk": "Olá!"}

data: {"chunk": " Sin"}

...

event: end
data: {"ticket_id": "TK-00042"}
```

Erro no meio da geração (o `200` já foi enviado; o stream termina depois do evento):

```
event: error
data: {"ticket_id": "TK-00042", "message": "A geração foi interrompida"}
```

Para ver os headers (`Content-Type: text/event-stream`, `Cache-Control: no-cache`), acrescente `-D -`.

### F3 Relatório de temas: Asynchronous Request-Reply

```bash
# 1. Pedido: 202 em milissegundos, com Location e Retry-After
curl -i -s -X POST localhost:8000/reports/topics -H "Content-Type: application/json" -d '{"start": "2026-08-01", "end": "2026-08-31"}'
#   HTTP/1.1 202 Accepted
#   location: /reports/topics/status/<id>
#   retry-after: 5
#   {"id":"<id>","state":"pending"}

# 2. Status: 200 com progresso enquanto roda; 303 para o resultado quando pronto
curl -i -s localhost:8000/reports/topics/status/<id>
#   200 {"state":"running","progress":"20/34"}     (com retry-after: 5)
#   303 See Other, location: /reports/topics/<id>  (pronto)

# 3. Resultado: siga o 303 com -L, ou chame o Location diretamente
curl -s -L localhost:8000/reports/topics/status/<id>
curl -s localhost:8000/reports/topics/<id>
#   200 {"start":"2026-08-01","end":"2026-08-31","total_tickets":5000,"topics":[...]}
```

Tudo de uma vez: o polling respeita o `Retry-After` e para no `303` ou em `failed`. Sozinho no pool de 10 lotes, o mês inteiro fica pronto em ~40 s. Um segundo relatório pedido logo depois espera vaga atrás do primeiro (~70 s medido).

```bash
loc=$(curl -s -D - -o /dev/null -X POST localhost:8000/reports/topics -H "Content-Type: application/json" -d '{"start": "2026-08-01", "end": "2026-08-31"}' | tr -d '\r' | awk 'tolower($1)=="location:" {print $2}')
until [ "$(curl -s -o /dev/null -w '%{http_code}' localhost:8000$loc)" = 303 ] || curl -s localhost:8000$loc | grep -q failed; do
  curl -s localhost:8000$loc; echo; sleep 5
done
curl -s -L localhost:8000$loc | cut -c1-200
```

### Campos e status além dos Contratos sugeridos

| Onde | O que | Por quê |
|---|---|---|
| F2, nenhum destino gera o 1º trecho | `503 {"detail": "..."}` JSON, **sem** abrir o SSE | A rota obtém o primeiro trecho antes de enviar os headers; a falha antes de qualquer texto fica igual a F1/F4 |
| F3 `POST` → `202` | corpo `{"id": "<id>", "state": "pending"}` | O cliente já tem o id sem interpretar o `Location` |
| F3 `POST` com `start` > `end` | `422 {"detail": "A data inicial é posterior à data final"}` | O mesmo da v1, antes de criar tarefa |
| F3 status `pending`/`running` | `progress` em **lotes** (`"n/total"`; `"0/?"` enquanto lê os tickets) e header `Retry-After: 5` | O trabalho é contado por lote de 150 tickets |
| F3 status com falha | `200 {"state": "failed", "reason": "Serviço de IA indisponível no momento (lote 10 de 34)"}` | Falha visível, com motivo |
| F3 resultado antes de pronto | `409 {"detail": "O relatório ainda não está pronto"}` | O recurso existe, mas não está no estado pedido |
| F3 resultado de tarefa em `failed` | `409 {"detail": "O relatório falhou: <motivo>"}` | Idem |
| F3 id desconhecido (status ou resultado) | `404 {"detail": "Relatório não encontrado"}` | Também depois de reiniciar a aplicação (estado em memória) ou após 1 h do fim da tarefa |

## Troca de modelo

O modelo físico de cada capacidade fica só em `gateway/config.yaml`: a linha `litellm_params` logo abaixo do `model_name` da capacidade. Trocar exige **alterar esse arquivo e reiniciar só o serviço `gateway`**, sem rebuild e sem reiniciar o `app`. Exemplo: a F1 (`ticket-classifier`) sai do `gpt-fake-large` (OpenAI) para o `claude-fake-large` (Anthropic).

```yaml
  - model_name: ticket-classifier
    litellm_params: {<<: *gpt-large, timeout: 2.0}       # antes
    litellm_params: {<<: *claude-large, timeout: 2.0}    # depois
```

```bash
# 0. Quando o app subiu
docker inspect -f '{{.State.StartedAt}}' $(docker compose ps -q app)

# 1. Antes: a F1 vai ao gpt-fake-large
curl -s -X POST localhost:8090/admin/reset >/dev/null
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" --data-binary @- <<<"$TK42"; echo
curl -s 'localhost:8090/admin/calls?last=1'; echo

# 2. Troca no gateway/config.yaml (a mesma edição acima, por sed) e restart só do gateway
sed -i '/model_name: ticket-classifier$/{n;s/\*gpt-large/*claude-large/}' gateway/config.yaml
git diff gateway/config.yaml
docker compose restart gateway && docker compose up -d --wait gateway

# 3. Depois: a próxima chamada aparece em /admin/calls com o novo modelo
curl -s -X POST localhost:8090/admin/reset >/dev/null
curl -s -X POST localhost:8000/tickets/classification -H "Content-Type: application/json" --data-binary @- <<<"$TK42"; echo
curl -s 'localhost:8090/admin/calls?last=1'; echo
#   ... "provider":"anthropic","model":"claude-fake-large","task":"classify" ...

# 4. O app não reiniciou: mesmo StartedAt do passo 0
docker inspect -f '{{.State.StartedAt}}' $(docker compose ps -q app)

# 5. Desfazer
git checkout -- gateway/config.yaml && docker compose restart gateway && docker compose up -d --wait gateway
```

O restart do gateway leva ~17 s até ele ficar saudável (medido na prova e de novo nesta entrega). Nesse intervalo, as features respondem `503`. A resposta da F1 é a mesma nos dois modelos (os dois `large` são equivalentes); quem mostra a troca é o `/admin/calls`.

## Roteiro de governança

Chaves e políticas em `gateway/keys.json`, garantidas pelo `gateway/bootstrap.py` a cada subida ([ADR 0011](docs/adr/0011-governanca-de-chaves-orcamentos-e-limites.md)):

| Chave | Capacidades | Orçamento | Limite |
|---|---|---|---|
| `helpdesk-app` (`sk-helpdesk-app-0001`) | as 4 | US$ 100 a cada 30 dias | 300 req/min |
| `demo-budget` (`sk-demo-budget-0001`) | `ticket-classifier` | US$ 0,0001 | — |
| `demo-rpm` (`sk-demo-rpm-0001`) | `ticket-classifier` | — | 1 req/min |

Funções usadas no roteiro: chamada ao gateway com uma chave, e contagem de chamadas no provider.

```bash
gw() { curl -s -w '\nHTTP %{http_code}\n' localhost:4000/v1/chat/completions -H "Authorization: Bearer $1" -H "Content-Type: application/json" \
  -d '{"model": "ticket-classifier", "messages": [{"role": "user", "content": "TASK: classify\nO produto veio quebrado, pedido #605065."}]}' | cut -c1-160; }
ncalls() { curl -s 'localhost:8090/admin/calls?last=500' | python -c 'import json, sys; print("chamadas em /admin/calls:", len(json.load(sys.stdin)))'; }
```

**Recusa por orçamento**. O custo de uma classificação, US$ 0,000165, já passa do orçamento de US$ 0,0001. O `/key/update` com a master key zera o gasto da chave de demonstração, para o roteiro poder ser repetido.

```bash
curl -s -X POST localhost:8090/admin/reset >/dev/null
curl -s -o /dev/null localhost:4000/key/update -H "Authorization: Bearer sk-litellm-master-0001" -H "Content-Type: application/json" -d '{"key": "sk-demo-budget-0001", "spend": 0}'
ncalls                      # 0
gw sk-demo-budget-0001      # HTTP 200: aceita, e o gasto passa do orçamento
ncalls                      # 1
gw sk-demo-budget-0001      # HTTP 429 "Budget has been exceeded!" (type budget_exceeded)
gw sk-demo-budget-0001      # HTTP 429
ncalls                      # 1: as recusas não chegaram ao provider
```

**Recusa por limite de requisições** (1 req/min):

```bash
curl -s -X POST localhost:8090/admin/reset >/dev/null
ncalls                      # 0
gw sk-demo-rpm-0001         # HTTP 200
gw sk-demo-rpm-0001         # HTTP 429 "Rate limit exceeded" (type throttling_error)
gw sk-demo-rpm-0001         # HTTP 429
ncalls                      # 1: as recusas não chegaram ao provider
```

Se a primeira chamada de `demo-rpm` já vier `429`, a janela de um minuto ainda está ocupada (por uma execução anterior ou por `tests/gateway`): espere ~60 s. O gasto só aparece para leitura em `/key/info` ~12 s depois da chamada, mas a recusa é imediata (L4 na [ADR 0003](docs/adr/0003-gateway-litellm-proxy.md)).

Na aplicação, as mesmas recusas na chave `helpdesk-app` viram `503`, com `detail` `"Orçamento do serviço de IA esgotado"` ou `"Limite de requisições ao serviço de IA atingido; tente novamente em instantes"` ([resilience.md, seção 4](docs/evidence/resilience.md#4-erro-explícito-na-aplicação)).

## Mapa de decisões

| ADR | Nível | Resumo |
|---|---|---|
| [0001](docs/adr/0001-acesso-a-modelos-so-por-gateway.md) | corporativa | Todo uso de LLM passa por um gateway self-hosted com pelo menos dois providers homologados; credenciais de provider nunca em serviços de aplicação |
| [0002](docs/adr/0002-teto-de-gasto-mensal-com-ia.md) | corporativa | Teto de gasto por aplicação como orçamento da chave do gateway: US$ 100 a cada 30 dias para o helpdesk, decidido pelo produto com finanças e revisado a cada período |
| [0003](docs/adr/0003-gateway-litellm-proxy.md) | solução | LiteLLM Proxy v1.102.1 como serviço `gateway` entre app e providers; limitações L1–L7 e onde cada uma foi resolvida |
| [0004](docs/adr/0004-banco-do-gateway-postgres.md) | solução | Postgres (`db`) exigido pelas chaves virtuais, orçamentos e limites; chaves criadas por bootstrap idempotente no entrypoint do gateway, sem serviço extra |
| [0005](docs/adr/0005-capacidades-logicas.md) | solução | Uma capacidade lógica por feature, com primário, fallback técnico e fraco; chave da app restrita aos nomes lógicos; troca de modelo por configuração |
| [0006](docs/adr/0006-modo-de-execucao-por-feature.md) | solução | Modo de execução por feature: F1 e F4 síncronas, F2 em streaming SSE, F3 em Asynchronous Request-Reply com estado em memória |
| [0007](docs/adr/0007-politica-de-fallback.md) | solução | Fallback técnico em todas; modelo fraco em F1, F2 e F3; F4 falha explicitamente, porque o mini troca nota fiscal por pedido |
| [0008](docs/adr/0008-resiliencia-timeouts-retries-e-orcamento-de-latencia.md) | software | Retry e fallback só no gateway (SDK com `max_retries=0`), timeout por destino e por capacidade dimensionados pelo orçamento de latência, sem cooldown |
| [0009](docs/adr/0009-estrutura-da-aplicacao.md) | software | Portas (`LanguageModel`, `TicketSource`), adaptador único `adapters.gateway`, features só sobre `ports`/`schemas`, `main` como composição, `502`/`503` por erro de domínio |
| [0010](docs/adr/0010-leitura-da-metrica.md) | software | Zona de dor como critério, com `schemas` como única exceção estável por natureza; leitura das três medições |
| [0011](docs/adr/0011-governanca-de-chaves-orcamentos-e-limites.md) | solução | Chaves virtuais declaradas em `gateway/keys.json`: app com orçamento e 300 req/min, mais chaves de demonstração de orçamento e de limite |
