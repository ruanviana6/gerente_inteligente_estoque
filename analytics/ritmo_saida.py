"""Ritmo de saídas e leitura sazonal simples a partir do histórico já sincronizado.

Não consulta API, não inventa demanda em dias sem venda e não altera o ERP.
Sazonalidade só é declarada quando há pelo menos dois anos do mesmo mês.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

LIMITE_RITMO = 0.15  # 15% para subir ou cair; abaixo disso, estável


def _serie(vendas: pd.DataFrame, codigo: str, inicio: date, fim: date) -> pd.Series:
    """Quantidade diária no intervalo inclusive; dia sem linha vale zero observado, não estimativa."""
    dias = pd.date_range(inicio, fim, freq="D")
    if vendas.empty:
        return pd.Series(0.0, index=dias)
    parte = vendas.loc[vendas["codigo"].astype(str).eq(str(codigo))]
    if parte.empty:
        return pd.Series(0.0, index=dias)
    grupo = parte.groupby(pd.to_datetime(parte["data"]).dt.normalize())["quantidade"].sum()
    return grupo.reindex(dias, fill_value=0).astype(float)


def classificar_ritmo(recente: float, anterior: float) -> str:
    """Compara duas janelas de igual duração. Sem base anterior, não inventa direção."""
    if anterior <= 0 and recente <= 0:
        return "Sem saída nas duas janelas"
    if anterior <= 0:
        return "Saída recente sem base anterior"
    variacao = (recente - anterior) / anterior
    if variacao >= LIMITE_RITMO:
        return "Subindo"
    if variacao <= -LIMITE_RITMO:
        return "Caindo"
    return "Estável"


def leitura_sazonal(vendas: pd.DataFrame, codigo: str, referencia: date) -> tuple[str, str]:
    """Compara o mês atual com o mesmo mês de anos anteriores. Exige dois anos."""
    if vendas.empty:
        return "Histórico insuficiente", "Não há vendas deste produto no lote."
    parte = vendas.loc[vendas["codigo"].astype(str).eq(str(codigo))].copy()
    if parte.empty:
        return "Histórico insuficiente", "Nenhuma saída registrada deste produto."
    datas = pd.to_datetime(parte["data"])
    parte = parte.assign(_ano=datas.dt.year, _mes=datas.dt.month).loc[datas.dt.day <= referencia.day]
    mesmo = parte.loc[parte["_mes"].eq(referencia.month) & parte["_ano"].lt(referencia.year)]
    anos = sorted(mesmo["_ano"].unique().tolist())
    if len(anos) < 2:
        primeira = datas.min().date() if not datas.empty else None
        ultima = datas.max().date() if not datas.empty else None
        faixa = f"{primeira:%d/%m/%Y} a {ultima:%d/%m/%Y}" if primeira and ultima else "sem datas"
        return (
            "Histórico insuficiente para sazonalidade",
            f"Há {len(anos)} ano(s) do mês {referencia.month:02d} antes de {referencia.year}. "
            f"Saídas observadas: {faixa}. Sem dois anos do mesmo mês, não comparo estação.",
        )
    media_anos = float(mesmo.groupby("_ano")["quantidade"].sum().mean())
    atual = parte.loc[parte["_ano"].eq(referencia.year) & parte["_mes"].eq(referencia.month)]
    soma_atual = float(atual["quantidade"].sum()) if not atual.empty else 0.0
    if media_anos <= 0:
        return "Sem saída típica neste mês", "Os anos anteriores deste mês somam zero."
    razao = soma_atual / media_anos
    if razao >= 1.2:
        texto = "Acima do mesmo mês em anos anteriores"
    elif razao <= 0.8:
        texto = "Abaixo do mesmo mês em anos anteriores"
    else:
        texto = "Próximo do mesmo mês em anos anteriores"
    return texto, (
        f"Mês {referencia.month:02d}/{referencia.year}: {soma_atual:.0f} un. "
        f"Média dos anos {anos[0]}–{anos[-1]} neste mês: {media_anos:.0f} un."
    )


def resumir_ritmo(vendas: pd.DataFrame, codigos: list[str], referencia: date) -> pd.DataFrame:
    """Uma linha por produto: saídas de 7 e 28 dias, ritmo e nota sazonal."""
    linhas = []
    fim = referencia
    ini7 = fim - timedelta(days=6)
    ant7_fim = ini7 - timedelta(days=1)
    ant7_ini = ant7_fim - timedelta(days=6)
    ini28 = fim - timedelta(days=27)
    ant28_fim = ini28 - timedelta(days=1)
    ant28_ini = ant28_fim - timedelta(days=27)
    base = vendas if isinstance(vendas, pd.DataFrame) else pd.DataFrame(columns=["codigo", "data", "quantidade"])
    base = base.loc[pd.to_datetime(base["data"]).dt.date <= referencia]
    por_produto = dict(tuple(base.groupby(base["codigo"].astype(str), sort=False)))
    vazio = base.iloc[:0]
    for codigo in codigos:
        produto = por_produto.get(str(codigo), vazio)
        s7 = float(_serie(produto, codigo, ini7, fim).sum())
        p7 = float(_serie(produto, codigo, ant7_ini, ant7_fim).sum())
        s28 = float(_serie(produto, codigo, ini28, fim).sum())
        p28 = float(_serie(produto, codigo, ant28_ini, ant28_fim).sum())
        sazonal, detalhe = leitura_sazonal(produto, codigo, referencia)
        linhas.append({
            "codigo": str(codigo),
            "saida_historico": float(produto["quantidade"].sum()),
            "saida_7d": s7,
            "saida_7d_anterior": p7,
            "saida_28d": s28,
            "ritmo_7d": classificar_ritmo(s7, p7),
            "ritmo_28d": classificar_ritmo(s28, p28),
            "sazonalidade": sazonal,
            "detalhe_sazonal": detalhe,
            "periodo_7d": f"{ini7:%d/%m/%Y} a {fim:%d/%m/%Y}",
            "periodo_28d": f"{ini28:%d/%m/%Y} a {fim:%d/%m/%Y}",
        })
    return pd.DataFrame(linhas)
