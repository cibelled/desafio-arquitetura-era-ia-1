# 0009. Estruturar a aplicação em portas, um adaptador único do gateway e o `main` como ponto de composição

- Status: aceita
- Data: 2026-12-22
- Nível: software

## Contexto

Na v1, as features importavam `config` (nomes físicos, chaves, URLs) e `llm` (os dois SDKs instanciados na importação). `config` tinha D = 1,0 e `llm`, D = 0,8, os dois na zona de dor. Cada feature escolhia o provider no código, e trocar modelo era deploy ([plano, seção 1](../refactoring-plan.md#1-ponto-de-partida)).

Erros também dependiam do framework: `classification` e `extraction` levantavam `HTTPException(502)` de dentro da feature.

## Opções consideradas

1. **Manter `llm` como fachada concreta, só trocando os SDKs pelo gateway**.
   - Contras: as features continuariam dependendo de um componente concreto e volátil (o cliente HTTP, timeouts, tradução de erros).
2. **Portas e adaptadores**: as features dependem de abstrações, e a implementação concreta fica num único componente montado pelo `main`.
3. **Um cliente do gateway por feature**.
   - Contras: SDK e tradução de erros repetidos em quatro lugares, e o critério "código que chama o gateway num único componente" seria violado.

## Decisão

Opção 2.

- **`ports`**: contratos de que as features dependem.
  - `LanguageModel(Protocol)`:
    - `complete(capability, task, content) -> str`;
    - `stream(capability, task, content) -> Generator[str, None, None]`, da Etapa 6. É `Generator`, e não `Iterator`, porque o contrato inclui `close()`: quem parar de consumir no meio fecha o stream e a geração para.
  - `TicketSource(Protocol)`: `in_period(start, end) -> list[dict]`.
  - Os dois erros do contrato:
    - `ModelOutputError(detail)`: o modelo respondeu fora do contrato da feature;
    - `ModelUnavailableError(detail)`: nenhuma resposta (destinos esgotados, tempo, limite ou orçamento).
- **`adapters.gateway`**: `GatewayLanguageModel(LanguageModel)`, o **único componente que chama o gateway**. Ele usa o SDK `openai`, `max_retries=0` e timeout por capacidade, e traduz qualquer falha do SDK em `ModelUnavailableError`. Recebe URL, chave e timeouts no construtor e não lê o ambiente. **Só o `main` o importa.**
- **`tickets`**: `JsonlTicketSource(TicketSource)`, com o caminho injetado.
- **Features** (`classification`, `suggestion`, `extraction`, `report`): recebem o `LanguageModel` por parâmetro e conhecem só o nome da sua capacidade lógica. **Dependem só de `ports` e `schemas`.** O `report` foi dividido na Etapa 6: guarda só o domínio (`split`, `summarize`, `merge`) e não sabe de threads.
- **`report_jobs`**: ciclo de vida das tarefas da F3 (pool, estados, cancelamento, watchdog), em memória. Depende de `report`, `ports` e `schemas`; só o `main` o importa.
- **`main`**: ponto de composição. É o único que lê o ambiente (`GATEWAY_URL`, `GATEWAY_KEY`), conhece as implementações, monta os objetos uma vez, define timeouts, lote e paralelismo, e traduz o contrato HTTP:

| Situação | Exceção | Status e corpo |
|---|---|---|
| Modelo respondeu fora do contrato (categoria não permitida, pedido fora de `#NNNNNN`) | `ModelOutputError` | `502 {"detail": "Classificação fora dos valores permitidos"}` / `{"detail": "Número de pedido em formato inválido"}`, os mesmos da v1 |
| Gateway não respondeu (destinos esgotados, timeout, `429` de limite ou orçamento, chave inválida, gateway fora) | `ModelUnavailableError` | `503 {"detail": ...}`, com o `detail` por causa ([resilience.md, seção 4](../evidence/resilience.md#4-erro-explícito-na-aplicação)) |
| F2: falha depois do primeiro trecho | `ModelUnavailableError` no stream | `event: error` no SSE (o `200` já foi enviado) |
| F3: período invertido | validação da rota | `422 {"detail": "A data inicial é posterior à data final"}` |

- **Revisões do plano que moldaram a estrutura** ([plano, seção 6](../refactoring-plan.md#6-revisões-do-plano)):
  - **R1**: `config.py` deixou de existir. Com um único consumidor ele virava indireção, e a configuração, que é volátil, mora no componente mais instável, o `main` (I = 1).
  - **R2**: as exceções de domínio ficam em `ports`, junto do contrato que as levanta, e cada exceção nova precisa se justificar. Um `errors.py` separado cairia na zona de dor.
  - **R3**: o `app` recebe por `environment` só as variáveis de que precisa. O `env_file` vazava a master key do gateway e a senha do banco.
  - **R4**: a extração reaproveita `ModelOutputError` com o `detail` da v1, e o `422` do relatório subiu para a rota, sem exceção nova.
  - **R5**: `ModelUnavailableError`, a segunda e última exceção do contrato. Uma terceira poria `ports` na zona de dor.
- **Adaptadores declaram a porta que implementam** (herança explícita do `Protocol`). A conformidade fica verificável no ponto de definição.

## Consequências

- **Positivas**:
  - Features testáveis com um `LanguageModel` falso.
  - Trocar o gateway ou o SDK muda um componente só.
  - Nenhuma feature conhece provider, modelo físico, SDK ou FastAPI (exceto os tipos pydantic de `schemas`).
- **Custos**:
  - O `main` concentra muita coisa (Ce 9): composição, rotas, formato SSE e mapeamento de erros. Isso é aceitável enquanto ele for o único ponto volátil, mas é onde o crescimento vai doer primeiro.
  - `ports` está no limite da zona de dor (A = 0,5): o próximo erro de contrato precisa reaproveitar uma das duas exceções.

## Evidência

- Imports: `grep -rn "adapters" app/helpdesk` só encontra `app/helpdesk/main.py`; `grep -rn "import openai\|from openai" app/helpdesk` só encontra `adapters/gateway.py`.
- Métrica da `main`: `metrics/results/main.csv` (ADR 0010).
- Corpos de erro iguais aos da v1: [plano, seção 7](../refactoring-plan.md#7-migração-completa-v2-decoupled) (comparação ASGI) e `tests/characterization/`.
- `503` explícito: [resilience.md, provas 3 e 6](../evidence/resilience.md#prova-6-os-dois-providers-inteiros-em-500) e `tests/gateway/test_resilience.py::test_dois_providers_fora_dao_erro_explicito_rapido`.
