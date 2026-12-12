"""Visão Geral com até seis KPIs, cinco prioridades e dois gráficos compactos."""

from zoneinfo import ZoneInfo

import pandas as pd
import streamlit as st

from integracoes.gestaoclick import GestaoClickError
from web.errors import AppError, AuthenticationError, AuthorizationError
from web.gestor_ui import render_atualidade, secao_atencao_hoje
from web.pedidos_abertos import painel_pedidos_abertos
from web.real_catalog_stock_page import consultar_catalogo_real
from web.real_home_status import consultar_fontes_reais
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
    for fonte, loja_id in fontes:
        try:
            if contexto.can("inventory.view"):
                from web.estoque_direto import painel_estoque

                painel_estoque(servico, contexto, loja_id)
            foto = consultar_catalogo_real(servico.auth, loja_id)
            if contexto.can("inventory.view"):
                painel_pedidos_abertos(servico, contexto, fonte, loja_id, foto)
            if foto:
                horario = foto["created_at"].astimezone(ZoneInfo("America/Fortaleza"))
                st.caption(f'Estoque da loja {loja_id} consultado em {horario:%d/%m/%Y às %H:%M} (Fortaleza).')
                a, b = st.columns(2)
                a.metric("Produtos consultados", len(foto["rows"]))
                b.metric("Total em estoque na consulta", f'{foto["total_stock"]:,.0f}'.replace(",", "."))
                zerados = [r for r in foto["rows"] if r["Saldo na fotografia (não atual)"] == 0]
                if zerados and contexto.can("inventory.view"):
                    st.subheader("Produtos sem estoque na última consulta")
                    tabela_legivel(pd.DataFrame(zerados)[["Produto", "Produto (ID)", "Saldo na fotografia (não atual)"]],
                                   hide_index=True, width="stretch", key=f"estoque_zerado_{fonte}_{loja_id}")
            else:
                st.info(f"Loja {loja_id}: consulte o saldo pela aba Estoque.")
        except (AuthenticationError, AuthorizationError):
            raise
        except (AppError, GestaoClickError, ValueError) as erro:
            st.warning(str(erro) if isinstance(erro, GestaoClickError) else "Não foi possível consultar os dados da loja.")



def visao_geral(servico, contexto):
    """Ao abrir não chama load_inventory, motor, treinamento, histórico bruto nem ERP; a lista de produtos só sai sob pedido."""
    page_header('Visão Geral', 'O que precisa de atenção, por quê e onde conferir.')
    _historico_real_na_abertura(servico, contexto)
    dados = servico.dashboard()
    meta = dados.get('metadata') or {}
    st.markdown("**Os números são deste lote**")
    render_atualidade(meta, dados.get("calculated_at"))
    st.caption("Abrir o site não consulta o GestãoClick. A leitura é automática só no lote já autorizado, e só lê: não compra, não mexe no saldo e não emite nota.")
    resumo = dados.get('summary')
    if contexto.profile.role == 'Master' and (resumo or meta.get('snapshot_date')):
        if st.button('Atualizar indicadores', help='Processo explícito: recalcula estoque e ciclos e publica somente um resumo compacto.'):
            with st.spinner('Preparando o resumo autorizado…'):
                servico.refresh_dashboard()
            st.rerun()
    if not resumo:
        st.info("Ainda não há resumo para decidir. Quando saldo e vendas estiverem no lote, os produtos que pedem atenção aparecem aqui.")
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
    modo = 'Amostra de teste — não use para comprar' if resumo.get('mode') == 'demo' else 'Lote consolidado'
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
        ('Sem estoque e com demanda', estoque['stockouts'], 'Saldo zero e ainda há saída média', 'danger'),
        ('Risco antes da chegada', estoque['risk'], 'Pode acabar antes do fornecedor entregar', 'warning'),
        ('Próxima solicitação', f'{caixas} caixas' if caixas is not None else 'Revisar dados',
         'Pedir até ' + (reposicao.get('next_request') or 'data ainda não estimada'), 'brand'),
        ('Vendas em 30 dias', vendas.get('current_30') if vendas.get('current_30') is not None else 'Não disponível',
         'O que saiu de fato; não inclui venda perdida', 'info'),
        ('Clientes para olhar', comercial.get('customers') if comercial else 'Não disponível', 'Alertas já prontos, sem cálculo novo nesta tela', 'info'),
        ('Cidades para olhar', comercial.get('cities') if comercial else 'Não disponível', 'Separadas por loja; grupo pequeno não entra', 'info'),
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
            st.caption(f'De {meta.get("period_start")} a {meta.get("period_end")}. Não é o saldo desta hora.')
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
