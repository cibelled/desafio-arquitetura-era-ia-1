# 0003. Usar o LiteLLM Proxy v1.102.1 como gateway, entre a aplicação e os providers

- Status: aceita
- Data: 2026-12-22
- Nível: solução

## Contexto

A ADR 0001 exige um gateway self-hosted. O requisito 5 pede que ele entregue:

- capacidades lógicas com troca de modelo por configuração;
- chave virtual da aplicação, sem as chaves dos providers;
- pelo menos uma chave com orçamento e uma com limite de requisições, recusadas antes do provider;
- timeout explícito, retry limitado com backoff e fallback técnico para outro provider em toda capacidade;
- fallback para modelo fraco, decidido por feature.

Os dois providers simulados falam formatos diferentes: Chat Completions (OpenAI) e Messages (Anthropic). Na v1 a aplicação tinha um SDK para cada um.

## Opções consideradas

1. **SDK direto com um wrapper próprio na aplicação**.
   - Prós: nenhum serviço novo; controle total do comportamento.
   - Contras: as credenciais continuam na aplicação, o que a ADR 0001 proíbe. Seria preciso reimplementar a tradução entre os dois formatos, fallback entre providers, preço, orçamento persistido e chaves virtuais. Seria um gateway dentro da aplicação, sem servir a outras aplicações.
2. **Outro gateway self-hosted**.
   - Prós: existem alternativas com recursos parecidos.
   - Contras: nenhuma foi testada contra o provider simulado. O LiteLLM é a sugestão do enunciado, e a imagem `v1.102.1` é a que o `provider-fake/README.md` documenta como testada.
3. **Gateway SaaS**: proibido pelo enunciado (o avaliador sobe tudo localmente).
4. **LiteLLM Proxy `v1.102.1`, como serviço `gateway` entre `app` e `provider-fake`**.
   - Prós: expõe um único formato (Chat Completions) para todos os destinos e traduz para o formato Messages da Anthropic. Também tem grupos de modelos com fallbacks, política de retry por grupo, timeout por destino, preço por token, chaves virtuais com orçamento e `rpm_limit`.
   - Contras: precisa de Postgres para as chaves (ADR 0004) e tem as limitações L1–L7 abaixo.

## Decisão

Opção 4.

- **Posição**: o serviço `gateway` (`ghcr.io/berriai/litellm:v1.102.1`, porta 4000) é o único que conhece os providers.
  - A aplicação chama `http://gateway:4000` com a chave `HELPDESK_APP_KEY`, usando o SDK `openai` com `max_retries=0`. Esse SDK só existe em `app/helpdesk/adapters/gateway.py` (ADR 0009).
  - A borda (`edge`) continua na frente da aplicação; o gateway não fica exposto aos clientes do helpdesk.
- **Configuração versionada**: `gateway/config.yaml` define capacidades, destinos, timeouts, retries, fallbacks e preços. `gateway/keys.json` define as chaves virtuais.
- **Limitações encontradas e onde foram resolvidas.** O enunciado pede: "documente-a no ADR e resolva na aplicação em vez de desistir do efeito".

| # | Limitação do LiteLLM v1.102.1 | Onde foi resolvida |
|---|---|---|
| L1 | Depois da última tentativa num destino, o router ainda dorme um backoff antes do fallback: +1,19 s a +1,74 s com `500`, +2,40 s com `429` | No orçamento de latência: timeouts de F1/F4 reduzidos para 2,0 s, para o pior caso caber em 12,7 s (ADR 0008) |
| L2 | Orçamento estourado é recusado com `429` e `type: budget_exceeded`, e não com `400` | Na aplicação: `adapters/gateway.py::_detail` olha o `type` antes do status |
| L3 | Sem streaming, o gateway não cancela o trabalho quando o cliente desiste. Na F2 síncrona com o primário em `timeout`, a app respondia `503` aos 27 s e o fallback terminava ~13 s depois, para ninguém | Resolvida pela F2 em streaming (ADR 0006). O fallback começa aos 3 s, o primeiro trecho chega em 3,94 s, e a desistência do cliente encerra a chamada ao provider em 4,0 s |
| L4 | O gasto só aparece em `/key/info` (11,7 s) e `/spend/logs` (12,0 s) depois da escrita em lote no banco | Não afeta a recusa, que usa contador em memória. No roteiro, esperar ~15 s antes de **ler** o gasto |
| L5 | `/key/update` com `budget_duration` recalcula o fim do período: reaplicar a política a cada subida adiaria o reset do gasto para sempre | `gateway/bootstrap.py` só manda os campos que divergem de `keys.json` (ADR 0004) |
| L6 | Com `enforce_fallback_model_access: true`, o router pula todo fallback que a chave não poderia chamar diretamente | Mantido o padrão `false`, explícito no config. A chave continua sem acesso direto aos grupos `-fallback`/`-weak` (`403`) |
| L7 | Quando tudo falha, a mensagem de erro do LiteLLM expõe nomes internos (`Available Model Group Fallbacks=[...]`) | Na aplicação: o adaptador nunca repassa a mensagem; o cliente recebe só o `detail` da app |

Ponto conferido que **não** é limitação: o fallback no meio do stream do router só acontece antes do primeiro trecho. Depois que houve texto, o erro é relançado. Por isso a F2 nunca emenda textos de dois modelos, e não houve o que desligar ([flows.md](../evidence/flows.md#midstream_error-no-primário)).

## Consequências

- **Positivas**:
  - A aplicação tem um SDK e um formato só.
  - Fallback, retry, orçamento e limites são configuração versionada.
  - Trocar modelo é restart do serviço `gateway`, sem rebuild nem restart do `app`.
- **Custos**:
  - Postgres a operar (ADR 0004).
  - Subida a frio do gateway mais lenta: 263 s sem internet, ~48 s com ([plano, seção 2](../refactoring-plan.md#2-arquitetura-alvo)).
  - Comportamentos da ferramenta que pesam no orçamento de latência (L1) e na leitura do gasto (L4). Uma atualização de versão do LiteLLM exige refazer as provas de `tests/gateway/`, porque L1, L2, L5 e L6 foram conferidas no código desta versão.

## Evidência

- Limitações, com as provas de cada uma: [resilience.md, seção 3](../evidence/resilience.md#3-o-que-o-litellm-fez-e-o-que-não-fez).
- L3 resolvida em streaming: [flows.md, primário em `timeout`](../evidence/flows.md#primário-em-timeout) e [cliente desiste no meio](../evidence/flows.md#cliente-desiste-no-meio-a-geração-para).
- `tests/gateway/` (resiliência e governança) verde contra o compose.
