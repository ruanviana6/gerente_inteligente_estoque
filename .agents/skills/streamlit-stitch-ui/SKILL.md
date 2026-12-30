---
name: streamlit-stitch-ui
description: Construir e manter telas Streamlit da Flatter com paleta Stitch dark graphite + terracotta, navegação segura sem erro de widget, auto-refresh de 5 min, seletores Playwright e sessão persistente.
---

# Streamlit Stitch UI

Use esta skill ao editar `web/theme.py`, `web/ui.py`, `web/pages.py`, `web/browser_session.py`, `web/estoque_direto.py`, `web/fila_nativa.py` ou páginas das 9 abas do aplicativo.

## Paleta Stitch (Dark Graphite + Terracotta)

Preserve rigorosamente os tokens de `PALETTE` em `web/theme.py` e `.streamlit/config.toml`:

| Papel | Hex | Uso |
| :--- | :--- | :--- |
| Background | `#111317` | Fundo principal da aplicação |
| Sidebar | `#16191F` | Barra lateral de navegação e conta |
| Surface | `#1C2027` | Cards, painéis e containers (`surface`, `metric_card`) |
| Brand | `#B84B24` | Terracota institucional Flatter (selos, bordas e destaque primário) |
| Brand Text | `#F28B66` | Realce textual e borda superior de destaque da marca |
| Text | `#F1F3F5` | Texto primário de alta legibilidade |
| Secondary | `#9CA3AF` | Legendas, rótulos auxiliares e subtítulos |
| Border | `#6B7280` | Divisores neutros e contornos secundários |

- Utilize sempre os componentes de `web/theme.py` (`surface`, `metric_card`, `page_header`, `brand_header`, `status_badge`) estilizados por classes `.st-key-flatter_*`.
- **Segurança em HTML**: `st.html` recebe exclusivamente CSS/marcação estática. Nomes de produtos, clientes, pedidos e valores vindos do banco entram apenas em widgets nativos do Streamlit.

## Navegação fluida e sem erro de widget

- **Evitar `StreamlitWidgetAlreadyInstantiatedError`**: nunca atribua `st.session_state["_pagina"] = ...` depois que `st.radio("Navegação", ..., key="_pagina")` já foi instanciado no rerun atual. Para navegar programaticamente a partir de botões ou atalhos de uma página:
  1. Use callback `on_click` ou grave o destino em `st.session_state["_pagina_pendente"]` seguido de `st.rerun()`.
  2. Consuma `st.session_state.pop("_pagina_pendente", None)` **antes** de renderizar o `st.radio(..., key="_pagina")` na sidebar em `web/ui.py` (ou aplique a mesma convenção `*_pendente` para subáreas como `admin_area` e `reposicao_area`).
- **Zero burocracia**: não adicione checkboxes repetidos de consentimento/autorização para abrir abas, filtrar períodos ou visualizar dados já sincronizados no Supabase.

## Auto-refresh de 5 minutos por padrão

- Os quadros operacionais ao vivo (`web/estoque_direto.py`, `web/fila_nativa.py` e visões equivalentes) usam `@st.fragment(run_every=300)` **ativo por padrão** (`300s` = 5 minutos).
- O auto-refresh recarrega apenas a base já sincronizada no Supabase dentro do escopo de autorização da sessão; **nunca** dispara requisições diretas ao GestãoClick a partir do navegador.

## Compatibilidade com seletores Playwright e acessibilidade

Os testes E2E em `.github/workflows/flatter.yml` (`scripts/validar_interface_*.py`) validam contratos visuais estritos. Nunca remova nem renomeie:

- `alt="Logotipo da Flatter"` na imagem renderizada por `brand_header()` (`web/theme.py`).
- Heading `"Relatório mensal"` (`st.subheader("Relatório mensal")`) na aba `Relatórios` (`web/pages.py`).
- Alvos interativos (`button`, `input`, `combobox`, itens de navegação) com altura/largura mínima de `44px` e `:focus-visible` nítido.

## Persistência de login (`web/browser_session.py`)

- O login deve sobreviver a `F5` e reabertura de aba sem pedir credenciais novamente enquanto a sessão persistente for válida.
- **Cookie opaco**: `render_browser_cookie()` grava somente o identificador aleatório do ticket (`Secure; SameSite=Lax`), nunca senhas, JWTs ou tokens do Supabase (que permanecem cifrados no backend via `web/persistent_sessions.py`).
- **Preservação de chaves**: ao limpar widgets de apresentação (`_limpar_apresentacao`), preserve sempre `STATE_KEYS` (`_browser_cookie_action`, `_skip_session_restore`, `_restore_attempted`, `_persistence_notice`).
- **Logout limpo**: `set_browser_cookie(None)` zera `Max-Age=0` e marca `_skip_session_restore = True` para impedir restauração indevida no mesmo ciclo.
