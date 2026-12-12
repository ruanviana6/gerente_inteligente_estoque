"""Quadro geral de reposição: o que repor, quanto e por quê, sem selecionar produto a produto.

A tela usa a projeção por ciclo que a página já calcula. Prazo e unidades por caixa são
completados em uma tabela editável (até 50 produtos por vez) que grava com as mesmas
funções e validações do cadastro individual; nada é enviado ao ERP nem vira pedido.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Callable

import pandas as pd
import streamlit as st

from dados import hoje_local
from reposicao.quadro import (
    fora_por_confirmacao,
    itens_sem_calculo,
    montar_quadro,
    passos,
    resumo_do_dia,
    resumo_quadro,
)
from reposicao.regras_lote import Alteracao, alteracoes, tabela_regras
from web.alertas_produto import estado_saldo
from web.errors import AppError, AuthenticationError, AuthorizationError
from web.gestor_ui import bloco_previsao, etiquetas_saldo
from web.theme import metric_card, surface

COLUNAS = ["urgencia", "codigo", "nome", "estoque", "cobertura_dias", "prazo_entrega_dias", "unidades_por_caixa",
           "metodo", "demanda_prazo", "quantidade", "caixas", "solicitar_ate", "chegada", "motivo"]
DETALHES_ABERTOS = 10
CHAVE_VERSAO = "_regras_versao"
CHAVE_MENSAGEM = "_regras_mensagem"


def _data(valor: object) -> str:
    return pd.Timestamp(valor).strftime("%d/%m/%Y") if isinstance(valor, str) and valor else "—"


def apresentar(quadro: pd.DataFrame) -> pd.DataFrame:
    """Texto legível: ausência vira orientação, nunca zero inventado."""
    t = quadro.copy()
    if "unidades_por_caixa" not in t.columns:
        t["unidades_por_caixa"] = pd.NA
    t["unidades_por_caixa"] = t["unidades_por_caixa"].map(lambda v: "Cadastrar" if pd.isna(v) else str(int(v)))
    t["metodo"] = "Média de 30 dias × prazo"
    t["caixas"] = t["caixas"].map(lambda v: "Cadastrar caixa" if pd.isna(v) else str(int(v)))
    t["cobertura_dias"] = t["cobertura_dias"].map(lambda v: "—" if pd.isna(v) else str(int(v)))
    t["demanda_prazo"] = t["demanda_prazo"].map(lambda v: "—" if pd.isna(v) else f"{float(v):.1f}")
    for campo in ("solicitar_ate", "chegada"):
        t[campo] = t[campo].map(_data)
    return t[COLUNAS]


def salvar_alteracoes(
    servico: Any, validar: Callable[..., Any], mudancas: list[Alteracao], regras: dict, vigencia: date,
) -> tuple[int, list[str]]:
    """Grava prazo e caixa pelos mesmos métodos do cadastro individual; falhas não interrompem os demais."""
    validar()
    existentes = {r["sku"]: r for r in regras.get("rules", [])}
    revisoes = regras.get("revisions", {})
    produtos = None
    feitos, falhas = 0, []
    for m in mudancas:
        try:
            if m.prazo_dias is not None:
                if produtos is None:
                    produtos = validar_produtos(servico, validar)
                p = produtos.loc[m.codigo]
                servico.update_parameters(m.codigo, {"prazo_entrega_dias": m.prazo_dias,
                                                     "estoque_seguranca": int(p["estoque_seguranca"]),
                                                     "cobertura_alvo_dias": int(p["cobertura_alvo_dias"])})
            if m.unidades_por_caixa is not None:
                r = existentes.get(m.codigo, {})
                servico.save_replenishment_packaging(
                    m.codigo, vigencia, m.unidades_por_caixa, r.get("minimum_lot", 0),
                    r.get("production_multiple", 1), r.get("maximum_units"), r.get("note", ""), revisoes.get(m.codigo))
            feitos += 1
        except (AuthenticationError, AuthorizationError):
            raise
        except (AppError, KeyError, ValueError) as erro:
            falhas.append(f"{m.codigo}: {erro}")
    return feitos, falhas


def validar_produtos(servico: Any, validar: Callable[..., Any]) -> pd.DataFrame:
    """Lê segurança e cobertura-alvo atuais, para que mudar o prazo não altere os outros parâmetros."""
    novo = servico.load_inventory("parameters.edit")
    validar(novo.get("_access_context"))
    return novo["products"].set_index("codigo")


def _editor_regras(servico: Any, contexto: Any, quadro: pd.DataFrame, vista: pd.DataFrame, regras: dict,
                   hoje: date, resumo: dict) -> None:
    from web.pages import _validar_contexto  # import tardio: pages importa este módulo
    if not contexto.can("parameters.edit"):
        if resumo["sem_embalagem"]:
            st.caption(f"{resumo['sem_embalagem']} item(ns) sem regra de caixa. Peça a um perfil com permissão de "
                       "editar parâmetros para completar.")
        return
    versao = int(st.session_state.get(CHAVE_VERSAO, 0))
    with st.expander("Completar prazo e unidades por caixa dos itens do quadro", expanded=bool(resumo["sem_embalagem"])):
        mensagem = st.session_state.pop(CHAVE_MENSAGEM, None)
        if mensagem:
            st.success(mensagem)
        base = tabela_regras(quadro, vista, regras)
        base = base.sort_values("unidades_por_caixa", na_position="first", kind="stable").head(50).reset_index(drop=True)
        st.caption("Edite as células e salve. Sem unidades por caixa a quantidade fica em unidades de necessidade. "
                   "Lote mínimo, múltiplo e máximo vigentes são preservados; nada vai ao ERP.")
        editado = st.data_editor(
            base, key=f"reposicao_regras_editor_{versao}", hide_index=True, width="stretch", num_rows="fixed",
            disabled=["codigo", "nome"],
            column_config={
                "codigo": "SKU", "nome": "Produto",
                "prazo_dias": st.column_config.NumberColumn("Prazo de reposição (dias)", min_value=0, max_value=365, step=1),
                "unidades_por_caixa": st.column_config.NumberColumn("Unidades por caixa", min_value=1, max_value=100000, step=1),
            })
        if st.button("Salvar regras alteradas", key="reposicao_regras_salvar", type="primary"):
            try:
                mudancas = alteracoes(base, editado)
            except ValueError as erro:
                st.error(str(erro))
                return
            if not mudancas:
                st.info("Nenhuma alteração para salvar.")
                return
            with st.spinner("Salvando regras…"):
                feitos, falhas = salvar_alteracoes(
                    servico, lambda *a: _validar_contexto(contexto, a[0] if a else servico.context()),
                    mudancas, regras, hoje)
            for falha in falhas:
                st.error(falha)
            if feitos:
                st.session_state[CHAVE_VERSAO] = versao + 1
                st.session_state[CHAVE_MENSAGEM] = (f"{feitos} produto(s) atualizado(s). O quadro foi recalculado; "
                                                    "nenhuma informação foi enviada ao ERP.")
                st.rerun()


def render_quadro_urgencia(servico: Any, contexto: Any, dados: dict, vista: pd.DataFrame, projecao: pd.DataFrame,
                           regras: dict, referencia: date, ciclo: int, aceitou_incerteza: bool = False) -> None:
    """Primeira coisa que o gestor vê na reposição: produtos, quantidades e motivos, já ordenados."""
    from web.pages import _tabela
    hoje = hoje_local().date()
    quadro = montar_quadro(projecao, vista, hoje)
    resumo = resumo_quadro(quadro, projecao)
    st.subheader("O que pedir")
    with surface("quadro_hoje", tone="brand"):
        st.markdown("**O que fazer hoje**")
        for frase in resumo_do_dia(quadro, resumo):
            st.write(frase)
    colunas = st.columns(4, gap="small", wrap=True)
    with colunas[0]:
        metric_card("Produtos a repor", resumo["itens"], key="quadro_itens", width="stretch",
                    note=f"Para cobrir {ciclo} dias")
    with colunas[1]:
        metric_card("Unidades a solicitar", resumo["unidades"], key="quadro_unidades", width="stretch",
                    note="Sem caixa, fica em unidades")
    with colunas[2]:
        metric_card("Caixas", resumo["caixas"], key="quadro_caixas", width="stretch",
                    note=f"{resumo['sem_embalagem']} sem unidades por caixa")
    with colunas[3]:
        metric_card("Acaba antes de chegar", resumo["em_risco"], key="quadro_risco", width="stretch",
                    tone="warning" if resumo["em_risco"] else "neutral")
    pendentes_de_aceite = 0 if aceitou_incerteza else fora_por_confirmacao(projecao, vista)
    if pendentes_de_aceite:
        st.warning(f"{pendentes_de_aceite} produto(s) ficaram de fora: histórico curto. Abra “Mudar prazo ou incluir estimativa incerta” para vê-los como estimativa.")
    if resumo["sem_calculo"]:
        with st.expander(f"{resumo['sem_calculo']} produto(s) fora do quadro por falta de dado calculável"):
            _tabela(itens_sem_calculo(projecao), ["codigo", "nome", "observacao"], key="quadro_sem_calculo")
            st.caption("Não é possível afirmar que não precisam de reposição. Complete o histórico ou revise a disponibilidade.")
    if quadro.empty:
        st.info("Nenhum produto precisa de reposição neste ciclo, entre os que têm dados calculáveis.")
    else:
        _tabela(apresentar(quadro), COLUNAS, key="reposicao_quadro_geral")
        st.caption("A quantidade deste quadro usa a média dos últimos 30 dias elegíveis vezes o prazo. "
                   "No detalhe de cada item, a previsão avaliada diz se outro método errou menos no passado; "
                   "isso não troca a quantidade sozinho. Sem unidades por caixa, a linha fica em unidades.")
        st.markdown("**Por que cada item entrou**")
        for posicao, linha in quadro.head(DETALHES_ABERTOS).iterrows():
            with st.expander(f"{linha['urgencia']} · {linha['nome']} · {int(linha['quantidade'])} un."):
                item = vista.loc[vista["codigo"].eq(linha["codigo"])].iloc[0]
                etiquetas_saldo(*estado_saldo(item["estoque"], referencia, hoje))
                st.write(linha["motivo"])
                for etapa in passos(linha, item, ciclo):
                    st.caption(etapa)
                bloco_previsao(dados, item, referencia, True)
        if len(quadro) > DETALHES_ABERTOS:
            st.caption(f"Os demais {len(quadro) - DETALHES_ABERTOS} itens seguem na tabela; use o seletor abaixo para "
                       "conferir qualquer produto.")
    _editor_regras(servico, contexto, quadro, vista, regras, hoje, resumo)
