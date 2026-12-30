# ROADMAP.md — Central de Apoio à Decisão Operacional Flatter

Plano arquitetural consolidado para evoluir o `gerente_inteligente_estoque` (branch `implementacao/web-supabase`) de um painel de consulta sincronizado para um **sistema enxuto de apoio à decisão operacional** para a **Loja `416023` (Flagship - Flatter)**, preservando segurança, desempenho e simplicidade no dia a dia.

> Consulte [`AGENTS.md`](AGENTS.md) para regras inegociáveis e `.agents/skills/` para os procedimentos operacionais de sincronização, interface Stitch, leitura GestãoClick e CI/PR.

---

## 1. Premissa central do negócio: fábrica própria

A operação da Flatter é **verticalizada**: não existem fornecedores externos além da **própria fábrica** abastecendo a Loja `416023`.

- **Fora de escopo (descartado):** cotação, comparação de preços entre fornecedores, ranking de fornecedores externos e ruptura atribuída a fornecedor externo.
- **Adaptações de planejamento:**
  - *Lead time de fornecedor* → **lead time de fábrica** (tempo de produção + transferência até o estoque da loja).
  - *Pontualidade de fornecedor* → **aderência ao prazo de entrega da produção interna**.
  - *Sugestão / simulador de compras* → **fila de prioridade e simulador de lote de produção** (o que a fábrica deve produzir primeiro quando a capacidade é limitada).

---

## 2. Regras inegociáveis de arquitetura e segurança

1. **GestãoClick somente leitura (`GET`):** nenhuma rotina cria, edita, baixa estoque, altera situação ou emite nota fiscal no ERP; `tipo=vendas_balcao` permanece recusado.
2. **Zero baixa dupla:** leitura de vendas, mudança de `Em separação` → `Concretizada` ou consulta fiscal jamais descontam estoque novamente sobre o saldo oficial sincronizado.
3. **Sem inventar dados ausentes:** estados sem confirmação explícita (ex.: despacho, entrega, data exata de transição no ERP) nunca são exibidos como concluídos ou exatos.
4. **Idempotência e preservação histórica:** reprocessar uma janela ou receber evento repetido não duplica linhas nem apaga histórico (`sales_line_versions`, `audit_events`).
5. **Supabase como fonte única de verdade:** nenhuma tela operacional deve depender de `st.session_state` volátil ou upload manual de CSV.
6. **Camadas separadas:** regras determinísticas, estatísticas e de planejamento ficam em módulos Python puros (`motor.py`, `analytics/`, `previsao/`, `reposicao/`), separados da camada Streamlit (`web/`).
7. **Sincronização e UX:** worker automático a cada 15 min no horário comercial (`08:00–18:00` Fortaleza / `UTC-3`), auto-refresh de 5 min ativo por padrão, paleta Stitch dark graphite + terracotta, layout responsivo (desktop `1440px` e celular `390px`) e zero checkboxes burocráticos.
8. **Segurança e CI:** credenciais isoladas fora do código/logs/PRs, `Automação / Notas Fiscais` travada em modo manual/DEMO até homologação formal e nenhum merge sem todos os checks do GitHub Actions verdes.
9. **Auditoria enxuta:** registrar somente metadados necessários à rastreabilidade (data, origem, referência, status, contagem de registros e código técnico de erro).

---

## 3. Diagnóstico técnico do repositório atual

### Pontos sólidos
- **Worker transacional (`sincronizacao/automatic.py`):** fluxo `claim -> authorize -> read -> reconcile -> begin -> stage (50 linhas) -> preview -> commit -> catalog -> finish`, com retry controlado para falhas transitórias, limpeza de staging órfão e diagnóstico seguro (`diag_stage`, `diag_type`, `diag_reason`, `diag_http_status`, `diag_sqlstate`).
- **Base unificada no Supabase:** RLS ativo, RPCs fechadas e separação entre `private.*` e `public.*`.
- **Núcleo matemático puro já estruturado:** `motor.py` (média por dias elegíveis e ponto de pedido), `previsao/demanda.py` (Syntetos-Boylan / Croston-SBA + backtest sem ruptura), `reposicao/` (embalagens, regras e cenários).
- **Fluxo operacional principal funcionando:** 9 abas no tema Stitch, `Expedição` com `codigo` comercial, nome do cliente (`customer_name`) e despacho em lote por cliente, `Relatórios` sem erro de widget, `Regras de Reposição` sem CSV e controle de visibilidade de produtos somente no app (`public.inactive_products`, `Administração → Produtos no app`).

### Pontos frágeis / acoplamentos identificados
- **Persistência local em `web/transportadoras.py`:** ainda grava em `data/transportadoras.json` (sistema de arquivos efêmero no Streamlit Cloud; exige backup CSV manual).
- **Caminhos legados com `st.session_state`:** `web/estoque_direto.py` e `web/fila_nativa.py` ainda mantêm leituras sob demanda em memória de sessão, devendo convergir para os snapshots do Supabase.
- **Ausência de snapshot diário histórico automático de estoque:** `private.catalog_stock_current` mantém apenas o retrato atual, e `public.catalog_stock_batches` possui apenas 8 lotes esporádicos (`18/11/2026` a `29/12/2026`), impedindo medir automaticamente quantos dias cada SKU permaneceu zerado no mês.
- **Acoplamento de apresentação em `web/pages.py`:** concentra administração, usuários, regras de reposição, relatórios e auditoria (quebrar gradualmente apenas ao alterar cada módulo, sem reescrita total).
- **Sessão persistente (`F5`):** os logs do Supabase registram `403` em `persistent_register` por divergência de `SUPABASE_BACKEND_SECRET` entre os Secrets do Streamlit Cloud e `private.backend_credentials` (ação operacional do proprietário no painel do Streamlit).
- **Cálculo comercial em lote:** `commercial_insights` (`Clientes`, `Cidades`, `Produtos Juntos`) ainda não possui agendamento recorrente automático equivalente ao worker de vendas/catálogo.

---

## 4. Validação da integração GestãoClick e Supabase

### 4.1 Comportamento real dos status (`6548068`, `6548069`, `6548070`) e os 3 saldos

Fotografia real medida no Supabase (`csiqpzoudruzppfbpqqx`, janela a partir de `30/11/2026`):

| `situacao_id` | Status interno | Linhas | Pedidos | Unidades líquidas | Papel operacional |
| :--- | :--- | ---: | ---: | ---: | :--- |
| `6548070` | `completed` (Concretizada) | 7.290 | 866 | 17.541 | Venda efetivada; compõe demanda fechada, giro e Curva ABC. |
| `6548068` | `separating` (Em separação) | 214 | 16 | 1.142 | Pedido comprometido na expedição; compõe demanda fechada observada. |
| `6548069` | `potential` (Em andamento) | 232 | 20 | 813 | Demanda potencial aberta; **não** baixa saldo nem entra na Curva ABC. |

Catálogo atual sincronizado (`private.catalog_stock_current`): **249 produtos ativos** (`191` com saldo > 0, `58` zerados, `10` sem categoria no ERP), totalizando **54.940 unidades** no saldo oficial retornado pelo ERP.

**Fórmula dos 3 saldos implementada em [`analytics/giro_abc.py`](analytics/giro_abc.py) (`calcular_saldos_sku`, `separacao_ja_baixa_estoque=True`):**
- **Estoque Comprometido:** unidades em `6548068` (Em separação). Já descontado do saldo oficial informado pelo ERP — não baixar duas vezes.
- **Estoque Disponível:** saldo oficial retornado pelo GestãoClick (`saldo_erp`), livre para novas vendas.
- **Estoque Físico estimado:** `saldo_erp + em_separacao` (fisicamente presente antes do despacho).
- **Demanda Potencial (sensibilidade):** unidades em `6548069` (Em andamento). Exibida separadamente e em `disponivel_apos_potencial = max(0, saldo_erp - em_andamento)`.

> **Conferência recomendada no GestãoClick:** validar na tela de situações de venda da Loja `416023` a flag **"Lançar estoque"** de `6548068`, `6548069` e `6548070`. Se `6548068` deixar de baixar estoque no ERP, basta acionar `separacao_ja_baixa_estoque=False` no cálculo centralizado.

### 4.2 Eventos e datas reais disponíveis (fluxo WMS adaptado)

| Etapa do fluxo de referência | Fonte real disponível hoje | Limitação / regra de honestidade |
| :--- | :--- | :--- |
| Entrada / validação | `GET /vendas` (`data`, `codigo`, `situacao_id`, `nome_cliente`, `produtos[]`) | A API **não** devolve `source_updated_at` nem hora exata da venda. |
| Liberação / Picking | `private.pedidos_separacao` (`6548068`) + `sales_line_versions.observed_at` | `36.660` versões e `59` pedidos já têm transição observada entre syncs — rotular como janela observada, nunca como timestamp exato do ERP. |
| Conferência | `private.conferencia_itens` (`itens`, `valores`, `atualizado_em`) | `0` registros ainda; não exibir acuracidade real enquanto vazio. |
| Packing / Separação pronta | `private.expedicoes.separado_em` | `0` registros ainda; diferencia pedido separado de despachado. |
| Despacho | `private.expedicoes.despachado_em`, `envio`, `detalhe` | `0` registros ainda; nunca marcar como despachado sem registro ou saída de `6548068`. |
| Ocorrências / atrasos | `private.expedicao_observacoes` | `0` registros ainda; aging pode ser medido desde `data_pedido` em dias úteis (Fortaleza). |
| Acompanhamento / encerramento | Mudança observada para `6548070` na sync | Sem confirmação externa de entrega ao cliente, não exibir como "entregue". |

### 4.3 Demanda censurada (2 níveis, sem inventar vendas perdidas)

Base real disponível: **71 dias distintos de venda** (`01/10/2026` a `29/12/2026`), **8 lotes históricos** em `catalog_stock_batches` (`1.980` linhas) e **6 SKUs zerados** hoje que registraram venda nos últimos 30 dias.

- **Nível 1 (ativo na Etapa 1 — `analytics/giro_abc.py`):** sinaliza `demanda_censurada = True` quando um SKU possui venda na janela recente e está com `estoque_disponivel <= 0` (ou `dias_ruptura_por_sku > 0`). Alerta visual explícito na `Previsão de Demanda` e filtro `"Demanda censurada"` na tabela de SKUs, sem inventar unidades perdidas.
- **Nível 2 (Etapa 3):** gravar snapshot diário automático enxuto (`private.catalog_stock_daily_snapshots`, 1 retrato/dia por loja durante o worker — ~249 linhas/dia, < 8 MB/ano) para alimentar `motor.medias_por_produto` e `previsao/demanda.py`, excluindo dias comprovadamente zerados do denominador da média diária e das janelas de backtest.

### 4.4 Menores ajustes estruturais recomendados
1. Isolar novos cálculos em módulos Python puros (`analytics/`, `reposicao/`, `previsao/`), mantendo `web/` restrito a interface e chamadas RPC (padrão aplicado em `analytics/giro_abc.py`).
2. Migrar `data/transportadoras.json` para tabela `public.carriers` no Supabase com RLS e importação única dos dados existentes.
3. Convergir `web/estoque_direto.py` e `web/fila_nativa.py` para leitura primária dos snapshots sincronizados no Supabase, deixando GET direto ao ERP apenas como ação sob demanda.
4. Fatiar `web/pages.py` incrementalmente conforme cada área for evoluída.

---

## 5. Indicadores-chave (GS1, APQC e WMS adaptados à fábrica própria)

| Pilar | Indicador | Situação atual | Etapa alvo |
| :--- | :--- | :--- | :--- |
| Estoque | Os 3 saldos (físico, comprometido, disponível) | Base pronta (`giro_abc.py`) | Etapa 1 |
| Estoque | Giro real (`saídas / saldo`), cobertura em dias e ruptura | Base pronta (`giro_abc.py`) | Etapa 1 |
| Estoque | Acuracidade, estoque parado e capital imobilizado | Parcial (depende de custo/inventário) | Etapa 2 / 3 |
| Expedição | Pedidos atrasados e aging (tempo parado) | Atraso ativo; aging na Etapa 2 | Etapa 2 |
| Expedição | Pedidos atendidos integralmente, acuracidade de separação, divergências | Estrutura `conferencia_itens` pronta | Etapa 2 |
| Expedição | Tempo de separação e tempo de expedição | Estrutura `expedicoes` pronta | Etapa 2 |
| Fábrica própria | Lead time real de produção e aderência ao prazo interno | A estruturar | Etapa 3 |
| Fábrica própria | Demanda censurada (nível diário) e aderência da previsão (WAPE/viés) | Nível 1 na Etapa 1; WAPE em `previsao/` | Etapa 3 |
| Fábrica própria | Rupturas causadas por atraso de reposição interna | A estruturar | Etapa 3 / 4 |

---

## 6. Plano arquitetural em 4 etapas

### Etapa 1 — Confiabilidade operacional e Inteligência Comercial responsiva *(concluída — PR #114)*
- **Entregas:**
  - Auditoria dos 3 saldos e regras de status `6548068` / `6548069` / `6548070` sem baixa dupla.
  - Módulo puro `analytics/giro_abc.py` (formatação pt-BR, 3 saldos, Curva ABC, giro, cobertura, demanda censurada Nível 1 e série cronológica de previsão).
  - Correção da `Previsão de Demanda (Próximos 30 dias)`: eixo X temporal real em Altair (eliminando zigue-zague alfabético `D1`, `D10`..`D19`, `D2`), linha de referência de estoque disponível e aviso de demanda censurada.
  - Redesenho mobile de `Curva ABC & Giro de Estoque`: cards empilhados com barras de progresso sem corte de coluna, KPIs dos 3 saldos e tabela acionável de SKUs por classe (com filtro padrão `"Classe A em risco"` e espaçamento contra sobreposição da barra flutuante no celular).
  - Publicação deste `ROADMAP.md` na raiz.
- **Critério de pronto (DoD):** testes unitários/AppTest cobrindo ordenação cronológica do eixo X, formatação pt-BR, 3 saldos e demanda censurada; validação Playwright em `1440px` e `390px` sem rolagem horizontal nem sobreposição visual; todos os 8 checks do GitHub Actions verdes.

### Etapa 2 — Inteligência de expedição, qualidade cadastral e Transportadoras no Supabase *(concluída)*
- **Entregas:**
  - Painel de pedidos pendentes com **aging** em dias úteis (desde `data_pedido`), filtros rápidos (incluindo calendário brasileiro e data de entrada em separação) e histórico consultável por pedido (`expedicao_historico_pedido`).
  - Painel de **divergências operacionais**, incluindo os SKUs sem categoria no GestãoClick e diferenças registradas em `private.conferencia_itens` (`expedicao_divergencias`).
  - Indicadores de atendimento e tempos reais **somente** sobre registros confirmados em `private.expedicoes` (`analytics/expedicao_inteligencia.py`).
  - Migração de `web/transportadoras.py` (`data/transportadoras.json`) para tabela `public.carriers` no Supabase com RLS, RPCs fechadas (`carriers_list`, `carriers_upsert`, `carriers_delete`, `carriers_import`) e importação segura de CSV.
- **Critério de pronto (DoD):** migração SQL aditiva testada com RLS, CRUD de transportadoras persistindo após logout/F5/reboot, aging e divergências validados com testes unitários e AppTest, CI 100% verde.

### Etapa 3 — Inteligência de fábrica própria (produção interna)
- **Entregas:**
  - Snapshot diário automático enxuto de catálogo (`private.catalog_stock_daily_snapshots`) gravado pelo worker.
  - **Demanda censurada Nível 2** integrada a `motor.medias_por_produto` e `previsao/demanda.py` (WAPE/viés em backtest sem dias de ruptura).
  - **Fila de prioridade de produção** (o que fabricar primeiro com capacidade limitada, cruzando Classe A, cobertura, lead time de fábrica e estoque comprometido).
  - **Simulador de lote de produção** (*"e se a fábrica atrasar X dias?"*, *"e se a demanda subir Y%?"*, respeitando lote mínimo, múltiplo, embalagem e alerta de risco de encalhe).
  - Registro opcional de ordens de produção internas (apenas no Supabase) para medir **lead time real** e **aderência ao prazo interno**.
- **Critério de pronto (DoD):** zero alterações de escrita no GestãoClick; cálculos puros em `reposicao/` e `previsao/` com cobertura de testes; backtest reproduzível sem vazamento futuro; simulador validado em desktop e celular; CI verde.

### Etapa 4 — Inteligência avançada, fiscal e fechamento de segurança
- **Entregas:**
  - **Central de atenção priorizada** na `Visão Geral`: poucos cards acionáveis explicando *o quê*, *por quê*, *qual pedido/SKU afeta* e *qual ação priorizar*.
  - **Detector de anomalias** (picos acima da média, quedas repentinas, pedidos com quantidades atípicas e saltos suspeitos no histórico).
  - **Diagnóstico de causa** relacionando rupturas a pedidos afetados, atrasos de produção interna ou falha de planejamento.
  - Avaliação futura de **GTIN / código de barras** para conferência física na expedição e **homologação fiscal** (mantendo `Automação / Notas Fiscais` em modo manual/DEMO até validação formal com contabilidade).
  - **Fechamento de segurança:** alinhar `SUPABASE_BACKEND_SECRET` no Streamlit Cloud (corrigindo `403` no `F5`), rotacionar credenciais expostas anteriormente (GestãoClick e Supabase no Streamlit Cloud Secrets e `SYNC_JOB_CONFIG_JSON`) e remover a exceção temporária do Pillow (`GHSA-rr9w-vmjp-9cg9` em `.github/workflows/tests.yml`) assim que `Pillow 13.1.0` estiver disponível.
- **Critério de pronto (DoD):** checklist de segurança encerrado sem exceções ativas no CI, logs limpos sem `403` em `persistent_register`, todas as abas responsivas e auditadas.
