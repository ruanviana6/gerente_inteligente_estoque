"""Cenários de cobertura da consulta nativa."""
from decimal import Decimal
from types import SimpleNamespace

from web.estoque_direto import avaliar


def test_cobertura_por_situacao_e_unidade():
    """Não desconta separações outra vez e não infere zero quando falta venda."""
    produtos = [SimpleNamespace(id=k, estoque=Decimal(q), nome=k, variacoes=())
                for k, q in zip("ABCD", [7, 0, 5, 1], strict=True)]
    estados = [{"id": "1", "nome": "Em separação"}, {"id": "2", "nome": "Concretizada"}]
    docs = [SimpleNamespace(situacao_id=s, itens=[
        SimpleNamespace(produto_id=k, variacao_id=None, quantidade=Decimal(q), sigla_unidade=u)
    ]) for s, k, q, u in [("1", "A", 3, "UN"), ("2", "A", 4, "UN"), ("3", "A", 9, "UN"), ("2", "D", 2, "CX")]]
    por_id = {r["ID"]: r for r in avaliar(produtos, docs, estados)}
    assert por_id["A"]["Dias estimados"] == 7
    assert por_id["A"]["Saldo"] == 7
    assert por_id["A"]["Situação"] == "Cobertura curta"
    assert por_id["B"]["Situação"] == "Sem estoque"
    assert por_id["C"]["Dias estimados"] is None
    assert por_id["D"]["Dias estimados"] is None
