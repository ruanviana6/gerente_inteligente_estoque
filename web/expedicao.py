"""Fila interna da loja com layout Stitch, autoria e horário atribuídos pelo banco."""
import hashlib
from datetime import date, datetime
from zoneinfo import ZoneInfo

import streamlit as st

from analytics.expedicao_inteligencia import (
    calcular_aging_pedido,
    classificar_aging,
    detectar_skus_sem_categoria,
    montar_linha_tempo_pedido,
    resumir_expedicao_operacional,
)
from web.errors import AppError
from web.rotulos import tabela_legivel
from web.theme import metric_card, status_badge, surface

_FUSO_FORTALEZA = ZoneInfo("America/Fortaleza")


def _parse_data(valor) -> date | None:
    """Converte data ISO (YYYY-MM-DD) ou timestamp ISO em date no fuso de Fortaleza."""
    if not valor:
        return None
    if isinstance(valor, datetime):
        return (valor.astimezone(_FUSO_FORTALEZA) if valor.tzinfo else valor).date()
    if isinstance(valor, date):
        return valor
    texto = str(valor).strip()
    if not texto:
        return None
    try:
        if len(texto) == 10 and texto[4] == "-" and texto[7] == "-":
            return date.fromisoformat(texto)
        dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        return (dt.astimezone(_FUSO_FORTALEZA) if dt.tzinfo else dt).date()
    except ValueError:
        return None


def _formatar_data_br(valor) -> str:
    """Formata data ISO ou date no modelo brasileiro DD/MM/AAAA."""
    d = _parse_data(valor)
    if d is not None:
        return d.strftime("%d/%m/%Y")
    return str(valor or "—")


def _formatar_data_hora_br(valor) -> str:
    """Formata timestamp ISO no modelo brasileiro DD/MM/AAAA HH:MM (Fortaleza)."""
    if not valor:
        return ""
    if isinstance(valor, datetime):
        dt = valor.astimezone(_FUSO_FORTALEZA) if valor.tzinfo else valor
        return dt.strftime("%d/%m/%Y %H:%M")
    texto = str(valor).strip()
    if not texto:
        return ""
    try:
        if len(texto) == 10 and texto[4] == "-" and texto[7] == "-":
            return date.fromisoformat(texto).strftime("%d/%m/%Y")
        dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        dt = dt.astimezone(_FUSO_FORTALEZA) if dt.tzinfo else dt
        return dt.strftime("%d/%m/%Y %H:%M")
    except ValueError:
        return texto


def _filtrar_linhas_por_periodo(linhas: list[dict], periodo, *, historico: bool = False) -> list[dict]:
    """Filtra a fila ou o histórico pelo intervalo escolhido no calendário."""
    if not linhas or not periodo:
        return linhas
    if isinstance(periodo, date) and not isinstance(periodo, datetime):
        inicio = fim = periodo
    elif isinstance(periodo, (tuple, list)):
        datas = [d for d in periodo if isinstance(d, date)]
        if not datas:
            return linhas
        inicio = min(datas)
        fim = max(datas)
    else:
        return linhas

    filtradas: list[dict] = []
    for linha in linhas:
        ref = _parse_data(linha.get("despachado_em")) if historico else (
            _parse_data(linha.get("data_pedido")) or _parse_data(linha.get("em_separacao_em"))
        )
        if ref is not None and inicio <= ref <= fim:
            filtradas.append(linha)
    return filtradas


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

    # Barra de filtros Stitch: abas de fila + busca + calendário + página
    opcoes_fila = {
        "aguardando": f"Aguardando ({len(fila_aguardando)})",
        "atraso": f"Em atraso ({len(fila_atrasados)})",
        "despachados": f"Despachados ({len(fila_despachados)})",
        "indicadores": "Indicadores & Divergências",
    }
    filtro_chave = st.session_state.get("_exp_filtro_ativo", "aguardando")
    if filtro_chave not in opcoes_fila:
        filtro_chave = "aguardando"

    f_col, b_col, d_col, p_col = st.columns([2.9, 1.3, 1.2, 0.6], gap="small", vertical_alignment="bottom")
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
            placeholder="Buscar pedido ou cliente…",
            label_visibility="collapsed",
            key="exp_busca_texto",
        ).strip().lower()
    with d_col:
        periodo_cal = st.date_input(
            "Filtrar por data",
            value=(),
            format="DD/MM/YYYY",
            key=f"exp_calendario_{filtro_chave}",
            help="Selecione um dia ou intervalo (DD/MM/AAAA) para filtrar os pedidos.",
            label_visibility="collapsed",
        )
    with p_col:
        pagina = st.number_input(
            "Página",
            value=1,
            min_value=1,
            step=1,
            key=f"pagina_expedicao_{filtro_chave}",
            label_visibility="collapsed",
        )

    if filtro_chave == "indicadores":
        _render_painel_indicadores_divergencias(servico, contexto, fila_aguardando, fila_despachados)
        return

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
            or busca in str(linha.get("cliente") or "").lower()
            or busca in str(linha.get("loja", "")).lower()
            or busca in str(linha.get("envio", "")).lower()
        ]

    tem_filtro_data = bool(periodo_cal)
    if tem_filtro_data and linhas:
        linhas = _filtrar_linhas_por_periodo(linhas, periodo_cal, historico=historico)

    if not linhas:
        if not historico and not offset and not busca and not tem_filtro_data and filtro_chave == "aguardando":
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
            dt = _formatar_data_hora_br(linha.get("despachado_em")) or None
            formatadas.append({
                "Pedido": linha.get("pedido_codigo") or linha.get("pedido"),
                "Cliente": linha.get("cliente") or f"Loja {linha.get('loja')}",
                "Despachado em (Fortaleza)": dt,
                "Quem despachou": linha.get("responsavel"),
                "Forma de envio": linha.get("envio"),
                "Retirada / Excursão": linha.get("detalhe"),
                "Observação": linha.get("observacao"),
            })
        tabela_legivel(formatadas, hide_index=True, width="stretch")
        return

    modo_visao = st.session_state.get("_exp_modo_visao", "cliente")
    if modo_visao not in ("cliente", "pedido"):
        modo_visao = "cliente"
    cap_col, modo_col = st.columns([3.2, 1.4], gap="small", vertical_alignment="center")
    with cap_col:
        st.caption(
            "Atraso contado a partir do 2º dia útil após a data do pedido (seg–sex, Fortaleza). "
            "Data 'Em sep.' indica a primeira detecção pela sincronização."
        )
    with modo_col:
        with st.container(horizontal=True, horizontal_alignment="right", gap="small"):
            if st.button(
                "Por cliente",
                key="exp_modo_cliente",
                type="primary" if modo_visao == "cliente" else "secondary",
            ):
                st.session_state["_exp_modo_visao"] = "cliente"
                st.rerun()
            if st.button(
                "Por pedido",
                key="exp_modo_pedido",
                type="primary" if modo_visao == "pedido" else "secondary",
            ):
                st.session_state["_exp_modo_visao"] = "pedido"
                st.rerun()

    # Cabeçalho tabular limpo
    h1, h2, h3, h4, h5, h6 = st.columns([0.9, 1.5, 0.85, 0.95, 1.15, 1.55], gap="small")
    h1.caption("PEDIDO")
    h2.caption("CLIENTE E DESTINO")
    h3.caption("ITENS")
    h4.caption("SEPARAÇÃO")
    h5.caption("SEPARAÇÃO / PRAZO")
    h6.caption("AÇÃO")

    if modo_visao == "cliente":
        grupos = _agrupar_por_cliente(linhas)
        for grupo_chave, pedidos_grupo in grupos:
            if len(pedidos_grupo) == 1:
                _render_pedido_individual(servico, contexto, pedidos_grupo[0])
            else:
                _render_grupo_cliente(servico, contexto, grupo_chave, pedidos_grupo)
    else:
        for linha in linhas:
            _render_pedido_individual(servico, contexto, linha)


def _agrupar_por_cliente(linhas: list[dict]) -> list[tuple[str, list[dict]]]:
    """Agrupa pedidos pelo nome do cliente preservando a ordem de prioridade.

    Pedidos sem cliente identificado permanecem em grupos individuais para nunca
    misturar destinatários distintos.
    """
    grupos: dict[str, list[dict]] = {}
    ordem: list[str] = []
    for linha in linhas:
        cliente = str(linha.get("cliente") or "").strip()
        if cliente:
            chave = f"cli_{cliente.casefold()}"
        else:
            chave = f"ped_{linha['source_id']}_{linha['loja']}_{linha['pedido']}"
        if chave not in grupos:
            grupos[chave] = []
            ordem.append(chave)
        grupos[chave].append(linha)
    return [(chave, grupos[chave]) for chave in ordem]


def _render_pedido_individual(servico, contexto, linha: dict) -> None:
    """Renderiza a linha/card individual de um pedido na fila de expedição."""
    fonte, loja, pedido = linha["source_id"], linha["loja"], linha["pedido"]
    pedido_exibicao = str(linha.get("pedido_codigo") or pedido)
    chave = f"exp_{fonte}_{loja}_{pedido}"
    chave_aberto = f"{chave}_painel_aberto"
    separado = bool(linha["separado_em"])
    atrasado = bool(linha["atrasado"])
    aberto = bool(st.session_state.get(chave_aberto, False))
    args = {"p_fonte": fonte, "p_loja": loja, "p_pedido": pedido}

    cliente_lbl = str(linha.get("cliente") or "").strip() or f"Cliente não informado · Loja {loja}"
    data_pedido_br = _formatar_data_br(linha.get("data_pedido"))
    destino_lbl = linha.get("destino") or f"Pedido {data_pedido_br}"
    itens_qtd = linha.get("itens_qtd")
    skus_qtd = linha.get("skus_qtd")
    prazo_lbl = _formatar_data_br(linha.get("prazo_data") or linha.get("data_pedido"))
    em_sep_lbl = _formatar_data_hora_br(linha.get("em_separacao_em"))
    aging_dias = calcular_aging_pedido(linha)
    _, aging_tom = classificar_aging(aging_dias)
    with surface(f"{chave}_row"):
        c1, c2, c3, c4, c5, c6 = st.columns([0.9, 1.5, 0.85, 0.95, 1.15, 1.55], gap="small", vertical_alignment="center")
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
            st.write(f"Prazo: {prazo_lbl}")
            if em_sep_lbl:
                st.caption(f"Em sep.: {em_sep_lbl}")
            with st.container(horizontal=True, gap="small"):
                status_badge(f"{aging_dias}d úteis", tone=aging_tom)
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
            chave_hist = f"{chave}_hist_aberto"
            hist_aberto = bool(st.session_state.get(chave_hist, False))
            if st.button(
                "Ocultar linha do tempo" if hist_aberto else "Ver linha do tempo do pedido",
                key=f"{chave}_toggle_hist",
                type="secondary",
            ):
                st.session_state[chave_hist] = not hist_aberto
                st.rerun()
            if hist_aberto:
                try:
                    hist_dados = servico.auth.rpc("expedicao_historico_pedido", args, "shipping.manage")
                except AppError as exc:
                    st.warning(str(exc))
                else:
                    eventos = montar_linha_tempo_pedido(hist_dados)
                    if eventos:
                        tabela_legivel(eventos, hide_index=True, width="stretch")
                    else:
                        st.caption("Sem eventos históricos registrados para este pedido.")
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
                return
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


def _render_grupo_cliente(servico, contexto, grupo_chave: str, pedidos_grupo: list[dict]) -> None:
    """Agrupa múltiplos romaneios/pedidos do mesmo cliente para conferência e despacho em lote."""
    chave_grupo = f"exp_grp_{hashlib.sha1(grupo_chave.encode('utf-8')).hexdigest()[:12]}"
    chave_aberto = f"{chave_grupo}_aberto"
    aberto = bool(st.session_state.get(chave_aberto, False))

    cliente_lbl = str(pedidos_grupo[0].get("cliente") or "").strip()
    codigos = [str(p.get("pedido_codigo") or p["pedido"]) for p in pedidos_grupo]
    prontos = sum(1 for p in pedidos_grupo if p.get("separado_em"))
    algum_atrasado = any(bool(p.get("atrasado")) for p in pedidos_grupo)
    total_itens = sum(float(p.get("itens_qtd") or 0) for p in pedidos_grupo)
    total_skus = sum(int(p.get("skus_qtd") or 0) for p in pedidos_grupo)
    prazo_urgente_iso = min(str(p.get("prazo_data") or p["data_pedido"]) for p in pedidos_grupo)
    prazo_urgente_br = _formatar_data_br(prazo_urgente_iso)
    datas_sep = [p.get("em_separacao_em") for p in pedidos_grupo if p.get("em_separacao_em")]
    em_sep_grupo = _formatar_data_hora_br(min(str(d) for d in datas_sep)) if datas_sep else ""
    aging_max_grp = max(calcular_aging_pedido(p) for p in pedidos_grupo)
    _, aging_tom_grp = classificar_aging(aging_max_grp)
    todos_prontos = prontos == len(pedidos_grupo)

    with surface(f"{chave_grupo}_row"):
        c1, c2, c3, c4, c5, c6 = st.columns([0.9, 1.5, 0.85, 0.95, 1.15, 1.55], gap="small", vertical_alignment="center")
        with c1:
            st.markdown(f"**{len(pedidos_grupo)} pedidos**")
            resumo_codigos = ", ".join(f"#{c}" for c in codigos[:3])
            if len(codigos) > 3:
                resumo_codigos += f" +{len(codigos) - 3}"
            st.caption(resumo_codigos)
        with c2:
            st.markdown(f"**{cliente_lbl}**")
            st.caption("Múltiplos romaneios do mesmo cliente")
        with c3:
            if total_itens > 0:
                st.write(f"{int(round(total_itens))} un.")
                if total_skus:
                    st.caption(f"{total_skus} SKUs")
            else:
                st.caption("Conferir")
        with c4:
            if todos_prontos:
                status_badge("Separação pronta", tone="success")
            elif prontos > 0:
                status_badge(f"{prontos}/{len(pedidos_grupo)} prontos", tone="info")
            else:
                status_badge("A separar", tone="warning")
        with c5:
            st.write(f"Prazo: {prazo_urgente_br}")
            if em_sep_grupo:
                st.caption(f"Em sep.: {em_sep_grupo}")
            with st.container(horizontal=True, gap="small"):
                status_badge(f"{aging_max_grp}d úteis", tone=aging_tom_grp)
                if algum_atrasado:
                    status_badge("Atrasado", tone="danger")
        with c6:
            envio = st.selectbox(
                "Envio do cliente",
                ["Correios", "Entrega", "Retirada", "Excursão", "Presencial"],
                index=None,
                placeholder="Envio…",
                label_visibility="collapsed",
                key=f"{chave_grupo}_envio",
            )
            if st.button(
                "Fechar" if aberto else "Conferir / Despachar",
                key=f"{chave_grupo}_toggle",
                type="primary" if todos_prontos else "secondary",
                width="stretch",
            ):
                st.session_state[chave_aberto] = not aberto
                st.rerun()

        if not aberto:
            return

        st.divider()
        st.caption("Selecione os pedidos/romaneios que sairão juntos nesta remessa:")
        selecionados: list[dict] = []
        for linha in pedidos_grupo:
            fonte, loja, pedido = linha["source_id"], linha["loja"], linha["pedido"]
            codigo_lbl = str(linha.get("pedido_codigo") or pedido)
            separado = bool(linha.get("separado_em"))
            qtd = int(round(float(linha.get("itens_qtd") or 0)))
            status_txt = "Separação pronta" if separado else "A separar"
            data_ped_br = _formatar_data_br(linha.get("data_pedido"))
            sep_item = _formatar_data_br(linha.get("em_separacao_em")) if linha.get("em_separacao_em") else ""
            sufixo_sep = f" · Em sep. {sep_item}" if sep_item else ""
            marcado = st.checkbox(
                f"Pedido #{codigo_lbl} · {qtd} un. · {status_txt} · Pedido {data_ped_br}{sufixo_sep}",
                value=True,
                key=f"{chave_grupo}_sel_{fonte}_{loja}_{pedido}",
            )
            if marcado:
                selecionados.append(linha)

        if not selecionados:
            st.info("Marque ao menos um pedido para conferir ou despachar.")
            return

        pendentes_separacao = [p for p in selecionados if not p.get("separado_em")]
        for linha in pendentes_separacao:
            fonte, loja, pedido = linha["source_id"], linha["loja"], linha["pedido"]
            codigo_lbl = str(linha.get("pedido_codigo") or pedido)
            chave_ped = f"exp_{fonte}_{loja}_{pedido}"
            args = {"p_fonte": fonte, "p_loja": loja, "p_pedido": pedido}
            st.markdown(f"**Conferência do pedido #{codigo_lbl}**")
            _itens(servico, contexto, args, chave_ped, False)

        if pendentes_separacao:
            st.caption("Conclua e marque como separado cada pedido selecionado acima para liberar o despacho em lote.")
            return

        detalhe = None
        if envio in ("Retirada", "Excursão"):
            detalhe = st.text_input(
                "Quem retirou?" if envio == "Retirada" else "Qual excursão?",
                max_chars=120,
                key=f"{chave_grupo}_detalhe_{envio}",
            )
        precisa_justificativa = any(bool(p.get("atrasado")) for p in selecionados)
        obs_lote = st.text_area(
            "Justificativa do atraso (obrigatória para pedidos em atraso)"
            if precisa_justificativa
            else "Observação do despacho (opcional)",
            max_chars=500,
            key=f"{chave_grupo}_obs",
        )
        desabilitado = (
            not envio
            or (detalhe is not None and not detalhe.strip())
            or (precisa_justificativa and not obs_lote.strip())
        )
        rotulo_btn = (
            f"Despachar {len(selecionados)} pedidos do cliente"
            if len(selecionados) > 1
            else "Saiu / Despachar"
        )
        if st.button(rotulo_btn, key=f"{chave_grupo}_despachar_lote", type="primary", disabled=desabilitado):
            for linha in selecionados:
                args = {
                    "p_fonte": linha["source_id"],
                    "p_loja": linha["loja"],
                    "p_pedido": linha["pedido"],
                }
                servico.auth.rpc(
                    "expedicao_registrar",
                    args | {
                        "p_acao": "despachar",
                        "p_envio": envio,
                        "p_detalhe": detalhe,
                        "p_observacao": obs_lote,
                    },
                    "shipping.manage",
                )
            st.rerun()


def _render_painel_indicadores_divergencias(
    servico,
    contexto,
    fila_aguardando: list[dict],
    fila_despachados: list[dict],
) -> None:
    """Painel Etapa 2: aging em dias úteis, tempos reais confirmados e divergências operacionais."""
    resumo = resumir_expedicao_operacional(fila_aguardando, fila_despachados)
    faixas = resumo["faixas"]

    st.subheader("Aging da fila atual (dias úteis · seg–sex)", anchor=False)
    a1, a2, a3, a4 = st.columns(4, gap="small")
    with a1:
        metric_card("No prazo (0–1d)", str(faixas["no_prazo"]), key="exp_ind_01", note="Dentro do ciclo normal", tone="success", width="stretch")
    with a2:
        metric_card("Atenção (2–3d)", str(faixas["atencao"]), key="exp_ind_23", note="Monitorar separação", tone="warning", width="stretch")
    with a3:
        metric_card("Crítico (4+ d)", str(faixas["critico"]), key="exp_ind_4p", note="Prioridade máxima", tone="danger" if faixas["critico"] else "neutral", width="stretch")
    with a4:
        media_txt = f"{resumo['aging_medio_dias_uteis']:.1f}".replace(".", ",")
        metric_card(
            "Aging médio / máx.",
            f"{media_txt}d",
            key="exp_ind_media",
            note=f"Máximo: {resumo['aging_max_dias_uteis']}d úteis · {resumo['prontos']} pronto(s)",
            tone="info",
            width="stretch",
        )

    st.subheader("Indicadores reais de atendimento (despachos confirmados)", anchor=False)
    if resumo["total_despachados_confirmados"] == 0:
        st.info(
            "Ainda não há despachos confirmados no app para calcular tempo real de separação, "
            "tempo de despacho ou taxa no prazo. Assim que os primeiros pedidos forem despachados, "
            "os indicadores aparecerão aqui automaticamente."
        )
    else:
        t1, t2, t3 = st.columns(3, gap="small")
        with t1:
            sep_h = resumo["tempo_medio_separacao_horas"]
            sep_txt = f"{sep_h:.1f}h".replace(".", ",") if sep_h is not None else "—"
            metric_card("Tempo médio de separação", sep_txt, key="exp_ind_tsep", note="Entre detecção e marcação pronta", tone="info", width="stretch")
        with t2:
            desp_d = resumo["tempo_medio_despacho_dias_uteis"]
            desp_txt = f"{desp_d:.1f}d".replace(".", ",") if desp_d is not None else "—"
            metric_card("Tempo médio até despacho", desp_txt, key="exp_ind_tdesp", note="Em dias úteis desde o pedido", tone="info", width="stretch")
        with t3:
            taxa = resumo["taxa_no_prazo_pct"]
            taxa_txt = f"{taxa:.1f}%".replace(".", ",") if taxa is not None else "—"
            metric_card("Atendimento no prazo", taxa_txt, key="exp_ind_taxa", note=f"Base: {resumo['total_despachados_confirmados']} despacho(s)", tone="success", width="stretch")

    st.subheader("Divergências de conferência na expedição", anchor=False)
    try:
        divergencias = servico.auth.rpc("expedicao_divergencias", {}, "shipping.manage") or []
    except AppError as exc:
        st.warning(f"Não foi possível consultar divergências de conferência: {exc}")
        divergencias = []

    if not divergencias:
        st.caption("Nenhuma divergência de conferência pendente na fila atual.")
    else:
        linhas_div = [
            {
                "Pedido": d.get("pedido"),
                "Data do pedido": _formatar_data_br(d.get("data_pedido")),
                "Esperado (un.)": int(round(float(d.get("esperado_qtd") or 0))),
                "Conferido (un.)": int(round(float(d.get("conferido_qtd") or 0))),
                "Atualizado em": _formatar_data_hora_br(d.get("atualizado_em")),
                "Observação": d.get("observacao") or "—",
            }
            for d in divergencias
        ]
        tabela_legivel(linhas_div, hide_index=True, width="stretch")

    st.subheader("Qualidade cadastral no GestãoClick (SKUs sem categoria)", anchor=False)
    skus_sem_cat: list[dict] = []
    if contexto.can("inventory.view"):
        try:
            from web.real_catalog_stock_page import consultar_catalogo_real

            foto = consultar_catalogo_real(servico.auth)
            if isinstance(foto, dict) and foto.get("rows"):
                skus_sem_cat = detectar_skus_sem_categoria(foto["rows"])
        except Exception:
            skus_sem_cat = []
    else:
        st.caption("Permissão de visualização de estoque necessária para inspecionar categorias do catálogo.")
        return

    if not skus_sem_cat:
        st.caption("Todos os produtos ativos do catálogo sincronizado possuem categoria preenchida no GestãoClick.")
    else:
        st.caption(
            f"{len(skus_sem_cat)} produto(s) ativo(s) sem categoria no GestãoClick. "
            "Ajuste o cadastro no ERP; a sincronização automática reflete a correção em até 15 minutos."
        )
        tabela_legivel(skus_sem_cat, hide_index=True, width="stretch")

