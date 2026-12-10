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
from web.rotulos import tabela_legivel


def instalar() -> None:
    """Substitui o planejamento publicado pelo fluxo completo de uso diário."""
    import web.pages as pages

    pages._planejamento_reposicao = _planejamento


LIMITE_RITMO_PRODUTOS = 60
CHAVE_RITMO = "_ritmo_saidas_cache"


def _ritmo_do_foco(vendas: Any, codigos: list[str], referencia: Any) -> pd.DataFrame:
    """Ritmo de saídas só dos produtos em foco, guardado na sessão enquanto o lote não muda.

    Calcular para todo o catálogo custava segundos a cada clique. A chave inclui a data do
    saldo, os códigos e o tamanho e a soma do histórico: mudar de lote recalcula.
    """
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

    pages.page_header("Reposição Inteligente", "Veja o que repor primeiro, quantas unidades pedir e quando elas podem faltar.")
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
    st.markdown("**O que repor neste ciclo**")
    meta = dados.get("metadata") or {}
    st.caption(
        f"Saldo de {referencia:%d/%m/%Y}. Vendas do lote: "
        f"{meta.get('period_start', 'início não informado')} a {meta.get('period_end', 'fim não informado')}. "
        "Origem: sincronização autorizada, só leitura. A tela não grava compra, estoque nem nota."
    )
    regras = servico.replenishment_rules(hoje_local().date())
    if referencia < hoje_local().date():
        st.warning("A simulação usa um estoque de data anterior. Atualize o saldo antes de solicitar à indústria.")
    config = regras["configuration"]
    # Padrão sensato (ciclo principal, pedir hoje): o gestor só abre isto se quiser simular outro cenário.
    with st.expander(f"Ajustar o ciclo e quando pedir (hoje: ciclo de {config['cycle_primary']} dias, pedir hoje)"):
        ciclo = st.radio("Ciclo de reposição", [config["cycle_primary"], config["cycle_alternative"]], horizontal=True)
        espera = st.selectbox(
            "Quando solicitar", [0, config["cycle_primary"], config["cycle_alternative"]],
            format_func=lambda n: "Hoje" if n == 0 else f"Em {n} dias",
        )
    # Itens de estimativa incerta aparecem no quadro, marcados. A confirmação só vale para exportar e propor.
    projecao = projetar_painel(vista, regras, referencia, ciclo, espera, True)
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
    from web.quadro_geral_ui import render_quadro_urgencia
    render_quadro_urgencia(servico, contexto, dados, vista, projecao, regras, referencia, ciclo, True)
    painel = dados["panel"]
    em_foco = painel.loc[
        painel["quantidade_sugerida"].gt(0) | painel["risco_prazo"].astype(bool) | painel["status"].eq("Ruptura"),
        "codigo",
    ].astype(str).tolist()
    ritmo = _ritmo_do_foco(dados.get("sales"), em_foco[:LIMITE_RITMO_PRODUTOS], referencia)
    with st.expander("Ritmo de saídas do histórico já sincronizado"):
        st.caption(
            "Compara os últimos 7 e 28 dias com a janela anterior. "
            "Sazonalidade só é declarada com dois anos do mesmo mês. Não é consulta nova ao GestãoClick."
        )
        if len(em_foco) > LIMITE_RITMO_PRODUTOS:
            st.caption(f"Ritmo dos {LIMITE_RITMO_PRODUTOS} primeiros produtos em atenção, de {len(em_foco)} no total.")
        if ritmo.empty:
            st.info("Nenhum produto em reposição, risco ou ruptura para medir o ritmo neste lote.")
        else:
            pages._tabela(
                ritmo,
                ["codigo", "saida_historico", "saida_7d", "ritmo_7d", "saida_28d", "ritmo_28d", "sazonalidade", "periodo_28d"],
                key="ritmo_saidas",
            )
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
    with st.expander("Todos os produtos do ciclo (inclui os sem necessidade de reposição)"):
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
            tabela_legivel(projecao.loc[projecao["codigo"].eq(codigo), ["necessidade_liquida", "chegada", "ruptura", "observacao"]], hide_index=True)
            if item["requer_revisao"]:
                st.warning(str(item["aviso_qualidade"]))
    incluir_incertos = False
    if contexto.can("replenishment.export") or contexto.can("decisions.write"):
        incluir_incertos = st.checkbox(
            "Incluir na exportação e na proposta os itens de estimativa incerta (histórico curto ou disponibilidade incerta).",
            help="O quadro acima já mostra esses itens, marcados. Aqui você decide se eles também saem em arquivo ou proposta.",
        )
    if contexto.can("replenishment.export"):
        filtros.update(ciclo=ciclo, espera=espera, aceitar=incluir_incertos)
        pages.csv_export(servico, "industry", filtros, contexto)
    if contexto.can("decisions.write"):
        projecao_proposta = projecao if incluir_incertos else projetar_painel(vista, regras, referencia, ciclo, espera, False)
        elegiveis = projecao_proposta.loc[projecao_proposta["unidades"].notna() & projecao_proposta["unidades"].gt(0)]
        nao_calculaveis = int(projecao_proposta["unidades"].isna().sum())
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
