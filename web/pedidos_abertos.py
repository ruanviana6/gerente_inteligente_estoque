"""Quantidades abertas por produto, observadas na loja e período indicados."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

import streamlit as st

from dados import hoje_local
from integracoes.account_setup import consultar_conta, validar_conta
from integracoes.gestaoclick import ContratoInvalido, GestaoClickError
from integracoes.sales_audit import consultar_vendas_integrais
from web.alertas_produto import IDADE_MAXIMA_SALDO_DIAS
from web.errors import AppError, AuthenticationError, AuthorizationError
from web.rotulos import tabela_legivel
from web.sales_service import access_stamp


def quantidades_abertas(documentos, situacoes):
    """Mantém os totais independentes e uma quantidade desconhecida se houver unidade incompatível."""
    estados = {}
    for nome, campo in (("em separação", "separacao"), ("em andamento", "andamento")):
        ids = [s["id"] for s in situacoes if s["nome"].strip().casefold() == nome]
        if len(ids) != 1 or ids[0] in estados:
            raise ContratoInvalido(f"Confira a situação “{nome}” no GestãoClick. A consulta exige uma correspondência única.")
        estados[ids[0]] = campo
    produtos = {}
    for doc in documentos:
        campo = estados.get(doc.situacao_id)
        if campo is None:
            continue
        for item in doc.itens:
            totais = produtos.setdefault(item.produto_id, {"separacao": Decimal(0), "andamento": Decimal(0)})
            if (item.sigla_unidade or "").strip().upper() != "UN":
                totais[campo] = None
            elif totais[campo] is not None:
                totais[campo] += item.quantidade
    return [{"id": codigo, **{campo: format(qtd, "f") if qtd is not None else None
                              for campo, qtd in totais.items()}} for codigo, totais in produtos.items()]


def total_unidades(produtos, situacao):
    total = Decimal(0)
    for produto in produtos:
        if produto[situacao] is None:
            return "Unidade a conferir"
        total += Decimal(produto[situacao])
    inteiro, _, fracao = format(total, ",f").partition(".")
    fracao = fracao.rstrip("0")
    return inteiro.replace(",", ".") + ("," + fracao if fracao else "")


def painel_pedidos_abertos(servico, contexto, fonte, loja, foto):
    from web.integration_page import _secrets

    auth = servico.auth
    stamp = access_stamp(contexto, auth.generation)

    def conferir():
        if stamp != access_stamp(auth.require("inventory.view"), auth.generation):
            raise AuthorizationError("A autorização mudou durante a consulta.")

    def atualizar_manual():
        try:
            conferir()
            momento = datetime.now(timezone.utc)
            fim = hoje_local().date()
            inicio = fim - timedelta(days=6)
            conta = consultar_conta(auth, _secrets, autorizado=True)
            consulta = consultar_vendas_integrais(auth, _secrets, conta, loja, inicio, fim,
                                                   autorizado=True, conferir_loja=True)
            produtos = quantidades_abertas(consulta.documentos, conta.situacoes)
            validar_conta(auth, conta)
            conferir()
            auth.rpc("pedidos_abertos_salvar", {
                "p_source_id": fonte, "p_store_id": loja,
                "p_inicio": inicio.isoformat(), "p_fim": fim.isoformat(),
                "p_consultado_em": momento.isoformat(), "p_produtos": produtos,
            }, "inventory.view")
            return True
        except (AuthenticationError, AuthorizationError):
            raise
        except (GestaoClickError, AppError) as erro:
            st.warning(f"Consulta não atualizada. {erro}")
            return False

    escopo = {"p_source_id": fonte, "p_store_id": loja}
    st.subheader("Pedidos que ainda podem sair")
    st.caption(f"Loja {loja} · Em separação mostra unidades aguardando saída. Em andamento mostra unidades que ainda podem seguir para separação.")

    salvo = auth.rpc("pedidos_abertos_ler", escopo, "inventory.view")
    conferir()
    if not salvo:
        st.info("A sincronização automática ainda não publicou o quadro de pedidos.")
        if st.button("Consultar últimos 7 dias no GestãoClick", key=f"pedidos_abertos_{fonte}_{loja}"):
            if atualizar_manual():
                salvo = auth.rpc("pedidos_abertos_ler", escopo, "inventory.view")
                conferir()
        if not salvo:
            return

    hora = datetime.fromisoformat(salvo["consultado_em"]).astimezone(ZoneInfo("America/Fortaleza"))
    consultado_em = datetime.fromisoformat(salvo["consultado_em"])
    automatic = salvo.get("automatic") is True
    stale = datetime.now(timezone.utc) - consultado_em.astimezone(timezone.utc) > timedelta(minutes=30)
    if automatic and not stale:
        st.caption("Quadro atualizado automaticamente a partir das vendas consolidadas no Supabase.")
    else:
        if automatic and stale:
            st.warning("A atualização automática dos pedidos está atrasada. Confira o agendador.")
        if st.button("Atualizar últimos 7 dias no GestãoClick", key=f"pedidos_abertos_{fonte}_{loja}"):
            if atualizar_manual():
                salvo = auth.rpc("pedidos_abertos_ler", escopo, "inventory.view")
                conferir()
                hora = datetime.fromisoformat(salvo["consultado_em"]).astimezone(ZoneInfo("America/Fortaleza"))

    inicio, fim = (date.fromisoformat(salvo[c]) for c in ("inicio", "fim"))
    st.caption(f"Pedidos datados de {inicio:%d/%m/%Y} a {fim:%d/%m/%Y} · Situação consultada em {hora:%d/%m/%Y às %H:%M} (Fortaleza).")
    separacao, andamento = st.columns(2)
    separacao.metric("Unidades em separação", total_unidades(salvo["produtos"], "separacao"))
    andamento.metric("Unidades em andamento", total_unidades(salvo["produtos"], "andamento"))
    if foto:
        data_saldo = foto["created_at"].astimezone(ZoneInfo("America/Fortaleza")).date()
        if (hoje_local().date() - data_saldo).days > IDADE_MAXIMA_SALDO_DIAS:
            st.warning(f"O último saldo é de {data_saldo:%d/%m/%Y}. Atualize o catálogo na aba Estoque antes de planejar a reposição.")
    saldos = {r["Produto (ID)"]: r for r in foto["rows"]} if foto else {}
    linhas = []
    for item in salvo["produtos"]:
        produto = saldos.get(item["id"], {})
        linhas.append({"Produto": produto.get("Produto", "Nome indisponível"),
                       "Em separação (unidades)": float(item["separacao"]) if item["separacao"] is not None else None,
                       "Em andamento (unidades)": float(item["andamento"]) if item["andamento"] is not None else None,
                       "Estoque na data da consulta": produto.get("Saldo na fotografia (não atual)"),
                       "Código no GestãoClick": item["id"]})
    if linhas:
        linhas.sort(key=lambda r: (-(r["Em separação (unidades)"] or 0), -(r["Em andamento (unidades)"] or 0), r["Produto"]))
        tabela_legivel(linhas, hide_index=True, width="stretch", key=f"tabela_pedidos_{fonte}_{loja}")
        st.caption("Quantidade em branco indica item com unidade a conferir. O saldo vem da consulta de estoque indicada abaixo.")
    else:
        st.info("Nenhum item de pedido em separação ou em andamento foi encontrado nesse período.")
