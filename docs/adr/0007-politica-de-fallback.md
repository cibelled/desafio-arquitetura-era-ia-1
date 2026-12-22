# 0007. Ter fallback técnico em toda capacidade e usar o modelo fraco só onde uma resposta pior é melhor que nenhuma

- Status: aceita
- Data: 2026-12-22
- Nível: solução

## Contexto

Na v1, um provider fora derrubava metade do helpdesk: com a Anthropic em `error_500`, F2 e F3 responderam `500` (README, Dor 3a). O requisito 5 pede:

- fallback técnico para um destino equivalente em outro provider, em toda capacidade;
- a decisão sobre o modelo fraco tomada feature por feature, porque ela é "de produto, não só de infra".

A evidência é a comparação direta no provider simulado das quatro tarefas nos quatro modelos ([mini-vs-large.md](../evidence/mini-vs-large.md)):

| Tarefa | `large` OpenAI × `large` Anthropic | `large` × `mini` |
|---|---|---|
| `classify` | idênticas | **idênticas** (TK-00002 `product_defect`/`medium`; TK-00395 `payment`/`high`) |
| `suggest` | idênticas byte a byte | **mini válido e mais curto**: 1.099 × 2.451 caracteres (275 × 613 tokens) |
| `topics` | idênticas | **idênticas** (mesmos temas, contagens e exemplos) |
| `extract` | idênticas | **mini errado**: troca a nota fiscal pelo pedido e zera `product` |

Em todas as tarefas, os dois `mini` dão a mesma saída entre si.

A pergunta de cada seção abaixo: **uma resposta pior é melhor que nenhuma, para quem consome esta feature?**

## Opções consideradas

Para cada feature:

1. Só fallback técnico; sem `large` nenhum, falha explícita.
2. Fallback técnico e, sem `large` nenhum, o modelo fraco.

O fallback técnico em si não está em discussão: os dois `large` dão a mesma saída, então ele não troca qualidade por disponibilidade. Ele vale para as quatro capacidades.

## Decisão

Comum às quatro capacidades (ADR 0008):

- **Fallback técnico**: o `large` do outro provider, com **1 tentativa**.
- **Primário**: até **2 tentativas** (1 retry só para `500`, `503` e `429`; timeout não repete).
- **Fraco**, quando existe: `openai/gpt-fake-mini`, com **1 tentativa**, chamado só depois de os dois `large` falharem.

### F1 Classificar ticket: com modelo fraco

- **Fallback técnico**: `ticket-classifier` (`openai/gpt-fake-large`, 2 tentativas) → `ticket-classifier-fallback` (`anthropic/claude-fake-large`, 1 tentativa).
- **Uma resposta pior é melhor que nenhuma?** Aqui ela nem é pior: `classify` deu saída **idêntica** nos quatro modelos, nos dois tickets testados. O mini é só mais rápido (~0,65 s contra ~1,4 s) e mais barato. O cliente na tela de abertura recebe a confirmação em vez de um erro.
- **Decisão**: modelo fraco `ticket-classifier-weak` (`gpt-fake-mini`, 1 tentativa). Sem nenhum `large`, a F1 responde `200` pelo mini.

### F2 Sugerir resposta: com modelo fraco

- **Fallback técnico**: `reply-writer` (`anthropic/claude-fake-large`, 2 tentativas) → `reply-writer-fallback` (`openai/gpt-fake-large`, 1 tentativa).
- **Uma resposta pior é melhor que nenhuma?** Sim. O mini dá um texto **válido e mais curto**: mesma abertura, os mesmos cinco passos, um parágrafo de reforço em vez de vinte, e o fechamento (1.099 contra 2.451 caracteres). O consumidor é um atendente que **revisa e edita** o texto antes de enviar. Um rascunho mais curto ainda adianta o trabalho dele, e nenhum texto adianta nada.
- **Decisão**: modelo fraco `reply-writer-weak` (`gpt-fake-mini`, 1 tentativa). Sem nenhum `large`, a F2 responde `200` em SSE pelo mini, com a sugestão curta (275 trechos, `event: end` em ~5,3 s).
- **Limite do fallback**: a troca de destino só acontece antes do primeiro trecho. Depois de começar a gerar, um erro vira `event: error`, nunca uma emenda de dois modelos (ADR 0006).

### F3 Relatório de temas: com modelo fraco

- **Fallback técnico**: `topic-summarizer` (`anthropic/claude-fake-large`, 2 tentativas) → `topic-summarizer-fallback` (`openai/gpt-fake-large`, 1 tentativa), **por lote**.
- **Uma resposta pior é melhor que nenhuma?** Aqui ela nem é pior: `topics` deu saída **idêntica** nos quatro modelos para o mesmo lote, e o mini é ~3× mais rápido (~1,4 s contra ~4,1 s no lote de 10 tickets). O painel recebe o relatório em vez de `failed`.
- **Decisão**: modelo fraco `topic-summarizer-weak` (`gpt-fake-mini`, 1 tentativa). Sem nenhum `large`, cada lote cai no mini e a tarefa chega a `done`, com o mesmo resultado, em 21,6 s.

### F4 Extrair dados do pedido: sem modelo fraco (falha explícita)

- **Fallback técnico**: `order-extractor` (`openai/gpt-fake-large`, 2 tentativas) → `order-extractor-fallback` (`anthropic/claude-fake-large`, 1 tentativa).
- **Uma resposta pior é melhor que nenhuma?** **Não.** O consumidor é uma automação de troca e devolução **sem revisão humana**, e o mini erra de um jeito que a validação não pega:
  - Com uma nota fiscal de 6 dígitos antes do pedido, o mini devolve **o número da nota fiscal como `order_number`**. No TK-00002, `#530720` em vez de `#605065`; no TK-00138, `#719371` em vez de `#650818`. O formato `#NNNNNN` é válido, então a validação da aplicação aceita.
  - O mini **zera `product`** mesmo quando o texto cita o produto (`mochila executiva` no TK-00138, `panela de pressão` no TK-00068).
  - **O caso não é raro**: 717 dos 5.000 tickets de `data/tickets.jsonl` (14%) têm mais de um número de 6 dígitos no texto. São todos os que citam nota fiscal.

  Uma resposta errada com formato válido gera uma troca do pedido errado, que custa frete, estoque e cliente. Um erro explícito para a automação, que pode tentar de novo ou encaminhar a um humano, é melhor.
- **Decisão**: **sem modelo fraco**. Sem nenhum `large`, a F4 responde `503 {"detail": "Serviço de IA indisponível no momento"}` e não chama nenhum mini.

## Consequências

- **Positivas**:
  - Com um provider inteiro fora, as quatro features respondem pelo outro.
  - Com os dois `large` fora, F1, F2 e F3 continuam no ar, e a F4 falha explicitamente, em ~2,4 s, em vez de alimentar uma troca errada.
- **Custos**:
  - Na F2 degradada, o atendente recebe um rascunho mais curto e precisa completá-lo.
  - Com os dois `large` fora, a automação da F4 para. Fica a cargo dela tentar de novo ou encaminhar ao atendimento humano.
  - A decisão depende da evidência no provider simulado. Com modelos reais, a comparação `large` × `mini` precisa ser refeita antes de manter o mini em F1, F2 e F3.

## Evidência

- Comparação `large` × `mini`: [mini-vs-large.md, resumo e conclusões](../evidence/mini-vs-large.md#conclusões-por-tarefa) e a saída de [extract do TK-00002](../evidence/mini-vs-large.md#extract--tk-00002).
- 717 de 5.000: `python -c "import json,re; t=[json.loads(l) for l in open('data/tickets.jsonl',encoding='utf-8')]; print(sum(len(re.findall(r'(?<!\d)\d{6}(?!\d)',x['text']))>1 for x in t))"`.
- Fallback técnico (2 tentativas no primário, sucesso no outro provider): [resilience.md, prova 2](../evidence/resilience.md#prova-2-primário-em-500-fallback-técnico-em-cada-capacidade) e `tests/gateway/test_resilience.py::test_primario_em_500_cai_no_fallback_tecnico`.
- Dois `large` fora (F1/F2/F3 pelo mini, F4 `503` sem chamada `extract` a mini): [resilience.md, prova 3](../evidence/resilience.md#prova-3-os-dois-large-em-500-minis-normais), [flows.md, F2](../evidence/flows.md#os-dois-large-em-500-mini), [flows.md, F3](../evidence/flows.md#os-dois-large-em-500-mini-1) e `tests/gateway/test_resilience.py::test_dois_large_fora_usa_o_mini_e_a_extracao_falha_explicitamente`.
- Tabela de fallback do README, conferida na Etapa 7 com os dois `large` em `error_500`.
