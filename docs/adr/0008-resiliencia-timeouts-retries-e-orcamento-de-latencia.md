# 0008. Concentrar retry e fallback no gateway e dimensionar timeouts pelo orçamento de latência

- Status: aceita
- Data: 2026-12-22
- Nível: software

## Contexto

- **Padrões dos SDKs na v1**: timeout de leitura de 600 s por tentativa e 2 retries, com backoff de 0,5 s a 8 s. São 20 vezes os 30 s da borda: a borda sempre desistia primeiro, e a aplicação nunca. Com o provider em `timeout`, a thread podia ficar presa até ~15 min (README, Dor 3b).
- **Retries se multiplicam**: o enunciado avisa que retries configurados em mais de um lugar (SDK, gateway, aplicação) se multiplicam. Na v1, cada `500` virava 3 chamadas só pelo SDK.
- **Orçamentos de latência**: F1 em até 3 s (até 15 s com o primário em `timeout`); F2 com o primeiro trecho em até 1,5 s; a borda corta após 30 s sem bytes.
- **Tempos medidos por chamada** ([resilience.md, seção 2](../evidence/resilience.md#2-orçamento-de-latência)):
  - F1/F4: ~1,1 s no `large`, ~0,4 s no mini.
  - F2: primeiro token em ~0,8 s no `large` e ~0,3 s no mini.
  - F3: ~9,8 s por lote no `large`, ~2,7 s no mini.

## Opções consideradas

1. **Retry no SDK e no gateway**: tentativas multiplicadas, número máximo imprevisível. Descartada.
2. **Retry e fallback na aplicação**: a aplicação conheceria destinos físicos, o que a ADR 0005 proíbe.
3. **Retry e fallback só no gateway; a aplicação só limita quanto espera e traduz a falha**.

## Decisão

Opção 3. Onde mora cada mecanismo:

| Mecanismo | Onde | Configuração |
|---|---|---|
| Timeout por destino | gateway | `litellm_params.timeout` (F1, F3, F4) e `stream_timeout` (F2, até o primeiro byte e entre trechos) em `gateway/config.yaml` |
| Timeout do cliente por capacidade | app | `GATEWAY_TIMEOUTS_S` em `app/helpdesk/main.py`: 14 s (F1), 14 s (F4), 20 s por leitura (F2), 60 s por lote (F3) |
| Retry | só gateway | `model_group_retry_policy` nos primários: 1 retry para `InternalServerError`, `ServiceUnavailableError` e `RateLimitError`; `TimeoutErrorRetries: 0`; `num_retries: 0` nos grupos `-fallback` e `-weak` |
| Sem retry no SDK | app | `OpenAI(..., max_retries=0)` em `adapters/gateway.py` |
| Backoff | gateway (LiteLLM) | `Retry-After` do provider quando houver (o `429` simulado manda `2`), senão 0,5 s × 2^n; sempre com até 0,75 s de jitter |
| Cooldown | desligado | `disable_cooldowns: true`. Com um destino por grupo, cooldown só tiraria o primário de rota por alguns segundos, e o número de tentativas passaria a depender de requisições anteriores |
| Fallback técnico e fraco | gateway | `router_settings.fallbacks` (ADR 0007) |
| Erro explícito | app | o adaptador traduz toda falha em `ModelUnavailableError(detail)`, e o `main` responde `503 {"detail"}` (ADR 0009) |
| Cancelamento na desistência (F2) | app + gateway | a rota SSE fecha o stream do gateway num `finally`; o LiteLLM cancela a chamada ao provider |
| Prazo, cancelamento e failed (F3) | app | `report_jobs`: primeira falha definitiva cancela os lotes pendentes; watchdog de 300 s (ADR 0006) |

**Timeout não repete no mesmo destino**: a tentativa travada já consumiu a maior fatia do orçamento, e um destino travado tende a continuar travado. O próximo passo útil é trocar de destino.

**Número máximo de tentativas por destino** (primário / fallback / fraco):

| Capacidade | Timeout por destino | Tentativas | Pior caso no gateway | Timeout da app |
|---|---|---|---|---|
| `ticket-classifier` (F1) | 2,0 s / 2,0 s / 1,2 s | 2 / 1 / 1 | 2 × 2,0 + 2 × 2,75 + 2,0 + 1,2 = **12,7 s** | 14 s |
| `order-extractor` (F4) | 2,0 s / 2,0 s / — | 2 / 1 / — | 9,5 + 2,0 = **11,5 s** | 14 s |
| `reply-writer` (F2) | `stream_timeout` 3 s / 3 s / 2 s | 2 / 1 / 1 | até o 1º trecho: 2 × 3 + 2 × 2,75 + 3 + 2 = **16,5 s** | 20 s por leitura |
| `topic-summarizer` (F3) | 14 s / 14 s / 5 s | 2 / 1 / 1 | por lote: 2 × 14 + 2 × 2,75 + 14 + 5 = **52,5 s** | 60 s por lote |

- **Regra do pior caso**: um destino com 2 tentativas custa `2 × timeout + 2 × backoff`. O LiteLLM dorme um backoff também depois da última tentativa, antes do fallback (L1, ADR 0003). O backoff máximo é 2,75 s (`Retry-After: 2` + 0,75 de jitter).
- **Regra do timeout da app**: ele fica **acima** do pior caso do gateway, para a app nunca desistir enquanto o gateway ainda pode resolver, e **abaixo** dos 30 s da borda onde ela está no caminho (F1, F2, F4). A F3 roda em segundo plano, sem a borda, e pode esperar 60 s.
- **Por que 2,0 s em F1/F4**: dá ~1,8× de folga sobre a chamada medida (~1,1 s). Com 2,5 s e 1,5 s (primeira versão), o pior caso da F1 dava 14,5 s, colado nos 15 s. Foi a L1 que obrigou a reduzir.

## Consequências

- **Positivas**:
  - O número de chamadas ao provider por requisição é previsível e aparece em `/admin/calls`: no máximo 4 (F1, F2, F3 por lote) ou 3 (F4).
  - Nenhuma feature termina em `504`.
  - Os dois providers fora dão `503` explícito em ~2,5 s.
- **Custos**:
  - Um primário só lento, que responderia em 2,5 s, é abandonado aos 2,0 s em F1/F4 e cai no fallback.
  - O orçamento depende de um comportamento da ferramenta (L1): ao atualizar o LiteLLM, refazer as provas.
  - Sem cooldown, um primário fora continua recebendo 2 tentativas em toda requisição. É mais custo de latência (~1 a 2,5 s por requisição), em troca de um comportamento determinístico.

## Evidência

- Orçamento e pior caso: [resilience.md, seção 2](../evidence/resilience.md#2-orçamento-de-latência); F2 em streaming: [resilience.md, seção 7](../evidence/resilience.md#7-etapa-6-o-que-mudou-com-streaming-f2-e-assíncrono-f3).
- 2 tentativas no primário e backoff de 0,72 s a 1,24 s: [prova 2](../evidence/resilience.md#prova-2-primário-em-500-fallback-técnico-em-cada-capacidade). `Retry-After` respeitado (2,44 s): [prova 5](../evidence/resilience.md#prova-5-429-no-primário). Timeout sem retry, F1 em 3,3 s: [prova 4](../evidence/resilience.md#prova-4-primário-da-f1-em-timeout).
- `tests/gateway/test_resilience.py`:
  - `test_primario_em_500_cai_no_fallback_tecnico`;
  - `test_429_no_primario_respeita_retry_after_antes_do_fallback`;
  - `test_classificacao_com_primario_em_timeout_responde_em_ate_15_s`;
  - `test_dois_providers_fora_dao_erro_explicito_rapido`.
- `tests/flows/test_flows.py::test_f1_com_primario_em_timeout_responde_em_ate_15_s`.
