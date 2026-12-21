# Plano de refatoração: da v1-coupled à v2-decoupled

Objetivo: tirar de `app/` todo conhecimento sobre providers, modelos físicos e credenciais, sem mudar o comportamento externo (a suíte `tests/characterization/` passa sem alteração). A aplicação passa a pedir **capacidades lógicas** a um AI Gateway (LiteLLM Proxy), e quem decide o modelo físico é a configuração do gateway.

A métrica é a do requisito 3 (`metrics/measure.py`). Ela aponta onde olhar; cada mudança abaixo tem um motivo estrutural, e nenhuma existe só para mover um ponto no gráfico.

## 1. Ponto de partida

Medição da `v1-coupled` (`metrics/results/v1-coupled.csv`, gráfico em `metrics/results/v1-coupled.png`):

| Componente | Ca | Ce | I | A | D | Zona de dor? |
|---|---|---|---|---|---|---|
| classification | 1 | 3 | 0.75 | 0.0 | 0.25 | não |
| config | 6 | 0 | 0.0 | 0.0 | **1.0** | **sim** |
| extraction | 1 | 3 | 0.75 | 0.0 | 0.25 | não |
| llm | 4 | 1 | 0.2 | 0.0 | **0.8** | **sim** |
| main | 0 | 5 | 1.0 | 0.0 | 0.0 | não |
| report | 1 | 4 | 0.8 | 0.0 | 0.2 | não |
| schemas | 5 | 0 | 0.0 | 0.0 | **1.0** | **sim** |
| suggestion | 1 | 3 | 0.75 | 0.0 | 0.25 | não |
| tickets | 1 | 1 | 0.5 | 0.0 | 0.5 | não (fronteira: I = 0,5) |

Leitura:

- **config** (D = 1,0): é importado por seis componentes e não tem nenhuma abstração. Ele concentra exatamente o que é volátil: nomes de modelos físicos (`gpt-fake-large`, `claude-fake-large`), nomes das chaves dos providers, base URLs e parâmetros do relatório. Tudo isso muda com frequência, mas qualquer mudança atinge seis módulos e exige rebuild (dor 4 do diagnóstico). É a definição de zona de dor: concreto, muito usado e volátil.
- **llm** (D = 0,8): quatro features dependem dele, e ele é o próprio acoplamento ao provider. Instancia os SDKs `OpenAI` e `Anthropic` na importação, com as chaves e os padrões de timeout e retry (dores 3 e 4). Duas funções concretas por provider (`call_openai`, `call_anthropic`) obrigam cada feature a escolher o provider no código.
- **schemas** (D = 1,0): cinco componentes importam os tipos pydantic de entrada e saída, e não há abstração. A diferença para os outros dois é que ele não é volátil: os tipos são o contrato HTTP das quatro features, fixo no enunciado e fixado pela suíte de caracterização. Ele cai na zona pela fórmula sem ser um problema real (ver critério de pronto).
- As features ficam perto da Main Sequence (concretas e instáveis), mas pelo motivo errado: são instáveis porque dependem de `config` e `llm`, isto é, do provider.

## 2. Arquitetura-alvo

```
main.py  (ponto de composição: lê config, instancia adaptadores, injeta nas features, mapeia erros)
  ├── config.py               leitura do ambiente (GATEWAY_URL, GATEWAY_KEY, timeouts, arquivo de tickets)
  ├── adapters/gateway.py     ÚNICO componente que fala com o gateway (SDK openai)
  ├── tickets.py              implementação de TicketSource (arquivo jsonl)
  └── classification / suggestion / extraction / report
         └── dependem só de ports.py e schemas.py
```

- **`ports.py`**: as abstrações das quais as features dependem.
  - `LanguageModel(Protocol)`: `complete(capability: str, task: str, content: str) -> str`.
  - `TicketSource(Protocol)`: `in_period(start: date, end: date) -> list[dict]`.
  - Exceção de domínio `ModelOutputError(detail)`: o modelo respondeu, mas fora do contrato (ex.: categoria não permitida).
- **`adapters/gateway.py`**: `GatewayLanguageModel`, que implementa `LanguageModel` com o SDK `openai` (formato Chat Completions, que o LiteLLM expõe para todos os destinos).
  - Recebe no construtor URL, chave, timeout e `max_tokens`; não lê ambiente nem importa `config`.
  - Usa `max_retries=0`: retry e fallback são responsabilidade do gateway (Etapa 5). Retry em dois lugares multiplica as tentativas.
  - Timeout explícito, menor que os 30 s da borda e maior que a chamada mais longa da v1 (F2, ~16 s).
  - Nenhuma feature o importa.
- **Features**: `classification`, `suggestion`, `extraction` e `report` recebem um `LanguageModel` (e o `report`, um `TicketSource` e o tamanho do lote) por injeção. Cada uma conhece só o nome da sua capacidade lógica (`ticket-classifier`, `reply-writer`, `order-extractor`, `topic-summarizer`), que é o contrato estável com o gateway. Nenhum nome de modelo físico.
- **`tickets.py`**: `JsonlTicketSource(path)`, a implementação de `TicketSource`. O caminho do arquivo é injetado, não lido de `config`.
- **Adaptadores declaram a porta que implementam** (herdam explicitamente do `Protocol`). Motivo estrutural: a conformidade fica verificável no ponto de definição (type checker) e a relação adaptador → porta fica explícita no código, em vez de implícita por tipagem estrutural.
- **`main.py`**: ponto de composição. É o único que importa `config`, o adaptador do gateway e `tickets`, monta os objetos uma vez e os injeta nas rotas.
- **`llm.py`**: desaparece. Sua responsabilidade passa para o adaptador do gateway.
- **Mapeamento de erros**: hoje `classification.py:14` e `extraction.py:16` levantam `HTTPException(502, ...)` direto da feature, o que prende a regra de negócio ao FastAPI. Na v2, as features levantam `ModelOutputError(detail)` e um exception handler em `main.py` o converte para `502` com o **mesmo `detail`** (`"Classificação fora dos valores permitidos"`, `"Número de pedido em formato inválido"`). A validação `start > end` do relatório (`422`, `"A data inicial é posterior à data final"`) é regra de entrada da rota e fica com o mesmo status e `detail`. Erros do gateway (SDK) continuam sem tratamento, como na v1 (`500`). Tratá-los é escopo das Etapas 5 e 6.
- **Credenciais**: a aplicação conhece só `GATEWAY_URL` e `GATEWAY_KEY` (chave virtual do LiteLLM). As chaves dos providers vivem só no gateway.

## 3. Componentes-alvo

| Componente | Estratégia | Esperado depois |
|---|---|---|
| `llm` | **Inverter a dependência**: as features passam a depender de `ports.LanguageModel`; a implementação concreta vai para `adapters.gateway`. `llm` é removido. | Sai da medição. |
| `config` | **Reduzir Ca**: só `main` lê configuração; nomes físicos e chaves saem de `app/`. | Ca 6 → 1, Ce 0. A fórmula ainda o põe na zona de dor (D = 1). Ver item 4. |
| `ports` (novo) | **Aumentar A**: as abstrações de que as features dependem. | Ca ≈ 6 (4 features, 2 adaptadores), Ce 0, A = 2/3 ≈ 0,67 (2 Protocols + 1 exceção), D ≈ 0,33. |
| `adapters.gateway` (novo) | **Compor em vez de herdar**: encapsula o cliente `OpenAI` (composição), recebido configurado pelo construtor. | Ce 1 (ports), Ca 1 (main): I = 0,5, A = 0, D = 0,5. Fora da zona de dor (I não é < 0,5), mas na fronteira. |
| `classification`, `suggestion`, `extraction` | **Inverter a dependência**: trocam `config` + `llm` por `ports` + `schemas`. | Ce 2, Ca 1: I ≈ 0,67, D ≈ 0,33. |
| `report` | Idem, mais `TicketSource` e o tamanho do lote injetados. | Ce 2, Ca 1: I ≈ 0,67, D ≈ 0,33. |
| `tickets` | **Inverter a dependência**: deixa de ler `config`, recebe o caminho e implementa `ports.TicketSource`. | Ce 1 (ports), Ca 1 (main): I = 0,5, D = 0,5. |
| `schemas` | Nenhuma mudança: é o contrato HTTP. | Ca 5, Ce 0, D = 1. Candidato a estável por natureza. |
| `main` | Passa a ser o ponto de composição. | Ce sobe (≈ 9), Ca 0: I = 1, D = 0. |

## 4. Critério de pronto

A refatoração (tag `v2-decoupled`) está pronta quando **todos** valem:

1. **Métrica**: nenhum componente na zona de dor (A < 0,5, I < 0,5 e D ≥ 0,5), exceto os declarados **estáveis por natureza** no ADR da métrica, com justificativa. O adaptador do gateway e as quatro features **nunca** podem ser exceção.
   - Candidato previsto: `schemas` (tipos de valor do contrato HTTP, fixados pela suíte; só mudam se o contrato mudar).
   - `config` também cai na zona pela fórmula (concreto, Ce 0). A previsão é tratá-lo como estável por natureza depois de ter perdido os nomes físicos e as chaves, mas isso depende de como ele ficar depois do piloto.
2. **Dependências**: só `main` importa `adapters.gateway`; nenhuma feature importa `config`, `llm` ou qualquer SDK.
3. **Comportamento**: a suíte de caracterização passa sem nenhuma alteração (`git diff v1-coupled -- tests/characterization/` vazio).
4. **Gateway**: `grep -rE "gpt-fake|claude-fake" app/` e `grep -rE "FAKE_OPENAI_KEY|FAKE_ANTHROPIC_KEY|sk-fake-openai|sk-ant-fake" app/` vazios. `docker compose config` sem chaves de provider no serviço `app`, e `docker compose exec app env` sem elas.
5. Cada capacidade lógica aponta para um modelo `large`. O `mini` muda as saídas fixadas pela suíte (ver `docs/evidence/mini-vs-large.md`).

Estado intermediário combinado: enquanto `llm.py` existir (features ainda não migradas), o serviço `app` mantém o `env_file: .env` com as chaves dos providers. A remoção do `env_file` e a verificação do item 4 são critério de saída da migração completa, não do piloto.

## 5. Piloto

(preenchido depois do piloto)

## 6. Revisões do plano

(preenchido depois do piloto)

## 7. Handoff para o agente

(preenchido ao longo da refatoração)
