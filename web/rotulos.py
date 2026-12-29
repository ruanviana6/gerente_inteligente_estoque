"""Nomes de apresentação das tabelas operacionais."""
import pandas as pd
import streamlit as st

ROTULOS = {
    "codigo": "Código do produto", "nome": "Produto", "categoria": "Categoria", "fornecedor": "Fornecedor", "status": "Situação",
    "estoque": "Estoque (un.)", "venda_media_diaria": "Demanda média por dia (unidades)", "cobertura_dias": "Dias estimados de estoque",
    "prazo_entrega_dias": "Prazo de entrega (dias)", "risco_prazo": "Risco antes da entrega",
    "aviso_qualidade": "Qualidade do histórico", "custo_unitario": "Custo unitário (R$)",
    "capital_estoque": "Valor do estoque a preço de custo (R$)", "quantidade_sugerida": "Quantidade a repor (unidades)",
    "pedidos_pendentes": "Unidades a receber", "reservas": "Reservas (un.)",
    "estoque_seguranca": "Estoque de segurança (unidades)", "ponto_pedido": "Ponto de pedido",
    "posicao_estoque": "Saldo com reservas e pedidos a receber", "estoque_alvo": "Estoque desejado (unidades)",
    "demanda_estimavel": "Há dados para estimar a demanda?", "requer_revisao": "Requer revisão",
    "media_longa": "Média de 90 dias", "tendencia": "Tendência", "classe_abc": "Classe por valor de custo (ABC)",
    "dias_sem_venda": "Dias sem venda", "display_name": "Nome", "role": "Perfil",
    "active": "Conta ativa", "user_id": "Código do usuário", "created_at": "Registrado em",
    "snapshot_date": "Data do estoque", "period_start": "Início do histórico",
    "period_end": "Fim do histórico", "source": "Origem", "action": "Ação",
    "quantidade": "Quantidade (un.)", "observacao": "Observação",
    "previsao_30": "Demanda em 30 dias", "demanda_prazo": "Demanda até a chegada (un.)", "caixas": "Caixas sugeridas", "unidades": "Quantidade em unidades",
    "solicitar_ate": "Solicitar até", "chegada": "Chegada estimada",
    "metodo": "Método da quantidade", "unidades_por_caixa": "Unidades por caixa",
    "sku": "Código do produto", "SKU": "Código do produto", "product_id": "Produto no GestãoClick (código)",
    "Produto (ID)": "Produto no GestãoClick (código)", "Documento (ID)": "Código do documento",
    "Situação (ID)": "Código da situação", "Variação (ID)": "Código da variação",
    "Linha de estoque (ID)": "Código do registro de estoque",
    "Saída observada (UN)": "Unidades em separação ou concretizadas",
    "UN observadas no período": "Unidades em separação ou concretizadas",
    "UN comerciais observadas": "Unidades em separação ou concretizadas",
    "Saldo na fotografia": "Estoque na data da consulta",
    "Saldo na fotografia (não atual)": "Estoque na data da consulta",
    "Saldo na fotografia (histórico, UN)": "Estoque na data da consulta (unidades)",
    "Saldo GET (unidade do ERP não conferida)": "Saldo no GestãoClick (unidade a confirmar)",
    "Vendas fechadas observadas (UN)": "Unidades em separação ou concretizadas",
    "Situação da fotografia": "Situação do estoque na data da consulta",
    "Código interno (fotografia)": "Código interno do produto",
    "Conferir no ERP": "Conferir no GestãoClick", "Ticket médio (R$)": "Valor médio por pedido (R$)",
    "diferenca_absoluta": "Diferença em unidades", "variacao_percentual": "Variação (%)",
    "unidades_anteriores": "Unidades no período anterior", "pedidos_anteriores": "Pedidos no período anterior",
    "demanda_diaria_observada": "Média de unidades por dia", "snapshot_referencia": "Data do saldo",
    "dias_snapshot_zero": "Dias com saldo zero registrado", "dias_snapshot_desconhecido": "Dias com saldo desconhecido",
    "sku_a": "Código do primeiro produto", "sku_b": "Código do segundo produto",
    "nome_a": "Primeiro produto", "nome_b": "Segundo produto", "dia_semana": "Dia da semana",
    "confianca_a_b": "Fração dos pedidos do primeiro que incluem o segundo",
    "confianca_b_a": "Fração dos pedidos do segundo que incluem o primeiro",
    "lift": "Frequência conjunta em relação ao esperado", "store_id": "Código da loja",
    "document_id": "Código do pedido", "source_id": "Código da fonte", "line_id": "Código do item",
    "sale_date": "Data da venda", "product_name": "Produto", "quantity": "Quantidade",
    "returned_quantity": "Quantidade devolvida",
    "event_type": "Tipo de evento", "updated_at": "Atualizado em", "finished_at": "Concluído em",
    "started_at": "Iniciado em", "batch_id": "Código do lote", "error_code": "Código do erro",
    "observed_at": "Data da consulta", "closed_documents": "Pedidos considerados",
    "total_observed_un": "Unidades em separação ou concretizadas", "product_count": "Quantidade de produtos",
    "saida_historico": "Saídas em todo o período disponível", "saida_7d": "Saídas em 7 dias",
    "saida_28d": "Saídas em 28 dias", "sazonalidade": "Variação por época do ano",
    "periodo_28d": "Período de 28 dias", "ritmo_7d": "Média diária em 7 dias", "ritmo_28d": "Média diária em 28 dias",
    "cobertura": "Tempo estimado de estoque", "necessidade_liquida": "Quantidade que falta",
    "ruptura": "Previsão de falta", "data": "Data", "requested_at": "Solicitado em",
}


def tabela_legivel(dados, **opcoes):
    """Traduz cabeçalhos presentes, mantendo tipos, chaves e ordem das colunas."""
    tabela = dados if isinstance(dados, pd.DataFrame) else pd.DataFrame(dados)
    ajustes = opcoes.pop("column_config", {})
    nomes = {chave: ROTULOS.get(chave, chave.replace("_", " ").capitalize())
             for chave in tabela.columns if isinstance(chave, str) and (chave in ROTULOS or "_" in chave)}
    return st.dataframe(tabela, column_config=nomes | ajustes, **opcoes)
