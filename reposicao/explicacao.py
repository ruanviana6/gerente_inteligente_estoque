"""Explica, passo a passo, como a quantidade sugerida de reposição foi obtida.

Não calcula nada novo: apenas apresenta os termos que o motor já usou (saldo,
reservas, pendentes, demanda elegível, prazo, segurança, alvo) e aponta dados
essenciais ausentes em vez de inventá-los. A decisão de compra é do gestor.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

ESSENCIAIS = {
    "prazo_entrega_dias": "prazo do fornecedor",
    "estoque_seguranca": "estoque de segurança",
    "cobertura_alvo_dias": "cobertura alvo",
}


@dataclass(frozen=True)
class ExplicacaoReposicao:
    """Termos do cálculo e a narrativa, para exibir ao lado da sugestão."""

    codigo: str
    saldo: float | None
    data_saldo: date | None
    reservas: int
    pendentes: int
    demanda_media: float | None
    dias_elegiveis: int
    cobertura_dias: float | None
    prazo_dias: int | None
    seguranca: int | None
    estoque_alvo: int | None
    posicao: int | None
    quantidade_sugerida: int | None
    dados_faltantes: tuple[str, ...]
    passos: tuple[str, ...]


def explicar(linha: pd.Series, data_saldo: date | None) -> ExplicacaoReposicao:
    """Monta a explicação de uma linha do painel sem recalcular a sugestão."""
    faltam = tuple(rotulo for campo, rotulo in ESSENCIAIS.items() if pd.isna(linha.get(campo)))
    saldo = linha.get("estoque")
    if pd.isna(saldo):
        faltam = ("saldo atual",) + faltam
    if faltam:
        return ExplicacaoReposicao(
            str(linha["codigo"]), None, data_saldo, 0, 0, None, 0, None, None, None, None, None, None,
            faltam, (f"Sugestão indisponível: complete {', '.join(faltam)}.",))
    reservas, pendentes = int(linha.get("reservas", 0)), int(linha.get("pedidos_pendentes", 0))
    media, prazo, seguranca = float(linha["venda_media_diaria"]), int(linha["prazo_entrega_dias"]), int(linha["estoque_seguranca"])
    cobertura = None if pd.isna(linha.get("cobertura_dias")) else float(linha["cobertura_dias"])
    alvo, posicao, qtd = int(linha["estoque_alvo"]), int(linha["posicao_estoque"]), int(linha["quantidade_sugerida"])
    quando = f"{data_saldo:%d/%m/%Y}" if data_saldo else "data não informada"
    passos = (
        f"Saldo observado: {int(saldo)} un. em {quando}.",
        f"Reservas: {reservas} un. (saem da posição).",
        f"Compras pendentes: {pendentes} un. Pendente ainda NÃO é mercadoria recebida; só entra na posição "
        "para evitar pedir em duplicidade, e não conta como entregue na checagem de risco.",
        f"Demanda média elegível: {media:.2f} un./dia em {int(linha['dias_elegiveis'])} dias elegíveis "
        "(dias de ruptura comprovada ficam de fora).",
        "Cobertura: " + (f"{cobertura:.1f} dias (saldo ÷ demanda)." if cobertura is not None else "não calculável sem demanda."),
        f"Prazo do fornecedor: {prazo} dias; estoque de segurança: {seguranca} un.",
        f"Estoque-alvo: {alvo} un. = demanda × maior entre prazo e cobertura alvo + segurança.",
        f"Posição: {posicao} un. = saldo + pendentes − reservas.",
        f"Quantidade sugerida: {qtd} un. = máximo entre 0 e (alvo − posição). Decisão de compra do gestor.",
    )
    return ExplicacaoReposicao(
        str(linha["codigo"]), float(saldo), data_saldo, reservas, pendentes, media, int(linha["dias_elegiveis"]),
        cobertura, prazo, seguranca, alvo, posicao, qtd, (), passos)
