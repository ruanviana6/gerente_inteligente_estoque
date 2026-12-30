---
name: sync-supabase-worker
description: Manter, diagnosticar e evoluir o worker de sincronização automática GestãoClick -> Supabase (fluxo fetch -> stage -> commit, diagnóstico seguro, lotes/retry e agendamento no GitHub Actions).
---

# Sync Supabase Worker

Use esta skill ao trabalhar em `sincronizacao/automatic.py`, `sincronizacao/service.py`, `scripts/run_sync.py`, `integracoes/catalog_full.py` ou `.github/workflows/sincronizacao.yml`.

## Fluxo transacional (`fetch -> stage -> commit`)

O worker processa uma janela autorizada por vez, fora da navegação do Streamlit e usando apenas a biblioteca padrão do Python:

1. **Reserva e autorização (`claim` / `authorize`)**: chama `sync_job_claim` e revalida vínculo de organização, fonte, Loja `416023` e `contract_hash` via `sync_job_step(action="authorize")` usando o segredo delegado (`SYNC_JOB_SECRET`), nunca `service_role` nem senha Master.
2. **Fetch e reconciliação (`read` / `reconcile`)**: lê os registros do GestãoClick exclusivamente via `GET` dentro do orçamento de tempo/requisições, reconcilia quantidades líquidas, ordena por `(document_id, line_id)` e calcula o `content_hash` SHA-256 determinístico.
3. **Stage paginado (`begin` / `stage` / `preview`)**: inicia a execução (`begin`), envia páginas de 100 linhas (`stage`) para a área temporária e confere contagem e soma líquida (`preview`) antes de promover qualquer dado.
4. **Commit, catálogo e avanço (`commit` / `catalog` / `finish`)**:
   - Promove o lote de vendas (`commit` com `p_coverage_confirmed=False`).
   - Atualiza o snapshot completo do catálogo (`sync_job_catalog`) conferindo contagem total e soma de estoque.
   - Só avança o checkpoint no banco em `finish`, após confirmação explícita de vendas e catálogo. Se o lote de vendas já estiver `completed` em uma retomada (`resumed=True`), o worker pula nova leitura de vendas no ERP e conclui apenas catálogo + `finish`.

## Diagnóstico seguro (zero vazamento)

- Em falhas de execução em `sincronizacao/automatic.py`, emita em `stderr` **somente** o envelope técnico estruturado:
  - `diag_stage`: etapa exata onde ocorreu a interrupção (`claim`, `validate_job`, `authorize`, `read`, `reconcile`, `begin`, `stage`, `preview`, `commit`, `catalog`, `finish`).
  - `diag_type`: nome da classe da exceção (`type(exc).__name__`).
  - `diag_reason`: motivo técnico seguro e truncado (até 180 caracteres), restrito a mensagens internas controladas, códigos HTTP, `SQLSTATE` ou `timeout`.
- Em falhas de configuração em `scripts/run_sync.py`, reporte apenas metadados estruturais do JSON (`invalid_syntax` com linha/coluna, `duplicate_keys`, `top_level_keys`, `size_bytes`), nunca o conteúdo de `SYNC_JOB_CONFIG_JSON`.
- **Proibido**: imprimir `repr` de objetos de configuração, headers, tokens, URLs completas com parâmetros sensíveis ou payloads brutos do ERP/Supabase.

## Controle de lote, orçamento e retry transitório

- **Limites por execução**: janela máxima de `MAX_BATCH_DAYS = 30`, orçamento total de `MAX_JOB_SECONDS = 180`, `timeout_seconds = 10`, `max_pages = 100`, `max_requests = 150` e `max_records = 10000` (catálogo limitado a `700 KB` por payload RPC).
- **Falhas transitórias (rede, HTTP 5xx/429, timeout ou SQL transitório)**: não faça loops longos que estourem o job nem promova dados parciais. Registre `fail` no lease quando houver `claim_token` válido e encerre com código de saída `1`; o checkpoint permanece intacto para retomada limpa no próximo ciclo de 15 minutos.
- **Concorrência**: o workflow usa `concurrency: group: sincronizacao-gestaoclick` com `cancel-in-progress: false` para nunca interromper um commit em andamento.

## Agendamento operacional

Definido em `.github/workflows/sincronizacao.yml`:

- **Horário comercial**: a cada 15 minutos das `08:00` às `18:00` em Fortaleza (`UTC-3`), mapeado nos crons `*/15 11-20 * * *` e `0 21 * * *` (UTC).
- **Branch executada**: o arquivo de cron precisa existir na branch padrão para agendamento pelo GitHub, mas faz checkout explícito de `ref: implementacao/web-supabase` com `persist-credentials: false`.
- **Modos**:
  - `python -m scripts.run_sync --check`: valida sintaxe e contrato de `SYNC_JOB_CONFIG_JSON` sem acessar a rede.
  - `python -m scripts.run_sync --run`: executa uma janela quando `vars.SYNC_SCHEDULER_ENABLED == 'true'` (via `schedule` ou `workflow_dispatch` com `mode=run`).
