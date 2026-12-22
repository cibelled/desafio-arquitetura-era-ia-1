# 0002. Limitar o gasto mensal com IA por aplicação com um orçamento na chave do gateway

- Status: aceita
- Data: 2026-12-22
- Nível: corporativa

## Contexto

- **Gasto sem limite já aconteceu**: na Dor 1 da v1, o relatório do mês continuou chamando o provider por ~5 min depois do `504` da borda. Foram 30 chamadas e ~US$ 0,75 (de US$ 0,85 do relatório inteiro) pagos por um resultado que ninguém recebeu (README, Dor 1). Um defeito em loop, ou um fallback em cascata, gastaria sem teto.
- **Custo medido com os preços declarados** ([resilience.md, seção 5](../evidence/resilience.md#5-governança)):
  - Um ticket que passa por F1, F2 e F4 custa ~US$ 0,0097, quase tudo na F2 (`claude-fake-large`).
  - O relatório do mês custa ~US$ 0,85.
  - Os 5.000 tickets de um mês dão ~US$ 49.
- **Sem preço não há orçamento**: o gateway não conhece o preço dos modelos simulados; sem preço declarado, o custo é zero e nenhum orçamento estoura. Os preços do `provider-fake/README.md` estão em `gateway/config.yaml` (`input_cost_per_token`, `output_cost_per_token`).

## Opções consideradas

1. **Sem teto, só acompanhamento da fatura dos providers**.
   - Prós: nada a operar.
   - Contras: o gasto indevido é descoberto um mês depois; não impede a Dor 1.
2. **Teto na aplicação**: contador de gasto no código.
   - Prós: controle fino por feature.
   - Contras: cada aplicação reimplementa preço e contagem de tokens, e a app precisaria conhecer modelos físicos e preços, o que a ADR 0001 tira dela.
3. **Teto por chave virtual no gateway**: orçamento em dólares com período de renovação, recusado pelo próprio gateway.
   - Prós: um só lugar com os preços; a recusa acontece antes de chegar ao provider; vale para qualquer aplicação.
   - Contras: o teto é por chave (por aplicação), não por feature; depende de o preço estar declarado.

## Decisão

Opção 3, como política corporativa:

- **Toda aplicação tem um orçamento mensal na sua chave do gateway.** Para o helpdesk: **US$ 100 a cada 30 dias** na chave `helpdesk-app` (`gateway/keys.json`: `max_budget: 100.0`, `budget_duration: "30d"`).
- **Por que US$ 100**: ~US$ 49 por mês no volume atual (5.000 tickets) mais o relatório (US$ 0,85) dão uma margem de ~2×. A margem absorve variação de volume e fallbacks, mas um defeito que gaste muito acima do normal é cortado.
- **Quando estoura**: o gateway recusa a chamada (`429`, `type: budget_exceeded`), sem chegar ao provider. F1, F2 e F4 respondem `503 {"detail": "Orçamento do serviço de IA esgotado"}`. O relatório da F3 vai a `failed`, com esse motivo. Preferimos o helpdesk sem IA e com erro explícito a um gasto sem teto.
- **Quem decide**: o valor é decidido pela pessoa responsável pelo produto helpdesk, com a área financeira. A equipe que opera o gateway só aplica o valor no `gateway/keys.json`. Mudar o teto é um commit nesse arquivo, revisado por quem decide.
- **Quando revisar**: ao fim de cada período de 30 dias, comparando o gasto da chave (`/key/info`) com o teto. Revisar antes disso quando mudar o modelo físico ou o preço de uma capacidade, ou quando o volume de tickets mudar.

A mecânica (chaves, limites de requisição, bootstrap) está na ADR 0011.

## Consequências

- **Positivas**:
  - O pior gasto possível do helpdesk num mês é conhecido: US$ 100.
  - A recusa é imediata e não gera chamada ao provider.
  - Trocar para um modelo mais caro fica visível no gasto da chave, porque o preço está declarado junto com o modelo.
- **Custos**:
  - Estourar o teto para todas as features de IA ao mesmo tempo, inclusive a F1, que é barata. Separar por feature exigiria uma chave por feature, o que não se justifica hoje.
  - O gasto só aparece para **leitura** ~12 s depois da chamada (L4). A recusa não atrasa: o contador fica em memória.
  - Com mais de uma réplica do gateway, o contador em memória não é compartilhado (L4). Seria preciso Redis, fora do escopo de hoje.
  - Todo modelo novo precisa entrar no `config.yaml` com preço; sem preço, o orçamento deixa de valer para ele.

## Evidência

- Recusa por orçamento antes do provider: [resilience.md, prova 7a](../evidence/resilience.md#prova-7-governança) e `tests/gateway/test_governance.py::test_orcamento_estourado_recusa_a_chamada_seguinte`. A 1ª chamada é aceita; as seguintes são recusadas em ~10 ms, e `/admin/calls` continua com 1 chamada.
- Preço conferido: uma classificação com 16 tokens de entrada e 13 de saída custou US$ 0,00017 = 16 × 2,5e-6 + 13 × 1e-5 ([resilience.md, seção 1](../evidence/resilience.md#1-capacidades)).
- Tradução para `503` com o `detail` de orçamento: [resilience.md, seção 4](../evidence/resilience.md#4-erro-explícito-na-aplicação).
- Roteiro executável: seção "Roteiro de governança" do README.
