"""Quadro de prioridades da Reposição: ver o que precisa de atenção sem escolher produto a produto.

Recebe o painel já calculado pelo motor e a projeção do ciclo. Não consulta rede,
banco ou ERP. A compra continua decisão do gestor; nada é enviado ao GestãoClick.
"""
from __future__ import annotations

from datetime import date
from typing import Any

import pandas as pd

from web.alertas_produto import estado_saldo, gerar_alertas, selecionar_indicador

ABAS = (
    ("reposicao", "Precisa repor"),
    ("risco", "Pode acabar antes"),
    ("ruptura", "Em ruptura"),
    ("excesso", "Parado / excesso"),
    ("revisao", "Dados a revisar"),
)

COLUNAS = [
    "codigo", "nome", "status", "estoque", "cobertura_dias", "prazo_entrega_dias",
    "venda_media_diaria", "quantidade_sugerida", "pedidos_pendentes",
]


def _rotulo_cobertura(valor: object) -> str:
    if valor is None or (isinstance(valor, float) and pd.isna(valor)):
        return "—"
    try:
        dias = float(valor)
    except (TypeError, ValueError):
        return "—"
    if dias < 0:
        return "—"
    inteiro = int(dias)
    return f"{inteiro} dia" if inteiro == 1 else f"{inteiro} dias"


def quadro_prioridades_reposicao(
    painel: pd.DataFrame,
    referencia: date | None,
    hoje: date,
    *,
    mostrar_quantidade: bool = True,
) -> None:
    """Mostra, de uma vez, produtos que exigem reposição, anomalias e quantidades sugeridas."""
    import streamlit as st
    from web.gestor_ui import etiquetas_saldo, abrir_produto
    from web.theme import status_badge, surface
    if painel is None or painel.empty:
        st.info("Sem base de estoque e vendas para montar o quadro de prioridades.")
        return

    st.subheader("Prioridades e anomalias")
    st.caption(
        "Veja de uma vez o que exige atenção. Não é preciso abrir produto por produto. "
        "Clique em um item só se quiser a memória completa do cálculo e a previsão."
    )

    contagens = {chave: len(selecionar_indicador(painel, chave)) for chave, _ in ABAS}
    metricas = st.columns(len(ABAS), gap="small")
    for coluna, (chave, rotulo) in zip(metricas, ABAS):
        with coluna:
            st.metric(rotulo, contagens[chave])

    opcoes_aba = [f"{rotulo} ({contagens[chave]})" for chave, rotulo in ABAS]
    escolha = st.radio(
        "Filtro do quadro",
        opcoes_aba,
        horizontal=True,
        key="quadro_prioridades_aba",
        label_visibility="collapsed",
    )
    chave_escolhida = ABAS[opcoes_aba.index(escolha)][0]
    lista = selecionar_indicador(painel, chave_escolhida)

    if lista.empty:
        st.info("Nenhum produto neste filtro com os dados atuais.")
        return

    visivel = lista.copy()
    if "cobertura_dias" in visivel.columns:
        visivel["cobertura"] = visivel["cobertura_dias"].map(_rotulo_cobertura)
    colunas = [c for c in (
        "codigo", "nome", "status", "estoque", "cobertura", "prazo_entrega_dias",
        "venda_media_diaria", "quantidade_sugerida", "pedidos_pendentes",
    ) if c in visivel.columns]
    if not mostrar_quantidade and "quantidade_sugerida" in colunas:
        colunas.remove("quantidade_sugerida")

    st.dataframe(
        visivel[colunas],
        hide_index=True,
        width="stretch",
        column_config={
            "codigo": "Código",
            "nome": "Produto",
            "status": "Status",
            "estoque": "Saldo",
            "cobertura": "Cobertura",
            "prazo_entrega_dias": "Prazo fornecedor (dias)",
            "venda_media_diaria": "Demanda média/dia",
            "quantidade_sugerida": "Sugestão (un.)",
            "pedidos_pendentes": "Pendentes (un.)",
        },
        key=f"quadro_prioridades_{chave_escolhida}",
    )
    st.caption(
        f"{len(lista)} produto(s) neste filtro. A sugestão é interna ao gerente: "
        "nada é enviado ao ERP. Pendente ainda não é mercadoria recebida."
    )

    alertas = gerar_alertas(
        lista if chave_escolhida != "reposicao" else painel,
        referencia,
        hoje,
        limite=5,
        mostrar_quantidade=mostrar_quantidade,
    )
    codigos = set(lista["codigo"].astype(str))
    alertas = [a for a in alertas if a.codigo in codigos][:5]
    if not alertas:
        return

    st.markdown("**Leituras rápidas deste filtro**")
    for indice, alerta in enumerate(alertas):
        with surface(f"quadro_alerta_{chave_escolhida}_{indice}"):
            with st.container(horizontal=True, wrap=True, gap="small"):
                if alerta.tipo == "ruptura":
                    status_badge("Ruptura", tone="danger")
                elif alerta.tipo == "risco":
                    status_badge("Acaba antes da entrega", tone="danger")
                elif alerta.tipo == "excesso":
                    status_badge("Excesso", tone="warning")
                else:
                    status_badge("Dados a completar", tone="neutral")
            etiquetas_saldo(alerta.saldo_estado, alerta.saldo_desatualizado)
            st.write(f"**{alerta.produto}** · {alerta.loja}")
            st.write(alerta.evidencia)
            st.caption(f"Período: {alerta.periodo or 'não informado'} · {alerta.acao}")
            st.button(
                "Abrir memória do cálculo",
                key=f"quadro_abrir_{chave_escolhida}_{indice}",
                on_click=abrir_produto,
                args=(alerta.codigo, "Reposição Inteligente"),
            )


def resumo_comercial_didatico(registros: list[dict], dimensao: str, alertas_mapa: dict[str, str]) -> None:
    """Resumo didático no topo da Inteligência Comercial antes da lista detalhada."""
    import streamlit as st
    from web.theme import surface
    if not registros:
        return
    st.subheader("O que a inteligência comercial está vendo")
    st.caption(
        "Mudanças observadas nos pedidos já sincronizados. Não provam causa nem abandono. "
        "Use como pista para investigar no ERP oficial."
    )
    contagem: dict[str, int] = {}
    for item in registros:
        codigo = item.get("alert_code") or "outro"
        contagem[codigo] = contagem.get(codigo, 0) + 1
    colunas = st.columns(min(4, max(1, len(contagem))), gap="small")
    for coluna, (codigo, total) in zip(colunas, sorted(contagem.items(), key=lambda x: -x[1])):
        with coluna:
            st.metric(alertas_mapa.get(codigo, codigo), total)
    st.markdown("**Principais pistas desta página**")
    for item in registros[:5]:
        titulo = alertas_mapa.get(item.get("alert_code"), "Variação observada")
        with surface(f"comercial_resumo_{item.get('alert_code')}_{item.get('period_end')}"):
            st.write(f"**{titulo}**")
            if dimensao == "customer":
                st.write("Referência:", item.get("customer_ref", "Não informada"))
            elif dimensao == "city":
                st.write(
                    "Local:",
                    item.get("city_name") or item.get("city_code"),
                    item.get("state") or "",
                )
            else:
                st.write("SKUs:", item.get("sku_a"), "e", item.get("sku_b"))
            st.caption(
                f"Período {item.get('period_start')} a {item.get('period_end')} · "
                f"calculado em {item.get('computed_at') or 'não informado'}"
            )
