"""Quadro, ritmo de saídas e simulação de ciclo na Reposição Inteligente.

Ligado na entrada do app para a tela ficar utilizável sem alterar o ERP.
Os números saem do lote já sincronizado (GET autorizado), não de uma consulta
nova a cada clique.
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
from web.quadro_prioridades import quadro_prioridades_reposicao


def instalar() -> None:
    """Substitui o planejamento publicado pelo fluxo completo de uso diário."""
    import web.pages as pages

    pages.ROTULOS.update({
        "saida_historico": "Saídas em todo o período disponível",
        "saida_7d": "Saídas em 7 dias",
        "ritmo_7d": "Ritmo 7 dias",
        "saida_28d": "Saídas em 28 dias",
        "ritmo_28d": "Ritmo 28 dias",
        "sazonalidade": "Sazonalidade",
        "periodo_28d": "Período de 28 dias",
    })
    pages._planejamento_reposicao = _planejamento


def _planejamento(servico: Any, contexto: Any) -> None:
    import web.pages as pages

    pages.page_header("Reposição Inteligente", "Prioridades, ritmo de saída e simulação. Nada é enviado ao ERP.")
    if contexto.profile.role == "Master" and contexto.can("integrations.manage"):
        loja_real = pages.escolher_loja_real(servico.auth)
        pages.quadro_reposicao_real_controls(servico, contexto, loja_real)
        pages.reposicao_real_manual_controls(servico, contexto, loja_real)
        pages.real_triage_controls(servico, contexto, loja_real)
    modulo = "replenishment.view" if contexto.can("replenishment.view") else "trends.view"
    dados = pages._carregar(servico, modulo, contexto)
    if dados is None:
        return
    if st.session_state.get("_produto_foco") in set(dados["panel"]["codigo"]):
        pages._limpar_filtros("reposicao")
    vista, filtros = pages._filtros(dados["panel"], "reposicao")
    if not contexto.can("replenishment.view"):
        st.caption("Sua conta possui acesso às tendências, sem permissão para consultar sugestões de reposição.")
        pages._tabela(vista, ["codigo", "nome", "venda_media_diaria", "tendencia"], key="reposicao_tendencias")
        return
    try:
        referencia = pd.Timestamp((dados.get("metadata") or {})["snapshot_date"]).date()
    except (KeyError, ValueError, TypeError):
        st.warning("A data do estoque não está disponível. Atualize os dados antes de simular.")
        return
    quadro_prioridades_reposicao(
        dados["panel"], referencia, hoje_local().date(), mostrar_quantidade=True,
    )
    vendas = dados.get("sales")
    ritmo = resumir_ritmo(
        vendas if isinstance(vendas, pd.DataFrame) else pd.DataFrame(columns=["codigo", "data", "quantidade"]),
        dados["panel"]["codigo"].astype(str).tolist(),
        referencia,
    )
    foco = dados["panel"].loc[
        dados["panel"]["quantidade_sugerida"].gt(0)
        | dados["panel"]["risco_prazo"].astype(bool)
        | dados["panel"]["status"].eq("Ruptura"),
        "codigo",
    ].astype(str)
    amostra = ritmo.loc[ritmo["codigo"].isin(set(foco))] if not ritmo.empty else ritmo
    st.markdown("**Ritmo de saídas (histórico já sincronizado)**")
    meta = dados.get("metadata") or {}
    st.caption(
        f"Saldo de {referencia:%d/%m/%Y}. Vendas do lote: "
        f"{meta.get('period_start', 'início não informado')} a {meta.get('period_end', 'fim não informado')}. "
        "A tela não chama o GestãoClick de novo: usa o que a sincronização autorizada já gravou. "
        "Sazonalidade só compara o mês quando existem dois anos anteriores do mesmo mês."
    )
    if amostra.empty:
        st.info("Nenhum produto em reposição, risco ou ruptura para medir o ritmo neste lote.")
    else:
        pages._tabela(
            amostra,
            ["codigo", "saida_historico", "saida_7d", "ritmo_7d", "saida_28d", "ritmo_28d", "sazonalidade", "periodo_28d"],
            key="ritmo_saidas",
        )
    st.divider()
    st.markdown("**Simulação do ciclo e projeção de caixas**")
    regras = servico.replenishment_rules(hoje_local().date())
    if referencia < hoje_local().date():
        st.warning("A simulação usa um estoque de data anterior. Atualize o saldo antes de solicitar à indústria.")
    config = regras["configuration"]
    ciclo = st.radio("Ciclo de reposição", [config["cycle_primary"], config["cycle_alternative"]], horizontal=True)
    espera = st.selectbox(
        "Quando solicitar", [0, config["cycle_primary"], config["cycle_alternative"]],
        format_func=lambda n: "Hoje" if n == 0 else f"Em {n} dias",
    )
    aceitar = st.checkbox("Revisei as limitações do histórico e aceito uma estimativa com disponibilidade incerta.")
    projecao = projetar_painel(vista, regras, referencia, ciclo, espera, aceitar)
    previsoes = projecao["previsao_30"].dropna()
    caixas = projecao["caixas"].dropna()
    colunas = st.columns(3, gap="small", wrap=True)
    with colunas[0]:
        pages.metric_card(
            "Demanda em 30 dias", f"{previsoes.sum():.1f}" if not previsoes.empty else "Não calculável",
            key="flatter_demanda_30", note="Soma parcial dos produtos estimáveis", width="stretch",
        )
    with colunas[1]:
        pages.metric_card(
            "Caixas estimadas", int(caixas.sum()) if not caixas.empty else "Não calculável",
            key="flatter_caixas", note=f"Referência habitual: {config['reference_boxes']} caixas", width="stretch",
        )
    with colunas[2]:
        pages.metric_card(
            "Itens com risco", int(projecao["risco"].sum()), key="flatter_risco_ciclo", tone="warning", width="stretch",
        )
    st.caption("A referência de caixas não é um limite de capacidade. Pendências sem data confirmada não entram na projeção.")
    tabela = projecao.copy()
    for campo in ("previsao_30", "caixas", "unidades", "solicitar_ate"):
        tabela[campo] = tabela[campo].map(lambda valor: "Não calculável" if pd.isna(valor) else str(valor))
    prazo_demanda = demanda_no_prazo(vista).round(1)
    prazo_demanda.index = vista["codigo"]
    tabela["demanda_prazo"] = tabela["codigo"].map(prazo_demanda).map(
        lambda valor: "Não calculável" if pd.isna(valor) else str(valor))
    colunas_tabela = [
        "codigo", "nome", "estoque", "status", "demanda_prazo", "previsao_30", "caixas", "unidades",
        "solicitar_ate", "observacao",
    ]
    if contexto.can("trends.view"):
        colunas_tabela.insert(4, "tendencia")
    pages._tabela(tabela, colunas_tabela, key="reposicao_tabela")
    if not projecao.empty:
        opcoes = vista.set_index("codigo")["nome"].to_dict()
        pages._produto_em_foco(opcoes, "reposicao_produto")
        st.markdown("**Detalhe opcional de um produto**")
        st.caption("O quadro acima já lista as prioridades. Abra um produto só para ver a memória do cálculo.")
        codigo = st.selectbox(
            "Produto para conferir a sugestão", list(opcoes),
            format_func=lambda sku: f"{sku} · {opcoes[sku]}", key="reposicao_produto",
        )
        item = vista.loc[vista["codigo"].eq(codigo)].iloc[0]
        pages.etiquetas_saldo(*estado_saldo(item["estoque"], referencia, hoje_local().date()))
        with st.expander("Por que sugeriu?", expanded=st.session_state.pop("_expandir_sugestao", False)):
            pages._explicar_reposicao(item)
            pages.bloco_previsao(dados, item, referencia, True)
            st.write(projecao.loc[projecao["codigo"].eq(codigo), ["necessidade_liquida", "chegada", "ruptura", "observacao"]])
            if item["requer_revisao"]:
                st.warning(str(item["aviso_qualidade"]))
    if contexto.can("replenishment.export"):
        filtros.update(ciclo=ciclo, espera=espera, aceitar=aceitar)
        pages.csv_export(servico, "industry", filtros, contexto)
    if contexto.can("decisions.write"):
        elegiveis = projecao.loc[projecao["unidades"].notna() & projecao["unidades"].gt(0)]
        nao_calculaveis = int(projecao["unidades"].isna().sum())
        if nao_calculaveis:
            st.warning(f"{nao_calculaveis} produto(s) sem quantidade calculável não entram na proposta.")
        confirmar = st.checkbox("Revisei as quantidades e os itens sem cálculo; desejo registrar uma proposta interna.")
        if st.button("Registrar proposta interna", disabled=not confirmar or elegiveis.empty):
            pages._validar_contexto(contexto, servico.context())
            itens = [
                {"sku": linha["codigo"], "units": int(linha["unidades"]), "boxes": int(linha["caixas"]),
                 "packaging_id": linha["embalagem_id"]}
                for linha in elegiveis.to_dict("records")
            ]
            servico.save_industry_proposal(ciclo, referencia, itens)
            st.success("Proposta interna registrada. Nenhum pedido foi enviado à indústria ou ao ERP.")
