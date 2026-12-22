# 0010. Ler a métrica como sinal, com `schemas` como única exceção estável por natureza

- Status: aceita
- Data: 2026-12-22
- Nível: software

## Contexto

A métrica do requisito 3 (`metrics/measure.py`) foi o juiz estrutural da refatoração. A régua é fixa:

- componente = cada módulo `.py` de `app/helpdesk/`, inclusive subpastas, identificado com pontos (`adapters.gateway`), exceto `__init__.py`;
- dependência = import que resolve para outro componente;
- Ca = quantos componentes importam este; Ce = quantos este importa;
- I = Ce / (Ca + Ce); A = classes que herdam de `Protocol`/`ABC` ÷ total de classes; D = |A + I − 1|;
- duas casas decimais.

**Zona de dor**: A < 0,5, I < 0,5 e D ≥ 0,5. Os testes da régua estão em `metrics/tests/`.

Três medições versionadas em `metrics/results/` (Ca / Ce / I / A / D):

| Componente | v1-coupled | v2-decoupled | main |
|---|---|---|---|
| adapters.gateway | — | 1 / 1 / 0.5 / 0.0 / 0.5 | 1 / 1 / 0.5 / 0.0 / 0.5 |
| classification | 1 / 3 / 0.75 / 0.0 / 0.25 | 1 / 2 / 0.67 / 0.0 / 0.33 | 1 / 2 / 0.67 / 0.0 / 0.33 |
| config | 6 / 0 / 0.0 / 0.0 / **1.0** | removido | — |
| extraction | 1 / 3 / 0.75 / 0.0 / 0.25 | 1 / 2 / 0.67 / 0.0 / 0.33 | 1 / 2 / 0.67 / 0.0 / 0.33 |
| llm | 4 / 1 / 0.2 / 0.0 / **0.8** | removido | — |
| main | 0 / 5 / 1.0 / 0.0 / 0.0 | 0 / 8 / 1.0 / 0.0 / 0.0 | 0 / 9 / 1.0 / 0.0 / 0.0 |
| ports | — | 7 / 0 / 0.0 / 0.67 / 0.33 | 8 / 0 / 0.0 / 0.5 / 0.5 |
| report | 1 / 4 / 0.8 / 0.0 / 0.2 | 1 / 2 / 0.67 / 0.0 / 0.33 | 2 / 2 / 0.5 / 0.0 / 0.5 |
| report_jobs | — | — | 1 / 3 / 0.75 / 0.0 / 0.25 |
| schemas | 5 / 0 / 0.0 / 0.0 / **1.0** | 5 / 0 / 0.0 / 0.0 / **1.0** | 6 / 0 / 0.0 / 0.0 / **1.0** |
| suggestion | 1 / 3 / 0.75 / 0.0 / 0.25 | 1 / 2 / 0.67 / 0.0 / 0.33 | 1 / 2 / 0.67 / 0.0 / 0.33 |
| tickets | 1 / 1 / 0.5 / 0.0 / 0.5 | 1 / 1 / 0.5 / 0.0 / 0.5 | 1 / 1 / 0.5 / 0.0 / 0.5 |

Em negrito, quem está na zona de dor: na v1, `config`, `llm` e `schemas`; na v2 e na `main`, só `schemas`.

## Opções consideradas

1. **Otimizar o D de cada componente**: perseguir a Main Sequence número a número.
   - Contras: leva a desenhar código para a fórmula (Protocols sem uso para subir o A, imports artificiais para mudar o I).
2. **Usar a zona de dor como critério e ler cada número pelo motivo estrutural**, com uma lista curta e justificada de exceções estáveis por natureza.

## Decisão

Opção 2. O critério de pronto é: **nenhum componente na zona de dor, exceto os declarados estáveis por natureza**. O adaptador do gateway e as features nunca podem ser exceção.

**Exceção declarada: `schemas`** (Ca 6, Ce 0, A 0, D 1,0).

- São os tipos pydantic de entrada e saída do contrato HTTP das quatro features, fixo no enunciado e fixado pela suíte de caracterização. Ele é concreto e muito usado justamente por ser um contrato.
- Só muda se o contrato externo mudar, o que exige mudar a suíte também. Na `main`, mudou uma vez, de forma deliberada: a F2 em SSE removeu `ReplySuggestion`.
- Transformá-lo em Protocols para subir o A seria desenhar código para a fórmula.

**`config` não foi declarado** (R1 do plano): era o que mais mudava. Ele foi dissolvido no `main`.

**Leitura das três medições**:

- **v1 → v2: `config` e `llm` saíram da zona por deixarem de existir.**
  - `llm` virou `adapters.gateway` (inversão de dependência); `config` se dissolveu no `main`.
  - Os nomes físicos e as chaves dos providers foram para `gateway/config.yaml` e o serviço `gateway`. Esse era o problema real por trás dos dois D altos (Dor 4).
- **Features de D 0,25 para 0,33, e isso é melhora estrutural.**
  - Elas perderam dependências concretas e voláteis (`config`, `llm`) e passaram a depender só de `ports` (abstrato) e `schemas` (contrato). Ce caiu de 3 para 2 (o `report`, de 4 para 2), e com Ca 1 o I caiu de 0,75 para 0,67.
  - A fórmula lê isso como afastamento da Main Sequence, mas o motivo é bom: menos dependência de coisas que mudam.
  - Para uma feature, o critério útil é "fora da zona e dependendo só de abstrações e do contrato", não "D menor".
- **`adapters.gateway`** (I 0,5, D 0,5, na fronteira):
  - Ca 1 é só o `main`, como deve ser para um adaptador. Ce 1 é a porta que ele declara implementar.
  - Sem a herança explícita do `Protocol` (decidida antes do piloto, por legibilidade), ele teria Ce 0 e cairia na zona. Fica registrado o quanto essa decisão pesa no número.
  - É o **único componente que chama o gateway**, e nenhuma feature o importa.
- **`ports`** (v2: A 0,67; `main`: A 0,5): o componente mais estável (Ca 8, I 0) e o único abstrato, onde a Main Sequence pede.
  - O A caiu para 0,5 com a segunda exceção do contrato (`ModelUnavailableError`, R5). O método `stream` não muda o número: A conta classes, não métodos.
  - Está na fronteira: uma terceira exceção o poria na zona.
- **`report_jobs`** (I 0,75, D 0,25): o componente novo que mais vai mudar (paralelismo, prazos, um dia fila ou persistência). Nasce instável e concreto, onde componentes voláteis devem estar. Não é, nem precisa ser, exceção.
- **`report`** (`main`: I 0,5, na fronteira): ganhou um dependente (`report_jobs`) quando a orquestração saiu dele. É a separação domínio × orquestração aparecendo no número.
- **`tickets`** (I 0,5): adaptador de `TicketSource`, mesmo caso do `adapters.gateway`: Ca 1 (`main`), Ce 1 (a porta).
- **`main`** (I 1, D 0): ponto de composição. Ce cresceu de 5 para 9 porque conhece todas as implementações. É o lugar certo para o que é volátil.

## Consequências

- **Positivas**:
  - A métrica apontou o que era problema (`config`, `llm`) e confirmou a direção.
  - Toda previsão do plano foi comparada com a medição, e a divergência do piloto virou a revisão R1.
  - A lista de exceções tem um item, justificado.
- **Custos**:
  - Três componentes ficam exatamente na fronteira (`adapters.gateway`, `tickets` e `report` em I = 0,5; `ports` em A = 0,5), e qualquer mudança neles precisa ser medida de novo.
  - A leitura exige julgamento: a métrica sozinha diria que as features pioraram.

## Evidência

- `metrics/results/v1-coupled.csv`, `v2-decoupled.csv` e `main.csv`, com os `.png` (gráfico A × I).
- Reproduzir: `python metrics/measure.py app/helpdesk --name main`. Para uma tag, use `git worktree` (seção "Como rodar" do README). `pytest metrics/tests -q` cobre a régua.
- Leituras detalhadas: [plano, medição v1 → v2](../refactoring-plan.md#medição-v1--v2) e [medição v2 → main](../refactoring-plan.md#medição-v2--main).
