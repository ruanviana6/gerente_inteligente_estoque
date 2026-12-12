"""Fila interna da loja com autoria e horário atribuídos pelo banco."""
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from web.rotulos import tabela_legivel
from web.theme import page_header


def conferir(itens, quantidades):
    """Valida cada linha, inclusive quando um produto se repete."""
    if not itens or set(quantidades) != set(itens):
        return False
    return all(type(q) is int and q == itens[k]["qtd"] and q > 0 for k, q in quantidades.items())


def _mostrar_carga(estado):
    """Distingue a última carga completa da tentativa que afeta este pedido."""
    nomes = {
        "staging": "em preparação", "previewed": "prévia sem confirmação",
        "interrupted": "interrompida", "cancelled": "cancelada", "ausente": "sem carga",
        "completed": "cobertura incompleta" if estado.get("bloqueado") else "confirmada",
    }
    instante = estado.get("ultima_carga")
    horario = "sem registro"
    if instante:
        local = datetime.fromisoformat(instante).astimezone(ZoneInfo("America/Fortaleza"))
        horario = local.strftime("%d/%m/%Y às %H:%M (Fortaleza)")
    st.caption(f"Sincronização: {nomes.get(estado['situacao'], 'indisponível')} · Última carga completa: {horario}")


def _itens(servico, contexto, args, chave, pronto):
    """Carrega sob demanda e vincula cada alteração à revisão exibida."""
    from web.pages import _validar_contexto

    if not st.checkbox("Conferir produtos", key=chave + "_abrir"):
        return False
    auth = servico.auth
    estado = auth.rpc("expedicao_itens", args, "shipping.manage")
    _validar_contexto(contexto, auth.require("shipping.manage"))
    if estado and "situacao" in estado:
        _mostrar_carga(estado)
        if estado.get("bloqueado"):
            st.warning("Separação e despacho bloqueados. Peça ao Master que reconcilie e confirme "
                       "uma carga completa para a loja e a data do pedido.")
            return False
    if estado and estado.get("divergencia"):
        st.error("Os itens do pedido divergiram. Confira o pedido no GestãoClick e reconcilie a sincronização antes do despacho.")
        return False
    if not estado or not estado.get("itens"):
        st.warning("Itens ausentes ou divergentes. Confira a sincronização antes de continuar.")
        return False
    itens = estado["itens"]
    salvos = estado["salvos"]
    revisao = estado["revisao"]
    if estado["mudou"]:
        st.warning("O pedido mudou. Confira novamente todas as quantidades.")
    total = sum(i["qtd"] for i in itens.values())
    feito = sum(salvos.values())
    st.progress(feito / total, text=f"{feito} de {total} unidades salvas")
    valores = {}
    for codigo, item in itens.items():
        qtd = item["qtd"]
        valores[codigo] = st.number_input(
            f"SKU {item['sku']} · Linha {codigo} · Pedido: {qtd} un. · Separado",
            min_value=0, max_value=qtd, step=1, value=salvos.get(codigo, 0),
            key=f"{chave}_{revisao}_{codigo}",
        )
    if st.button("Salvar quantidades", key=f"salvar_{chave}_{revisao}"):
        auth.rpc("expedicao_itens", args | {"p_revisao": revisao, "p_valores": valores}, "shipping.manage")
        st.rerun()
    if any(q != salvos.get(codigo, 0) for codigo, q in valores.items()):
        st.warning("Há alterações pendentes. Salve as quantidades antes de avançar.")
        return False
    if not conferir(itens, salvos):
        st.info("Salve todas as unidades conferidas para liberar a próxima etapa.")
        return False
    if not pronto:
        if st.button("Marcar como separado", key=chave + revisao):
            auth.rpc("expedicao_registrar", args | {"p_acao": "separar"}, "shipping.manage")
            st.rerun()
        return False
    return revisao


def expedicao(servico, contexto):
    """Apresenta o estado persistido da loja e registra uma etapa por vez."""
    from web.pages import _validar_contexto

    page_header("Expedição", "Pedidos em separação na última sincronização. Os registros de despacho ficam no Gerente.")
    if (
        contexto.can("integrations.manage")
        and contexto.profile.role == "Master"
        and st.checkbox("Sincronizar vendas para a fila", key="exp_sync")
    ):
        from integracoes.configuration import missing_configuration
        from web.integration_page import _secrets, sincronizar_vendas

        faltam = set(missing_configuration(_secrets()))
        mapas = {"GESTAOCLICK_FIELD_MAP_JSON", "GESTAOCLICK_STATUS_MAP_JSON"}
        if faltam and faltam <= mapas:
            from web.fila_nativa import painel

            painel(servico, contexto)
            st.caption("A conferência persistente e o despacho exigem os mapas de campos e situações.")
            return

        sincronizar_vendas(servico, expedicao=True)
        st.caption("Desmarque a opção acima para voltar à fila.")
        return
    filtro = st.radio("Fila", ["Pedidos aguardando despacho", "Em atraso", "Despachados"], horizontal=True)
    historico = filtro == "Despachados"
    pagina = st.number_input("Página", value=1, min_value=1, step=1, key=f"pagina_expedicao_{filtro}")
    offset = (pagina - 1) * 50
    if historico:
        linhas = servico.auth.rpc("expedicao_listar", {"p_historico": True, "p_offset": offset}, "shipping.manage")
    else:
        linhas = servico.auth.rpc("expedicao_fila", {"p_atrasados": filtro == "Em atraso", "p_offset": offset}, "shipping.manage")
    _validar_contexto(contexto, servico.auth.require("shipping.manage"))
    if not linhas:
        if not historico and not offset and filtro != "Em atraso":
            situacao = servico.auth.rpc("expedicao_origem", {}, "shipping.manage")
            _validar_contexto(contexto, servico.auth.require("shipping.manage"))
            if situacao != "com_linhas":
                st.warning({
                    "sem_fonte": "Nenhuma loja ativa. Solicite ao Master a conferência da fonte de vendas.",
                    "sem_carga": "Nenhuma sincronização concluída para as lojas ativas. Solicite ao Master a carga de vendas.",
                    "sem_linhas": "Há carga concluída, mas sem itens disponíveis. Confira o período e os filtros da loja.",
                }.get(situacao, "Não foi possível confirmar a origem da fila."))
                return
        st.info("Nenhum despacho nesta página." if historico else "Nenhum pedido em separação nesta página da base sincronizada.")
        return
    if historico:
        for linha in linhas:
            linha["despachado_em"] = datetime.fromisoformat(linha["despachado_em"]).astimezone(
                ZoneInfo("America/Fortaleza")).strftime("%d/%m/%Y %H:%M")
        colunas = {"loja": "Loja", "pedido": "Pedido", "despachado_em": "Data e hora do despacho (Fortaleza)",
                   "responsavel": "Quem despachou", "envio": "Forma de envio", "detalhe": "Quem retirou ou qual excursão",
                   "observacao": "Observação"}
        tabela_legivel([{titulo: linha.get(campo) for campo, titulo in colunas.items()} for linha in linhas],
                     hide_index=True, width="stretch")
        return
    st.caption("Atraso a partir do segundo dia útil após a data do pedido. Contagem de segunda a sexta, horário de Fortaleza.")
    for linha in linhas:
        fonte, loja, pedido = linha["source_id"], linha["loja"], linha["pedido"]
        chave = f"exp_{fonte}_{loja}_{pedido}"
        etapa = "Separação registrada" if linha["separado_em"] else "A separar"
        with st.expander(f"{'Atrasado · ' if linha['atrasado'] else ''}Pedido {pedido} · Loja {loja} · {linha['data_pedido']} · {etapa}"):
            args = {"p_fonte": fonte, "p_loja": loja, "p_pedido": pedido}
            obs = None
            if linha["atrasado"]:
                obs = st.text_area("Justificativa do atraso", value=linha.get("observacao") or "",
                                   max_chars=500, key=chave+"_obs")
                if st.button("Salvar justificativa", key=chave+"_salvar_obs", disabled=not obs.strip()):
                    servico.auth.rpc("expedicao_justificar", args | {"p_observacao": obs}, "shipping.manage")
                    st.success("Justificativa salva.")
            revisao = _itens(servico, contexto, args, chave, bool(linha["separado_em"]))
            if not revisao:
                continue
            envio = st.selectbox("Forma de envio", ["Correios", "Entrega", "Retirada", "Excursão", "Presencial"],
                                 index=None, key=chave+"_envio")
            detalhe = None
            if envio in ("Retirada", "Excursão"):
                detalhe = st.text_input("Quem retirou?" if envio == "Retirada" else "Qual excursão?",
                                        max_chars=120, key=chave+envio)
            if obs is None:
                obs = st.text_area("Observação (opcional)", max_chars=500, key=chave+"_obs")
            if st.button("Confirmar despacho", key=f"{chave}_confirmar_{revisao}",
                         disabled=not envio or (detalhe is not None and not detalhe.strip())
                         or (linha["atrasado"] and not obs.strip())):
                servico.auth.rpc("expedicao_registrar", args | {"p_acao": "despachar", "p_envio": envio,
                                 "p_detalhe": detalhe, "p_observacao": obs}, "shipping.manage")
                st.rerun()
