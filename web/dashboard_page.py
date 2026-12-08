"""Visão Geral com até seis KPIs, cinco prioridades e dois gráficos compactos."""

from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from integracoes.gestaoclick import GestaoClickError
from web.errors import AppError, AuthenticationError, AuthorizationError
from web.gestor_ui import secao_atencao_hoje
from web.real_catalog_stock_page import consultar_catalogo_real
from web.real_home_status import consultar_fontes_reais, consultar_status_real
from web.rotulos import tabela_legivel
from web.theme import metric_card, page_header, surface

ALERTAS = {
    'risk': ('Risco antes da chegada da produção', 'O prazo da indústria pode ultrapassar a cobertura elegível.', 'Reposição Inteligente', 'risco'),
    'stockout': ('Falta de estoque registrada', 'O saldo informado é zero; ausência de venda não prova ausência de demanda.', 'Estoque', 'ruptura'),
    'production': ('Revisar a próxima solicitação', 'Há produtos com sugestão. Confira cobertura e conversão por embalagem.', 'Reposição Inteligente', ''),
    'excess': ('Excesso ou produtos com baixo giro', 'A classificação depende do histórico declarado e da disponibilidade.', 'Estoque', ''),
    'quality': ('Revisar a qualidade do histórico', 'Faltam dados ou há disponibilidade incerta; as recomendações exigem revisão.', 'Estoque', 'qualidade'),
    'customer': ('Clientes com redução ou cadência atrasada', 'Alertas publicados com comparação temporal; não representam probabilidade de abandono.', 'Inteligência Comercial', ''),
    'city': ('Mudança relevante de cidades', 'Sinais publicados por fonte/loja, respeitando o tamanho mínimo dos grupos.', 'Inteligência Comercial', ''),
}


def _abrir(pagina, foco=''):
    """Muda somente o destino de navegação, mantendo as permissões do próximo rerun."""
    st.session_state['_pagina'] = pagina
    st.session_state['_foco_prioridade'] = foco


def _historico_real_na_abertura(servico, contexto):
    """Mostra os últimos dados reais salvos, não chama ERP nem sugere compras."""
    if contexto.profile.role != "Master" or not contexto.can("integrations.manage"):
        return
    try:
        fontes = consultar_fontes_reais(servico.auth)
    except (AuthenticationError, AuthorizationError):
        raise
    except (AppError, GestaoClickError):
        st.warning("Não foi possível conferir as fontes autorizadas.")
        return
    for _, loja_id in fontes:
        _observacao_da_loja(servico, contexto, loja_id)


def _observacao_da_loja(servico, contexto, loja_id):
    """Exibe cada loja autorizada separadamente, inclusive quando só há catálogo."""

    try:
        dados = consultar_status_real(servico.auth, loja_id)
    except (AuthenticationError, AuthorizationError):
        raise
    except (AppError, GestaoClickError, ValueError, TypeError):
        st.warning(
            "A última coleta real não pôde ser conferida neste momento. "
            "Consulte Administração → Integrações para revisar a fonte."
        )
        return
    if dados is None:
        # Uma loja pode ter catálogo real sem histórico de vendas consolidado.
        # Mostrar a fotografia NÃO significa transformar seus saldos em atuais.
        try:
            foto = consultar_catalogo_real(servico.auth, loja_id)
        except (AuthenticationError, AuthorizationError):
            raise
        except (AppError, GestaoClickError, ValueError, TypeError):
            st.warning("Não foi possível consultar a fotografia desta loja no Supabase.")
            return
        if foto is None:
            st.info(
                f"Loja {loja_id}: ainda sem fotografia de estoque ou observação "
                "de demanda registrada. Faça a primeira conferência na aba Estoque."
            )
            return
        st.subheader("Estoque na última consulta ao GestãoClick")
        a, b = st.columns(2)
        a.metric("Produtos consultados", len(foto["rows"]))
        b.metric("Total em estoque na consulta", f'{foto["total_stock"]:,.0f}'.replace(",", "."))
        horario = foto["created_at"].astimezone(ZoneInfo("America/Fortaleza"))
        st.caption(f'Loja {loja_id} · Estoque consultado em {horario:%d/%m/%Y %H:%M} (Fortaleza).')
        st.warning(
            "Saldo HISTÓRICO, não atual. Ainda não há observação comercial "
            "reconciliada para esta loja; não é seguro calcular reposição."
        )
        zerados = [row for row in foto["rows"] if row["Saldo na fotografia (não atual)"] == 0]
        if zerados and contexto.can("inventory.view"):
            st.subheader("Produtos sem estoque na última consulta")
            tabela_legivel(pd.DataFrame(zerados)[["Produto", "Produto (ID)", "Saldo na fotografia (não atual)"]],
                         hide_index=True, width="stretch")
        faltam = sum(row["Produto"] == "Não informado" for row in foto["rows"])
        if faltam:
            st.info(
                f"{faltam} produtos ainda não possuem nome nesta fotografia. "
                "Atualize o catálogo pela aba Estoque para carregar os rótulos reais."
            )
        return
    st.subheader("Pedidos e estoque · última consulta salva")
    a, b, c = st.columns(3)
    a.metric("Pedidos considerados no período", dados.closed_documents)
    b.metric("Unidades nos pedidos do período", f"{dados.total_observed_un:,.0f}".replace(",", "."))
    c.metric("Produtos contados em unidades", dados.product_count)
    observado = dados.observed_at.astimezone(ZoneInfo("America/Fortaleza")).strftime("%d/%m/%Y %H:%M")
    estoque = dados.stock_snapshot_at.astimezone(ZoneInfo("America/Fortaleza")).strftime("%d/%m/%Y %H:%M")
    st.caption(
        f"Loja {dados.store_id} · Vendas observadas de "
        f"{dados.period_start:%d/%m/%Y} a {dados.period_end:%d/%m/%Y} · "
        f"Pedidos consultados em {observado} · Estoque consultado em {estoque} (Fortaleza). "
        "A contagem inclui itens em unidades de pedidos em separação ou concretizados."
    )
    if contexto.can("inventory.view"):
        priorizadas = sorted(dados.rows, key=lambda r: (r.stock_snapshot is None,
                             r.stock_snapshot != 0, -r.observed_un, r.product_id))
        st.subheader("Produtos para conferir agora")
        tabela_legivel([{"Produto": r.product_name or r.product_id, "Unidades nos pedidos do período": float(r.observed_un),
                       "Estoque na data da consulta": float(r.stock_snapshot) if r.stock_snapshot is not None else None,
                       "Ação": ("Conferir saldo e prazo de reposição" if r.stock_snapshot == 0
                                else "Verificar saldo" if r.stock_snapshot is None else "Acompanhar saídas")}
                      for r in priorizadas[:20]], hide_index=True, width="stretch")
    zerados = sum(row.stock_snapshot == 0 for row in dados.rows)
    baixos = sum(
        row.stock_snapshot is not None and 0 < row.stock_snapshot <= 10
        for row in dados.rows
    )
    st.caption(
        f"Na data da consulta, {zerados} produtos observados tinham saldo zero "
        f"e {baixos} tinham entre 1 e 10 unidades. Confira no ERP antes de agir."
    )
    st.warning(
        "Os saldos mostram a quantidade registrada na data indicada. "
        "Esses números NÃO são vendas consolidadas nem cálculo de reposição. "
        "Atualize os dados pela Administração antes de tomar decisões."
    )


def visao_geral(servico, contexto):
    """Ao abrir não chama load_inventory, motor, treinamento, histórico bruto nem ERP; a lista de produtos só sai sob pedido."""
    page_header('Visão Geral', 'O que precisa de atenção, por quê e onde conferir.')
    _historico_real_na_abertura(servico, contexto)
    dados = servico.dashboard()
    meta = dados.get('metadata') or {}
    resumo = dados.get('summary')
    if contexto.profile.role == 'Master' and (resumo or meta.get('snapshot_date')):
        if st.button('Atualizar indicadores', help='Processo explícito: recalcula estoque e ciclos e publica somente um resumo compacto.'):
            with st.spinner('Preparando o resumo autorizado…'):
                servico.refresh_dashboard()
            st.rerun()
    if not resumo:
        st.info(
            "Quando existirem fotografias reais autorizadas, elas aparecem acima. "
            "A visão consolidada de reposição depende da validação do histórico "
            "operacional de vendas, alterações e devoluções. Nenhum indicador foi inventado."
        )
        secao_atencao_hoje(servico, contexto)
        return
    itens = dados.get("produtos_repor")
    if itens and contexto.can("replenishment.view"):
        from dados import hoje_local
        from web.alertas_produto import IDADE_MAXIMA_SALDO_DIAS

        idade = (hoje_local().date() - pd.Timestamp(meta["snapshot_date"]).date()).days
        if 0 <= idade <= IDADE_MAXIMA_SALDO_DIAS:
            st.subheader("Reposições prioritárias")
            tabela_legivel([{"Produto": item["produto"], "SKU": item["codigo"],
                           "Reposição sugerida (un.)": item["quantidade"]} for item in itens],
                         hide_index=True, width="stretch")
        else:
            st.warning("Atualize a fotografia de saldo para conferir as quantidades sugeridas de reposição.")
    fonte = meta.get('source', 'Fonte não informada')
    modo = 'Fonte simulada (não utilizar no trabalho)' if resumo.get('mode') == 'demo' else 'Fonte de consolidação informada'
    st.caption(f'Fonte: {fonte} · {modo}')
    st.caption(f'Saldo observado: {meta.get("snapshot_date", "não disponível")} · '
               f'Histórico: {meta.get("period_start", "não disponível")} a {meta.get("period_end", "não disponível")} · '
               f'Resumo calculado: {dados.get("calculated_at") or "pendente"}')
    if dados.get('stale') and resumo:
        st.warning('Este resumo pertence à atualização anterior. Dados, parâmetros ou embalagens mudaram; confira a data antes de decidir.')
    estoque = resumo['inventory']
    reposicao = resumo.get('replenishment') or {}
    vendas = resumo.get('sales') or {}
    comercial = dados.get('commercial') or {}
    caixas = reposicao.get('boxes')
    cards = [
        ('Sem estoque e com demanda', estoque['stockouts'], 'Saldo zero e demanda média acima de zero', 'danger'),
        ('Risco antes da chegada', estoque['risk'], 'Prazo da indústria e demanda elegível', 'warning'),
        ('Próxima solicitação', f'{caixas} caixas' if caixas is not None else 'Revisar dados',
         'Solicitar até ' + (reposicao.get('next_request') or 'data não estimada'), 'brand'),
        ('Vendas observadas · 30 dias', vendas.get('current_30') if vendas.get('current_30') is not None else 'Não disponível',
         'Unidades observadas; não representam demanda perdida', 'info'),
        ('Clientes com alertas publicados', comercial.get('customers') if comercial else 'Não disponível', 'Regras e modelos já avaliados, sem treino nesta tela', 'info'),
        ('Cidades com alertas publicados', comercial.get('cities') if comercial else 'Não disponível', 'Grupos protegidos, separados por fonte e loja', 'info'),
    ]
    for inicio in (0, 3):
        colunas = st.columns(3, gap='small', wrap=True)
        for indice, (titulo, valor, nota, tom) in enumerate(cards[inicio:inicio+3]):
            with colunas[indice]:
                metric_card(titulo, valor, key=f'flatter_overview_kpi_{inicio+indice}', note=nota, tone=tom, width='stretch')
    secao_atencao_hoje(servico, contexto)
    if reposicao:
        st.caption(f'Ciclos {reposicao["primary"]}/{reposicao["alternative"]} dias · '
                   f'Referência editável de {reposicao["reference_boxes"]} caixas, sem pressupor capacidade do caminhão. '
                   f'Produtos com embalagem ou dados a conferir: {reposicao["unknown_packaging"]}.')
    if vendas.get('change_pct') is not None:
        st.caption(f'Variação observada de unidades: {vendas["change_pct"]:+.1f}% frente aos 30 dias anteriores. '
                   'A comparação não corrige demanda perdida nem comprova sazonalidade.')
    if comercial:
        st.caption(f'Comercial publicado: {comercial["period_start"]} a {comercial["period_end"]}. '
                   'Os períodos das fontes podem diferir; contagens consideram somente alertas publicados, com limites por grupo.')
    prioridades = list(resumo.get('priorities', []))
    if comercial.get('customer_decline'):
        prioridades.append({'kind': 'customer', 'count': comercial['customer_decline'], 'priority': 2})
    if comercial.get('city_decline') or comercial.get('cities'):
        prioridades.append({'kind': 'city', 'count': comercial.get('city_decline') or comercial['cities'], 'priority': 3})
    destinos = {'Estoque': 'inventory.view', 'Reposição Inteligente': 'replenishment.view', 'Inteligência Comercial': 'commercial.view'}
    st.subheader('Prioridades para conferência')
    for indice, alerta in enumerate(sorted(prioridades, key=lambda a: a['priority'])[:5]):
        titulo, justificativa, pagina, foco = ALERTAS[alerta['kind']]
        with surface(f'flatter_overview_alert_{indice}'):
            st.markdown(f'**{titulo} · {alerta["count"]}**')
            st.write(justificativa)
            st.caption(f'Período de referência: {meta.get("period_start")} a {meta.get("period_end")}. '
                       'Não é uma leitura em tempo real; confirme a qualidade e os detalhes antes de agir.')
            if contexto.can(destinos[pagina]):
                st.button('Abrir ' + pagina, key=f'overview_acao_{indice}', on_click=_abrir, args=(pagina, foco))
    if not prioridades:
        st.info('Sem alertas prioritários no resumo disponível. Isso não comprova ausência de riscos não observados.')
    if vendas.get('daily'):
        st.subheader('Unidades vendidas · últimos 30 dias observados')
        serie = pd.DataFrame(vendas['daily']).set_index('date')
        st.line_chart(serie.rename(columns={'units': 'Unidades'}), height=220)
    ciclos = reposicao.get('cycles') or []
    if ciclos and all(c.get('boxes') is not None for c in ciclos):
        st.subheader('Comparação de ciclos de solicitação')
        st.bar_chart(pd.DataFrame({'Ciclo': [f'{c["days"]} dias' for c in ciclos],
                                  'Caixas': [c['boxes'] for c in ciclos]}).set_index('Ciclo'), height=220)
    if contexto.can('finance.view') and resumo.get('finance'):
        with st.expander('Capital a custo · consulta financeira autorizada'):
            financeiro = resumo['finance']
            valor = financeiro.get('capital')
            st.write('Capital conhecido em estoque: ' + (('R$ ' + f'{valor:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')) if valor is not None else 'Não disponível'))
            st.caption('A custo informado, não receita. ' + ('Há custos ausentes; valor parcial.' if financeiro.get('partial') else 'Custos conhecidos no resumo.'))
    if dados.get('fiscal') and resumo.get('mode') != 'demo':
        fiscal = dados['fiscal']
        st.caption(f'Fiscal DEMO: {fiscal["pending"]} pendentes · {fiscal["conference"]} necessitam conferência. '
                   'Nenhum documento ou dado pessoal é mostrado neste resumo.')
        st.button('Abrir Automação / Notas Fiscais', on_click=_abrir, args=('Automação / Notas Fiscais',), key='overview_fiscal')
