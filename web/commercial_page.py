"""Página comercial que consulta apenas resultados previamente calculados."""

from __future__ import annotations

from collections.abc import Mapping

import pandas as pd
import streamlit as st

from analytics.occupancy import avisos_ocupacao
from web.errors import AuthorizationError
from web.quadro_prioridades import resumo_comercial_didatico
from web.rotulos import tabela_legivel
from web.sales_page import vendas
from web.theme import page_header

ALERTAS = {
    "cadencia_atrasada": "Compras mais espaçadas que o histórico",
    "volume_crescente": "Volume de compras aumentou",
    "volume_reduzido": "Volume de compras diminuiu",
    "mix_alterado": "Composição dos produtos mudou",
    "cidade_crescimento": "Demanda da cidade aumentou",
    "cidade_queda": "Demanda da cidade diminuiu",
    "produtos_juntos": "Produtos comprados no mesmo pedido",
}

def _perfil(contexto, campo):
    """Lê o perfil validado, aceitando também a representação usada em testes."""
    perfil = contexto.profile
    return perfil.get(campo) if isinstance(perfil, Mapping) else getattr(perfil, campo)


def _mesmo_acesso(inicial, atual) -> None:
    """Impede apresentar resultados depois de alteração de identidade ou permissões."""
    if (_perfil(inicial, "user_id") != _perfil(atual, "user_id")
            or _perfil(inicial, "organization_id") != _perfil(atual, "organization_id")
            or inicial.permissions != atual.permissions):
        raise AuthorizationError("Seu acesso mudou. Atualize a página.")


def _armazenamento(servico, contexto) -> None:
    """Mede ocupação somente após ação explícita do Master."""
    if _perfil(contexto, "role") != "Master":
        return
    with st.expander("Armazenamento do projeto"):
        st.caption("Medições do projeto são restritas ao Master e não substituem as cotas oficiais do provedor.")
        if st.button("Medir e registrar ocupação"):
            medida = servico.storage_overview()
            if medida.get("database_bytes") is None:
                st.warning(medida.get("reason") or "Medição indisponível.")
            else:
                servico.record_storage_measurement()
                _mesmo_acesso(contexto, servico.context())
                st.metric("Banco PostgreSQL", f"{medida['database_bytes'] / 1_000_000:.2f} MB")
                tamanho = medida.get("storage_bytes")
                st.metric("Objetos de Storage", f"{tamanho / 1_000_000:.2f} MB" if tamanho is not None else "Não disponível")
                if tamanho is None:
                    st.caption(medida.get("reason") or "A ocupação dos objetos não pôde ser confirmada.")
                for aviso in avisos_ocupacao(medida["database_bytes"], tamanho):
                    st.warning(f"{aviso['resource']}: {aviso['fraction']:.0%} da referência gratuita. Confira a cota atual no painel do Supabase.")
                if medida.get("tables"):
                    tabela_legivel(pd.DataFrame(medida["tables"]), hide_index=True, width="stretch")
        if st.button("Consultar histórico de ocupação"):
            historico = servico.storage_history()
            _mesmo_acesso(contexto, servico.context())
            if historico:
                tabela_legivel(pd.DataFrame(historico), hide_index=True, width="stretch")
            else:
                st.info("Ainda não há medições registradas.")
        if st.button("Consultar avaliações de modelos"):
            modelos = servico.commercial_model_status()
            _mesmo_acesso(contexto, servico.context())
            if not modelos:
                st.info("Nenhum modelo foi avaliado e publicado por processo autorizado.")
            for modelo in modelos:
                st.write("Método:", modelo["model"], "Treino até:", modelo["training_end"])
                st.json(modelo["evaluation"])



def _resumo_abc_e_previsao_linhas(linhas: list[dict], dias_janela: int) -> tuple[pd.DataFrame, float, int]:
    """Calcula Curva ABC por volume e projeção linear de 30 dias via módulo puro."""
    from analytics.giro_abc import analisar_abc_giro_previsao

    analise = analisar_abc_giro_previsao(linhas, dias_janela)
    return analise.resumo_abc, analise.media_diaria, analise.previsao_30d


def _carregar_dados_abc_supabase(servico, contexto) -> tuple[list[dict], int, str, object | None, str | None]:
    """Lê os últimos 30 dias de vendas sincronizadas no Supabase (somente com trends.view)."""
    if not contexto.can("trends.view") or not hasattr(servico, "auth"):
        return [], 0, "", None, None
    from datetime import date, timedelta

    from dados import hoje_local
    from web.errors import AppError
    from web.sales_service import _sales_payload, _source_list

    try:
        fontes = _source_list(servico.auth.rpc("integration_sources", {}, "trends.view"))
    except AppError:
        return [], 0, "", None, None
    ativas = [f for f in fontes if f.get("active") and f.get("stores")]
    if not ativas:
        return [], 0, "", None, None
    fonte = next((f for f in ativas if str(f["name"]).casefold().startswith("gestãoclick:")), ativas[0])
    source_id, store_id = fonte["id"], fonte["stores"][0]
    fim = hoje_local().date()
    last = fonte.get("last_sync") or {}
    if isinstance(last.get("period_end"), str):
        try:
            fim = date.fromisoformat(last["period_end"])
        except ValueError:
            pass
    inicio = fim - timedelta(days=29)
    try:
        payload = _sales_payload(
            servico.auth.rpc(
                "sales_payload",
                {
                    "p_source_id": source_id,
                    "p_store_id": store_id,
                    "p_start": inicio.isoformat(),
                    "p_end": fim.isoformat(),
                },
                "trends.view",
            ),
            source_id,
            store_id,
        )
    except AppError:
        return [], 0, "", None, store_id
    _mesmo_acesso(contexto, servico.context())
    from web.product_visibility import filtrar_linhas_vendas_ativas, obter_chaves_inativas

    linhas = filtrar_linhas_vendas_ativas(payload.get("rows") or [], obter_chaves_inativas(servico.auth))
    datas = sorted({str(r.get("sale_date")) for r in linhas if r.get("sale_date")})
    if datas:
        try:
            d_ini, d_fim = date.fromisoformat(datas[0]), date.fromisoformat(datas[-1])
            dias = max(1, (d_fim - d_ini).days + 1)
            rotulo = f"Loja {store_id} · {d_ini:%d/%m/%Y} a {d_fim:%d/%m/%Y}"
            return linhas, dias, rotulo, d_fim, store_id
        except ValueError:
            pass
    return linhas, 30, f"Loja {store_id} · {inicio:%d/%m/%Y} a {fim:%d/%m/%Y}", fim, store_id


def _carregar_vendas_abc_supabase(servico, contexto) -> tuple[list[dict], int, str]:
    """Compatibilidade: retorna apenas linhas, janela em dias e rótulo do período."""
    linhas, dias, rotulo, _, _ = _carregar_dados_abc_supabase(servico, contexto)
    return linhas, dias, rotulo


def _carregar_catalogo_comercial(servico, contexto, store_id: str | None) -> list[dict] | None:
    """Consulta a fotografia do catálogo sincronizado quando permitido ao Master."""
    if (
        _perfil(contexto, "role") != "Master"
        or not contexto.can("integrations.manage")
        or not hasattr(servico, "auth")
    ):
        return None
    from web.errors import AppError, AuthenticationError
    from web.product_visibility import aplicar_filtro_inativos_foto
    from web.real_catalog_stock_page import consultar_catalogo_real

    try:
        foto = aplicar_filtro_inativos_foto(servico.auth, consultar_catalogo_real(servico.auth, store_id))
    except (AuthenticationError, AuthorizationError):
        raise
    except (AppError, ValueError, TypeError):
        return None
    if not foto:
        return None
    rows = foto.get("rows")
    return list(rows) if isinstance(rows, list) else None


def _grafico_previsao_altair(analise):
    """Monta gráfico Altair com eixo X temporal real e destaque Stitch."""
    import altair as alt

    df = analise.serie_previsao.copy()
    # Usa meio-dia para evitar deslocamento de data em fusos negativos (UTC-3).
    df["data_plot"] = pd.to_datetime(df["data_iso"] + "T12:00:00")
    df["serie_lbl"] = "Demanda acumulada"

    eixo_x = alt.X(
        "data_plot:T",
        title="Data",
        axis=alt.Axis(
            format="%d/%m",
            tickCount=6,
            labelColor="#9CA3AF",
            titleColor="#9CA3AF",
            gridColor="#2C3C45",
            domainColor="#6B7280",
            tickColor="#6B7280",
        ),
    )
    eixo_y = alt.Y(
        "demanda_acumulada:Q",
        title="Unidades acumuladas",
        axis=alt.Axis(
            format=",.0f",
            labelExpr="replace(datum.label, /,/g, '.')",
            labelColor="#9CA3AF",
            titleColor="#9CA3AF",
            gridColor="#2C3C45",
            domainColor="#6B7280",
            tickColor="#6B7280",
        ),
    )
    tooltips = [
        alt.Tooltip("data_br:N", title="Data"),
        alt.Tooltip("dia_num:Q", title="Dia"),
        alt.Tooltip("demanda_acumulada_br:N", title="Demanda acumulada (un.)"),
    ]
    base = alt.Chart(df).encode(x=eixo_x)
    area = base.mark_area(color="#B84B24", opacity=0.16).encode(y=eixo_y)
    linha = base.mark_line(color="#B84B24", strokeWidth=2.5).encode(y=eixo_y, tooltip=tooltips)
    pontos = base.mark_circle(color="#F28B66", size=34, opacity=0.85).encode(y=eixo_y, tooltip=tooltips)
    camadas = [area, linha, pontos]

    disp = analise.estoque_disponivel_total
    mostrar_ref = disp is not None and 0 < disp <= max(1, analise.previsao_30d) * 4
    if mostrar_ref:
        df_ref = pd.DataFrame({
            "estoque_ref": [float(disp)],
            "rotulo": [f"Estoque disponível: {int(round(disp)):,} un.".replace(",", ".")],
        })
        regra = alt.Chart(df_ref).mark_rule(
            color="#6EE7B7",
            strokeDash=[6, 4],
            strokeWidth=2,
        ).encode(
            y="estoque_ref:Q",
            tooltip=[alt.Tooltip("rotulo:N", title="Referência")],
        )
        camadas.append(regra)

    return (
        alt.layer(*camadas)
        .properties(height=210, background="transparent", padding={"top": 12, "right": 10, "bottom": 4, "left": 4})
        .configure_view(stroke=None)
    ), mostrar_ref


def _formatar_tabela_skus(df_skus: pd.DataFrame) -> pd.DataFrame:
    """Converte métricas de SKU em tabela enxuta formatada no padrão pt-BR."""
    from analytics.giro_abc import (
        formatar_cobertura_br,
        formatar_decimal_br,
        formatar_inteiro_br,
    )

    if df_skus.empty:
        return pd.DataFrame()
    linhas = []
    for row in df_skus.itertuples(index=False):
        disp_txt = "—" if pd.isna(row.estoque_disponivel) else formatar_inteiro_br(row.estoque_disponivel)
        giro_txt = "—" if pd.isna(row.giro_periodo) else f"{formatar_decimal_br(row.giro_periodo, 2)}x"
        cob_val = None if pd.isna(row.cobertura_dias) else float(row.cobertura_dias)
        linhas.append({
            "Produto": row.produto,
            "SKU": row.sku,
            "Classe": row.classe,
            "Vendas (un.)": formatar_inteiro_br(row.unidades_vendidas),
            "Média/dia": formatar_decimal_br(row.media_dia, 1),
            "Disp. (un.)": disp_txt,
            "Cobertura": formatar_cobertura_br(cob_val),
            "Giro": giro_txt,
            "Situação": row.alerta,
        })
    return pd.DataFrame(linhas)


def _bloco_abc_e_previsao(servico, contexto) -> None:
    """Exibe Curva ABC, Previsão 30d e Giro/Cobertura por SKU direto do Supabase."""
    from analytics.giro_abc import (
        analisar_abc_giro_previsao,
        formatar_cobertura_br,
        formatar_decimal_br,
        formatar_inteiro_br,
    )
    from web.theme import metric_card, status_badge, surface

    linhas, dias_janela, rotulo_periodo, data_fim, store_id = _carregar_dados_abc_supabase(servico, contexto)
    catalogo_rows = _carregar_catalogo_comercial(servico, contexto, store_id) if linhas else None
    analise = analisar_abc_giro_previsao(
        linhas,
        dias_janela,
        catalogo_rows=catalogo_rows,
        data_referencia=data_fim,
    )

    col_abc, col_prev = st.columns([1.0, 1.35], gap="small")
    with col_abc:
        with surface("comercial_curva_abc"):
            st.markdown("**Curva ABC (Volume vendido)**")
            st.caption(rotulo_periodo or "Base sincronizada")
            if not contexto.can("trends.view"):
                status_badge("Acesso a tendências restrito", tone="neutral")
                st.caption("A Curva ABC sobre vendas sincronizadas exige permissão de tendências (trends.view).")
            elif not analise.resumo_abc.empty:
                for row in analise.resumo_abc.itertuples(index=False):
                    frac = max(0.0, min(1.0, float(row.ParticipacaoFrac)))
                    st.markdown(
                        f"**{row.Classe}** — {formatar_inteiro_br(row.SKUs)} SKUs · "
                        f"**{formatar_inteiro_br(row.Unidades)} un.** ({row.Participação})"
                    )
                    st.progress(frac)
                if analise.skus_classe_a_risco > 0:
                    status_badge(
                        f"{formatar_inteiro_br(analise.skus_classe_a_risco)} item(ns) Classe A com baixa cobertura",
                        tone="warning",
                    )
                st.caption("Calculada diretamente das vendas concretizadas e em separação sincronizadas no Supabase.")
            else:
                status_badge("Aguardando vendas sincronizadas", tone="neutral")
                st.caption("Nenhuma venda sincronizada encontrada na janela recente no Supabase.")

    with col_prev:
        with surface("comercial_previsao_30d"):
            st.markdown("**Previsão de Demanda (Próximos 30 dias)**")
            if analise.media_diaria > 0 and not analise.serie_previsao.empty:
                st.markdown(f"**{formatar_inteiro_br(analise.previsao_30d)} un.**")
                if analise.possui_catalogo and analise.estoque_disponivel_total is not None:
                    giro_lbl = (
                        f"{formatar_decimal_br(analise.giro_global_periodo, 2)}x"
                        if analise.giro_global_periodo is not None
                        else "—"
                    )
                    st.caption(
                        f"Estoque disponível: {formatar_inteiro_br(analise.estoque_disponivel_total)} un. · "
                        f"Cobertura: {formatar_cobertura_br(analise.cobertura_global_dias)} · "
                        f"Giro no período: {giro_lbl}"
                    )
                if analise.skus_demanda_censurada > 0:
                    status_badge(
                        f"Demanda censurada: {formatar_inteiro_br(analise.skus_demanda_censurada)} "
                        "SKU(s) zerados com venda recente",
                        tone="warning",
                    )
                    st.caption(
                        "Produtos que zeraram o saldo podem ter vendido menos por falta de estoque; "
                        "a projeção pode estar subestimada."
                    )
                grafico, mostrar_ref = _grafico_previsao_altair(analise)
                st.altair_chart(grafico, width="stretch", theme=None)
                sufixo_ref = " · Linha tracejada verde = estoque disponível atual." if mostrar_ref else ""
                st.caption(
                    f"Projeção linear com base na média diária sincronizada "
                    f"({formatar_decimal_br(analise.media_diaria, 1)} un./dia em {analise.dias_janela} dia(s))."
                    f"{sufixo_ref}"
                )
            else:
                st.caption("—")
                st.caption("Sem volume sincronizado na janela recente para projetar os próximos 30 dias.")

    if not contexto.can("trends.view") or analise.skus.empty:
        return

    with surface("comercial_giro_skus"):
        st.markdown("**Giro de Estoque, Cobertura e Consulta de SKUs**")
        if analise.possui_catalogo and analise.estoque_disponivel_total is not None:
            k1, k2, k3, k4 = st.columns(4, gap="small")
            with k1:
                metric_card(
                    "Estoque disponível",
                    f"{formatar_inteiro_br(analise.estoque_disponivel_total)} un.",
                    key="com_disp_total",
                    note="Saldo livre oficial do ERP",
                    tone="success",
                    width="stretch",
                )
            with k2:
                metric_card(
                    "Em separação (6548068)",
                    f"{formatar_inteiro_br(analise.em_separacao_total)} un.",
                    key="com_sep_total",
                    note="Já descontado no saldo do ERP",
                    tone="warning",
                    width="stretch",
                )
            with k3:
                metric_card(
                    "Em andamento (6548069)",
                    f"{formatar_inteiro_br(analise.em_andamento_total)} un.",
                    key="com_pot_total",
                    note="Demanda potencial (não baixa saldo)",
                    tone="info",
                    width="stretch",
                )
            with k4:
                giro_val = (
                    f"{formatar_decimal_br(analise.giro_global_periodo, 2)}x"
                    if analise.giro_global_periodo is not None
                    else "—"
                )
                metric_card(
                    "Giro e cobertura",
                    giro_val,
                    key="com_giro_global",
                    note=f"Cobertura estimada: {formatar_cobertura_br(analise.cobertura_global_dias)}",
                    tone="brand",
                    width="stretch",
                )
        else:
            st.caption(
                "Saldos e cobertura por SKU ficam disponíveis para o perfil Master com catálogo sincronizado."
            )

        opcoes_filtro = [
            "Classe A em risco",
            "Classe A",
            "Classe B",
            "Classe C",
            "Demanda censurada",
            "Todos",
        ]
        indice_padrao = 0 if analise.skus_classe_a_risco > 0 else 1
        filtro = st.radio(
            "Filtrar SKUs",
            opcoes_filtro,
            index=indice_padrao,
            horizontal=True,
            key="comercial_abc_filtro",
        )
        busca = st.text_input(
            "Buscar produto ou SKU",
            placeholder="Digite nome, código ou categoria…",
            key="comercial_abc_busca",
        ).strip().casefold()

        df_skus = analise.skus.copy()
        if filtro == "Classe A em risco":
            df_skus = df_skus[(df_skus["classe"] == "A") & (df_skus["risco_ruptura"])]
        elif filtro == "Classe A":
            df_skus = df_skus[df_skus["classe"] == "A"]
        elif filtro == "Classe B":
            df_skus = df_skus[df_skus["classe"] == "B"]
        elif filtro == "Classe C":
            df_skus = df_skus[df_skus["classe"] == "C"]
        elif filtro == "Demanda censurada":
            df_skus = df_skus[df_skus["demanda_censurada"]]

        if busca:
            df_skus = df_skus[
                df_skus["produto"].astype(str).str.casefold().str.contains(busca, regex=False)
                | df_skus["sku"].astype(str).str.casefold().str.contains(busca, regex=False)
                | df_skus["categoria"].astype(str).str.casefold().str.contains(busca, regex=False)
            ]

        ordem_classe = {"A": 0, "B": 1, "C": 2}
        df_skus = df_skus.assign(_ord_c=df_skus["classe"].map(ordem_classe).fillna(9))
        df_skus = df_skus.sort_values(
            by=["_ord_c", "risco_ruptura", "unidades_vendidas", "sku"],
            ascending=[True, False, False, True],
        ).drop(columns=["_ord_c"])

        st.divider()
        st.caption(f"{formatar_inteiro_br(len(df_skus))} SKU(s) exibido(s)")
        # Espaço explícito evita que a barra flutuante do dataframe cubra a legenda no celular.
        st.html("<div style='height:0.65rem'></div>")
        tabela_skus = _formatar_tabela_skus(df_skus)
        if tabela_skus.empty:
            st.info("Nenhum SKU corresponde ao filtro selecionado.")
        else:
            st.dataframe(tabela_skus, hide_index=True, width="stretch", key="comercial_tabela_skus")


def comercial(servico, contexto) -> None:
    """Reúne visões comerciais e mantém a análise de vendas existente acessível."""
    page_header(
        "Inteligência Comercial",
        "Giro de estoque, Curva ABC e Previsão de Demanda",
        key="flatter_page_header_comercial",
    )
    _bloco_abc_e_previsao(servico, contexto)
    st.markdown("### Desempenho por cliente, cidade e produtos juntos")
    visoes = []
    if contexto.can("commercial.view"):
        visoes.extend(["Clientes", "Cidades", "Produtos Juntos"])
    if not visoes and contexto.can("trends.view"):
        visoes.append("Vendas")
    if not visoes:
        st.info("Sua conta não possui acesso à inteligência comercial.")
        return
    visao = st.radio("Visão comercial", visoes, horizontal=True)
    if visao == "Vendas":
        vendas(servico, contexto)
        return
    if visao == "Clientes" and not contexto.can("commercial.customer_detail"):
        st.info("A consulta por cliente exige permissão específica do Master.")
        return
    fontes = servico.commercial_sources()
    _mesmo_acesso(contexto, servico.context())
    if not fontes:
        st.info("Nenhuma fonte comercial autorizada está disponível. Clientes e cidades dependem da validação da API.")
        return
    opcoes = {f["id"]: f for f in fontes}
    source = st.selectbox("Fonte autorizada", list(opcoes), format_func=lambda uid: opcoes[uid]["name"])
    lojas = opcoes[source].get("stores") or []
    if not lojas:
        st.info("A fonte ainda não tem loja autorizada.")
        return
    store = st.selectbox("Loja", lojas)
    dimensao = {"Clientes": "customer", "Cidades": "city", "Produtos Juntos": "pair"}[visao]
    if (dimensao == "customer" and _perfil(contexto, "role") == "Master" and contexto.can("finance.view")
            and contexto.can("integrations.manage") and str(opcoes[source]["name"]).casefold().startswith("gestãoclick:")):
        from datetime import timedelta

        from dados import hoje_local
        from integracoes.account_setup import consultar_conta
        from integracoes.gestaoclick import GestaoClickError
        from integracoes.sales_audit import consultar_vendas_integrais
        from web.integration_page import _secrets

        with st.expander("Clientes com maior valor médio por pedido"):
            fim = hoje_local().date()
            inicio = fim - timedelta(days=6)
            st.caption(f"Vendas concretizadas de {inicio:%d/%m/%Y} a {fim:%d/%m/%Y}. Total dos pedidos dividido pela quantidade de pedidos.")
            if st.button("Consultar valor médio por pedido no GestãoClick"):
                try:
                    conta = consultar_conta(servico.auth, _secrets, autorizado=True)
                    resultado = consultar_vendas_integrais(servico.auth, _secrets, conta, store, inicio, fim,
                                                           autorizado=True, incluir_ticket=True)
                    _mesmo_acesso(contexto, servico.context())
                    if resultado.tickets:
                        tabela_legivel(resultado.tickets, hide_index=True)
                    else:
                        st.info("Nenhuma venda concretizada no período consultado.")
                except GestaoClickError as erro:
                    st.warning(str(erro))
    referencia_cliente = None
    if dimensao == "customer":
        referencia_cliente = st.text_input("Referência do cliente (opcional)", max_chars=64).strip() or None
        if referencia_cliente and (len(referencia_cliente) < 8 or any(c not in "0123456789abcdef" for c in referencia_cliente)):
            st.info("Informe pelo menos oito caracteres da referência mostrada no insight.")
            return
    pagina = st.number_input("Página de insights", min_value=1, max_value=2001, value=1, step=1)
    registros = servico.commercial_insights(source, store, dimensao, (int(pagina) - 1) * 10, referencia_cliente)
    _mesmo_acesso(contexto, servico.context())
    st.caption(f"Última sincronização informada: {opcoes[source].get('last_sync') or 'não disponível'}.")
    if not registros:
        st.info("Nenhum insight pré-calculado está disponível para esta fonte e visão.")
    else:
        resumo_comercial_didatico(registros, ALERTAS)
        st.subheader("Oportunidades para acompanhar")
        for item in registros:
            st.markdown("**" + ALERTAS.get(item["alert_code"], "Variação observada") + "**")
            if dimensao == "customer":
                st.write("Código de consulta do cliente:", item.get("customer_ref", "Não informada"))
            elif dimensao == "city":
                st.write("Local:", item.get("city_name") or item.get("city_code"), item.get("state") or "")
                st.write("Produtos com mais pedidos:", ", ".join(item.get("top_skus") or []) or "Amostra insuficiente por produto")
                st.caption("Período anterior: " + (", ".join(item.get("previous_top_skus") or []) or "amostra insuficiente por produto"))
            else:
                st.write("Códigos dos produtos:", item.get("sku_a"), "e", item.get("sku_b"))
            st.write(f"Período analisado: {item['period_start']} a {item['period_end']}.")
            st.caption(f"Método: regra estatística. Calculado em: {item.get('computed_at') or 'não informado'}. "
                       f"Cidade utilizada: { {'delivery': 'entrega', 'registration': 'cadastro', 'billing': 'faturamento'}.get(item.get('city_basis'), 'não informada')}.")
            if dimensao == "pair":
                st.caption(f"Os dois produtos apareceram juntos em {item['current_orders']} de {item['total_orders']} pedidos. "
                           f"Fração dos pedidos com os dois: {item['support']}. "
                           f"Fração dos pedidos do primeiro que incluem o segundo: {item['confidence']}. "
                           f"Frequência conjunta em relação ao esperado: {item['lift']}.")
            else:
                st.write(f"Unidades: {item['current_units']} no período e {item['previous_units']} no anterior de igual duração.")
                st.caption(f"Pedidos: {item['current_orders']} no período e {item['previous_orders']} no anterior. "
                           "A diferença deve ser investigada antes de decidir.")
                if dimensao == "customer":
                    if item.get("alert_code") == "cadencia_atrasada":
                        st.info("Oportunidade de contato: confira com o cliente se precisa repor. O saldo do cliente é desconhecido.")
                    st.caption(f"Intervalo habitual entre compras (mediana): {item.get('median_gap_days')} dias; "
                               f"dias desde a última compra: {item.get('recency_days')}; "
                               f"similaridade do mix: {item.get('mix_similarity')}.")
        st.caption("Os indicadores descrevem mudanças observadas; não provam causalidade nem abandono.")
