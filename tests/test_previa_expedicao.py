"""A prévia usa o lote inteiro e preserva a identidade da loja."""
from sincronizacao.fila import resumir_fila


def test_fila_mista_e_lojas():
    """Pedido repetido em lojas diferentes não se mistura."""
    base = {"source_id": "F", "store_id": "A", "document_id": "1", "status": "separating"}
    linhas = [base, base | {"status": "completed"}, base | {"store_id": "B"},
              base | {"document_id": "2", "status": "cancelled"}]
    assert resumir_fila(linhas) == {"linhas": 4, "pedidos": 1, "itens": 1, "mistos": 1}


def test_fila_varias_paginas():
    """A última linha divergente exclui o pedido inteiro."""
    linhas = [{"source_id": "F", "store_id": "A", "document_id": "1", "status": "separating"} for _ in range(101)]
    assert resumir_fila(linhas)["itens"] == 101
    linhas[-1]["status"] = "unknown"
    assert resumir_fila(linhas)["pedidos"] == 0
    assert resumir_fila([])["pedidos"] == 0
