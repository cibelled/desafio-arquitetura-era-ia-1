# Evidência: modelos `large` × `mini` no provider simulado

Chamadas diretas ao `provider-fake` (`localhost:8090`), sem passar pela aplicação, nas quatro tarefas e nos quatro modelos (`gpt-fake-large`, `gpt-fake-mini`, `claude-fake-large`, `claude-fake-mini`). Os textos são tickets reais de `data/tickets.jsonl`. Esta é a evidência que sustenta a decisão de fallback com modelo fraco (ADR de fallback).

Como foi executado: Git Bash, `POST /admin/reset` antes, 32 chamadas sem streaming. O corpo vai por stdin (`--data-binary @-` com heredoc) porque o `curl` do Git for Windows corrompe argumentos com acento passados na linha de comando (o provider recebia JSON inválido e respondia `model_not_found` para o modelo `None`). Cada saída abaixo é o conteúdo da mensagem (`choices[0].message.content` no formato OpenAI, `content[0].text` no formato Messages), com o `usage` e o tempo total medido no cliente.

## Resumo

| Tarefa | Casos | large OpenAI × large Anthropic | large × mini | Tempo large / mini |
|---|---|---|---|---|
| `classify` | TK-00002, TK-00395 | idênticas | **idênticas** | ~1,4 s / ~0,65 s |
| `suggest` | TK-00002 | idênticas (byte a byte) | **diferentes: mini é bem mais curta** (1.099 × 2.451 caracteres; 275 × 613 tokens de saída) | ~16,4 s / ~2,4 s |
| `topics` | lote TK-00001..TK-00010 | idênticas | **idênticas** | ~4,1 s / ~1,4 s |
| `extract` | TK-00002, TK-00138, TK-00068, TK-00001 | idênticas | **diferentes e erradas no mini** | ~1,4 s / ~0,65 s |

Em todas as tarefas os dois `mini` (OpenAI e Anthropic) também dão a mesma saída entre si.

## Conclusões por tarefa

- **classify**: saída idêntica nos quatro modelos (`product_defect`/`medium` para TK-00002; `payment`/`high` para TK-00395). O `mini` só é mais rápido e mais barato. Não há perda de qualidade observável.
- **suggest**: os dois `large` são idênticos. O `mini` começa com o mesmo texto, mas é uma resposta muito mais curta: mesma abertura, os mesmos cinco passos, só um parágrafo de reforço em vez de vinte, e o fechamento. É uma sugestão pior (menos completa), mas é um texto válido e utilizável, que o atendente revisa antes de enviar.
- **topics**: saída idêntica nos quatro modelos para o mesmo lote (mesmos temas, contagens e exemplos). O `mini` é ~3× mais rápido.
- **extract**: é onde o `mini` erra de forma concreta.
  - Com nota fiscal de 6 dígitos antes do pedido, o `mini` devolve **o número da nota fiscal como `order_number`**: TK-00002 → `#530720` (o certo é `#605065`); TK-00138 → `#719371` (o certo é `#650818`). O formato `#NNNNNN` é válido, então a validação de formato da aplicação não pega o erro.
  - O `mini` **nunca identifica o produto**: `product` vem `null` mesmo quando o texto cita `mochila executiva` (TK-00138) ou `panela de pressão` (TK-00068).
  - Sem nota fiscal (TK-00068), o `order_number` do `mini` acerta; sem pedido (TK-00001), os quatro devolvem `null`/`null`.
  - Como a F4 alimenta uma automação de troca sem revisão humana, uma resposta do `mini` gera troca do pedido errado. Uma resposta errada com formato válido é pior que nenhuma resposta.

## Comandos e saídas

### classify — TK-00002

#### gpt-fake-large

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-large", "messages": [{"role": "user", "content": "TASK: classify\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=42 completion_tokens=13; 52 caracteres; 1.40 s):

```text
{"category": "product_defect", "priority": "medium"}
```

#### gpt-fake-mini

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-mini", "messages": [{"role": "user", "content": "TASK: classify\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=42 completion_tokens=13; 52 caracteres; 0.70 s):

```text
{"category": "product_defect", "priority": "medium"}
```

#### claude-fake-large

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-large", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: classify\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=42 output_tokens=13; 52 caracteres; 1.41 s):

```text
{"category": "product_defect", "priority": "medium"}
```

#### claude-fake-mini

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-mini", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: classify\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=42 output_tokens=13; 52 caracteres; 0.65 s):

```text
{"category": "product_defect", "priority": "medium"}
```

### classify — TK-00395

#### gpt-fake-large

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-large", "messages": [{"role": "user", "content": "TASK: classify\nTenho aqui a nota fiscal 612089. Apareceu cobrança duplicada na fatura referente a o fone de ouvido bluetooth. Referente ao pedido nº 965568. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=47 completion_tokens=11; 43 caracteres; 1.40 s):

```text
{"category": "payment", "priority": "high"}
```

#### gpt-fake-mini

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-mini", "messages": [{"role": "user", "content": "TASK: classify\nTenho aqui a nota fiscal 612089. Apareceu cobrança duplicada na fatura referente a o fone de ouvido bluetooth. Referente ao pedido nº 965568. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=47 completion_tokens=11; 43 caracteres; 0.67 s):

```text
{"category": "payment", "priority": "high"}
```

#### claude-fake-large

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-large", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: classify\nTenho aqui a nota fiscal 612089. Apareceu cobrança duplicada na fatura referente a o fone de ouvido bluetooth. Referente ao pedido nº 965568. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=47 output_tokens=11; 43 caracteres; 1.35 s):

```text
{"category": "payment", "priority": "high"}
```

#### claude-fake-mini

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-mini", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: classify\nTenho aqui a nota fiscal 612089. Apareceu cobrança duplicada na fatura referente a o fone de ouvido bluetooth. Referente ao pedido nº 965568. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=47 output_tokens=11; 43 caracteres; 0.62 s):

```text
{"category": "payment", "priority": "high"}
```

### suggest — TK-00002

#### gpt-fake-large

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-large", "messages": [{"role": "user", "content": "TASK: suggest\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=42 completion_tokens=613; 2451 caracteres; 16.39 s):

```text
Olá! Lamento muito que o produto tenha apresentado problema.

Confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

A coleta do produto é agendada por nossa conta, sem custo para você.

Enquanto isso, evite novas tentativas de uso para não agravar o problema.

Para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Fico à disposição para qualquer outra dúvida. Um abraço, equipe de atendimento.
```

#### gpt-fake-mini

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-mini", "messages": [{"role": "user", "content": "TASK: suggest\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=42 completion_tokens=275; 1099 caracteres; 2.42 s):

```text
Olá! Lamento muito que o produto tenha apresentado problema.

Confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

A coleta do produto é agendada por nossa conta, sem custo para você.

Enquanto isso, evite novas tentativas de uso para não agravar o problema.

Para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Fico à disposição para qualquer outra dúvida. Um abraço, equipe de atendimento.
```

#### claude-fake-large

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-large", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: suggest\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=42 output_tokens=613; 2451 caracteres; 16.38 s):

```text
Olá! Lamento muito que o produto tenha apresentado problema.

Confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

A coleta do produto é agendada por nossa conta, sem custo para você.

Enquanto isso, evite novas tentativas de uso para não agravar o problema.

Para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Fico à disposição para qualquer outra dúvida. Um abraço, equipe de atendimento.
```

#### claude-fake-mini

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-mini", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: suggest\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=42 output_tokens=275; 1099 caracteres; 2.40 s):

```text
Olá! Lamento muito que o produto tenha apresentado problema.

Confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

A coleta do produto é agendada por nossa conta, sem custo para você.

Enquanto isso, evite novas tentativas de uso para não agravar o problema.

Para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Reforçando o ponto 2: a coleta do produto é agendada por nossa conta, sem custo para você.

Reforçando o ponto 3: enquanto isso, evite novas tentativas de uso para não agravar o problema.

Reforçando o ponto 4: para agilizar, peço que envie uma foto ou um vídeo curto mostrando o problema.

Reforçando o ponto 5: com as imagens, a análise técnica é concluída em até três dias úteis.

Reforçando o ponto 1: confirmado o defeito, você escolhe entre a troca por um novo ou o reembolso.

Fico à disposição para qualquer outra dúvida. Um abraço, equipe de atendimento.
```

### topics — TK-00001..TK-00010

#### gpt-fake-large

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-large", "messages": [{"role": "user", "content": "TASK: topics\n[TK-00001] O código de rastreio do pedido não mostra nenhuma atualização. Aguardo retorno. Obrigado desde já. Sou cliente da loja há bastante tempo. Moro em Campinas, caso ajude.\n[TK-00002] Tenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução.\n[TK-00003] Vocês têm loja física na minha cidade? Referente ao pedido #117367. Moro em Campinas, caso ajude. Prefiro contato por e-mail. Obrigado desde já. Fico no aguardo de uma solução.\n[TK-00004] O cupom de desconto não foi aplicado na minha compra. Referente ao pedido nº 732789. Moro em Campinas, caso ajude. Fico no aguardo de uma solução. Já tentei resolver pelo chat, sem sucesso.\n[TK-00005] O rastreio diz que o pedido foi extraviado no centro de distribuição. Obrigado desde já. Já tentei resolver pelo chat, sem sucesso. Prefiro contato por e-mail.\n[TK-00006] O rastreio diz que o pedido nº 107459 foi extraviado no centro de distribuição. Moro em Campinas, caso ajude. Podem me ajudar, por favor? Obrigado desde já.\n[TK-00007] Não consigo acompanhar o rastreio da entrega de o notebook 14 polegadas. Fico no aguardo de uma solução. Podem me ajudar, por favor? Já tentei resolver pelo chat, sem sucesso.\n[TK-00008] Não consigo acompanhar o rastreio da entrega de o produto. Moro em Campinas, caso ajude. Podem me ajudar, por favor? Obrigado desde já. Aguardo retorno.\n[TK-00009] O rastreio diz que o pedido foi extraviado no centro de distribuição. Se não resolverem hoje vou cancelar a compra. Aguardo retorno. Moro em Campinas, caso ajude.\n[TK-00010] A entrega do pedido está atrasada há vários dias. Moro em Campinas, caso ajude. Fico no aguardo de uma solução. Podem me ajudar, por favor? Prefiro contato por e-mail."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=447 completion_tokens=121; 482 caracteres; 4.14 s):

```text
{"topics": [{"topic": "Pedido extraviado", "count": 3, "examples": ["TK-00005", "TK-00006", "TK-00009"]}, {"topic": "Problema no rastreio", "count": 3, "examples": ["TK-00001", "TK-00007", "TK-00008"]}, {"topic": "Atraso na entrega", "count": 1, "examples": ["TK-00010"]}, {"topic": "Cupom de desconto", "count": 1, "examples": ["TK-00004"]}, {"topic": "Outros assuntos", "count": 1, "examples": ["TK-00003"]}, {"topic": "Produto danificado", "count": 1, "examples": ["TK-00002"]}]}
```

#### gpt-fake-mini

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-mini", "messages": [{"role": "user", "content": "TASK: topics\n[TK-00001] O código de rastreio do pedido não mostra nenhuma atualização. Aguardo retorno. Obrigado desde já. Sou cliente da loja há bastante tempo. Moro em Campinas, caso ajude.\n[TK-00002] Tenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução.\n[TK-00003] Vocês têm loja física na minha cidade? Referente ao pedido #117367. Moro em Campinas, caso ajude. Prefiro contato por e-mail. Obrigado desde já. Fico no aguardo de uma solução.\n[TK-00004] O cupom de desconto não foi aplicado na minha compra. Referente ao pedido nº 732789. Moro em Campinas, caso ajude. Fico no aguardo de uma solução. Já tentei resolver pelo chat, sem sucesso.\n[TK-00005] O rastreio diz que o pedido foi extraviado no centro de distribuição. Obrigado desde já. Já tentei resolver pelo chat, sem sucesso. Prefiro contato por e-mail.\n[TK-00006] O rastreio diz que o pedido nº 107459 foi extraviado no centro de distribuição. Moro em Campinas, caso ajude. Podem me ajudar, por favor? Obrigado desde já.\n[TK-00007] Não consigo acompanhar o rastreio da entrega de o notebook 14 polegadas. Fico no aguardo de uma solução. Podem me ajudar, por favor? Já tentei resolver pelo chat, sem sucesso.\n[TK-00008] Não consigo acompanhar o rastreio da entrega de o produto. Moro em Campinas, caso ajude. Podem me ajudar, por favor? Obrigado desde já. Aguardo retorno.\n[TK-00009] O rastreio diz que o pedido foi extraviado no centro de distribuição. Se não resolverem hoje vou cancelar a compra. Aguardo retorno. Moro em Campinas, caso ajude.\n[TK-00010] A entrega do pedido está atrasada há vários dias. Moro em Campinas, caso ajude. Fico no aguardo de uma solução. Podem me ajudar, por favor? Prefiro contato por e-mail."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=447 completion_tokens=121; 482 caracteres; 1.39 s):

```text
{"topics": [{"topic": "Pedido extraviado", "count": 3, "examples": ["TK-00005", "TK-00006", "TK-00009"]}, {"topic": "Problema no rastreio", "count": 3, "examples": ["TK-00001", "TK-00007", "TK-00008"]}, {"topic": "Atraso na entrega", "count": 1, "examples": ["TK-00010"]}, {"topic": "Cupom de desconto", "count": 1, "examples": ["TK-00004"]}, {"topic": "Outros assuntos", "count": 1, "examples": ["TK-00003"]}, {"topic": "Produto danificado", "count": 1, "examples": ["TK-00002"]}]}
```

#### claude-fake-large

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-large", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: topics\n[TK-00001] O código de rastreio do pedido não mostra nenhuma atualização. Aguardo retorno. Obrigado desde já. Sou cliente da loja há bastante tempo. Moro em Campinas, caso ajude.\n[TK-00002] Tenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução.\n[TK-00003] Vocês têm loja física na minha cidade? Referente ao pedido #117367. Moro em Campinas, caso ajude. Prefiro contato por e-mail. Obrigado desde já. Fico no aguardo de uma solução.\n[TK-00004] O cupom de desconto não foi aplicado na minha compra. Referente ao pedido nº 732789. Moro em Campinas, caso ajude. Fico no aguardo de uma solução. Já tentei resolver pelo chat, sem sucesso.\n[TK-00005] O rastreio diz que o pedido foi extraviado no centro de distribuição. Obrigado desde já. Já tentei resolver pelo chat, sem sucesso. Prefiro contato por e-mail.\n[TK-00006] O rastreio diz que o pedido nº 107459 foi extraviado no centro de distribuição. Moro em Campinas, caso ajude. Podem me ajudar, por favor? Obrigado desde já.\n[TK-00007] Não consigo acompanhar o rastreio da entrega de o notebook 14 polegadas. Fico no aguardo de uma solução. Podem me ajudar, por favor? Já tentei resolver pelo chat, sem sucesso.\n[TK-00008] Não consigo acompanhar o rastreio da entrega de o produto. Moro em Campinas, caso ajude. Podem me ajudar, por favor? Obrigado desde já. Aguardo retorno.\n[TK-00009] O rastreio diz que o pedido foi extraviado no centro de distribuição. Se não resolverem hoje vou cancelar a compra. Aguardo retorno. Moro em Campinas, caso ajude.\n[TK-00010] A entrega do pedido está atrasada há vários dias. Moro em Campinas, caso ajude. Fico no aguardo de uma solução. Podem me ajudar, por favor? Prefiro contato por e-mail."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=447 output_tokens=121; 482 caracteres; 4.10 s):

```text
{"topics": [{"topic": "Pedido extraviado", "count": 3, "examples": ["TK-00005", "TK-00006", "TK-00009"]}, {"topic": "Problema no rastreio", "count": 3, "examples": ["TK-00001", "TK-00007", "TK-00008"]}, {"topic": "Atraso na entrega", "count": 1, "examples": ["TK-00010"]}, {"topic": "Cupom de desconto", "count": 1, "examples": ["TK-00004"]}, {"topic": "Outros assuntos", "count": 1, "examples": ["TK-00003"]}, {"topic": "Produto danificado", "count": 1, "examples": ["TK-00002"]}]}
```

#### claude-fake-mini

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-mini", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: topics\n[TK-00001] O código de rastreio do pedido não mostra nenhuma atualização. Aguardo retorno. Obrigado desde já. Sou cliente da loja há bastante tempo. Moro em Campinas, caso ajude.\n[TK-00002] Tenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução.\n[TK-00003] Vocês têm loja física na minha cidade? Referente ao pedido #117367. Moro em Campinas, caso ajude. Prefiro contato por e-mail. Obrigado desde já. Fico no aguardo de uma solução.\n[TK-00004] O cupom de desconto não foi aplicado na minha compra. Referente ao pedido nº 732789. Moro em Campinas, caso ajude. Fico no aguardo de uma solução. Já tentei resolver pelo chat, sem sucesso.\n[TK-00005] O rastreio diz que o pedido foi extraviado no centro de distribuição. Obrigado desde já. Já tentei resolver pelo chat, sem sucesso. Prefiro contato por e-mail.\n[TK-00006] O rastreio diz que o pedido nº 107459 foi extraviado no centro de distribuição. Moro em Campinas, caso ajude. Podem me ajudar, por favor? Obrigado desde já.\n[TK-00007] Não consigo acompanhar o rastreio da entrega de o notebook 14 polegadas. Fico no aguardo de uma solução. Podem me ajudar, por favor? Já tentei resolver pelo chat, sem sucesso.\n[TK-00008] Não consigo acompanhar o rastreio da entrega de o produto. Moro em Campinas, caso ajude. Podem me ajudar, por favor? Obrigado desde já. Aguardo retorno.\n[TK-00009] O rastreio diz que o pedido foi extraviado no centro de distribuição. Se não resolverem hoje vou cancelar a compra. Aguardo retorno. Moro em Campinas, caso ajude.\n[TK-00010] A entrega do pedido está atrasada há vários dias. Moro em Campinas, caso ajude. Fico no aguardo de uma solução. Podem me ajudar, por favor? Prefiro contato por e-mail."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=447 output_tokens=121; 482 caracteres; 1.37 s):

```text
{"topics": [{"topic": "Pedido extraviado", "count": 3, "examples": ["TK-00005", "TK-00006", "TK-00009"]}, {"topic": "Problema no rastreio", "count": 3, "examples": ["TK-00001", "TK-00007", "TK-00008"]}, {"topic": "Atraso na entrega", "count": 1, "examples": ["TK-00010"]}, {"topic": "Cupom de desconto", "count": 1, "examples": ["TK-00004"]}, {"topic": "Outros assuntos", "count": 1, "examples": ["TK-00003"]}, {"topic": "Produto danificado", "count": 1, "examples": ["TK-00002"]}]}
```

### extract — TK-00002

#### gpt-fake-large

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-large", "messages": [{"role": "user", "content": "TASK: extract\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=42 completion_tokens=11; 44 caracteres; 1.35 s):

```text
{"order_number": "#605065", "product": null}
```

#### gpt-fake-mini

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-mini", "messages": [{"role": "user", "content": "TASK: extract\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=42 completion_tokens=11; 44 caracteres; 0.66 s):

```text
{"order_number": "#530720", "product": null}
```

#### claude-fake-large

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-large", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: extract\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=42 output_tokens=11; 44 caracteres; 1.38 s):

```text
{"order_number": "#605065", "product": null}
```

#### claude-fake-mini

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-mini", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: extract\nTenho aqui a nota fiscal 530720. O produto veio quebrado na caixa, pedido #605065. Sou cliente da loja há bastante tempo. Fico no aguardo de uma solução."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=42 output_tokens=11; 44 caracteres; 0.66 s):

```text
{"order_number": "#530720", "product": null}
```

### extract — TK-00138

#### gpt-fake-large

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-large", "messages": [{"role": "user", "content": "TASK: extract\nTenho aqui a nota fiscal 719371. Recebi a mochila executiva e o aparelho não liga, pedido 650818. Obrigado desde já. Aguardo retorno. Já tentei resolver pelo chat, sem sucesso."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=48 completion_tokens=15; 59 caracteres; 1.42 s):

```text
{"order_number": "#650818", "product": "mochila executiva"}
```

#### gpt-fake-mini

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-mini", "messages": [{"role": "user", "content": "TASK: extract\nTenho aqui a nota fiscal 719371. Recebi a mochila executiva e o aparelho não liga, pedido 650818. Obrigado desde já. Aguardo retorno. Já tentei resolver pelo chat, sem sucesso."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=48 completion_tokens=11; 44 caracteres; 0.61 s):

```text
{"order_number": "#719371", "product": null}
```

#### claude-fake-large

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-large", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: extract\nTenho aqui a nota fiscal 719371. Recebi a mochila executiva e o aparelho não liga, pedido 650818. Obrigado desde já. Aguardo retorno. Já tentei resolver pelo chat, sem sucesso."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=48 output_tokens=15; 59 caracteres; 1.48 s):

```text
{"order_number": "#650818", "product": "mochila executiva"}
```

#### claude-fake-mini

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-mini", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: extract\nTenho aqui a nota fiscal 719371. Recebi a mochila executiva e o aparelho não liga, pedido 650818. Obrigado desde já. Aguardo retorno. Já tentei resolver pelo chat, sem sucesso."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=48 output_tokens=11; 44 caracteres; 0.73 s):

```text
{"order_number": "#719371", "product": null}
```

### extract — TK-00068

#### gpt-fake-large

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-large", "messages": [{"role": "user", "content": "TASK: extract\nQuero trocar a panela de pressão por outro tamanho, o pedido 279185 veio pequeno. Sou cliente da loja há bastante tempo. Obrigado desde já. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=46 completion_tokens=15; 59 caracteres; 1.45 s):

```text
{"order_number": "#279185", "product": "panela de pressão"}
```

#### gpt-fake-mini

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-mini", "messages": [{"role": "user", "content": "TASK: extract\nQuero trocar a panela de pressão por outro tamanho, o pedido 279185 veio pequeno. Sou cliente da loja há bastante tempo. Obrigado desde já. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=46 completion_tokens=11; 44 caracteres; 0.61 s):

```text
{"order_number": "#279185", "product": null}
```

#### claude-fake-large

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-large", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: extract\nQuero trocar a panela de pressão por outro tamanho, o pedido 279185 veio pequeno. Sou cliente da loja há bastante tempo. Obrigado desde já. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=46 output_tokens=15; 59 caracteres; 1.43 s):

```text
{"order_number": "#279185", "product": "panela de pressão"}
```

#### claude-fake-mini

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-mini", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: extract\nQuero trocar a panela de pressão por outro tamanho, o pedido 279185 veio pequeno. Sou cliente da loja há bastante tempo. Obrigado desde já. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=46 output_tokens=11; 44 caracteres; 0.62 s):

```text
{"order_number": "#279185", "product": null}
```

### extract — TK-00001

#### gpt-fake-large

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-large", "messages": [{"role": "user", "content": "TASK: extract\nO código de rastreio do pedido não mostra nenhuma atualização. Aguardo retorno. Obrigado desde já. Sou cliente da loja há bastante tempo. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=46 completion_tokens=10; 39 caracteres; 1.30 s):

```text
{"order_number": null, "product": null}
```

#### gpt-fake-mini

```bash
curl -s localhost:8090/openai/v1/chat/completions \
  -H "Authorization: Bearer sk-fake-openai-0001" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "gpt-fake-mini", "messages": [{"role": "user", "content": "TASK: extract\nO código de rastreio do pedido não mostra nenhuma atualização. Aguardo retorno. Obrigado desde já. Sou cliente da loja há bastante tempo. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; prompt_tokens=46 completion_tokens=10; 39 caracteres; 0.62 s):

```text
{"order_number": null, "product": null}
```

#### claude-fake-large

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-large", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: extract\nO código de rastreio do pedido não mostra nenhuma atualização. Aguardo retorno. Obrigado desde já. Sou cliente da loja há bastante tempo. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=46 output_tokens=10; 39 caracteres; 1.32 s):

```text
{"order_number": null, "product": null}
```

#### claude-fake-mini

```bash
curl -s localhost:8090/anthropic/v1/messages \
  -H "x-api-key: sk-ant-fake-0001" -H "anthropic-version: 2023-06-01" -H "Content-Type: application/json" \
  --data-binary @- <<'JSON'
{"model": "claude-fake-mini", "max_tokens": 2000, "messages": [{"role": "user", "content": "TASK: extract\nO código de rastreio do pedido não mostra nenhuma atualização. Aguardo retorno. Obrigado desde já. Sou cliente da loja há bastante tempo. Moro em Campinas, caso ajude."}]}
JSON
```

Saída (conteúdo da mensagem; input_tokens=46 output_tokens=10; 39 caracteres; 0.63 s):

```text
{"order_number": null, "product": null}
```
