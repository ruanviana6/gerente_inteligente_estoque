"""Edição em lote de prazo e unidades por caixa, validada antes de qualquer gravação.

Puro: compara a tabela original com a editada e devolve só o que mudou, já validado.
A gravação é feita pelo serviço existente, item a item, com as mesmas regras do banco.
"""
from __future__ import annotations

from dataclasses import dataclass

import pandas as pd

LIMITE_ALTERACOES = 50
CAMPOS = ("prazo_dias", "unidades_por_caixa")


@dataclass(frozen=True)
class Alteracao:
    """O que mudar em um produto: campos ausentes (None) permanecem como estão."""

    codigo: str
    prazo_dias: int | None = None
    unidades_por_caixa: int | None = None


def _inteiro(valor: object, nome: str, minimo: int, maximo: int) -> int:
    if isinstance(valor, bool) or pd.isna(valor) or float(valor) != int(float(valor)):
        raise ValueError(f"{nome} deve ser um número inteiro.")
    numero = int(float(valor))
    if not minimo <= numero <= maximo:
        raise ValueError(f"{nome} deve estar entre {minimo} e {maximo}.")
    return numero


def alteracoes(original: pd.DataFrame, editado: pd.DataFrame) -> list[Alteracao]:
    """Diferenças entre as tabelas por ``codigo``; recusa valor inválido e lotes grandes demais."""
    base = original.set_index("codigo")
    novos = editado.set_index("codigo")
    mudancas: list[Alteracao] = []
    erros: list[str] = []
    for codigo in novos.index.intersection(base.index):
        campos: dict[str, int] = {}
        for campo, nome, minimo, maximo in (("prazo_dias", "Prazo", 0, 365),
                                            ("unidades_por_caixa", "Unidades por caixa", 1, 100_000)):
            antes, depois = base.at[codigo, campo], novos.at[codigo, campo]
            if (pd.isna(antes) and pd.isna(depois)) or (pd.notna(antes) and pd.notna(depois) and float(antes) == float(depois)):
                continue
            if pd.isna(depois):
                erros.append(f"{codigo}: não é possível apagar {nome.lower()}; informe um novo valor.")
                continue
            try:
                campos[campo] = _inteiro(depois, nome, minimo, maximo)
            except ValueError as erro:
                erros.append(f"{codigo}: {erro}")
        if campos:
            mudancas.append(Alteracao(str(codigo), **campos))
    if erros:
        raise ValueError(" ".join(erros[:5]))
    if len(mudancas) > LIMITE_ALTERACOES:
        raise ValueError(f"Salve no máximo {LIMITE_ALTERACOES} produtos por vez.")
    return mudancas


def tabela_regras(quadro: pd.DataFrame, painel: pd.DataFrame, regras: dict) -> pd.DataFrame:
    """Produtos do quadro com o prazo e a caixa vigentes, prontos para edição."""
    caixas = {r["sku"]: r.get("units_per_box") for r in regras.get("rules", [])}
    prazos = painel.set_index("codigo")["prazo_entrega_dias"]
    linhas = [{"codigo": c, "nome": n, "prazo_dias": int(prazos[c]), "unidades_por_caixa": caixas.get(c)}
              for c, n in zip(quadro["codigo"], quadro["nome"]) if c in prazos.index]
    return pd.DataFrame(linhas, columns=["codigo", "nome", "prazo_dias", "unidades_por_caixa"]).astype(
        {"unidades_por_caixa": "Int64"})
