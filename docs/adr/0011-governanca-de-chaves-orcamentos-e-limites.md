# 0011. Governar o acesso por chaves virtuais declaradas em arquivo, com orçamento e limite de requisições

- Status: aceita
- Data: 2026-12-22
- Nível: solução

## Contexto

- O requisito 5 pede, no mínimo, uma chave com orçamento e uma com limite de requisições. Uma requisição fora do limite precisa ser recusada pelo gateway antes de chegar ao provider.
- A ADR 0002 fixa o teto do helpdesk em US$ 100 a cada 30 dias.
- A ADR 0005 restringe a aplicação às quatro capacidades lógicas.
- **Carga esperada da chave da app**: o relatório da F3 roda 10 lotes de ~10 s em paralelo, ~60 req/min. As features por atendente somam-se a isso. O limite do LiteLLM conta requisições da chave, não as tentativas internas: retries e fallbacks não consomem ([resilience.md, seção 5](../evidence/resilience.md#5-governança)).
- **A recusa precisa ser demonstrável** pelo avaliador sem esperar 30 dias nem gastar US$ 100.

## Opções consideradas

1. **Criar as chaves à mão pela API do gateway**: passo manual na subida, sem histórico. Descartada.
2. **Política só na chave da aplicação**: demonstrar a recusa exigiria estourar US$ 100 ou mandar 300 req/min, o que é inviável no roteiro.
3. **Chaves declaradas em `gateway/keys.json`, garantidas pelo bootstrap (ADR 0004), com a chave da app e duas chaves de demonstração**.

## Decisão

Opção 3.

| Chave (`key_alias`) | Variável | Capacidades | Orçamento | Limite |
|---|---|---|---|---|
| `helpdesk-app` | `HELPDESK_APP_KEY` | as 4 | US$ 100 a cada 30 dias | 300 req/min |
| `demo-budget` | `DEMO_BUDGET_KEY` | `ticket-classifier` | US$ 0,0001, sem período | — |
| `demo-rpm` | `DEMO_RPM_KEY` | `ticket-classifier` | — | 1 req/min |

- **`helpdesk-app`**:
  - O orçamento vem da ADR 0002.
  - **300 req/min**: cobre alguns relatórios simultâneos (~60 req/min cada) mais o uso das features por atendentes, com folga. Um defeito em loop é cortado em segundos, não em horas.
- **Chaves de demonstração**: restritas à capacidade mais barata. O orçamento de US$ 0,0001 é menor que o custo de uma classificação (US$ 0,000165), então a 1ª chamada estoura o orçamento e a 2ª é recusada. O limite de 1 req/min recusa a 2ª chamada do mesmo minuto.
- **Recusa no gateway**: `429`, com `type: budget_exceeded` ou `throttling_error`, sem chamar o provider. A aplicação traduz para `503` com `detail` próprio. O `503`, e não o `429`, é porque o limite é da chave compartilhada por todos os atendentes, não de um cliente individual ([resilience.md, seção 4](../evidence/resilience.md#4-erro-explícito-na-aplicação)).
- **Valores das chaves** vêm do `.env` (`.env.example` tem valores de desenvolvimento, não segredos). As políticas vêm do `keys.json` versionado. Mudar uma política = commit no `keys.json` + `docker compose restart gateway`.

## Consequências

- **Positivas**:
  - Política versionada e revisável.
  - Recusa antes do provider, sem custo.
  - O roteiro de governança roda em segundos com as chaves de demonstração.
- **Custos**:
  - As chaves de demonstração existem no ambiente; num ambiente real, ficariam fora do `keys.json` de produção.
  - O gasto só é legível depois de ~12 s (L4).
  - A janela do `rpm_limit` é de um minuto: repetir o roteiro de limite antes de 60 s já começa recusado.
  - Com mais de uma réplica do gateway, os contadores em memória não são compartilhados (L4).

## Evidência

- Orçamento: 1ª `200`, 2ª e 3ª `429 budget_exceeded` em ~10 ms, `/admin/calls` com 1 chamada ([resilience.md, prova 7a](../evidence/resilience.md#prova-7-governança)); `tests/gateway/test_governance.py::test_orcamento_estourado_recusa_a_chamada_seguinte`.
- Limite: 2ª e 3ª no mesmo minuto `429 throttling_error`, `/admin/calls` com 1 chamada ([prova 7b](../evidence/resilience.md#prova-7-governança)); `tests/gateway/test_governance.py::test_limite_de_requisicoes_recusa_a_segunda_no_mesmo_minuto`.
- 34 lotes com pico de 10 simultâneos e nenhum `429` da chave da app: [resilience.md, seção 7](../evidence/resilience.md#7-etapa-6-o-que-mudou-com-streaming-f2-e-assíncrono-f3).
- Roteiro executável: seção "Roteiro de governança" do README.
