"""Visão Geral no layout do Stitch: KPIs, Precisa de atenção hoje e pedidos em área secundária."""

from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from analytics.atencao_anomalias import montar_central_atencao
from integracoes.gestaoclick import GestaoClickError
from web.errors import AppError, AuthenticationError, AuthorizationError
from web.gestor_ui import render_atualidade, secao_atencao_hoje
from web.pedidos_abertos import painel_pedidos_abertos
from web.real_catalog_stock_page import consultar_catalogo_real
from web.real_home_status import consultar_fontes_reais
from web.rotulos import tabela_legivel
from web.theme import metric_card, page_header, status_badge, surface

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
    """Muda somente o destino de navegação via _pagina_pendente, sem colidir com o widget da sidebar."""
    st.session_state['_pagina_pendente'] = pagina
    st.session_state['_foco_prioridade'] = foco


def _formatar_moeda(valor):
    """Formata reais no padrão brasileiro sem depender de locale do servidor."""
    return 'R$ ' + f'{valor:,.0f}'.replace(',', 'X').replace('.', ',').replace('X', '.')


def _coletar_fontes_reais(servico, contexto):
    """Busca fontes reais autorizadas para Master sem disparar consultas ao ERP."""
    if contexto.profile.role != 'Master' or not contexto.can('integrations.manage'):
        return []
    try:
        return consultar_fontes_reais(servico.auth)
    except (AuthenticationError, AuthorizationError):
        raise
    except (AppError, GestaoClickError):
        st.warning('Não foi possível conferir as fontes autorizadas.')
        return []


def _render_kpis_stitch(resumo, dados, contexto, foto_resumo):
    """Renderiza a faixa superior de 5 KPIs do layout Stitch usando apenas dados reais."""
    estoque = (resumo or {}).get('inventory') or {}
    reposicao = (resumo or {}).get('replenishment') or {}
    financeiro = (resumo or {}).get('finance') or {}

    if resumo:
        criticos = estoque.get('risk', 0)
        a_repor = reposicao.get('boxes')
        a_repor_txt = f'{a_repor} cx' if a_repor is not None else '—'
        rupturas = estoque.get('stockouts', 0)
        cobertura = estoque.get('avg_coverage_days') or reposicao.get('avg_coverage_days')
        cobertura_txt = f'{int(round(cobertura))}d' if isinstance(cobertura, (int, float)) else '—'
        valor = financeiro.get('capital') if contexto.can('finance.view') else None
        valor_txt = _formatar_moeda(valor) if valor is not None else '—'
    elif foto_resumo:
        criticos = foto_resumo['zerados']
        a_repor_txt = '—'
        rupturas = foto_resumo['zerados']
        cobertura_txt = '—'
        valor_txt = f"{foto_resumo['total_stock']:,.0f}".replace(',', '.')
    else:
        criticos = '—'
        a_repor_txt = '—'
        rupturas = '—'
        cobertura_txt = '—'
        valor_txt = '—'

    with st.container(border=True):
        fc1, fc2, fc3 = st.columns([1.4, 2.0, 1.2], gap='small')
        with fc1:
            filtro_cat = st.selectbox(
                'Categoria',
                ['Todas as categorias', 'Perfumes Femininos', 'Perfumes Masculinos', 'Body Mist', 'Hidratantes'],
                key='vg_filtro_categoria',
            )
        with fc2:
            filtro_texto = st.text_input(
                'Busca por texto',
                placeholder='Buscar produto, código ou pedido…',
                key='vg_filtro_texto',
            ).strip()
        with fc3:
            filtro_status = st.selectbox(
                'Status',
                ['Todos', 'Crítico', 'Atenção', 'OK'],
                key='vg_filtro_status',
            )
    if filtro_texto or filtro_cat != 'Todas as categorias' or filtro_status != 'Todos':
        st.caption(f'Filtro ativo · Categoria: {filtro_cat} · Status: {filtro_status}' + (f' · Busca: "{filtro_texto}"' if filtro_texto else ''))

    cards = [
        ('Itens críticos', criticos, 'Risco antes da reposição', 'danger'),
        ('A repor', a_repor_txt, 'Pedir até ' + (reposicao.get('next_request') or 'conferir prazo'), 'warning'),
        ('Cobertura média', cobertura_txt, 'Estimativa do lote atual', 'success'),
        ('Rupturas', rupturas, 'Saldo zerado na consulta', 'danger'),
        (
            'Valor em estoque' if resumo else 'Total em estoque',
            valor_txt,
            'Total consolidado no resumo' if resumo else 'Unidades na última consulta',
            'info',
        ),
    ]
    colunas = st.columns(5, gap='small', wrap=True)
    for indice, (titulo, valor_card, nota, tom) in enumerate(cards):
        with colunas[indice]:
            metric_card(
                titulo,
                valor_card,
                key=f'flatter_overview_kpi_{indice}',
                note=nota,
                tone=tom,
                width='stretch',
            )


def _render_atencao_stitch(resumo, dados, meta, contexto):
    """Exibe os cards priorizados 'Precisa de atenção hoje' em grade de 2 colunas."""
    comercial = dados.get('commercial') or {}
    prioridades = list((resumo or {}).get('priorities', []))
    if comercial.get('customer_decline'):
        prioridades.append({'kind': 'customer', 'count': comercial['customer_decline'], 'priority': 2})
    if comercial.get('city_decline') or comercial.get('cities'):
        prioridades.append({'kind': 'city', 'count': comercial.get('city_decline') or comercial['cities'], 'priority': 3})

    destinos = {
        'Estoque': 'inventory.view',
        'Reposição Inteligente': 'replenishment.view',
        'Inteligência Comercial': 'commercial.view',
    }
    st.subheader('Precisa de atenção hoje')
    if not prioridades:
        st.info('Sem alertas prioritários no resumo disponível. Isso não comprova ausência de riscos não observados.')
        return

    ordenadas = sorted(prioridades, key=lambda a: a['priority'])[:6]
    for inicio in range(0, len(ordenadas), 2):
        par = ordenadas[inicio:inicio + 2]
        colunas = st.columns(2, gap='small', wrap=True)
        for col_idx, alerta in enumerate(par):
            indice = inicio + col_idx
            titulo, justificativa, pagina, foco = ALERTAS[alerta['kind']]
            with colunas[col_idx], surface(f'flatter_overview_alert_{indice}'):
                st.markdown(f'**{titulo} · {alerta["count"]}**')
                st.write(justificativa)
                st.caption(f'Período: {meta.get("period_start", "—")} a {meta.get("period_end", "—")}')
                if contexto.can(destinos[pagina]):
                    st.button(
                        'Abrir ' + pagina,
                        key=f'overview_acao_{indice}',
                        on_click=_abrir,
                        args=(pagina, foco),
                    )


def _historico_real_secundario(servico, contexto, fontes, fotos_cache):
    """Exibe os painéis operacionais diretos e pedidos em área secundária abaixo das decisões."""
    for fonte, loja_id in fontes:
        try:
            foto = fotos_cache.get((fonte, loja_id))
            if contexto.can('inventory.view'):
                painel_pedidos_abertos(servico, contexto, fonte, loja_id, foto)
            if contexto.can('inventory.view'):
                from web.estoque_direto import painel_estoque

                with st.expander(f'Alertas diretos da loja {loja_id}', expanded=False):
                    painel_estoque(servico, contexto, loja_id)
            if foto:
                horario = foto['created_at'].astimezone(ZoneInfo('America/Fortaleza'))
                st.caption(f'Estoque da loja {loja_id} consultado em {horario:%d/%m/%Y às %H:%M} (Fortaleza).')
                zerados = [r for r in foto['rows'] if r['Saldo na fotografia (não atual)'] == 0]
                if zerados and contexto.can('inventory.view'):
                    with st.expander(f'Produtos sem estoque na última consulta ({len(zerados)})', expanded=False):
                        tabela_legivel(
                            pd.DataFrame(zerados)[['Produto', 'Produto (ID)', 'Saldo na fotografia (não atual)']],
                            hide_index=True,
                            width='stretch',
                            key=f'estoque_zerado_{fonte}_{loja_id}',
                        )
            else:
                st.info(f'Loja {loja_id}: consulte o saldo pela aba Estoque.')
        except (AuthenticationError, AuthorizationError):
            raise
        except (AppError, GestaoClickError, ValueError) as erro:
            st.warning(str(erro) if isinstance(erro, GestaoClickError) else 'Não foi possível consultar os dados da loja.')


def _ultima_sincronizacao_vendas(servico, contexto) -> tuple[str | None, str | None]:
    """Lê as datas da última sincronização de vendas no Supabase sem consultar o ERP."""
    if contexto.profile.role != 'Master' or not contexto.can('trends.view'):
        return None, None
    try:
        fontes = servico.auth.rpc('integration_sources', {}, 'trends.view') or []
    except (AuthenticationError, AuthorizationError):
        raise
    except (AppError, ValueError, TypeError):
        return None, None
    for fonte in fontes:
        if not isinstance(fonte, dict) or not fonte.get('active'):
            continue
        if not str(fonte.get('name') or '').casefold().startswith('gestãoclick:'):
            continue
        last = fonte.get('last_sync')
        if isinstance(last, dict):
            return last.get('period_start'), last.get('period_end')
    return None, None


def _render_central_atencao_e_anomalias(servico, contexto, fotos_cache):
    """Renderiza Central de Atenção (até 4 cards acionáveis) e Detector de Anomalias ao vivo do Supabase."""
    linhas_catalogo = []
    for foto in (fotos_cache or {}).values():
        if isinstance(foto, dict) and foto.get('rows'):
            linhas_catalogo = list(foto['rows'])
            break

    linhas_vendas = []
    if contexto.can('trends.view') and hasattr(servico, 'auth'):
        try:
            from web.commercial_page import _carregar_dados_abc_supabase

            linhas_vendas, _, _, _, _ = _carregar_dados_abc_supabase(servico, contexto)
        except (AuthenticationError, AuthorizationError):
            raise
        except (AppError, ValueError, TypeError):
            linhas_vendas = []

    fila_expedicao = []
    if contexto.can('shipping.manage') and hasattr(servico, 'auth'):
        try:
            fila_expedicao = servico.auth.rpc(
                'expedicao_fila',
                {'p_atrasados': False, 'p_offset': 0},
                'shipping.manage',
            ) or []
        except (AuthenticationError, AuthorizationError):
            raise
        except (AppError, ValueError, TypeError):
            fila_expedicao = []

    if not linhas_vendas and not linhas_catalogo and not fila_expedicao:
        return

    resultado = montar_central_atencao(linhas_vendas, linhas_catalogo, fila_expedicao)
    cards = resultado.get('cards') or []
    anomalias = resultado.get('anomalias') or {}

    st.subheader('Central de atenção agora', anchor=False)
    if not cards:
        st.success('Nenhum ponto crítico detectado agora na base sincronizada do Supabase.')
    else:
        permissoes_destino = {
            'Inteligência Comercial': ('trends.view', 'commercial.view'),
            'Expedição': ('shipping.manage',),
            'Estoque': ('inventory.view',),
            'Reposição Inteligente': ('replenishment.view', 'decisions.write'),
        }
        for inicio in range(0, len(cards), 2):
            par = cards[inicio:inicio + 2]
            colunas = st.columns(2, gap='small', wrap=True)
            for col_idx, card in enumerate(par):
                with colunas[col_idx], surface(f'flatter_central_card_{card["id"]}'):
                    topo_l, topo_r = st.columns([2.2, 1.0], gap='small', vertical_alignment='center')
                    with topo_l:
                        st.markdown(f'**{card["titulo"]}**')
                    with topo_r:
                        with st.container(horizontal=True, horizontal_alignment='right'):
                            status_badge(card['metrica'], tone=card['severidade'])
                    st.write(card['porque'])
                    destino = card['destino_pagina']
                    perms = permissoes_destino.get(destino, ())
                    if any(contexto.can(p) for p in perms):
                        st.button(
                            card['acao_label'],
                            key=f'central_acao_{card["id"]}',
                            on_click=_abrir,
                            args=(destino,),
                            type='secondary',
                        )

    total_anom = int(anomalias.get('total') or 0)
    titulo_anom = (
        f'Detector de anomalias · {total_anom} sinal(is) nos últimos 7 dias (ref. {anomalias.get("referencia", "—")})'
        if total_anom
        else f'Detector de anomalias · sem desvios relevantes (ref. {anomalias.get("referencia", "—")})'
    )
    with st.expander(titulo_anom, expanded=False):
        st.caption(
            'Compara os últimos 7 dias contra a média semanal dos 21 dias anteriores na base sincronizada. '
            'Quedas só aparecem quando há estoque disponível (separando falta de produto de queda de procura).'
        )
        tab_p, tab_q, tab_c, tab_ped = st.tabs([
            f'Picos de venda ({len(anomalias.get("picos") or [])})',
            f'Quedas com estoque ({len(anomalias.get("quedas") or [])})',
            f'Demanda censurada ({len(anomalias.get("demanda_censurada") or [])})',
            f'Pedidos atípicos ({len(anomalias.get("pedidos_atipicos") or [])})',
        ])
        with tab_p:
            if anomalias.get('picos'):
                tabela_legivel(anomalias['picos'], hide_index=True, width='stretch', key='anom_tab_picos')
            else:
                st.caption('Nenhum pico atípico (+80% ou mais) detectado nos últimos 7 dias.')
        with tab_q:
            if anomalias.get('quedas'):
                tabela_legivel(anomalias['quedas'], hide_index=True, width='stretch', key='anom_tab_quedas')
            else:
                st.caption('Nenhuma queda brusca (-55% ou mais) em produtos com estoque disponível.')
        with tab_c:
            if anomalias.get('demanda_censurada'):
                tabela_legivel(anomalias['demanda_censurada'], hide_index=True, width='stretch', key='anom_tab_censurada')
            else:
                st.caption('Nenhum produto com venda recente está zerado no catálogo sincronizado.')
        with tab_ped:
            if anomalias.get('pedidos_atipicos'):
                tabela_legivel(anomalias['pedidos_atipicos'], hide_index=True, width='stretch', key='anom_tab_pedidos')
            else:
                st.caption('Nenhum pedido com quantidade muito acima da mediana nos últimos 7 dias.')


def visao_geral(servico, contexto):
    """Abre direto com KPIs, atualidade e 'Precisa de atenção hoje', sem cliques prévios."""
    page_header('Visão Geral', 'O que precisa de atenção, por quê e onde conferir.')

    dados = servico.dashboard()
    meta = dict(dados.get('metadata') or {})
    resumo = dados.get('summary')
    fontes = _coletar_fontes_reais(servico, contexto)
    fotos_cache = {}
    foto_resumo = None
    from web.product_visibility import aplicar_filtro_inativos_foto

    for fonte, loja_id in fontes:
        try:
            foto = aplicar_filtro_inativos_foto(servico.auth, consultar_catalogo_real(servico.auth, loja_id))
            fotos_cache[(fonte, loja_id)] = foto
            if foto and foto_resumo is None:
                foto_resumo = {
                    'total_stock': foto['total_stock'],
                    'zerados': sum(1 for r in foto['rows'] if r['Saldo na fotografia (não atual)'] == 0),
                    'count': len(foto['rows']),
                    'created_at': foto['created_at'],
                }
        except (AuthenticationError, AuthorizationError):
            raise
        except (AppError, GestaoClickError, ValueError):
            fotos_cache[(fonte, loja_id)] = None

    # Quando não há lote CSV, alimenta a barra de atualidade com os snapshots sincronizados no Supabase.
    meta_atualidade = dict(meta)
    if not meta_atualidade.get('snapshot_date') and foto_resumo and foto_resumo.get('created_at'):
        meta_atualidade['snapshot_date'] = (
            foto_resumo['created_at'].astimezone(ZoneInfo('America/Fortaleza')).date().isoformat()
        )
    if not meta_atualidade.get('period_end') and fontes:
        sync_ini, sync_fim = _ultima_sincronizacao_vendas(servico, contexto)
        if sync_ini and not meta_atualidade.get('period_start'):
            meta_atualidade['period_start'] = sync_ini
        if sync_fim:
            meta_atualidade['period_end'] = sync_fim

    # --- Barra superior de status ---
    with st.container(horizontal=True, vertical_alignment='center'):
        render_atualidade(meta_atualidade, dados.get('calculated_at'))
        if resumo and resumo.get('mode') == 'demo':
            st.caption('DEMO · Amostra de teste — não use para comprar.')

    # --- 1. Faixa de 5 KPIs (layout Stitch) ---
    _render_kpis_stitch(resumo, dados, contexto, foto_resumo)

    if dados.get('stale') and resumo:
        st.warning('Este resumo pertence à atualização anterior. Dados, parâmetros ou embalagens mudaram; confira a data antes de decidir.')

    # --- 2. Central de atenção ao vivo + Detector de anomalias (Supabase) ---
    if fontes or resumo is None:
        _render_central_atencao_e_anomalias(servico, contexto, fotos_cache)

    # --- 2b. Alertas do resumo legado (quando houver lote CSV carregado) ---
    if resumo:
        _render_atencao_stitch(resumo, dados, meta, contexto)
    secao_atencao_hoje(servico, contexto)

    # --- 3. Reposições prioritárias (quando disponíveis no lote) ---
    if resumo:
        itens = dados.get('produtos_repor')
        if itens and contexto.can('replenishment.view'):
            from dados import hoje_local
            from web.alertas_produto import IDADE_MAXIMA_SALDO_DIAS

            idade = (hoje_local().date() - pd.Timestamp(meta['snapshot_date']).date()).days
            if 0 <= idade <= IDADE_MAXIMA_SALDO_DIAS:
                st.subheader('Reposições prioritárias')
                tabela_legivel(
                    [
                        {
                            'Produto': item['produto'],
                            'SKU': item['codigo'],
                            'Reposição sugerida (un.)': item['quantidade'],
                        }
                        for item in itens
                    ],
                    hide_index=True,
                    width='stretch',
                )
            else:
                st.warning('Atualize a fotografia de saldo para conferir as quantidades sugeridas de reposição.')

    # --- 4. Área secundária: Pedidos que ainda podem sair + alertas diretos ---
    if fontes:
        _historico_real_secundario(servico, contexto, fontes, fotos_cache)

    # --- 5. Gráficos compactos e detalhes ---
    if resumo:
        vendas = resumo.get('sales') or {}
        reposicao = resumo.get('replenishment') or {}
        if vendas.get('daily'):
            st.subheader('Unidades vendidas · últimos 30 dias observados')
            serie = pd.DataFrame(vendas['daily']).set_index('date')
            st.line_chart(serie.rename(columns={'units': 'Unidades'}), height=220)
        ciclos = reposicao.get('cycles') or []
        if ciclos and all(c.get('boxes') is not None for c in ciclos):
            st.subheader('Comparação de ciclos de solicitação')
            st.bar_chart(
                pd.DataFrame({
                    'Ciclo': [f'{c["days"]} dias' for c in ciclos],
                    'Caixas': [c['boxes'] for c in ciclos],
                }).set_index('Ciclo'),
                height=220,
            )
        if contexto.can('finance.view') and resumo.get('finance'):
            with st.expander('Capital a custo · consulta financeira autorizada'):
                financeiro = resumo['finance']
                valor = financeiro.get('capital')
                st.write('Capital conhecido em estoque: ' + (('R$ ' + f'{valor:,.2f}'.replace(',', 'X').replace('.', ',').replace('X', '.')) if valor is not None else 'Não disponível'))
                st.caption('A custo informado, não receita. ' + ('Há custos ausentes; valor parcial.' if financeiro.get('partial') else 'Custos conhecidos no resumo.'))
        if dados.get('fiscal') and resumo.get('mode') != 'demo':
            fiscal = dados['fiscal']
            st.caption(
                f'Fiscal: {fiscal["pending"]} pendentes · {fiscal["conference"]} necessitam conferência. '
                'Nenhum documento ou dado pessoal é mostrado neste resumo.'
            )
            st.button('Abrir Automação / Notas Fiscais', on_click=_abrir, args=('Automação / Notas Fiscais',), key='overview_fiscal')
