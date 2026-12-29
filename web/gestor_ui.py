"""Telas da decisão diária: o que exige atenção, por quê, quanto pode faltar e qual ação avaliar.

Nenhuma consulta acontece ao abrir a página: a lista de produtos é carregada somente
quando o gestor pede, com a autorização revalidada, e fica só na sessão dele. Os textos que
vêm do banco (nomes) passam por widgets nativos; as explicações são montadas por
``web.alertas_produto`` e ``previsao.lote`` com números, sem HTML.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

import pandas as pd
import streamlit as st

from dados import hoje_local
from previsao.lote import prever_produto
from web.alertas_produto import INDICADORES, AlertaProduto, gerar_alertas, selecionar_indicador
from web.atualidade import avaliar_atualidade, nivel_geral
from web.errors import AuthorizationError
from web.insights import gerar_insights
from web.theme import status_badge, surface

CHAVE_DADOS = "_gestor_dados"
CHAVE_FLASH = "_flash_indice"
CHAVE_PREVISOES = "_gestor_previsoes"
LIMITE_CACHE_PREVISOES = 200
TIPOS = {"ruptura": ("Ruptura", "danger"), "risco": ("Acaba antes da entrega", "danger"),
         "baixo": ("Estoque baixo", "warning"),
         "excesso": ("Excesso", "warning"), "dados": ("Dados a completar", "neutral")}
COLUNAS_LISTA = ["codigo", "nome", "status", "estoque", "cobertura_dias", "prazo_entrega_dias",
                 "venda_media_diaria"]


def abrir_produto(codigo: str, pagina: str) -> None:
    """Define o produto e a tela seguintes antes do próximo rerun; não guarda dados do produto."""
    st.session_state["_produto_foco"] = str(codigo)
    st.session_state["_pagina"] = pagina
    st.session_state["_foco_prioridade"] = ""


def etiquetas_saldo(estado: str, desatualizado: bool) -> None:
    """Três situações distintas: estoque zero, saldo desconhecido e dados desatualizados."""
    with st.container(horizontal=True, wrap=True, gap="small"):
        if estado == "zero":
            status_badge("Estoque zero", tone="danger")
        elif estado == "desconhecido":
            status_badge("Saldo desconhecido", tone="neutral")
        if desatualizado:
            status_badge("Dados desatualizados", tone="warning")


def render_atualidade(meta: dict | None, calculado_em: object = None) -> str:
    """Mostra o que está atrasado ou incompleto; devolve o pior nível encontrado."""
    sinais = avaliar_atualidade(meta, hoje_local().date(), calculado_em)
    if not (meta or {}).get("snapshot_date") and not (meta or {}).get("period_end") and any(
        k.startswith("estoque_direto_") and k.endswith("_ok") and st.session_state.get(k) is True
        for k in st.session_state
    ):
        st.info("O lote analítico ainda não tem datas de saldo e vendas. "
                "Para os alertas da consulta direta, confira o horário mostrado junto à loja.")
        return nivel_geral(sinais)
    criticos = [s for s in sinais if s.nivel == "critico"]
    atencoes = [s for s in sinais if s.nivel == "atencao"]
    if criticos or atencoes:
        with st.container(horizontal=True, wrap=True, gap="small"):
            for sinal in criticos:
                status_badge(sinal.titulo, tone="danger")
            for sinal in atencoes:
                status_badge(sinal.titulo, tone="warning")
    if all(s.nivel == "ok" for s in sinais):
        st.caption("Dados em dia: " + " · ".join(s.titulo for s in sinais) + ".")
    return nivel_geral(sinais)


def _destino(contexto: Any) -> tuple[str, str] | None:
    if contexto.can("replenishment.view"):
        return "Reposição Inteligente", "Ver recomendação e previsão"
    if contexto.can("inventory.view"):
        return "Estoque", "Ver produto"
    return None


def render_alerta(alerta: AlertaProduto, indice: int, contexto: Any, prefixo: str) -> None:
    """Cartão com produto, loja, evidência, período, estado do saldo e próxima ação."""
    rotulo, tom = TIPOS[alerta.tipo]
    with surface(f"{prefixo}_alerta_{indice}"):
        with st.container(horizontal=True, wrap=True, gap="small"):
            status_badge(rotulo, tone=tom)
        etiquetas_saldo(alerta.saldo_estado, alerta.saldo_desatualizado)
        st.subheader(f"{alerta.produto} · {alerta.loja}", anchor=False)
        st.write(alerta.evidencia)
        st.caption(f"Período analisado: {alerta.periodo or 'não informado'}")
        st.write("Próxima ação: " + alerta.acao)
        destino = _destino(contexto)
        if destino:
            st.button(destino[1], key=f"{prefixo}_abrir_{indice}", on_click=abrir_produto,
                      args=(alerta.codigo, destino[0]))


def _avancar(passo: int) -> None:
    st.session_state[CHAVE_FLASH] = int(st.session_state.get(CHAVE_FLASH, 0)) + passo


def flash_insights(painel: pd.DataFrame, contexto: Any, alertas: list[AlertaProduto]) -> None:
    """Flash rotativo preservado; os produtos mais urgentes entram primeiro e levam ao detalhe."""
    insights = gerar_insights(painel, contexto.permissions, alertas)
    if not insights:
        return
    indice = int(st.session_state.get(CHAVE_FLASH, 0)) % len(insights)
    insight = insights[indice]
    with surface("flatter_insight", tone="brand"):
        st.caption(f"LEITURA DO ESTOQUE · {indice + 1} DE {len(insights)}")
        st.subheader(insight.titulo, anchor=False)
        st.write(insight.texto)
        st.caption(insight.explicacao)
        with st.container(horizontal=True, wrap=True, gap="small"):
            st.button("Insight anterior", on_click=_avancar, args=(-1,), disabled=len(insights) < 2,
                      key="insight_anterior")
            st.button("Próximo insight", on_click=_avancar, args=(1,), disabled=len(insights) < 2,
                      key="insight_proximo")
            destino = _destino(contexto)
            if insight.codigo and destino:
                st.button(destino[1], key="insight_abrir", type="primary", on_click=abrir_produto,
                          args=(insight.codigo, destino[0]))


def _previsao_em_cache(dados: dict, codigo: str, referencia: date, prazo: int):
    cache = st.session_state.setdefault(CHAVE_PREVISOES, {})
    chave = (codigo, referencia.isoformat(), prazo)
    if chave not in cache:
        if len(cache) >= LIMITE_CACHE_PREVISOES:
            cache.clear()
        cache[chave] = prever_produto(dados["sales"], dados["snapshots"], codigo, referencia, prazo)
    return cache[chave]


def bloco_previsao(dados: dict, item: pd.Series, referencia: date, mostrar_quantidade: bool) -> None:
    """Previsão do produto aberto: horizonte do prazo, erro observado em período posterior e limites."""
    codigo, prazo = str(item["codigo"]), int(item["prazo_entrega_dias"])
    previsao = _previsao_em_cache(dados, codigo, referencia, prazo)
    st.markdown("**Previsão de demanda até a chegada**")
    if previsao.demanda_esperada is None:
        st.info(f"Previsão indisponível: {previsao.motivo_insuficiente}")
        for limite in previsao.limitacoes:
            st.caption(limite)
        return
    colunas = st.columns(3, gap="small", wrap=True)
    colunas[0].metric(f"Demanda esperada em {prazo} dias", f"{previsao.demanda_esperada:.1f} un.")
    ev = previsao.avaliacao
    colunas[1].metric("Erro da previsão (% ponderado)", f"{ev.wape * 100:.0f}%" if ev and ev.wape is not None else "Sem medida")
    colunas[2].metric("Histórico elegível", f"{previsao.dias_elegiveis} dias")
    nome = "média móvel de 30 dias" if previsao.metodo == "media_movel" else "Croston/SBA"
    st.write(f"Método: {nome}. Padrão da demanda: {previsao.padrao}. Horizonte: {prazo} dias, igual ao prazo do fornecedor.")
    if ev and ev.wape is not None:
        vies = "subestimou" if ev.vies < 0 else "superestimou"
        st.caption(f"Medido em {ev.origens} período(s) posteriores ao treino de cada um; em média o método {vies} "
                   f"a demanda em {abs(ev.vies) * 100:.0f}%. Erro percentual alto é esperado com poucas vendas.")
    if previsao.referencia and previsao.metodo != "media_movel" and previsao.referencia.wape is not None:
        st.caption(f"Referência simples (média móvel) teve erro de {previsao.referencia.wape * 100:.0f}%.")
    for limite in previsao.limitacoes:
        st.caption(limite)
    if mostrar_quantidade and item["demanda_estimavel"]:
        st.caption(f"Pedido a avaliar: {int(item['quantidade_sugerida'])} un. para cobrir o prazo e a cobertura-alvo "
                   "(a compra é decisão do gestor; nada é enviado ao ERP).")


def _validar(validar: Callable[[Any, Any], None], contexto: Any, dados: dict) -> bool:
    try:
        validar(contexto, dados.get("_access_context"))
    except AuthorizationError:
        st.session_state.pop(CHAVE_DADOS, None)
        return False
    return True


def secao_atencao_hoje(servico: Any, contexto: Any) -> None:
    """Visão Geral: alertas por produto, flash, lista de prioridades e produtos de cada indicador."""
    from web.pages import _tabela, _validar_contexto  # import tardio: pages importa este módulo
    if not (contexto.can("dashboard.view") and (contexto.can("inventory.view") or contexto.can("replenishment.view"))):
        return
    st.subheader("O que exige atenção hoje")
    dados = st.session_state.get(CHAVE_DADOS)
    if dados is not None and not _validar(_validar_contexto, contexto, dados):
        dados = None
    if dados is None:
        st.caption("Um toque mostra os produtos que pedem atenção, o motivo e o que avaliar. Usa o último estoque e histórico de vendas já sincronizados.")
        if st.button("Ver o que fazer hoje", key="gestor_carregar", type="primary"):
            with st.spinner("Calculando alertas dos produtos…"):
                novo = servico.load_inventory("dashboard.view")
            _validar_contexto(contexto, novo.get("_access_context"))
            st.session_state[CHAVE_DADOS] = novo
            st.rerun()
        return
    meta = dados.get("metadata") or {}
    render_atualidade(meta)
    painel = dados["panel"]
    if painel.empty:
        st.info("Ainda não há base de estoque e vendas para calcular alertas. Nenhum indicador foi inventado.")
        return
    try:
        saldo = pd.Timestamp(meta["snapshot_date"]).date()
    except (KeyError, ValueError, TypeError):
        saldo = None
    st.session_state.setdefault("alerta_dias_baixo", 7)
    dias_baixo = int(st.number_input(
        "Estoque baixo: avisar se o saldo cobrir menos de quantos dias",
        min_value=1, max_value=90, step=1, key="alerta_dias_baixo",
    ))
    st.caption("Vale nesta sessão. Quem acaba antes do fornecedor entregar continua na frente. Nada vai ao GestãoClick.")
    alertas = gerar_alertas(painel, saldo, hoje_local().date(), limite=10,
                            mostrar_quantidade=contexto.can("replenishment.view"),
                            dias_estoque_baixo=dias_baixo)
    flash_insights(painel, contexto, alertas)
    st.markdown("**Prioridades de hoje**")
    if not alertas:
        st.info("Nenhum produto com alerta neste lote. Isso não comprova ausência de riscos fora dos dados observados.")
    for indice, alerta in enumerate(alertas[:5]):
        render_alerta(alerta, indice, contexto, "visao")
    if len(alertas) > 5:
        with st.expander(f"Ver mais {len(alertas) - 5} prioridade(s)"):
            for indice, alerta in enumerate(alertas[5:], start=5):
                render_alerta(alerta, indice, contexto, "visao")
    st.markdown("**Produtos por indicador**")
    nome_para_chave = {f"{rotulo} ({len(selecionar_indicador(painel, chave, dias_baixo))})": chave
                       for chave, rotulo in INDICADORES.items()}
    escolha = st.radio("Indicador", list(nome_para_chave), key="gestor_indicador", label_visibility="collapsed")
    lista = selecionar_indicador(painel, nome_para_chave[escolha], dias_baixo)
    colunas = COLUNAS_LISTA + (["quantidade_sugerida"] if contexto.can("replenishment.view") else [])
    if lista.empty:
        st.info("Nenhum produto neste indicador.")
    else:
        _tabela(lista, [c for c in colunas if c in lista], key="gestor_lista")
    st.caption(f"Lote: {meta.get('source', 'fonte não informada')} · saldo de {meta.get('snapshot_date', 'data não informada')} · "
               f"vendas de {meta.get('period_start', '?')} a {meta.get('period_end', '?')}. "
               "As contagens acima saem das mesmas regras das listas.")
    if st.button("Atualizar lista", key="gestor_recarregar"):
        st.session_state.pop(CHAVE_DADOS, None)
        st.rerun()
