# 0001. Acessar modelos de linguagem só por um gateway self-hosted, com dois providers homologados

- Status: aceita
- Data: 2026-12-22
- Nível: corporativa

## Contexto

Na v1, cada serviço que usa LLM carrega o problema inteiro: as chaves dos providers, o SDK de cada um e a escolha do modelo físico no código.

- **Credenciais espalhadas**: o serviço `app` recebia `FAKE_OPENAI_KEY` e `FAKE_ANTHROPIC_KEY` pelo `env_file` e instanciava os SDKs `OpenAI` e `Anthropic` na importação (`llm.py`, removido na `v2-decoupled`). Qualquer serviço novo com IA repetiria isso.
- **Um provider fora derruba metade do produto**: com a Anthropic em `error_500`, F2 e F3 responderam `500` genérico, e cada requisição gerou 3 chamadas (SDK com 2 retries), sem tentar outro provider (README, Dor 3a). F1 e F4, na OpenAI, continuaram no ar.
- **Trocar modelo é deploy**: os nomes físicos eram constantes em `config.py`; a troca só teve efeito depois de reconstruir a imagem (README, Dor 4).
- O enunciado exige um gateway que suba localmente: "Gateways SaaS não são aceitos, porque o avaliador precisa subir tudo localmente".

## Opções consideradas

1. **Cada aplicação fala direto com os providers** (status quo da v1).
   - Prós: nenhuma peça a mais.
   - Contras: credenciais em todo serviço; fallback, orçamento e limites reimplementados em cada aplicação; troca de modelo exige deploy da aplicação.
2. **Gateway SaaS**.
   - Prós: nada para operar.
   - Contras: proibido pelo enunciado; os dados dos tickets sairiam da rede da empresa para um terceiro a mais.
3. **Gateway self-hosted como único caminho até os providers, com pelo menos dois providers homologados**.
   - Prós: credenciais num só lugar; fallback entre providers, orçamento, limites e troca de modelo viram configuração central.
   - Contras: um serviço a mais para operar (e seu banco, ADR 0004); um salto de rede a mais em cada chamada.

## Decisão

Opção 3, como política para todo serviço da empresa que use LLM:

- Todo uso de LLM passa por um AI Gateway self-hosted. Nenhum serviço de aplicação chama um provider diretamente.
- O gateway tem pelo menos **dois providers homologados** com modelos equivalentes, para que a queda de um tenha destino alternativo. Hoje são `openai` e `anthropic`, cada um com um modelo `large` e um `mini` (ADR 0005).
- **Credenciais de provider só existem no gateway.** Serviços de aplicação recebem apenas a URL do gateway e uma chave virtual emitida por ele, com as capacidades que podem usar e o orçamento (ADR 0002 e 0011).

A ferramenta e a posição do gateway são decisões de solução (ADR 0003).

## Consequências

- **Positivas**:
  - Vazar a chave de um serviço de aplicação expõe só uma chave virtual, que pode ser revogada sem trocar as chaves dos providers.
  - Com um provider inteiro fora, as quatro features continuam respondendo pelo outro (ADR 0007).
  - Trocar modelo não exige deploy da aplicação.
- **Custos**:
  - O gateway vira dependência crítica: se ele cair, nenhuma feature com IA responde. A app responde `503` explícito, não `500` nem `504` (ADR 0009).
  - Homologar um provider novo é responsabilidade da equipe dona do gateway, não de cada time.

## Evidência

- `compose.yaml`: o serviço `app` recebe só `GATEWAY_URL` e `GATEWAY_KEY`; `FAKE_OPENAI_KEY` e `FAKE_ANTHROPIC_KEY` só aparecem no serviço `gateway`.
- `grep -rE "gpt-fake|claude-fake|FAKE_OPENAI_KEY|FAKE_ANTHROPIC_KEY|sk-fake-openai|sk-ant-fake" app/` não encontra nada; `app/requirements.txt` não tem o SDK `anthropic` (critério 4 do [plano](../refactoring-plan.md#4-critério-de-pronto), verificado na [migração completa](../refactoring-plan.md#7-migração-completa-v2-decoupled)).
- Um provider inteiro fora sem derrubar feature: [resilience.md, prova 2](../evidence/resilience.md#prova-2-primário-em-500-fallback-técnico-em-cada-capacidade) e `tests/gateway/test_resilience.py::test_primario_em_500_cai_no_fallback_tecnico`.
