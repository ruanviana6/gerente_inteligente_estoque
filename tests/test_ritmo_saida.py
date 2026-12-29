"""Ritmo e sazonalidade com resultados conferidos à mão."""
from datetime import date

import pandas as pd

from analytics.ritmo_saida import classificar_ritmo, leitura_sazonal, resumir_ritmo


def test_ritmo_sobe_cai_e_estavel():
    assert classificar_ritmo(12, 10) == "Subindo"
    assert classificar_ritmo(8, 10) == "Caindo"
    assert classificar_ritmo(11, 10) == "Estável"
    assert classificar_ritmo(0, 0) == "Sem saída nas duas janelas"
    assert classificar_ritmo(3, 0) == "Saída recente sem base anterior"


def test_sazonalidade_exige_dois_anos_do_mesmo_mes():
    ref = date(2026, 12, 31)
    curto = pd.DataFrame([
        {"codigo": "A", "data": date(2025, 12, 10), "quantidade": 10},
        {"codigo": "A", "data": date(2026, 12, 1), "quantidade": 4},
    ])
    rotulo, _ = leitura_sazonal(curto, "A", ref)
    assert "insuficiente" in rotulo.casefold()
    longo = pd.concat([
        curto,
        pd.DataFrame([{"codigo": "A", "data": date(2024, 12, 5), "quantidade": 10}]),
    ], ignore_index=True)
    rotulo, detalhe = leitura_sazonal(longo, "A", ref)
    assert rotulo.startswith("Abaixo")
    assert "4" in detalhe


def test_resumo_soma_janelas():
    ref = date(2026, 12, 3)
    vendas = pd.DataFrame([
        {"codigo": "X", "data": date(2026, 12, 3), "quantidade": 2},
        {"codigo": "X", "data": date(2026, 12, 1), "quantidade": 3},
        {"codigo": "X", "data": date(2026, 11, 20), "quantidade": 10},
        {"codigo": "Y", "data": date(2026, 11, 1), "quantidade": 1},
    ])
    quadro = resumir_ritmo(vendas, ["X", "Y"], ref).set_index("codigo")
    assert quadro.loc["X", "saida_7d"] == 5
    assert quadro.loc["X", "saida_28d"] == 15
    assert quadro.loc["Y", "saida_7d"] == 0
    assert "03/12/2026" in quadro.loc["X", "periodo_7d"]


def test_compara_apenas_dias_decorridos():
    dados = pd.DataFrame([{"codigo": "X", "data": date(ano, 12, dia), "quantidade": qtd}
                          for ano, dia, qtd in [(2024, 1, 5), (2024, 24, 90), (2025, 1, 5), (2026, 1, 5)]])
    assert leitura_sazonal(dados, "X", date(2026, 12, 3))[0].startswith("Próximo")
