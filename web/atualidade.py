"""Sinais de atualidade e completude das fontes, para o painel não parecer atualizado sem estar.

Puro: recebe os metadados do lote e a data de hoje. Dias de vendas sem registro contam como
venda zero no motor; por isso um histórico que termina antes do saldo subestima a demanda.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import pandas as pd

IDADE_MAXIMA_DIAS = 2
IDADE_CRITICA_DIAS = 7
HISTORICO_MINIMO_DIAS = 30


@dataclass(frozen=True)
class SinalAtualidade:
    """Um achado sobre uma fonte: nível (ok, atencao, critico), título e o efeito nos números."""

    fonte: str
    nivel: str
    titulo: str
    detalhe: str


def _data(valor: object) -> date | None:
    if valor is None or (not isinstance(valor, str) and pd.isna(valor)) or str(valor).strip() in ("", "NaT"):
        return None
    try:
        return pd.Timestamp(valor).date()
    except (ValueError, TypeError):
        return None


def _idade(dia: date, hoje: date) -> int:
    return (hoje - dia).days


def avaliar_atualidade(meta: dict | None, hoje: date, calculado_em: object = None) -> list[SinalAtualidade]:
    """Avalia saldo, histórico de vendas e resumo calculado, do mais grave ao menos."""
    meta = meta or {}
    saldo, ini, fim = _data(meta.get("snapshot_date")), _data(meta.get("period_start")), _data(meta.get("period_end"))
    sinais: list[SinalAtualidade] = []
    if saldo is None:
        sinais.append(SinalAtualidade("saldo", "critico", "Saldo sem data",
                                      "Sem a data do saldo não é possível saber quão atual é o estoque."))
    else:
        idade = _idade(saldo, hoje)
        nivel = "ok" if idade <= IDADE_MAXIMA_DIAS else "critico" if idade > IDADE_CRITICA_DIAS else "atencao"
        sinais.append(SinalAtualidade(
            "saldo", nivel, f"Saldo de {saldo:%d/%m/%Y}" + ("" if idade <= 0 else f" ({idade} dia(s) atrás)"),
            "Saldo atual." if nivel == "ok" else
            "Saldo desatualizado: confira no ERP antes de agir; coberturas e riscos refletem aquele dia."))
    if fim is None:
        sinais.append(SinalAtualidade("vendas", "critico", "Histórico de vendas sem data final",
                                      "Não dá para saber até quando as vendas foram registradas."))
    else:
        if saldo is not None and fim < saldo:
            lacuna = (saldo - fim).days
            sinais.append(SinalAtualidade(
                "vendas", "critico" if lacuna > 3 else "atencao",
                f"Vendas terminam {lacuna} dia(s) antes do saldo",
                "Dias sem venda registrada contam como zero e podem subestimar a demanda; "
                "as sugestões podem sair menores do que o necessário."))
        idade_v = _idade(fim, hoje)
        if idade_v > IDADE_MAXIMA_DIAS and not (saldo is not None and fim < saldo):
            sinais.append(SinalAtualidade("vendas", "atencao", f"Última venda registrada em {fim:%d/%m/%Y}",
                                          f"Histórico com {idade_v} dia(s) de atraso."))
        if ini is not None and (fim - ini).days + 1 < HISTORICO_MINIMO_DIAS:
            sinais.append(SinalAtualidade(
                "vendas", "atencao", f"Histórico curto ({(fim - ini).days + 1} dias)",
                f"Há menos de {HISTORICO_MINIMO_DIAS} dias; médias, tendência e previsão ficam instáveis."))
        if not any(s.fonte == "vendas" for s in sinais):
            sinais.append(SinalAtualidade("vendas", "ok", f"Vendas até {fim:%d/%m/%Y}", "Histórico alinhado ao saldo."))
    calc = _data(calculado_em)
    if calculado_em is not None and calc is not None and _idade(calc, hoje) > IDADE_MAXIMA_DIAS:
        sinais.append(SinalAtualidade("resumo", "atencao", f"Resumo calculado em {calc:%d/%m/%Y}",
                                      "Os números do resumo podem não refletir os dados mais recentes."))
    ordem = {"critico": 0, "atencao": 1, "ok": 2}
    return sorted(sinais, key=lambda s: ordem[s.nivel])


def nivel_geral(sinais: list[SinalAtualidade]) -> str:
    """Pior nível entre os sinais; sem sinais, a situação é desconhecida e tratada como crítica."""
    if not sinais:
        return "critico"
    return min((s.nivel for s in sinais), key=lambda n: {"critico": 0, "atencao": 1, "ok": 2}[n])
