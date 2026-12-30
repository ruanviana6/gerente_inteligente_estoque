---
name: gestaoclick-readonly
description: Consultar a API REST do GestãoClick em modo estritamente somente leitura (GET) na Loja 416023, mapear status de pedidos e separar codigo comercial de id interno.
---

# GestãoClick Read-Only

Use esta skill ao trabalhar em `integracoes/`, `sincronizacao/`, `web/expedicao.py`, `web/dashboard_page.py`, `web/commercial_page.py` ou qualquer exibição de pedidos, vendas e catálogo vindos do ERP.

## Regra absoluta: somente leitura (`GET`)

- O cliente analítico (`integracoes/gestaoclick.py`) opera **exclusivamente via HTTP `GET`** sobre a base oficial `https://api.gestaoclick.com` (domínios `gestaoclick.com` / `gestaoclick.com.br`), sem seguir redirects e com contrato validado (`ContratoGestaoClick`).
- **Proibido em qualquer hipótese**: implementar ou disparar `POST`, `PUT`, `PATCH` ou `DELETE` no GestãoClick, alterar estoque, editar/criar pedidos ou emitir/cancelar NF-e pelo cliente analítico.
- **Modalidade recusada**: `tipo=vendas_balcao` (PDV) está desativado na operação da Flatter e deve continuar bloqueado no conector e nas prévias.
- **Loja ativa**: **Loja `416023`** (Flagship - Flatter). Sempre filtrar e validar `loja_id = "416023"` conforme o escopo autorizado da organização.

## Endpoints `GET` permitidos

Somente recursos presentes na allowlist `RECURSOS_CONSULTA` e declarados no contrato ativo da conta podem ser consultados:

- `GET /produtos`: catálogo, SKUs, variações e fotografia de saldo da loja (`integracoes/catalog_full.py`, `integracoes/catalog_preview.py`). Não confundir `variacoes[].id` (linha de estoque da variação) com o ID do item de venda.
- `GET /vendas`: pedidos/vendas de produtos paginados (`pagina`, `limite`) e filtrados por loja e janela de datas.
- `GET /lojas`: conferência cadastral do identificador oficial da loja (`integracoes/account_setup.py`).
- `GET /situacoes_vendas`: conferência dos códigos de situação de venda ativos na conta.

*(Probes diagnósticos isolados de leitura em `integracoes/fiscal_read_probe.py` e `integracoes/returns_read_probe.py` também são estritamente `GET` e nunca persistem nem alteram dados no ERP.)*

## Mapeamento de status de vendas (Loja `416023`)

Respeite o mapeamento canônico de `situacao_id` em `GESTAOCLICK_STATUS_MAP_JSON` e o impacto real de cada estado no estoque:

| `situacao_id` | Status interno | Significado no ERP | Regra de negócio no Gerente |
| :--- | :--- | :--- | :--- |
| `6548068` | `separating` | Em separação | Pedido em fila operacional/expedição; já reservado/impactado no fluxo do ERP (não aplicar baixa duplicada). |
| `6548069` | `potential` | Em andamento | Demanda potencial aberta; **não baixa estoque oficial** e deve aparecer separada de vendas concretizadas. |
| `6548070` | `completed` | Concretizada | Venda efetivada; compõe giro, demanda elegível, Curva ABC e relatórios comerciais sem nova baixa sobre o saldo sincronizado. |

## Identidade na UI: `codigo` comercial vs. `id` interno

Para que os números na tela batam exatamente com o que a equipe enxerga no GestãoClick:

- **Na interface (`Visão Geral`, `Estoque`, `Expedição`, `Inteligência Comercial`, tabelas e buscas)**: exiba sempre o **`codigo` comercial** do pedido/venda (ex.: número curto do pedido no GestãoClick).
- **No banco e no motor de sincronização**: mantenha o **`id` interno** do GestãoClick (`document_id`, `line_id`, `product_id`) **apenas** para deduplicação, chave primária/única, reconciliação de lotes e integridade referencial no Supabase, sem exibi-lo como número do pedido para o usuário final.
