"""Ponte entre o painel do motor e a previsão: séries diárias e previsão por produto.

Tudo é puro e determinístico. ``demanda_no_prazo`` vale para todos os produtos (é a
própria média móvel do motor vezes o prazo, vetorizada). A previsão avaliada com
backtest é mais cara e deve ser pedida só para poucos produtos (prioritários ou o
produto aberto) ou rodada fora da navegação por ``scripts/avaliar_previsoes.py``.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

from previsao.demanda import Previsao, prever_demanda

DIAS_HISTORICO = 90
JANELA_PADRAO = 30


def demanda_no_prazo(painel: pd.DataFrame) -> pd.Series:
    """Demanda esperada até a chegada: média elegível × prazo. NaN quando não estimável."""
    valor = painel["venda_media_diaria"].astype(float) * painel["prazo_entrega_dias"].astype(float)
    return valor.where(painel["demanda_estimavel"].astype(bool))


def series_produto(
    vendas: pd.DataFrame, snapshots: pd.DataFrame, codigo: str, fim: date, dias: int = DIAS_HISTORICO,
) -> tuple[list[float], list[bool]]:
    """Vendas diárias e dias de ruptura comprovada (saldo zero sem venda), mais antigo primeiro."""
    calendario = pd.date_range(end=pd.Timestamp(fim), periods=dias)
    v = vendas.loc[vendas["codigo"].eq(codigo)]
    por_dia = (v.assign(data=pd.to_datetime(v["data"]).dt.normalize()).groupby("data")["quantidade"].sum()
               .reindex(calendario, fill_value=0))
    s = snapshots.loc[snapshots["codigo"].eq(codigo)]
    saldo = (s.assign(data=pd.to_datetime(s["data"]).dt.normalize()).groupby("data")["estoque"].last()
             .reindex(calendario))
    ruptura = (saldo == 0) & (por_dia == 0)
    return [float(x) for x in por_dia], [bool(x) for x in ruptura]


def prever_produto(
    vendas: pd.DataFrame, snapshots: pd.DataFrame, codigo: str, fim: date, horizonte: int,
    janela: int = JANELA_PADRAO,
) -> Previsao:
    """Previsão avaliada de um produto, com horizonte alinhado ao prazo de abastecimento."""
    serie, ruptura = series_produto(vendas, snapshots, codigo, fim)
    return prever_demanda(serie, ruptura, max(1, int(horizonte)), janela)


def prever_prioritarios(
    painel: pd.DataFrame, vendas: pd.DataFrame, snapshots: pd.DataFrame, fim: date,
    codigos: list[str], janela: int = JANELA_PADRAO,
) -> dict[str, Previsao]:
    """Previsão de cada código pedido, usando o prazo do próprio produto como horizonte."""
    prazos = painel.set_index("codigo")["prazo_entrega_dias"]
    return {c: prever_produto(vendas, snapshots, c, fim, int(prazos[c]), janela) for c in codigos if c in prazos.index}


def resumo_erro(previsoes: dict[str, Previsao]) -> dict[str, float | int | None]:
    """Resumo do portfólio: produtos avaliáveis e WAPE médio simples do método usado e da referência."""
    avaliadas = [p for p in previsoes.values() if p.avaliacao and p.avaliacao.wape is not None]
    refs = [p.referencia.wape for p in avaliadas if p.referencia and p.referencia.wape is not None]
    return {
        "produtos": len(previsoes),
        "avaliados": len(avaliadas),
        "wape_metodo": sum(p.avaliacao.wape for p in avaliadas) / len(avaliadas) if avaliadas else None,
        "wape_referencia": sum(refs) / len(refs) if refs else None,
        "com_metodo_complexo": sum(1 for p in avaliadas if p.metodo != "media_movel"),
    }
