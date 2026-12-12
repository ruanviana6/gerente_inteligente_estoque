"""Triagem de estoque da loja por consulta nativa, independente da carga analítica."""
from datetime import datetime, timedelta
from decimal import Decimal
from time import monotonic
from zoneinfo import ZoneInfo

import streamlit as st

from integracoes.account_setup import consultar_conta, validar_conta
from integracoes.catalog_full import consultar_catalogo_completo
from integracoes.gestaoclick import ContratoInvalido, GestaoClickError
from integracoes.sales_audit import consultar_vendas_integrais
from reposicao.cenario_manual_real import preparar_reposicao_real
from web.errors import AppError, AuthenticationError, AuthorizationError
from web.sales_service import access_stamp

FUSO = ZoneInfo("America/Fortaleza")


def avaliar(produtos, documentos, situacoes):
    """Compara saldo com sete dias completos, sem abater separações novamente."""
    ids = set()
    for nome in ("em separação", "concretizada"):
        encontrados = [s["id"] for s in situacoes if s["nome"].strip().casefold() == nome]
        if len(encontrados) != 1 or encontrados[0] in ids or not encontrados[0]:
            raise ContratoInvalido("Situações sem correspondência única.")
        ids.add(encontrados[0])
    totais = {}
    incertos = set()
    for doc in documentos:
        if doc.situacao_id not in ids:
            continue
        for item in doc.itens:
            if item.variacao_id or (item.sigla_unidade or "").strip().upper() != "UN":
                incertos.add(item.produto_id)
            else:
                totais[item.produto_id] = totais.get(item.produto_id, Decimal(0)) + item.quantidade
    linhas = []
    for p in produtos:
        saldo = p.estoque
        volume = None if p.variacoes or p.id in incertos else totais.get(p.id)
        dias = saldo * 7 / volume if volume and volume > 0 and saldo is not None and saldo >= 0 else None
        if saldo is None or saldo < 0:
            alerta = "Conferir saldo"
        elif saldo == 0:
            alerta = "Sem estoque"
        elif dias is None:
            alerta = "Sem estimativa"
        elif dias <= 7:
            alerta = "Cobertura curta"
        else:
            alerta = "Acima de 7 dias"
        linhas.append({"Produto": p.nome or p.id, "ID": p.id, "Situação": alerta,
                       "Saldo": float(saldo) if saldo is not None else None,
                       "Vendas brutas (UN)": float(volume) if volume is not None else None,
                       "Dias estimados": round(float(dias), 1) if dias is not None else None})
    return sorted(linhas, key=lambda r: (r["Situação"] != "Sem estoque",
                                         r["Dias estimados"] is None, r["Dias estimados"] or 0, r["ID"]))


def _simular(loja, momento, linhas):
    """Usa a regra existente, exigindo parâmetros e validação explícita por produto."""
    opcoes = {r["ID"]: r for r in linhas if r["Saldo"] is not None and r["Saldo"] >= 0}
    if not opcoes:
        return
    codigo = st.selectbox("Produto para simular", list(opcoes), index=None,
                          format_func=lambda k: f"{opcoes[k]['Produto']} · {k}", key=f"sim_nativa_{loja}")
    if not codigo:
        return
    linha = opcoes[codigo]
    media = linha["Vendas brutas (UN)"]
    foto = {"store_id": loja, "created_at": momento,
            "rows": [{"Produto (ID)": codigo, "Produto": linha["Produto"], "Categoria": ""}]}
    with st.form(f"sim_{loja}_{codigo}_{momento.timestamp()}"):
        saldo = st.text_input("Saldo conferido (UN)", f"{linha['Saldo']:g}")
        diaria = st.text_input("Saída diária conferida (UN)", f"{media / 7:.4f}" if media else "")
        reservas = st.text_input("Reservas ainda não descontadas (UN)")
        prazo = st.text_input("Prazo de entrega (dias)")
        caixa = st.text_input("Unidades por caixa")
        seguranca = st.text_input("Estoque de segurança (UN)")
        ciclo = st.radio("Ciclo em dias", [14, 21], horizontal=True)
        ok = st.checkbox("Conferi unidades, devoluções, disponibilidade, média e parâmetros no ERP.")
        calcular = st.form_submit_button("Simular pedido")
    if calcular:
        try:
            r = preparar_reposicao_real(fotografia=foto, produto_id=codigo, estoque=saldo, reservas=reservas,
                                        media_diaria=diaria, prazo_dias=prazo, unidades_por_caixa=caixa,
                                        seguranca=seguranca, ciclo_dias=ciclo, referencia=momento.date(),
                                        conferencia_explicita=ok).resultado
        except ValueError as erro:
            st.warning(str(erro))
            return
        st.write(f"Necessidade líquida: {r.necessidade_liquida} UN · Solicitar {r.unidades} UN "
                 f"({r.caixas} caixas) · Chegada estimada em {r.data_chegada:%d/%m/%Y}")
        if r.risco_antes_chegada:
            st.warning("Risco de ruptura até a chegada da reposição.")


def painel_estoque(servico, contexto, loja, *, planejar=False):
    """Atualiza apenas mediante consentimento enquanto esta página estiver aberta."""
    from web.integration_page import _secrets

    if not loja or not contexto.can("inventory.view") or not contexto.can("integrations.manage"):
        return
    if contexto.profile.role != "Master" or (planejar and not contexto.can("replenishment.view")):
        return
    auth = servico.auth
    assinatura = access_stamp(contexto, auth.generation)
    chave = f"estoque_direto_{loja}"
    st.subheader(f"Alertas da loja {loja}")
    st.caption("Saldo da consulta e vendas brutas dos sete dias completos anteriores. "
               "A cobertura é uma estimativa sem ajuste de devoluções, reservas ou períodos de ruptura.")
    if not st.checkbox("Autorizo consultar catálogo e vendas no GestãoClick", key=chave + "_ok"):
        st.button("Atualizar agora", key=chave + "_inativo", disabled=True, width="stretch",
                  help="Autorize a consulta acima para atualizar os alertas.")
        return
    auto = st.toggle("Atualizar a cada 5 minutos nesta tela", key=chave + "_auto")

    def verificar():
        atual = auth.require("integrations.manage")
        if (atual.profile.role != "Master" or not atual.can("inventory.view")
                or (planejar and not atual.can("replenishment.view"))
                or assinatura != access_stamp(atual, auth.generation)):
            raise AuthorizationError("Acesso alterado.")

    @st.fragment(run_every=300 if auto else None)
    def mostrar():
        """Revalida a identidade antes de ler ou reapresentar valores da sessão."""
        verificar()
        salvo = st.session_state.get(chave)
        if salvo and salvo[0] != assinatura:
            st.session_state.pop(chave, None)
            salvo = None
        manual = st.button("Atualizar agora", key=chave + "_ler", type="primary", width="stretch",
                           help="Consulta saldo e vendas desta loja sem esperar a atualização automática.")
        if manual or (
            auto and (not salvo or monotonic() >= salvo[1])
        ):
            try:
                fim = datetime.now(FUSO).date() - timedelta(days=1)
                inicio = fim - timedelta(days=6)
                conta = consultar_conta(auth, _secrets, autorizado=True)
                catalogo = consultar_catalogo_completo(auth, _secrets, conta, loja, autorizado=True)
                if catalogo.loja_solicitada != loja:
                    raise ContratoInvalido("Loja divergente.")
                momento = datetime.now(FUSO)
                lote = consultar_vendas_integrais(auth, _secrets, conta, loja, inicio, fim,
                                                   autorizado=True, conferir_loja=True)
                validar_conta(auth, conta)
                verificar()
                linhas = avaliar(catalogo.produtos, lote.documentos, conta.situacoes)
                salvo = (assinatura, monotonic() + 295, momento, linhas)
            except (AuthenticationError, AuthorizationError):
                st.session_state.pop(chave, None)
                raise
            except (AppError, GestaoClickError):
                salvo = (assinatura, monotonic() + 595, None, [])
            st.session_state[chave] = salvo
        if not salvo:
            return
        _, _, momento, linhas = salvo
        if not momento:
            st.warning("A consulta não foi concluída. Confira loja, situações e limites de paginação em Integrações.")
            return
        st.caption(f"Saldo consultado em {momento:%d/%m/%Y às %H:%M:%S} (Fortaleza). "
                   "Pedidos em separação e concretizados entram uma vez no volume bruto.")
        if datetime.now(FUSO) - momento > timedelta(minutes=10):
            st.warning("Saldo com mais de dez minutos. Atualize para simular.")
            return
        riscos = [r for r in linhas if r["Situação"] in ("Sem estoque", "Cobertura curta", "Conferir saldo")]
        st.write(f"Sem estoque: {sum(r['Situação'] == 'Sem estoque' for r in riscos)} · "
                 f"Cobertura de até 7 dias: {sum(r['Situação'] == 'Cobertura curta' for r in riscos)} · "
                 f"Sem estimativa: {sum(r['Situação'] == 'Sem estimativa' for r in linhas)}")
        if any(r["Dias estimados"] is None for r in linhas):
            st.caption("Sem estimativa pode indicar variação, unidade incompatível ou falta de venda válida. "
                       "Um campo vazio não significa venda zero.")
        if riscos or planejar:
            st.dataframe(linhas if planejar else riscos, hide_index=True, width="stretch")
        st.caption("A atualização acima vale para os alertas desta loja. Os lotes salvos têm datas próprias.")
        if planejar:
            _simular(loja, momento, linhas)

    mostrar()
