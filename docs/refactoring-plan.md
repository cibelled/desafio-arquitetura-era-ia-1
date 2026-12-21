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

### Gateway (no ar desde o piloto)

- **Imagem**: `ghcr.io/berriai/litellm:v1.102.1`, a testada no `provider-fake/README.md`. Configuração versionada em `gateway/config.yaml` (montada em `/gateway`), com uma capacidade lógica por feature: `ticket-classifier` (F1) e `order-extractor` (F4) → `openai/gpt-fake-large`; `reply-writer` (F2) e `topic-summarizer` (F3) → `anthropic/claude-fake-large`. As chaves dos providers chegam só ao serviço `gateway` (`os.environ/FAKE_*_KEY`). Fallback, retries, orçamento e limites ficam para a Etapa 5.
- **Chaves virtuais exigem banco**: `DATABASE_URL` (Postgres no serviço `db`, `postgres:16-alpine` com healthcheck `pg_isready`) e `LITELLM_MASTER_KEY` em `general_settings`. Senha do banco e master key ficam no `.env.example`.
- **Migrações sem internet**: confirmei na própria imagem, já que a ferramenta context7 não estava disponível nesta sessão. A v1.102.1 traz `PRISMA_OFFLINE_MODE=true` e o Prisma CLI em `PRISMA_CLI_PATH=/opt/prisma/binaries/...`. Na subida, o pacote `litellm_proxy_extras` usa esse CLI e roda `prisma migrate deploy` com as 171 migrações empacotadas. Não precisei de alternativa (imagem `litellm-database` ou migração manual).
  - Prova: subi `db` + `gateway` numa rede Docker `internal: true`, com `https://pypi.org` inacessível de dentro do container. As migrações rodaram, a chave foi criada e uma chamada a `ticket-classifier` respondeu.
  - Custo observado: a subida a frio sem internet levou **263 s**, contra ~48 s com internet. Ficaram ~3,4 min antes de "Prisma CLI toolchain ready", compatível com esperas de timeout de rede; a causa não foi confirmada. `LITELLM_LOCAL_MODEL_COST_MAP=True` evita buscar a tabela de preços na internet.
- **Chave da aplicação sem passo manual**: o entrypoint do serviço `gateway` é `gateway/bootstrap.py` (só stdlib, roda com o Python da imagem).
  - Ele sobe o `litellm` como processo filho e espera `/health/readiness` com `db: connected`.
  - Se `/key/info` encontra `HELPDESK_APP_KEY`, reaplica a lista de capacidades com `/key/update`; se não, cria com `/key/generate`, `key_alias: helpdesk-app` e `models` restrito às 4 capacidades.
  - Só então grava `/tmp/helpdesk-key-ready`, que o healthcheck exige. O `app` depende do gateway saudável. Sinais são repassados ao filho.
  - Idempotência: reiniciar o gateway loga "chave da aplicação atualizada" e o banco continua com uma única linha `helpdesk-app`.
  - Restrições observadas: com a chave da app, um modelo fora da lista dá `403` e uma chave inválida dá `401`. O LiteLLM exige chave virtual com pelo menos 16 caracteres, por isso `sk-helpdesk-app-0001`.
- **Sem serviço extra de bootstrap**: o bootstrap roda dentro do container do gateway, então o único serviço além de `app` e `gateway` é o `db`, que terá ADR próprio.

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

Estado intermediário combinado: enquanto `llm.py` existir (features ainda não migradas), o serviço `app` ainda recebe as chaves dos providers. A remoção delas e a verificação do item 4 são critério de saída da migração completa, não do piloto. (Ver revisão R3: o `env_file` previsto aqui foi trocado por duas variáveis explícitas.)

## 5. Piloto

**Componente escolhido**: `classification` (F1). É a feature mais simples (saída curta, de valores fixos), tem uma regra de erro (`502` para categoria ou prioridade fora dos valores permitidos) e exercita o caminho inteiro: porta, adaptador, composição e mapeamento de erro.

**O que foi feito**:

- `ports.py` com o mínimo para o piloto: `LanguageModel(Protocol)` e `ModelOutputError`. `TicketSource` fica para quando o `report` migrar.
- `adapters/gateway.py` com `GatewayLanguageModel(LanguageModel)`: SDK `openai`, `max_retries=0`, `timeout=25 s`, `max_tokens=2000` (o mesmo `MAX_OUTPUT_TOKENS` que a v1 mandava à Anthropic). URL, chave e timeouts são recebidos no construtor.
- `classification.py` recebe o `LanguageModel` por parâmetro, pede a capacidade `ticket-classifier` e levanta `ModelOutputError`. Não importa mais `config`, `llm` nem `fastapi`.
- `main.py` monta o adaptador a partir de `config` e converte `ModelOutputError` em `502 {"detail": ...}`.
- `config.py` ganhou `GATEWAY_URL`, `GATEWAY_KEY` e `GATEWAY_TIMEOUT_S`, e perdeu `CLASSIFICATION_MODEL`.
- F2, F3 e F4 continuam pelo `llm.py`, direto no provider (estado intermediário, sem tag).

**Verificação**:

- Suíte de caracterização: **16 passed**, sem alteração (`git diff v1-coupled -- tests/characterization/` vazio).
- F1 pelo gateway: `POST /tickets/classification` respondeu `200` em 1,8 s.
  - `/admin/calls` registrou `openai gpt-fake-large classify 200` (o mesmo modelo físico da v1).
  - O spend log do LiteLLM confirma o caminho: `model_group: ticket-classifier`, `key_alias: helpdesk-app`, `model: openai/gpt-fake-large`. O `/admin/calls` sozinho não distingue chamada direta de chamada via gateway, porque o modelo físico é o mesmo.
- Erro `502` idêntico: com um modelo falso que devolve `{"category": "spam", ...}`, chamado direto no ASGI nas duas imagens, a v1 e o piloto respondem `502 application/json {"detail":"Classificação fora dos valores permitidos"}`.

**Medição antes e depois** (`python metrics/measure.py app/helpdesk --name pilot`; resultado não versionado):

| Componente | Antes (= v1) Ca/Ce/I/A/D | Depois do piloto Ca/Ce/I/A/D | Zona de dor? |
|---|---|---|---|
| adapters.gateway | — | 1 / 1 / 0.5 / 0.0 / 0.5 | não (fronteira: I = 0,5) |
| classification | 1 / 3 / 0.75 / 0.0 / 0.25 | 1 / 2 / 0.67 / 0.0 / **0.33** | não |
| config | 6 / 0 / 0.0 / 0.0 / 1.0 | **6** / 0 / 0.0 / 0.0 / 1.0 | sim |
| extraction | 1 / 3 / 0.75 / 0.0 / 0.25 | igual | não |
| llm | 4 / 1 / 0.2 / 0.0 / 0.8 | 3 / 1 / 0.25 / 0.0 / 0.75 | sim |
| main | 0 / 5 / 1.0 / 0.0 / 0.0 | 0 / 8 / 1.0 / 0.0 / 0.0 | não |
| ports | — | 3 / 0 / 0.0 / **0.5** / 0.5 | não (fronteira: A = 0,5) |
| report | 1 / 4 / 0.8 / 0.0 / 0.2 | igual | não |
| schemas | 5 / 0 / 0.0 / 0.0 / 1.0 | igual | sim |
| suggestion | 1 / 3 / 0.75 / 0.0 / 0.25 | igual | não |
| tickets | 1 / 1 / 0.5 / 0.0 / 0.5 | igual | não (fronteira) |

**Leitura**:

- **Melhorou**: `classification` deixou de depender de `config` e `llm` (Ce 3 → 2, agora só `ports` e `schemas`). `llm` perdeu um dependente (Ca 4 → 3, D 0,8 → 0,75). `ports` nasceu com Ca 3, Ce 0 e A 0,5, e o adaptador nasceu fora da zona.
- **Piorou (pela fórmula)**: o D da `classification` subiu de 0,25 para 0,33. Com menos dependências de saída, I caiu e o ponto se afastou da Main Sequence, embora a estrutura esteja claramente melhor. Para as features, o critério útil é "fora da zona de dor e só dependendo de abstrações", não "D menor".
- **Surpresa 1, `config` não se mexeu (Ca 6)**: a `classification` saiu, mas o `main` entrou, porque agora monta o adaptador com os dados de `config`. Além disso, `config` passou a misturar dois mundos: os parâmetros do gateway (lidos só pelo `main`) e os do provider direto (lidos pelo `llm` e pelas features não migradas). O Ca só cai quando a última feature sair. Mesmo assim, o destino previsto (Ca 1, só o `main`) continua com D = 1.
- **Surpresa 2, `ports` está no limite**: uma única exceção de domínio já leva A a 0,5 (1 Protocol, 1 classe concreta), exatamente na fronteira da zona (A < 0,5 é zona). A previsão de A ≈ 0,67 dependia de `TicketSource` entrar e de nenhuma outra exceção ser criada.
- **Adaptador também no limite**: `adapters.gateway` ficou com I = 0,5 porque importa `ports` (herança explícita do Protocol, decidida na seção 2 antes do piloto) e só o `main` o importa. Sem a declaração explícita, Ce seria 0 e ele cairia na zona (I = 0, D = 1). A decisão foi tomada por motivo estrutural e registrada antes da medição (commit `4d6962f`), mas o piloto mostrou o quanto ela pesa no número.
- **`schemas`**: sem mudança, como previsto (Ca 5, D 1).

## 6. Revisões do plano

**R1. Onde a configuração é lida: `config.py` deixa de existir no fim da migração e a leitura do ambiente vai para o `main`.**

- Plano original: `config` continuaria como módulo lido só pelo `main` (Ca 6 → 1), e talvez fosse declarado estável por natureza.
- O piloto mostrou duas coisas:
  1. Migrar features não reduz o Ca de `config` enquanto `llm` existir, e o `main` vira mais um dependente.
  2. O estado final previsto (Ca 1, Ce 0, A 0) cai na zona de dor com D = 1.
- Declará-lo estável por natureza seria desonesto: `config` é justamente o que mais muda (URL, timeouts, tamanho do lote). O motivo de ele ser um módulo separado era ser compartilhado por seis componentes; com um único consumidor, ele vira uma indireção.
- A configuração é volátil e deve morar no componente mais instável, o ponto de composição (`main`, I = 1): é a direção que o princípio de dependências estáveis pede. Por isso, quando `llm.py` sair, a leitura de ambiente passa para o `main` e `config.py` é removido.
- Isso não é um import a menos para mover um ponto: é tirar um módulo cujo papel (constantes compartilhadas) deixou de existir. `TICKETS_PER_CALL`, o caminho do arquivo de tickets, `MAX_OUTPUT_TOKENS` e o timeout continuam injetados nos objetos pelo `main`.

**R2. Exceções de domínio ficam em `ports`, e o A de `ports` passa a ser acompanhado como critério.**

- Plano original: `ports` com 2 Protocols e 1 exceção, A ≈ 0,67.
- O piloto mostrou que cada exceção conta como classe concreta: com só `LanguageModel` e `ModelOutputError`, A = 0,5, na fronteira. As Etapas 5 e 6 provavelmente vão pedir um erro explícito para indisponibilidade do gateway; com `TicketSource` e duas exceções, A = 2/4 = 0,5, e uma terceira exceção poria `ports` na zona.
- Alternativa avaliada: um módulo `errors.py` separado. Seria concreto, com Ca alto (features e `main`) e I = 0, ou seja, D = 1 na zona, e precisaria entrar na lista de estáveis por natureza. Pior: separaria coisas que mudam juntas, porque a exceção que a feature levanta faz parte do mesmo contrato do `LanguageModel`.
- Decisão: `ports` continua um módulo só (contratos e erros do contrato), e cada nova exceção precisa justificar sua existência. Nada de criar uma exceção por caso de erro quando uma com `detail` resolve. Se uma nova abstração entrar por motivo próprio, ótimo; se A cair abaixo de 0,5, a solução é rever as exceções, não inventar Protocols.

**R3. Estado intermediário sem `env_file` no `app`.**

- Plano original (seção 4): manter o `env_file: .env` no `app` até o fim da migração.
- Com o gateway, o `.env` passou a conter `LITELLM_MASTER_KEY` e `POSTGRES_PASSWORD`. O `docker compose config` mostrou que o `env_file` levava a chave mestra do gateway e a senha do banco para dentro do `app`, que é pior que a v1.
- Revisado: o `app` recebe por `environment` só `GATEWAY_URL`, `GATEWAY_KEY` e, temporariamente, `FAKE_OPENAI_KEY` e `FAKE_ANTHROPIC_KEY` (o que o `llm.py` ainda usa). As duas últimas saem junto com o `llm.py`.

**Lista de estáveis por natureza (revisada)**: só `schemas`. `config` sai da lista de candidatos (R1); `ports` não deve precisar (R2); adaptador e features não podem.

**Números esperados ao fim da migração (revisados)**:

- Previsão de grafo, ainda não medida: `ports` com Ca 7 (4 features, 2 adaptadores, `main`), A 0,67 com `TicketSource`.
- `adapters.gateway` e `tickets` com Ce 1 e Ca 1 (I = 0,5).
- Features com Ce 2 e Ca 1 (I = 0,67).
- `schemas` em D 1, declarado.
- `main` com I = 1. `config` e `llm` não existem.

## 7. Handoff para o agente

**Agente**: Claude Code (Claude Opus), operando no repositório com acesso a shell, Docker e git. Rascunho; será completado na refatoração em escala (Etapa 4).

**O que o agente recebeu nesta etapa** (resumo do prompt):

- Escrever este plano antes de codar, com arquitetura-alvo (ports, um único adaptador do gateway com `max_retries=0` e timeout explícito, features com injeção, `main` como composição), componentes-alvo com estratégia e número esperado, e critério de pronto pela métrica.
- Subir o LiteLLM v1.102.1 com Postgres, capacidades lógicas por feature apontando para os modelos `large` da v1, chaves dos providers só no gateway e chave virtual da app criada sem passo manual por um bootstrap idempotente no entrypoint do gateway.
- Piloto em `classification`, medindo antes e depois, e uma revisão honesta do plano.
- Restrições: não tocar na tag `v1-coupled` nem em `tests/characterization/`; não desenhar código em função da fórmula.

**Como testes e métrica foram usados como juízes**:

- Suíte de caracterização pela borda, rodada contra a aplicação no compose depois de cada mudança em `app/`. Critério de aceite: 16 de 16, sem alteração na suíte.
- `metrics/measure.py` antes do piloto (confirmando que o estado de partida é a v1) e depois. Os números do piloto foram comparados com a previsão escrita na seção 3; onde divergiram ou ficaram na fronteira, viraram as revisões R1 e R2.
- Verificações pontuais além da suíte: `/admin/calls` e spend logs do gateway para o caminho da F1, a resposta `502` comparada com a da v1 no ASGI e `docker compose config` / `exec app env` para as credenciais.

**O que o agente produziu e foi rejeitado, e por quê**:

| Produção | Rejeitada por | Correção |
|---|---|---|
| Chave virtual `sk-helpdesk-app` | O próprio gateway: `/key/generate` respondeu `400` ("LiteLLM Virtual Key must be at least 16 characters long") e o bootstrap derrubou o gateway, que nunca ficou saudável | `sk-helpdesk-app-0001` |
| Espera de 300 s no bootstrap e no `start_period` | Subida a frio: o gateway não ficou pronto em 300 s na primeira execução e a sem internet levou 263 s | 660 s, alinhado aos 600 s que o próprio LiteLLM dá ao Prisma |
| `env_file: .env` mantido no `app` no estado intermediário | Inspeção de `docker compose config`: vazava a master key e a senha do banco | Duas variáveis explícitas (R3) |
| Verificação do `502` com `fastapi.testclient` | Não rodou: a imagem do `app` não tem `httpx` (o openai 3.19 não depende dele) | Chamada direta ao ASGI, na v1 e no piloto |

Nada foi rejeitado pela métrica nesta etapa: os números do piloto bateram com o que o grafo de imports previa. O que a métrica fez foi mostrar onde a previsão era frágil (fronteiras de `ports` e do adaptador) e onde o plano estava errado (`config`).
