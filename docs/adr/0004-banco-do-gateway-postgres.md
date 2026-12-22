# 0004. Dar ao gateway um Postgres próprio (serviço `db`) e criar as chaves no entrypoint do gateway

- Status: aceita
- Data: 2026-12-22
- Nível: solução

## Contexto

O enunciado exige um ADR para "cada serviço que você adicionar ao compose além de `app` e `gateway`". O `db` é o único serviço acrescentado.

- **Requisito de origem**: a governança mínima do requisito 5 pede uma chave com orçamento e uma com limite de requisições, e a ADR 0001 pede uma chave virtual para a aplicação.
- **O LiteLLM só tem chaves virtuais com banco**: `/key/generate`, orçamento por chave, gasto acumulado e `/spend/logs` exigem `DATABASE_URL` (Postgres, via Prisma) e `master_key` ([plano, seção 2](../refactoring-plan.md#2-arquitetura-alvo)). Sem banco não há chaves virtuais, nem orçamento ou limite por chave.
- **As chaves precisam existir sem passo manual**: o avaliador sobe tudo com um comando, e a pista do enunciado é que "as chaves precisam ser criadas sem passo manual".
- **Migrações sem internet**: a imagem `v1.102.1` traz o Prisma CLI e 171 migrações empacotadas (`PRISMA_OFFLINE_MODE=true`). Provado numa rede Docker `internal: true`: as migrações rodaram e a chave foi criada ([plano, seção 2](../refactoring-plan.md#2-arquitetura-alvo)).

## Opções consideradas

1. **Sem banco**: só a master key na aplicação.
   - Contras: a aplicação teria a chave de administrador do gateway, e não haveria orçamento nem `rpm_limit`. Não cumpre o requisito 5.
2. **Postgres dedicado ao gateway, com as chaves criadas por um serviço extra de bootstrap** (um container que roda uma vez e sai).
   - Prós: separação clara.
   - Contras: um segundo serviço extra, com seu próprio ADR. A ordem de subida fica frágil: o `app` teria de esperar o fim de um container que sai, e não um healthcheck.
3. **Postgres dedicado ao gateway, com o bootstrap no entrypoint do próprio gateway**.
   - Prós: um único serviço extra (`db`); o gateway só fica saudável quando as chaves existem.
   - Contras: o entrypoint do gateway deixa de ser o da imagem.
4. **Outro banco (ex.: SQLite)**: o `schema.prisma` do LiteLLM na imagem declara `provider = "postgresql"`, e as 171 migrações empacotadas são de Postgres. Trocar de banco exigiria manter um schema próprio.

## Decisão

Opção 3.

- **Serviço `db`**: `postgres:16-alpine`, banco `litellm`, volume `gateway-db` e healthcheck `pg_isready`. Só o gateway o usa: a aplicação não tem banco, e o estado da F3 fica em memória (ADR 0006).
- **Bootstrap**: o entrypoint do gateway é `gateway/bootstrap.py`. Ele usa só a biblioteca padrão e roda com o Python da imagem do LiteLLM. Passos:
  1. Sobe o `litellm` como processo filho.
  2. Espera `/health/readiness` com `db: connected`, por até 660 s (o próprio LiteLLM dá 600 s ao Prisma na primeira subida).
  3. Para cada chave de `gateway/keys.json`: se não existe, cria com `/key/generate`; se existe, manda a `/key/update` **só os campos que divergem** (L5 da ADR 0003).
  4. Grava `/tmp/helpdesk-key-ready`, que o healthcheck do compose exige.
  5. Repassa `SIGTERM`/`SIGINT` ao filho.
- O `app` depende do `gateway` saudável, e o `gateway` do `db` saudável.

## Consequências

- **Positivas**:
  - `docker compose up -d --build --wait` sobe tudo com as chaves prontas.
  - Reiniciar o gateway não duplica chaves nem zera o gasto acumulado (log "já conforme").
  - Mudar a política de uma chave é editar `keys.json` e reiniciar o gateway.
- **Custos**:
  - Mais um serviço com estado. `docker compose down -v` apaga o volume: as chaves são recriadas na subida seguinte, mas o gasto acumulado e o histórico de `/spend/logs` se perdem.
  - Subida a frio mais lenta: as migrações levaram 263 s sem internet e ~48 s com internet. Por isso o `start_period` do healthcheck é 660 s.
  - O entrypoint próprio precisa acompanhar mudanças de API de chaves numa atualização do LiteLLM.

## Evidência

- `compose.yaml` (serviços `db` e `gateway`, `depends_on` com `service_healthy`, healthcheck do gateway exigindo `/tmp/helpdesk-key-ready`).
- Idempotência e prova sem internet: [plano, seção 2](../refactoring-plan.md#2-arquitetura-alvo).
- As três chaves funcionando depois de uma subida do zero (`down -v`): `tests/gateway/test_governance.py` e [resilience.md, seção 5](../evidence/resilience.md#5-governança).
- `docker compose logs gateway | grep bootstrap` mostra "chave helpdesk-app criada" na primeira subida e "já conforme" num restart.
