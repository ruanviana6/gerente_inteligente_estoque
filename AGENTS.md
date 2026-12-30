# AGENTS.md — Central de Inteligência de Estoque Flatter

Guia operacional para agentes de programação neste repositório (`ruanviana6/gerente_inteligente_estoque`). Priorize soluções enxutas, determinísticas, práticas e seguras que funcionem no dia a dia sem burocracia para o usuário.

## Objetivo operacional (5 pilares)

1. **Dados ao vivo, sem trabalho manual**: sincronização automática do GestãoClick a cada 15 minutos no horário comercial (`08:00–18:00` Fortaleza / `UTC-3`) e atualização automática dos quadros em tela a cada 5 minutos por padrão (`run_every=300`), sem exigir cliques manuais em atualizar catálogo, janelas de 7 dias ou reativação de opções.
2. **Números confiáveis e iguais ao GestãoClick**: `Visão Geral`, `Estoque`, `Reposição Inteligente`, `Expedição` e `Inteligência Comercial` leem da mesma base sincronizada no Supabase e exibem o `codigo` comercial do pedido que bate com o ERP.
3. **Decisão rápida de estoque e compras**: leitura imediata de saldo disponível, itens em separação, giro (Curva ABC), previsão de demanda e sugestão auditável de quando/quanto repor, com regras de reposição e relatórios diretos.
4. **Praticidade e experiência fluida**: sessão persistente mesmo após `F5`, navegação sem erros pelas 9 abas (`Visão Geral`, `Estoque`, `Reposição Inteligente`, `Inteligência Comercial`, `Expedição`, `Transportadoras`, `Automação / Notas Fiscais`, `Relatórios` e `Administração`), zero checkboxes repetidos de autorização e identidade visual escura limpa da marca.
5. **Segurança sem dor de cabeça**: integração estritamente somente leitura com o GestãoClick, credenciais isoladas nos Secrets e módulo fiscal travado em modo seguro/DEMO até homologação explícita.

## Arquitetura resumida

- **Aplicação Web**: Streamlit Community Cloud publicado a partir da branch `implementacao/web-supabase` (`app.py` -> `web/ui.py`), com tema Stitch dark graphite + terracotta (`web/theme.py`) e sessão persistente via cookie opaco + tokens cifrados no backend (`web/browser_session.py`, `web/persistent_sessions.py`).
- **Banco e Autenticação**: Supabase (PostgreSQL + Supabase Auth + RLS ativo por organização/permissão). O Supabase é a **fonte única de verdade** operacional para todas as abas.
- **Integração ERP**: API REST GestãoClick (`https://api.gestaoclick.com`), **Loja `416023`** (Flagship - Flatter), cliente `GET`-only validado por contrato (`integracoes/gestaoclick.py`, `integracoes/catalog_full.py`).
- **Worker de Sincronização**: GitHub Actions em `.github/workflows/sincronizacao.yml` executando `python -m scripts.run_sync --run` (`sincronizacao/automatic.py`) a cada 15 minutos das `08:00` às `18:00` no fuso de Fortaleza (`UTC-3` / `11:00–21:00 UTC`), usando biblioteca padrão Python e credencial delegada (`SYNC_JOB_CONFIG_JSON`).

## Regras inegociáveis

1. **GestãoClick somente leitura (`GET`)**: nunca criar, editar, baixar, cancelar ou excluir produtos, saldos, vendas, pedidos, clientes ou notas fiscais no ERP. Métodos de mutação HTTP (`POST`, `PUT`, `PATCH`, `DELETE`) contra o GestãoClick são proibidos; `tipo=vendas_balcao` permanece recusado.
2. **Zero vazamento de segredos ou dados sensíveis**: jamais registrar, imprimir, versionar ou expor chaves do Supabase, tokens GestãoClick, `SYNC_JOB_CONFIG_JSON`, payloads brutos de clientes, CNPJs reais ou `.env` em código, testes, logs, mensagens de erro ou descrições de PR.
3. **Automação / Notas Fiscais em modo manual/DEMO**: o módulo fiscal (`fiscal/`, `web/fiscal_page.py`, `supabase/functions/fiscal-demo/`) permanece em modo seguro/DEMO; nenhuma flag pode habilitar emissão fiscal automática no ERP.
4. **CI verde obrigatório antes do merge**: nenhuma PR pode ser mesclada com checks pendentes, cancelados ou vermelhos nos workflows do GitHub Actions (`Testes Python` e `Desempenho e interface Flatter`).
5. **Sem checkboxes burocráticos de autorização**: telas operacionais e quadros sincronizados devem abrir prontos para uso conforme as permissões da conta (RLS/Auth), sem exigir confirmações manuais repetitivas a cada navegação.
6. **Supabase como fonte única de verdade**: todas as visões analíticas e operacionais devem partir dos dados sincronizados no Supabase. Não reter catálogos/relatórios em `st.session_state` legado nem tornar o upload manual de CSV requisito para operar o sistema.

## Mapa do código e Skills especializadas

- `motor.py`, `reposicao/`, `previsao/`, `analytics/`: regras determinísticas de demanda, cobertura, semáforo, Curva ABC e sugestão de compra (não duplicar cálculos na camada Streamlit).
- `integracoes/` e `sincronizacao/`: cliente `GET`-only do GestãoClick, reconciliação e worker de sincronização em lotes.
- `web/`: autenticação, autorização, sessões persistentes, tema Stitch e páginas das 9 abas.
- `supabase/migrations/` e `tests/sql/`: schema aditivo (nunca editar migrações já aplicadas), RPCs fechadas e suíte SQL de RLS/concorrência.

Consulte as skills modulares em `.agents/skills/` antes de atuar em cada frente:
- [`.agents/skills/sync-supabase-worker/SKILL.md`](.agents/skills/sync-supabase-worker/SKILL.md): worker `fetch -> stage -> commit`, diagnóstico seguro, lotes/retry e cron.
- [`.agents/skills/streamlit-stitch-ui/SKILL.md`](.agents/skills/streamlit-stitch-ui/SKILL.md): paleta Stitch, navegação `_pagina_pendente`, auto-refresh 5 min, seletores Playwright e sessão no navegador.
- [`.agents/skills/gestaoclick-readonly/SKILL.md`](.agents/skills/gestaoclick-readonly/SKILL.md): endpoints `GET` permitidos, status da Loja `416023` e exibição do `codigo` comercial vs. `id` interno.
- [`.agents/skills/pr-ci-workflow/SKILL.md`](.agents/skills/pr-ci-workflow/SKILL.md): validação local, leitura de falhas no Actions, resolução de reviews e gate de merge.

## Validação padrão e convenções de PR

Antes de abrir ou atualizar qualquer Pull Request:

```bash
ruff check .
python -m pytest
```

- **Idioma e código**: comunicação, comentários não óbvios e docstrings sempre em **português brasileiro** claro e direto. Não use travessão (`—`) no `README.md`.
- **Branch-alvo**: abra PRs enxutas e focadas apontando para `implementacao/web-supabase`, preenchendo `.github/pull_request_template.md`.
- **Testes**: toda alteração de regra de negócio, sincronização, segurança ou fluxo de UI exige teste correspondente em `tests/` (e validação Playwright em `scripts/validar_interface_*.py` quando houver impacto visual ou de seletores).
