# 0006. Escolher o modo de execução de cada feature pelo contrato: F1 e F4 síncronas, F2 em streaming, F3 assíncrona

- Status: aceita
- Data: 2026-12-22
- Nível: solução

## Contexto

Na v1, as quatro features respondiam de forma síncrona, com o resultado inteiro no corpo. A borda (`edge/nginx.conf`, que não pode ser alterada) encerra com `504` qualquer upstream que passe **30 s sem enviar nenhum byte**. Os requisitos de experiência são medidos pela borda:

- F1: resultado completo em até 3 s; até 15 s com o primário em `timeout`.
- F2: primeiro trecho em até 1,5 s, antes da metade do tempo total, e o texto continua até completar.
- F3: o pedido do mês inteiro responde em até 1 s; o relatório com os 5.000 tickets fica disponível depois. Com os dois providers em `error_500`, a tarefa chega a falha visível, com motivo, em até 60 s.

A árvore de decisão usada em cada feature:

1. Alguém está esperando agora?
2. A resposta inteira cabe no orçamento de latência?
3. É consumível aos poucos?

Os contratos de cada modo seguem os "Contratos sugeridos" do enunciado. Os campos adicionais estão documentados na seção "Fluxos" do README.

## Opções consideradas

Para cada feature: **síncrono** (resultado inteiro no corpo), **streaming SSE** (trechos à medida que são gerados) ou **Asynchronous Request-Reply** (`202` + status + resultado). Callback/webhook foi descartado para a F3, porque quem pede "não expõe callback". Fila, worker e banco para a F3 foram considerados e descartados (ver F3).

## Decisão

### F1 Classificar ticket: síncrona

- **Contrato (enunciado)**: "Roda na abertura do ticket, com o cliente esperando a confirmação na tela. Saída curta, de valores fixos."
- **Alguém está esperando agora?** Sim: o cliente, na tela de abertura.
- **Cabe no orçamento de latência?** Sim. A chamada leva ~1,1 s no `large`, e o requisito é 3 s. No pior caso do gateway (primário com 2 tentativas, fallback e fraco), são 12,7 s, abaixo dos 15 s com o primário em `timeout` e dos 30 s da borda (ADR 0008).
- **É consumível aos poucos?** Não: são dois valores fixos (`category`, `priority`), que só têm sentido inteiros e depois de validados contra a lista permitida.
- **Decisão**: síncrona, **sem mudança de contrato**: `POST /tickets/classification` → `200 {"ticket_id", "category", "priority"}`.
- **Custo**: nenhum novo. A thread da requisição fica ocupada até 14 s no pior caso (timeout do cliente).

### F2 Sugerir resposta: streaming SSE

- **Contrato (enunciado)**: "O atendente está olhando a tela e começa a ler e editar assim que o texto aparece. Saída longa."
- **Alguém está esperando agora?** Sim: o atendente.
- **Cabe no orçamento de latência?** **Não como resposta inteira.** A geração completa leva ~16 s (613 tokens a ~40 tokens/s; 16,83 s medidos pela borda), mais de 10 vezes o 1,5 s exigido para o primeiro trecho. Na v1, o primeiro byte chegava em 15,96 s, junto com o fim (README, Dor 2). E duas gerações seguidas (primário em `timeout` mais fallback) não cabem nos 30 s da borda: esse era o `503` aos 27 s da L3 (ADR 0003).
- **É consumível aos poucos?** Sim: o atendente lê e edita o texto conforme ele chega.
- **Decisão**: streaming SSE.
- **Contrato implementado**:
  - `200`, `Content-Type: text/event-stream`, eventos `data: {"chunk": "..."}`.
  - Fim com `event: end` + `data: {"ticket_id": "..."}`.
  - Falha depois do primeiro trecho: `event: error` + `data: {"ticket_id": "...", "message": "A geração foi interrompida"}`, e o stream termina.
  - Headers `Cache-Control: no-cache` e `X-Accel-Buffering: no`, porque o `edge/nginx.conf` não desliga o `proxy_buffering`.
- **Primeiro trecho antes de abrir o SSE**: a rota obtém o primeiro trecho e só então envia os headers (`app/helpdesk/main.py::suggest_reply`). Se nenhum destino gerar texto, a resposta é `503 {"detail": ...}`, igual a F1/F4, e a tabela de fallback da F2 fica igual à das outras.
- **Sem fallback no meio do stream**: o router do LiteLLM só faz fallback antes do primeiro trecho, então o texto nunca é uma emenda de dois modelos. Com `midstream_error` no primário, o atendente recebe o texto parcial e o `event: error`, e pede de novo.
- **Timeouts**:
  - No gateway: `stream_timeout` 3 s / 3 s / 2 s (primário / fallback / fraco), contado até o primeiro byte e entre trechos.
  - Na app: 20 s por leitura.
  - Pior caso até o primeiro trecho: 16,5 s. Depois dele chega um trecho a cada ~25 ms, longe dos 30 s sem bytes da borda.
- **Custo**:
  - O contrato mudou: o cliente consome SSE e junta os trechos, e a suíte de caracterização da `main` foi atualizada para isso.
  - Um erro no meio da geração não é recuperado.
  - A app precisou fechar explicitamente o stream do gateway quando o cliente desiste. Sem isso, a geração ia até o fim para ninguém.

### F3 Relatório de temas: Asynchronous Request-Reply, com estado em memória

- **Contrato (enunciado)**: "O mês inteiro são 5.000 tickets. Quem pede é um painel interno no navegador, que não expõe callback. Ninguém fica esperando olhando para ele."
- **Alguém está esperando agora?** Não.
- **Cabe no orçamento de latência?** **Não, em nenhum orçamento síncrono.** São 5.000 tickets em lotes de 150, ou seja, 34 lotes de ~9,8 s. Em sequência, ~5,5 min; na v1, a borda respondia `504` aos 30 s e a app seguia chamando o provider por mais ~5 min (README, Dor 1). Mesmo em paralelo, o mês levou 39,9 s a 41,5 s, contra o 1 s exigido para aceitar o pedido.
- **É consumível aos poucos?** Não: o relatório soma contagens de todos os lotes e corta os exemplos em 3 na ordem dos lotes, e um relatório parcial teria contagens erradas.
- **Sem callback**: o painel no navegador consulta o status (polling).
- **Decisão**: Asynchronous Request-Reply, em processo, com estado em memória no componente `report_jobs` (ADR 0009).
- **Contrato implementado**:
  - `POST /reports/topics` valida a entrada (`start > end` continua `422`, com o mesmo `detail`) e responde `202 {"id", "state": "pending"}` com `Location: /reports/topics/status/{id}` e `Retry-After: 5`. A leitura dos tickets acontece em segundo plano.
  - `GET /reports/topics/status/{id}`:
    - `200 {"state": "pending"|"running", "progress": "n/total"}`, com `Retry-After: 5`;
    - `200 {"state": "failed", "reason": "..."}`;
    - `303` com `Location: /reports/topics/{id}` quando pronto;
    - `404` para id desconhecido.
  - `GET /reports/topics/{id}`: `200` com o `TopicsReport` da v1 quando pronto; `409` antes disso ou se falhou; `404` para id desconhecido.
- **Paralelismo**: 10 lotes simultâneos (`MAX_PARALLEL_BATCHES`), num pool único para todas as tarefas.
  - 10 lotes de ~10 s dão ~60 req/min, um quinto do `rpm_limit` de 300 da chave da app.
  - O mês sai em 4 rodadas (34 lotes).
  - A junção é na **ordem dos lotes**, nunca na de término.
- **Timeout do cliente por lote: 60 s**. Sem a borda no caminho, ele fica acima do pior caso do gateway para o `topic-summarizer` (52,5 s, ADR 0008). A app nunca desiste de um lote que o gateway ainda pode resolver.
- **Garantia de `failed` em até 60 s, e de que a tarefa nunca fica presa em `running`**:
  1. **O caminho real de falha é por lote.** O adaptador só levanta `ModelUnavailableError` depois que o gateway esgotou primário, fallback e fraco.
     - Com os destinos travados em `timeout`, isso leva 14 + 14 + 5 = **33 s** (timeout não repete; L1 não se aplica sem retry).
     - No pior caso estrito do orçamento (`500` lentos no primário), 52,5 s.
     - Acima disso, o timeout de 60 s do cliente encerra o lote do mesmo jeito.
     - Com os dois providers em `error_500`, cada destino falha na hora: o primeiro lote falhou em 2,64 s a 3,94 s.
  2. **A primeira falha definitiva encerra a tarefa.** A thread da tarefa espera os lotes com `FIRST_EXCEPTION`. Ao ver a primeira falha, cancela os lotes que ainda não começaram e marca `failed` com o motivo, por exemplo `"Serviço de IA indisponível no momento (lote 10 de 34)"`. Os lotes já em andamento terminam e são descartados (no máximo 10).
  3. **A primeira rodada começa no `202`.** Com o pool livre, os 10 primeiros lotes começam imediatamente. Então a primeira falha definitiva, e com ela o `failed`, acontece em no máximo ~60 s depois do pedido.
  4. **O watchdog de 300 s (`REPORT_DEADLINE_S`) é só rede de segurança.** Ele cobre uma tarefa que **ainda progride**, isto é, lotes que terminam com sucesso, mas devagar. No pior caso legítimo, 4 rodadas × 60 s = 240 s < 300 s, então o watchdog não dispara numa tarefa saudável. Se disparar, a tarefa vai a `failed` com "Prazo máximo do relatório excedido".
  5. **Duas redes a mais**:
     - Uma exceção inesperada na thread da tarefa vira `failed` ("Erro interno ao gerar o relatório").
     - Se a própria thread morrer, a consulta de status marca `failed` ao encontrar a tarefa em andamento 5 s depois do prazo (`WATCHDOG_GRACE_S`).

     Nenhum caminho deixa a tarefa em `running` para sempre.
- **Sem fila, worker ou banco**: o requisito é aceitar em 1 s e entregar depois, e sobreviver a reinício não é requisito. Um worker com fila e banco seriam três peças a mais, cada uma com seu ADR, para um ganho fora do escopo.
- **Custos**:
  - **Reiniciar a aplicação perde as tarefas** em andamento e os resultados. O painel recebe `404` e pede de novo.
  - O estado vive num único processo: a aplicação não pode ter mais de uma réplica atrás da borda sem afinidade, porque o status poderia cair em outra réplica.
  - Tarefas terminadas ficam 1 h em memória (`REPORT_RETENTION_S`).
  - O pool é compartilhado: um segundo relatório espera vaga atrás do primeiro, e a garantia de 60 s do item 3 vale com o pool livre. Com os providers fora, as tarefas anteriores também falham rápido e liberam o pool.

### F4 Extrair dados do pedido: síncrona

- **Contrato (enunciado)**: "Alimenta uma automação de troca e devolução sem revisão humana. Um campo errado gera uma troca errada, que custa frete, estoque e cliente."
- **Alguém está esperando agora?** Sim: a automação, que só segue com o resultado na mão.
- **Cabe no orçamento de latência?** Sim. A chamada leva ~1,1 s; o pior caso do gateway é 11,5 s e o timeout da app é 14 s, abaixo dos 30 s da borda.
- **É consumível aos poucos?** Não: a automação precisa do resultado inteiro e **validado**. O formato `#NNNNNN` do `order_number` é conferido antes de responder (`502` se inválido). Um `order_number` pela metade não serve para nada.
- **Decisão**: síncrona, **sem mudança de contrato**: `POST /tickets/extraction` → `200 {"ticket_id", "order_number", "product"}`.
- **Custo**: o mesmo da F1.

## Consequências

- **Positivas**:
  - Nenhum fluxo termina em `504` da borda.
  - F2 mostra texto em ~0,94 s, em vez de 16 s.
  - F3 aceita o mês em milissegundos e fica pronta em ~40 s, em vez de nunca chegar.
  - F1 e F4 continuam com o contrato da v1.
- **Custos**:
  - Dois contratos novos (F2 e F3) para os clientes adotarem.
  - Estado da F3 só em memória.
  - Um erro no meio da F2 não é recuperado.

## Evidência

- Requisitos de experiência medidos pela borda: [flows.md, requisitos](../evidence/flows.md#requisitos-de-experiência) e `tests/flows/test_flows.py`:
  - `test_f1_responde_em_ate_3_s` (1,18 s a 1,20 s);
  - `test_f1_com_primario_em_timeout_responde_em_ate_15_s` (3,19 s a 3,31 s);
  - `test_f2_primeiro_trecho_cedo_e_texto_ate_o_fim` (0,94 s de 16,83 s);
  - `test_f2_com_erro_no_meio_do_stream_termina_com_event_error`;
  - `test_f3_mes_inteiro_aceito_em_ate_1_s_e_pronto_depois` (`202` em 7 ms; pronto em 39,9 s a 41,5 s; 34 chamadas `topics`);
  - `test_f3_com_os_dois_providers_fora_chega_a_failed_em_ate_60_s` (2,64 s a 3,94 s).
- Contrato SSE e assíncrono: `tests/characterization/test_f2_reply_suggestion.py` e `test_f3_topics_report.py`.
- F2: [normal](../evidence/flows.md#normal), [`midstream_error`](../evidence/flows.md#midstream_error-no-primário), [primário em `timeout`](../evidence/flows.md#primário-em-timeout), [`503` antes do SSE](../evidence/flows.md#os-dois-providers-em-500-503-antes-de-abrir-o-sse).
- F3: [mês inteiro](../evidence/flows.md#mês-inteiro), [failed](../evidence/flows.md#os-dois-providers-em-500-failed), [estados e erros](../evidence/flows.md#erros-de-entrada-e-estados).
- Valores no código: `app/helpdesk/main.py` (`GATEWAY_TIMEOUTS_S`, `MAX_PARALLEL_BATCHES = 10`, `REPORT_DEADLINE_S = 300.0`, `REPORT_RETENTION_S = 3600.0`, `STATUS_RETRY_AFTER_S = "5"`) e `app/helpdesk/report_jobs.py` (`WATCHDOG_GRACE_S = 5.0`, `FIRST_EXCEPTION`).
