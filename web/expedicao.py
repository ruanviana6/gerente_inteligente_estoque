"""Fila interna da loja com layout Stitch, autoria e horário atribuídos pelo banco."""
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from web.rotulos import tabela_legivel
from web.theme import metric_card, status_badge, surface


def conferir(itens, quantidades):
    """Valida cada linha, inclusive quando um produto se repete."""
    if not itens or set(quantidades) != set(itens):
        return False
    return all(type(q) is int and q == itens[k]["qtd"] and q > 0 for k, q in quantidades.items())


def _mostrar_carga(estado):
    """Distingue a última carga completa da tentativa que afeta este pedido."""
    nomes = {
        "staging": "em preparação",
        "previewed": "prévia sem confirmação",
        "interrupted": "interrompida",
        "cancelled": "cancelada",
        "ausente": "sem carga",
        "completed": "cobertura incompleta" if estado.get("bloqueado") else "confirmada",
    }
    instante = estado.get("ultima_carga")
    horario = "sem registro"
    if instante:
        local = datetime.fromisoformat(instante).astimezone(ZoneInfo("America/Fortaleza"))
        horario = local.strftime("%d/%m/%Y às %H:%M (Fortaleza)")
    st.caption(f"Sincronização: {nomes.get(estado['situacao'], 'indisponível')} · Última carga completa: {horario}")


def _marcar_quantidade_pendente(chave):
    """Marca a revisão como alterada antes de reexecutar a página."""
    st.session_state[chave] = True


def _itens(servico, contexto, args, chave, pronto):
    """Carrega itens do pedido sob demanda (via botão) e vincula alterações à revisão."""
    from web.pages import _validar_contexto

    auth = servico.auth
    estado = auth.rpc("expedicao_itens", args, "shipping.manage")
    _validar_contexto(contexto, auth.require("shipping.manage"))
    if estado and "situacao" in estado:
        _mostrar_carga(estado)
        if estado.get("bloqueado"):
            st.warning(
                "Separação e despacho bloqueados. Peça ao Master que reconcilie e confirme "
                "uma carga completa para a loja e a data do pedido."
            )
            return False
    if estado and estado.get("divergencia"):
        st.error(
            "Os itens do pedido divergiram. Confira o pedido no GestãoClick e reconcilie "
            "a sincronização antes do despacho."
        )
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
    st.progress(feito / total if total else 0.0, text=f"{feito} de {total} unidades conferidas")
    valores = {}
    pendencia_key = f"{chave}_{revisao}_quantidade_pendente"
    st.session_state.setdefault(pendencia_key, False)
    for codigo, item in itens.items():
        qtd = item["qtd"]
        valores[codigo] = st.number_input(
            f"SKU {item['sku']} · Linha {codigo} · Pedido: {qtd} un.",
            min_value=0,
            max_value=qtd,
            step=1,
            value=salvos.get(codigo, 0),
            key=f"{chave}_{revisao}_{codigo}",
            on_change=_marcar_quantidade_pendente,
            args=(pendencia_key,),
        )
    col_a, col_b = st.columns([1, 1], gap="small")
    with col_a:
        if st.button("Salvar quantidades", key=f"salvar_{chave}_{revisao}", width="stretch"):
            auth.rpc("expedicao_itens", args | {"p_revisao": revisao, "p_valores": valores}, "shipping.manage")
            st.session_state[pendencia_key] = False
            st.rerun()
    if st.session_state.get(pendencia_key, False) or any(
        q != salvos.get(codigo, 0) for codigo, q in valores.items()
    ):
        st.caption("Há alterações não salvas nas quantidades.")
        return False
    if not conferir(itens, salvos):
        st.caption("Salve todas as unidades conferidas para liberar o despacho.")
        return False
    if not pronto:
        with col_b:
            if st.button("Marcar como separado", key=chave + revisao, type="primary", width="stretch"):
                auth.rpc("expedicao_registrar", args | {"p_acao": "separar"}, "shipping.manage")
                st.rerun()
        return False
    return revisao


def expedicao(servico, contexto):
    """Tela de Expedição no layout Stitch: 3 KPIs, abas de fila e ações diretas sem checkboxes."""
    from web.pages import _validar_contexto

    # Cabeçalho Stitch: título à esquerda, status + botão primário à direita
    cab_esq, cab_dir = st.columns([3.2, 1.8], gap="small", vertical_alignment="center")
    with cab_esq:
        st.title("Expedição", anchor=False)
        st.caption("Pedidos em separação e controle de saída · horário de Fortaleza")
    with cab_dir:
        with st.container(horizontal=True, horizontal_alignment="right", vertical_alignment="center", gap="small"):
            status_badge("Fila sincronizada", tone="success")
            if st.button("Atualizar agora", key="expedicao_atualizar_topo", type="primary"):
                st.rerun()

    # Consulta os lotes necessários para os KPIs e a fila ativa (mesmo RPC seguro)
    fila_aguardando = servico.auth.rpc("expedicao_fila", {"p_atrasados": False, "p_offset": 0}, "shipping.manage") or []
    _validar_contexto(contexto, servico.auth.require("shipping.manage"))
    fila_atrasados = servico.auth.rpc("expedicao_fila", {"p_atrasados": True, "p_offset": 0}, "shipping.manage") or []
    _validar_contexto(contexto, servico.auth.require("shipping.manage"))
    fila_despachados = servico.auth.rpc("expedicao_listar", {"p_historico": True, "p_offset": 0}, "shipping.manage") or []
    _validar_contexto(contexto, servico.auth.require("shipping.manage"))

    # 3 KPIs Stitch
    k1, k2, k3 = st.columns(3, gap="small")
    with k1:
        metric_card(
            "Aguardando despacho",
            str(len(fila_aguardando)),
            key="exp_kpi_aguardando",
            note="Separação pronta ou em andamento",
            tone="info",
            width="stretch",
        )
    with k2:
        metric_card(
            "Em atraso",
            str(len(fila_atrasados)),
            key="exp_kpi_atrasados",
            note="Prioridade imediata de saída",
            tone="danger" if fila_atrasados else "neutral",
            width="stretch",
        )
    with k3:
        metric_card(
            "Despachados",
            str(len(fila_despachados)),
            key="exp_kpi_despachados",
            note="Confirmados na página atual",
            tone="success",
            width="stretch",
        )

    # Barra de filtros Stitch: 3 botões de fila + busca
    opcoes_fila = {
        "aguardando": f"Aguardando ({len(fila_aguardando)})",
        "atraso": f"Em atraso ({len(fila_atrasados)})",
        "despachados": f"Despachados ({len(fila_despachados)})",
    }
    filtro_chave = st.session_state.get("_exp_filtro_ativo", "aguardando")
    if filtro_chave not in opcoes_fila:
        filtro_chave = "aguardando"

    f_col, b_col, p_col = st.columns([2.8, 1.8, 0.7], gap="small", vertical_alignment="bottom")
    with f_col:
        with st.container(horizontal=True, gap="small"):
            for k, rotulo in opcoes_fila.items():
                if st.button(
                    rotulo,
                    key=f"exp_tab_{k}",
                    type="primary" if filtro_chave == k else "secondary",
                ):
                    st.session_state["_exp_filtro_ativo"] = k
                    st.rerun()
    with b_col:
        busca = st.text_input(
            "Buscar",
            placeholder="Buscar pedido ou loja…",
            label_visibility="collapsed",
            key="exp_busca_texto",
        ).strip().lower()
    with p_col:
        pagina = st.number_input(
            "Página",
            value=1,
            min_value=1,
            step=1,
            key=f"pagina_expedicao_{filtro_chave}",
            label_visibility="collapsed",
        )

    historico = filtro_chave == "despachados"
    offset = (pagina - 1) * 50
    if offset == 0:
        linhas = (
            fila_despachados
            if historico
            else (fila_atrasados if filtro_chave == "atraso" else fila_aguardando)
        )
    elif historico:
        linhas = servico.auth.rpc("expedicao_listar", {"p_historico": True, "p_offset": offset}, "shipping.manage") or []
    else:
        linhas = servico.auth.rpc(
            "expedicao_fila",
            {"p_atrasados": filtro_chave == "atraso", "p_offset": offset},
            "shipping.manage",
        ) or []
    _validar_contexto(contexto, servico.auth.require("shipping.manage"))

    if busca and linhas:
        linhas = [
            linha for linha in linhas
            if busca in str(linha.get("pedido_codigo") or "").lower()
            or busca in str(linha.get("pedido", "")).lower()
            or busca in str(linha.get("loja", "")).lower()
            or busca in str(linha.get("envio", "")).lower()
        ]

    if not linhas:
        if not historico and not offset and not busca and filtro_chave == "aguardando":
            situacao = servico.auth.rpc("expedicao_origem", {}, "shipping.manage")
            _validar_contexto(contexto, servico.auth.require("shipping.manage"))
            if situacao != "com_linhas":
                st.warning({
                    "sem_fonte": "Nenhuma loja ativa. Solicite ao Master a conferência da fonte de vendas.",
                    "sem_carga": "Nenhuma sincronização concluída para as lojas ativas. Solicite ao Master a carga de vendas.",
                    "sem_linhas": "Há carga concluída, mas sem itens disponíveis. Confira o período e os filtros da loja.",
                }.get(situacao, "Não foi possível confirmar a origem da fila."))
                return
        st.info(
            "Nenhum despacho encontrado nesta visualização."
            if historico
            else "Nenhum pedido encontrado nesta visualização."
        )
        return

    if historico:
        formatadas = []
        for linha in linhas:
            dt = linha.get("despachado_em")
            if dt:
                dt = datetime.fromisoformat(dt).astimezone(ZoneInfo("America/Fortaleza")).strftime("%d/%m/%Y %H:%M")
            formatadas.append({
                "Loja": linha.get("loja"),
                "Pedido": linha.get("pedido_codigo") or linha.get("pedido"),
                "Despachado em (Fortaleza)": dt,
                "Quem despachou": linha.get("responsavel"),
                "Forma de envio": linha.get("envio"),
                "Retirada / Excursão": linha.get("detalhe"),
                "Observação": linha.get("observacao"),
            })
        tabela_legivel(formatadas, hide_index=True, width="stretch")
        return

    st.caption("Atraso contado a partir do 2º dia útil após a data do pedido (seg–sex, Fortaleza).")
    # Cabeçalho tabular limpo
    h1, h2, h3, h4, h5, h6 = st.columns([0.9, 1.5, 0.9, 1.0, 1.0, 1.6], gap="small")
    h1.caption("PEDIDO")
    h2.caption("CLIENTE E DESTINO")
    h3.caption("ITENS")
    h4.caption("SEPARAÇÃO")
    h5.caption("PRAZO / SAÍDA")
    h6.caption("AÇÃO")

    for linha in linhas:
        fonte, loja, pedido = linha["source_id"], linha["loja"], linha["pedido"]
        pedido_exibicao = str(linha.get("pedido_codigo") or pedido)
        chave = f"exp_{fonte}_{loja}_{pedido}"
        chave_aberto = f"{chave}_painel_aberto"
        separado = bool(linha["separado_em"])
        atrasado = bool(linha["atrasado"])
        aberto = bool(st.session_state.get(chave_aberto, False))
        args = {"p_fonte": fonte, "p_loja": loja, "p_pedido": pedido}

        cliente_lbl = linha.get("cliente") or f"Loja {loja}"
        destino_lbl = linha.get("destino") or f"Pedido {linha['data_pedido']}"
        itens_qtd = linha.get("itens_qtd")
        skus_qtd = linha.get("skus_qtd")
        prazo_lbl = str(linha.get("prazo_data") or linha["data_pedido"])
        with surface(f"{chave}_row"):
            c1, c2, c3, c4, c5, c6 = st.columns([0.9, 1.5, 0.9, 1.0, 1.0, 1.6], gap="small", vertical_alignment="center")
            with c1:
                st.markdown(f"**#{pedido_exibicao}**")
                if pedido_exibicao != str(pedido):
                    st.caption(f"ID {pedido}")
            with c2:
                st.markdown(f"**{cliente_lbl}**")
                st.caption(destino_lbl)
            with c3:
                if itens_qtd is not None and float(itens_qtd) > 0:
                    st.write(f"{int(round(float(itens_qtd)))} un.")
                    if skus_qtd:
                        st.caption(f"{int(skus_qtd)} SKUs")
                else:
                    st.caption("Conferir")
            with c4:
                status_badge(
                    "Separação pronta" if separado else "A separar",
                    tone="success" if separado else "warning",
                )
            with c5:
                st.write(prazo_lbl)
                if atrasado:
                    status_badge("Atrasado", tone="danger")
            with c6:
                envio = st.selectbox(
                    "Envio",
                    ["Correios", "Entrega", "Retirada", "Excursão", "Presencial"],
                    index=None,
                    placeholder="Envio…",
                    label_visibility="collapsed",
                    key=f"{chave}_envio",
                )
                if st.button(
                    "Fechar" if aberto else "Conferir / Despachar",
                    key=f"{chave}_toggle_itens",
                    type="primary" if separado else "secondary",
                    width="stretch",
                ):
                    st.session_state[chave_aberto] = not aberto
                    st.rerun()

            if aberto:
                st.divider()
                obs = None
                if atrasado:
                    obs = st.text_area(
                        "Justificativa do atraso",
                        value=linha.get("observacao") or "",
                        max_chars=500,
                        key=f"{chave}_obs",
                    )
                    if st.button("Salvar justificativa", key=f"{chave}_salvar_obs", disabled=not obs.strip()):
                        servico.auth.rpc("expedicao_justificar", args | {"p_observacao": obs}, "shipping.manage")
                        st.success("Justificativa salva.")
                revisao = _itens(servico, contexto, args, chave, separado)
                if not revisao:
                    continue
                detalhe = None
                if envio in ("Retirada", "Excursão"):
                    detalhe = st.text_input(
                        "Quem retirou?" if envio == "Retirada" else "Qual excursão?",
                        max_chars=120,
                        key=chave + envio,
                    )
                if obs is None:
                    obs = st.text_area("Observação (opcional)", max_chars=500, key=f"{chave}_obs")
                if st.button(
                    "Saiu / Despachar",
                    key=f"{chave}_confirmar_{revisao}",
                    type="primary",
                    disabled=not envio
                    or (detalhe is not None and not detalhe.strip())
                    or (atrasado and not obs.strip()),
                ):
                    servico.auth.rpc(
                        "expedicao_registrar",
                        args | {
                            "p_acao": "despachar",
                            "p_envio": envio,
                            "p_detalhe": detalhe,
                            "p_observacao": obs,
                        },
                        "shipping.manage",
                    )
                    st.rerun()
