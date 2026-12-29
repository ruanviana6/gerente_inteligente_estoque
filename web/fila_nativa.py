"""Consulta nativa da fila sem converter vendas em registros analíticos."""
from datetime import datetime, timedelta
from time import monotonic
from zoneinfo import ZoneInfo

import streamlit as st

from integracoes.account_setup import consultar_conta, validar_conta
from integracoes.configuration import validated_scope
from integracoes.gestaoclick import ContratoInvalido, GestaoClickError
from integracoes.sales_audit import consultar_vendas_integrais
from web.errors import AppError, AuthenticationError, AuthorizationError
from web.sales_service import access_stamp

FUSO = ZoneInfo("America/Fortaleza")


def em_separacao(documentos, situacoes):
    """Exige correspondência única da conta e compara o ID, sem agrupar produtos."""
    ids = [s["id"] for s in situacoes if s["nome"].strip().casefold() == "em separação"]
    if len(ids) != 1 or not ids[0] or sum(s["id"] == ids[0] for s in situacoes) != 1:
        raise ContratoInvalido("Confira a situação Em separação na conta. O ID precisa ser único.")
    return sorted((d for d in documentos if d.situacao_id == ids[0]), key=lambda d: (d.data, d.id))


def consultar(auth, carregar, assinatura, inicio, fim):
    """Valida a loja e o mesmo acesso antes e depois da consulta paginada."""
    def verificar():
        atual = auth.require("integrations.manage")
        if (atual.profile.role != "Master" or not atual.can("shipping.manage")
                or assinatura != access_stamp(atual, auth.generation)):
            raise AuthorizationError("Acesso à fila alterado.")
        return validated_scope(carregar(), atual.profile.organization_id)

    escopo = verificar()
    _, fonte, loja = escopo
    auth.rpc("sync_authorize_source", {"p_source_id": fonte, "p_store_id": loja}, "integrations.manage")
    conta = consultar_conta(auth, carregar, autorizado=True)
    em_separacao([], conta.situacoes)
    lote = consultar_vendas_integrais(auth, carregar, conta, loja, inicio, fim,
                                       autorizado=True, conferir_loja=True)
    validar_conta(auth, conta)
    if verificar() != escopo:
        raise AuthorizationError("A loja mudou durante a consulta.")
    return loja, em_separacao(lote.documentos, conta.situacoes)


def painel(servico, contexto):
    """Mantém a autorização de leitura limitada à sessão e ao escopo atual."""
    from web.integration_page import _secrets

    auth = servico.auth
    assinatura = access_stamp(contexto, auth.generation)
    hoje = datetime.now(FUSO).date()
    st.subheader("Em separação no GestãoClick")
    st.caption("Consulta direta de até sete dias por vez. Pedidos mais antigos exigem outro período. "
               "Esta lista não registra despacho nem modifica estoque.")
    datas = st.date_input("Datas de venda", (hoje - timedelta(days=6), hoje), max_value=hoje,
                          key="fila_nativa_datas")
    if len(datas) != 2 or not 0 <= (datas[1] - datas[0]).days < 7:
        st.info("Escolha de um a sete dias consecutivos.")
        return
    if not st.checkbox("Autorizo consultar a loja e as vendas do período no GestãoClick", key="fila_autorizar"):
        st.button("Atualizar agora", key="fila_nativa_inativa", disabled=True, width="stretch",
                  help="Autorize a consulta acima para atualizar os pedidos.")
        return
    auto = st.toggle("Atualizar a cada 5 minutos enquanto esta tela estiver aberta", key="fila_auto")
    if auto:
        st.caption("Cada atualização consome consultas da cota da API.")
    escopo = (assinatura, tuple(datas), validated_scope(_secrets(), contexto.profile.organization_id))
    chave = "_fila_nativa_leitura"

    @st.fragment(run_every=300 if auto else None)
    def renderizar():
        """Oculta resultados antigos após erro e evita repetir chamadas em cada clique."""
        atual = auth.require("integrations.manage")
        if (validated_scope(_secrets(), atual.profile.organization_id) != escopo[2]
                or assinatura != access_stamp(atual, auth.generation) or atual.profile.role != "Master"
                or not atual.can("shipping.manage")):
            st.session_state.pop(chave, None)
            st.rerun()
            return
        anterior = st.session_state.get(chave)
        if anterior and anterior[0] != escopo:
            anterior = None
            st.session_state.pop(chave, None)
        manual = st.button("Atualizar agora", key="fila_nativa_consultar", type="primary", width="stretch",
                           help="Consulta os pedidos em separação do período escolhido imediatamente.")
        if manual or (auto and (not anterior or monotonic() >= anterior[1])):
            try:
                with st.spinner("Conferindo situações e vendas da loja…"):
                    loja, pedidos = consultar(auth, _secrets, assinatura, *datas)
                anterior = (escopo, monotonic() + 295, datetime.now(FUSO), loja, pedidos)
            except (AuthenticationError, AuthorizationError):
                st.session_state.pop(chave, None)
                raise
            except (GestaoClickError, AppError):
                anterior = (escopo, monotonic() + 595, None, None, [])
            st.session_state[chave] = anterior
        if not anterior:
            return
        _, _, momento, loja, pedidos = anterior
        if momento is None:
            st.warning("Consulta incompleta. Confira loja, situação e período em Administração → Integrações. "
                       "Tente um período menor. No modo automático, nova tentativa em dez minutos.")
            return
        st.caption(f"Loja {loja} · Consulta de {momento:%d/%m/%Y às %H:%M:%S} (Fortaleza)")
        if (datetime.now(FUSO) - momento).total_seconds() > 600:
            st.warning("Esta lista tem mais de dez minutos. Atualize antes de conferir.")
        st.metric("Pedidos em separação", len(pedidos))
        if not pedidos:
            st.info("Nenhum pedido em separação retornado para estas datas.")
        for doc in pedidos:
            with st.expander(f"Pedido {doc.codigo} · {doc.data:%d/%m/%Y} · {len(doc.itens)} itens"):
                if not doc.itens:
                    st.warning("Pedido sem itens retornados. Confira no ERP.")
                for item in doc.itens:
                    variacao = f" · Variação {item.variacao_id}" if item.variacao_id else ""
                    unidade = item.sigla_unidade or "unidade a conferir"
                    st.text(f"Produto {item.produto_id}{variacao} · {item.quantidade} {unidade}")

    renderizar()
