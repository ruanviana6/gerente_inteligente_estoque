"""O ritmo de saídas só é calculado para os produtos em foco e não se repete sem mudança de lote."""
from datetime import date

import pandas as pd

import web.reposicao_operacao as operacao


def test_ritmo_so_dos_codigos_pedidos_e_guardado_na_sessao(monkeypatch):
    chamadas = []

    def falso(vendas, codigos, referencia):
        chamadas.append(list(codigos))
        return pd.DataFrame({"codigo": codigos})

    monkeypatch.setattr(operacao, "resumir_ritmo", falso)
    monkeypatch.setattr(operacao.st, "session_state", {})
    vendas = pd.DataFrame({"codigo": ["A", "B"], "data": pd.to_datetime(["2026-12-01"] * 2), "quantidade": [3, 4]})
    primeira = operacao._ritmo_do_foco(vendas, ["A"], date(2026, 12, 1))
    segunda = operacao._ritmo_do_foco(vendas, ["A"], date(2026, 12, 1))
    assert chamadas == [["A"]] and primeira is segunda              # um cálculo, só do produto em foco
    operacao._ritmo_do_foco(vendas, ["A", "B"], date(2026, 12, 1))   # outro conjunto recalcula
    operacao._ritmo_do_foco(vendas.assign(quantidade=[3, 9]), ["A", "B"], date(2026, 12, 1))  # histórico mudou
    assert [len(c) for c in chamadas] == [1, 2, 2]


def test_sem_produtos_em_foco_nao_calcula_nada(monkeypatch):
    monkeypatch.setattr(operacao, "resumir_ritmo", lambda *a: (_ for _ in ()).throw(AssertionError("não deveria calcular")))
    monkeypatch.setattr(operacao.st, "session_state", {})
    assert operacao._ritmo_do_foco(None, [], date(2026, 12, 1)).empty
