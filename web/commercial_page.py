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



def _bloco_abc_e_previsao(contexto) -> None:
    """Exibe Curva ABC e Previsão de Demanda (30d) a partir do último lote já carregado na sessão."""
    from web.theme import status_badge, surface

    # Busca dados de fotografia real já presentes na sessão (zero nova consulta ERP)
    foto = None
    for k, v in st.session_state.items():
        if isinstance(v, dict) and "rows" in v and isinstance(v.get("rows"), list) and v["rows"]:
            foto = v
            break
    vendas_diretas = None
    for k, v in st.session_state.items():
        if k.startswith("estoque_direto_") and isinstance(v, list) and v:
            vendas_diretas = v
            break

    col_abc, col_prev = st.columns([1.05, 1.35], gap="small")
    with col_abc:
        with surface("comercial_curva_abc"):
            h1, h2 = st.columns([2, 1])
            h1.markdown("**Curva ABC & Giro de Estoque**")
            h2.caption("Última consulta")
            if vendas_diretas:
                df_v = pd.DataFrame(vendas_diretas)
                if "Vendas brutas (UN)" in df_v.columns and "Produto" in df_v.columns:
                    df_v["vol"] = pd.to_numeric(df_v["Vendas brutas (UN)"], errors="coerce").fillna(0.0)
                    df_v = df_v[df_v["vol"] > 0].sort_values("vol", ascending=False).copy()
                else:
                    df_v = pd.DataFrame()
                if not df_v.empty:
                    total = df_v["vol"].sum()
                    df_v["acum"] = df_v["vol"].cumsum() / total
                    df_v["classe"] = df_v["acum"].apply(lambda x: "A" if x <= 0.80 else ("B" if x <= 0.95 else "C"))
                    cont = df_v.groupby("classe")["vol"].sum()
                    resumo_abc = pd.DataFrame({
                        "Classe": ["Classe A (Alto giro)", "Classe B (Giro médio)", "Classe C (Baixo giro)"],
                        "Unidades": [int(cont.get("A", 0)), int(cont.get("B", 0)), int(cont.get("C", 0))],
                        "Participação": [
                            f"{(cont.get('A', 0) / total) * 100:.0f}%",
                            f"{(cont.get('B', 0) / total) * 100:.0f}%",
                            f"{(cont.get('C', 0) / total) * 100:.0f}%",
                        ],
                    })
                    tabela_legivel(resumo_abc, hide_index=True, width="stretch")
                else:
                    status_badge("Aguardando volume de vendas", tone="neutral")
                    st.caption("Clique em Atualizar agora na Visão Geral ou Reposição Inteligente para calcular a Curva ABC com vendas reais.")
            else:
                status_badge("Sem série de vendas na sessão", tone="neutral")
                st.caption("Abra Visão Geral → Atualizar agora (ou Reposição Inteligente) para popular a Curva ABC com seus produtos reais.")

    with col_prev:
        with surface("comercial_previsao_30d"):
            p1, p2 = st.columns([2.2, 1])
            p1.markdown("**Previsão de Demanda (Próximos 30 dias)**")
            if vendas_diretas:
                df_v = pd.DataFrame(vendas_diretas)
                vol_7d = pd.to_numeric(df_v.get("Vendas brutas (UN)", pd.Series(dtype=float)), errors="coerce").fillna(0.0).sum()
                media_dia = vol_7d / 7.0 if vol_7d > 0 else 0.0
                if media_dia > 0:
                    proj_30 = round(media_dia * 30)
                    p2.markdown(f"**{proj_30:,} un.**".replace(",", "."))
                    serie = pd.DataFrame({
                        "Dia": [f"D{i}" for i in range(1, 31)],
                        "Demanda acumulada": [round(media_dia * i) for i in range(1, 31)],
                    }).set_index("Dia")
                    st.line_chart(serie, color="#B84B24", height=180)
                    st.caption(f"Projeção linear com base na média diária recente ({media_dia:.1f} un./dia).")
                else:
                    p2.caption("—")
                    st.caption("Sem vendas válidas no período para projetar os próximos 30 dias.")
            else:
                p2.caption("—")
                st.caption("A projeção de 30 dias aparece automaticamente assim que o último período de vendas é carregado.")


def comercial(servico, contexto) -> None:
    """Reúne visões comerciais e mantém a análise de vendas existente acessível."""
    page_header("Inteligência Comercial", "Giro de estoque, Curva ABC e Previsão de Demanda")
    _bloco_abc_e_previsao(contexto)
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
