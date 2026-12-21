"""Quadro, ritmo de saídas e simulação de ciclo na Reposição Inteligente (layout Stitch).

Ligado na entrada do app para a tela ficar prática, direta e sem expanders aninhados.
Os números saem do lote já sincronizado (GET autorizado), não de uma consulta nova a cada clique.
"""
from __future__ import annotations

from typing import Any

import pandas as pd
import streamlit as st

from analytics.ritmo_saida import resumir_ritmo
from dados import hoje_local
from previsao.lote import demanda_no_prazo
from reposicao.apresentacao import projetar_painel
from web.alertas_produto import estado_saldo
from web.rotulos import tabela_legivel
from web.theme import metric_card, status_badge, surface


def instalar() -> None:
    """Substitui o planejamento publicado pelo fluxo completo de uso diário."""
    import web.pages as pages

    pages._planejamento_reposicao = _planejamento


LIMITE_RITMO_PRODUTOS = 60
CHAVE_RITMO = "_ritmo_saidas_cache"


def _ritmo_do_foco(vendas: Any, codigos: list[str], referencia: Any) -> pd.DataFrame:
    """Ritmo de saídas só dos produtos em foco, guardado na sessão enquanto o lote não muda."""
    base = vendas if isinstance(vendas, pd.DataFrame) else pd.DataFrame(columns=["codigo", "data", "quantidade"])
    chave = (referencia.isoformat(), tuple(codigos), len(base), float(base["quantidade"].sum()) if len(base) else 0.0)
    guardado = st.session_state.get(CHAVE_RITMO)
    if guardado is not None and guardado[0] == chave:
        return guardado[1]
    ritmo = resumir_ritmo(base, codigos, referencia) if codigos else pd.DataFrame()
    st.session_state[CHAVE_RITMO] = (chave, ritmo)
    return ritmo


def _planejamento(servico: Any, contexto: Any) -> None:
    import web.pages as pages

    modulo = "replenishment.view" if contexto.can("replenishment.view") else "trends.view"
    dados = pages._carregar(servico, modulo, contexto)
    meta = (dados or {}).get("metadata") or {}

    # Cabeçalho Stitch
    cab_esq, cab_dir = st.columns([3.0, 2.0], gap="small", vertical_alignment="center")
    with cab_esq:
        st.title("Reposição Inteligente", anchor=False)
        st.caption("O que repor, quanto pedir e até quando solicitar · sem alterar o GestãoClick")
    with cab_dir:
        with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small"):
            snap = meta.get("snapshot_date")
            status_badge(
                f"Saldo {pd.Timestamp(snap):%d/%m/%Y}" if snap else "Aguardando carga",
                tone="success" if snap else "warning",
            )

    if dados is None:
        if contexto.profile.role == "Master" and contexto.can("integrations.manage"):
            loja_real = pages.escolher_loja_real(servico.auth)
            if loja_real and contexto.can("inventory.view") and contexto.can("replenishment.view"):
                from web.estoque_direto import painel_estoque

                painel_estoque(servico, contexto, loja_real, planejar=True)
        return

    if st.session_state.get("_produto_foco") in set(dados["panel"]["codigo"]):
        pages._limpar_filtros("reposicao")

    vista, filtros = pages._filtros(dados["panel"], "reposicao")
    if not contexto.can("replenishment.view"):
        st.caption("Sua conta possui acesso às tendências, sem permissão para consultar sugestões de reposição.")
        pages._tabela(vista, ["codigo", "nome", "venda_media_diaria", "tendencia"], key="reposicao_tendencias")
        return

    try:
        referencia = pd.Timestamp(meta["snapshot_date"]).date()
    except (KeyError, ValueError, TypeError):
        status_badge("Data do estoque indisponível", tone="warning")
        if contexto.profile.role == "Master" and contexto.can("integrations.manage"):
            loja_real = pages.escolher_loja_real(servico.auth)
            if loja_real and contexto.can("inventory.view") and contexto.can("replenishment.view"):
                from web.estoque_direto import painel_estoque

                painel_estoque(servico, contexto, loja_real, planejar=True)
            pages.quadro_reposicao_real_controls(servico, contexto, loja_real)
            pages.reposicao_real_manual_controls(servico, contexto, loja_real)
            pages.real_triage_controls(servico, contexto, loja_real)
        return

    # Barra inline de ciclo / prazo (sem expander escondido)
    regras = servico.replenishment_rules(hoje_local().date())
    config = regras["configuration"]
    with surface("rep_controle_inline"):
        c_ciclo, c_espera, c_est = st.columns([1.4, 1.4, 2.0], gap="small", vertical_alignment="center")
        with c_ciclo:
            ciclo = st.radio(
                "Cobrir dias",
                [config["cycle_primary"], config["cycle_alternative"]],
                horizontal=True,
                key="rep_ciclo_inline",
            )
        with c_espera:
            espera = st.selectbox(
                "Quando pedir",
                [0, config["cycle_primary"], config["cycle_alternative"]],
                format_func=lambda n: "Pedir hoje" if n == 0 else f"Daqui a {n} dias",
                key="rep_espera_inline",
            )
        with c_est:
            aceitar = st.toggle(
                "Incluir histórico curto (estimativa)",
                value=False,
                key="rep_aceitar_estimativa",
            )

    projecao = projetar_painel(vista, regras, referencia, ciclo, espera, aceitar)

    # Barra de filtros Stitch (Categoria, Busca por texto, Status)
    with surface("rep_filtros_stitch"):
        rf1, rf2, rf3 = st.columns([1.3, 2.0, 1.2], gap="small")
        with rf1:
            cats = sorted({str(c) for c in vista.get("categoria", pd.Series(dtype=str)).dropna() if str(c).strip()}) if "categoria" in vista.columns else []
            cat_sel = st.selectbox("Categoria", ["Todas as categorias"] + cats, key="rep_filtro_urgencia_cat")
        with rf2:
            txt_sel = st.text_input("Busca por texto", placeholder="Filtrar produto ou código…", key="rep_filtro_urgencia_txt").strip().lower()
        with rf3:
            st_sel = st.selectbox("Status", ["Todos", "Ruptura", "Crítico", "Atenção", "OK"], key="rep_filtro_urgencia_status")
    if cat_sel != "Todas as categorias" and "categoria" in projecao.columns:
        projecao = projecao.loc[projecao["categoria"].astype(str).eq(cat_sel)]
    if txt_sel:
        mask_nome = projecao["nome"].astype(str).str.lower().str.contains(txt_sel, na=False)
        mask_cod = projecao["codigo"].astype(str).str.lower().str.contains(txt_sel, na=False)
        projecao = projecao.loc[mask_nome | mask_cod]
    if st_sel != "Todos" and "status" in projecao.columns:
        projecao = projecao.loc[projecao["status"].astype(str).str.lower().str.contains(st_sel.lower(), na=False)]

    # 4 KPIs Stitch no topo
    elegiveis = projecao.loc[projecao["unidades"].notna() & projecao["unidades"].gt(0)]
    rupturas_n = int(vista["status"].eq("Ruptura").sum()) if "status" in vista else 0
    riscos_n = int(vista["risco_prazo"].sum()) if "risco_prazo" in vista else 0
    unidades_total = int(elegiveis["unidades"].sum()) if not elegiveis.empty else 0

    k1, k2, k3, k4 = st.columns(4, gap="small")
    with k1:
        metric_card("Itens a repor", str(len(elegiveis)), key="rep_kpi_repor", note=f"Ciclo de {ciclo} dias", tone="warning", width="stretch")
    with k2:
        metric_card("Rupturas", str(rupturas_n), key="rep_kpi_ruptura", note="Saldo zerado", tone="danger" if rupturas_n else "success", width="stretch")
    with k3:
        metric_card("Risco no prazo", str(riscos_n), key="rep_kpi_risco", note="Acaba antes da entrega", tone="danger" if riscos_n else "neutral", width="stretch")
    with k4:
        metric_card("Unidades sugeridas", f"{unidades_total:,}".replace(",", "."), key="rep_kpi_un", note="Soma do ciclo atual", tone="info", width="stretch")

    if referencia < hoje_local().date():
        status_badge(f"Atenção: saldo de {referencia:%d/%m/%Y} não é de hoje", tone="warning")

    # Navegação em abas horizontais limpas (zero expanders empilhados)
    nomes_abas = ["Prioridades", "Todos os produtos", "Ritmo de saídas", "Detalhe / Simular"]
    if contexto.profile.role == "Master" and contexto.can("integrations.manage"):
        nomes_abas.append("Consulta direta ERP")
    abas = st.tabs(nomes_abas)

    with abas[0]:
        from web.quadro_geral_ui import render_quadro_urgencia

        render_quadro_urgencia(servico, contexto, dados, vista, projecao, regras, referencia, ciclo, aceitar)
        if contexto.can("replenishment.export"):
            filtros.update(ciclo=ciclo, espera=espera, aceitar=aceitar)
            pages.csv_export(servico, "industry", filtros, contexto)
        if contexto.can("decisions.write"):
            nao_calculaveis = int(projecao["unidades"].isna().sum())
            if nao_calculaveis:
                st.caption(f"{nao_calculaveis} produto(s) sem quantidade calculável não entram na proposta.")
            if st.button("Registrar proposta interna", type="primary", disabled=elegiveis.empty, key="rep_registrar_proposta"):
                pages._validar_contexto(contexto, servico.context())
                itens = [
                    {
                        "sku": linha["codigo"],
                        "units": int(linha["unidades"]),
                        "boxes": int(linha["caixas"]),
                        "packaging_id": linha["embalagem_id"],
                    }
                    for linha in elegiveis.to_dict("records")
                ]
                servico.save_industry_proposal(ciclo, referencia, itens)
                st.success("Proposta interna registrada. Nenhum pedido foi enviado à indústria ou ao ERP.")

    with abas[1]:
        tabela = projecao.copy()
        for campo in ("previsao_30", "caixas", "unidades", "solicitar_ate"):
            tabela[campo] = tabela[campo].map(lambda valor: "Não calculável" if pd.isna(valor) else str(valor))
        prazo_demanda = demanda_no_prazo(vista).round(1)
        prazo_demanda.index = vista["codigo"]
        tabela["demanda_prazo"] = tabela["codigo"].map(prazo_demanda).map(
            lambda valor: "Não calculável" if pd.isna(valor) else str(valor)
        )
        colunas_tabela = [
            "codigo", "nome", "estoque", "status", "demanda_prazo", "previsao_30",
            "caixas", "unidades", "solicitar_ate", "observacao",
        ]
        if contexto.can("trends.view"):
            colunas_tabela.insert(4, "tendencia")
        pages._tabela(tabela, colunas_tabela, key="reposicao_tabela")

    with abas[2]:
        painel = dados["panel"]
        em_foco = painel.loc[
            painel["quantidade_sugerida"].gt(0) | painel["risco_prazo"].astype(bool) | painel["status"].eq("Ruptura"),
            "codigo",
        ].astype(str).tolist()
        ritmo = _ritmo_do_foco(dados.get("sales"), em_foco[:LIMITE_RITMO_PRODUTOS], referencia)
        st.caption("Compara os últimos 7 e 28 dias com a janela anterior, usando o histórico já sincronizado.")
        if len(em_foco) > LIMITE_RITMO_PRODUTOS:
            st.caption(f"Exibindo os {LIMITE_RITMO_PRODUTOS} primeiros produtos em atenção (de {len(em_foco)}).")
        if ritmo.empty:
            st.info("Nenhum produto em reposição, risco ou ruptura para medir o ritmo neste lote.")
        else:
            pages._tabela(
                ritmo,
                ["codigo", "saida_historico", "saida_7d", "ritmo_7d", "saida_28d", "ritmo_28d", "sazonalidade", "periodo_28d"],
                key="ritmo_saidas",
            )

    with abas[3]:
        if projecao.empty:
            st.info("Nenhum produto no filtro atual.")
        else:
            opcoes = vista.set_index("codigo")["nome"].to_dict()
            pages._produto_em_foco(opcoes, "reposicao_produto")
            codigo = st.selectbox(
                "Produto para conferir a memória do cálculo",
                list(opcoes),
                format_func=lambda sku: f"{sku} · {opcoes[sku]}",
                key="reposicao_produto",
            )
            item = vista.loc[vista["codigo"].eq(codigo)].iloc[0]
            pages.etiquetas_saldo(*estado_saldo(item["estoque"], referencia, hoje_local().date()))
            pages._explicar_reposicao(item)
            pages.bloco_previsao(dados, item, referencia, True)
            tabela_legivel(
                projecao.loc[projecao["codigo"].eq(codigo), ["necessidade_liquida", "chegada", "ruptura", "observacao"]],
                hide_index=True,
            )
            if item["requer_revisao"]:
                st.warning(str(item["aviso_qualidade"]))

    if len(abas) > 4:
        with abas[4]:
            loja_real = pages.escolher_loja_real(servico.auth)
            if loja_real and contexto.can("inventory.view") and contexto.can("replenishment.view"):
                from web.estoque_direto import painel_estoque

                painel_estoque(servico, contexto, loja_real, planejar=True)
            pages.quadro_reposicao_real_controls(servico, contexto, loja_real)
            pages.reposicao_real_manual_controls(servico, contexto, loja_real)
            pages.real_triage_controls(servico, contexto, loja_real)
