# 0005. Pedir capacidades lógicas, uma por feature, e mapear para modelos físicos só no gateway

- Status: aceita
- Data: 2026-12-22
- Nível: solução

## Contexto

- **Trocar modelo era deploy**: na v1, os modelos físicos (`gpt-fake-large`, `claude-fake-large`) eram constantes em `config.py`. A troca da F1 para `gpt-fake-mini` só teve efeito depois de 13 s de rebuild e reinício do `app` (README, Dor 4).
- **As features têm necessidades diferentes**: F1 e F4 são curtas (~1,1 s no `large`); F2 gera texto longo (~16 s, 613 tokens); F3 processa lotes de 150 tickets (~10 s por lote). O modelo fraco serve para umas e não para outras (ADR 0007).
- **Os dois `large` são equivalentes, e os dois `mini` também**: mesma saída nas quatro tarefas ([mini-vs-large.md, resumo](../evidence/mini-vs-large.md#resumo)).

## Opções consideradas

1. **A aplicação escolhe o modelo físico** (v1).
   - Contras: troca exige deploy, e a aplicação conhece providers.
2. **Uma capacidade única para tudo** (ex.: `helpdesk-llm`).
   - Prós: configuração menor.
   - Contras: não dá para ter timeout, fallback e modelo fraco diferentes por feature, e a F4 não pode cair no mini.
3. **Uma capacidade lógica por feature, com até três destinos (primário, fallback técnico, fraco)**.
   - Prós: cada feature tem seu timeout, sua política de degradação e seu preço.
   - Contras: mais grupos no `config.yaml` (11 entradas para 4 capacidades).

## Decisão

Opção 3.

| Capacidade | Feature | Primário | Fallback técnico | Fraco |
|---|---|---|---|---|
| `ticket-classifier` | F1 | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | `openai/gpt-fake-mini` |
| `order-extractor` | F4 | `openai/gpt-fake-large` | `anthropic/claude-fake-large` | nenhum |
| `reply-writer` | F2 | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | `openai/gpt-fake-mini` |
| `topic-summarizer` | F3 | `anthropic/claude-fake-large` | `openai/gpt-fake-large` | `openai/gpt-fake-mini` |

- **Primários**: os mesmos providers da v1 (F1/F4 na OpenAI, F2/F3 na Anthropic), para manter as saídas fixadas pela suíte de caracterização.
- **Fallback técnico**: o `large` equivalente do outro provider (ADR 0001: a queda de um provider não derruba a capacidade).
- **Fraco**: o `gpt-fake-mini`, o mais barato (US$ 0,15 / 0,60 por 1M tokens, contra 0,80 / 4,00 do `claude-fake-mini`), com a mesma saída do outro mini. Ele só entra onde a ADR 0007 decidiu.
- **Um grupo por destino** no `model_list` (`<capacidade>`, `<capacidade>-fallback`, `<capacidade>-weak`), ligados por `router_settings.fallbacks`. Assim cada destino tem seu timeout e seu preço.
- **A chave da aplicação só enxerga os quatro nomes lógicos** (`gateway/keys.json`, campo `models`). Chamar `-fallback` ou `-weak` diretamente dá `403`; o router chega neles pelos fallbacks.
- **A aplicação conhece só o nome da capacidade**: a constante `CAPABILITY` de cada feature. Nenhum nome físico existe em `app/`.
- **Trocar o modelo físico** = mudar o destino no `gateway/config.yaml` e `docker compose restart gateway`.

## Consequências

- **Positivas**:
  - Trocar modelo, provider ou preço é configuração, sem rebuild nem restart do `app`.
  - A política de degradação é por feature.
  - A chave vazada da aplicação não dá acesso a outros grupos do gateway.
- **Custos**:
  - O nome da capacidade é contrato entre app e gateway: renomear exige mudar os dois.
  - Durante o restart do gateway (17 s na prova), as features respondem `503`.
  - O `config.yaml` cresce com cada capacidade nova (até três grupos).

## Evidência

- Troca de modelo com restart só do gateway e o `StartedAt` do `app` inalterado: [resilience.md, prova 1](../evidence/resilience.md#prova-1-troca-de-modelo-sem-reiniciar-a-aplicação); roteiro na seção "Troca de modelo" do README.
- Chave restrita aos nomes lógicos (`403` para os grupos internos, nenhuma chamada ao provider): [resilience.md, prova 3b](../evidence/resilience.md#prova-3-os-dois-large-em-500-minis-normais) e `tests/gateway/test_resilience.py::test_chave_da_app_nao_chama_os_grupos_internos`.
- `grep -rE "gpt-fake|claude-fake" app/` vazio.
