"""Cenários fictícios de conferência por linha."""
from web.expedicao import conferir


def test_conferencia():
    """Exige conjunto exato de linhas e aceita correção até o total."""
    itens = {"a": {"sku": "A", "qtd": 3}, "b": {"sku": "A", "qtd": 1}}
    assert not conferir({}, {})
    assert not conferir(itens, {"a": 3})
    assert not conferir(itens, {"a": 2, "b": 1})
    assert not conferir(itens, {"a": 4, "b": 0})
    assert not conferir(itens, {"a": 3, "b": True})
    assert not conferir(itens, {"a": 3, "b": 1, "c": 0})
    assert conferir(itens, {"a": 3, "b": 1})
