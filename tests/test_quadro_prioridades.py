"""Quadro de prioridades: mesmas máscaras dos indicadores, sem inventar produtos."""
from datetime import date

import pandas as pd

from web.alertas_produto import selecionar_indicador
from web.quadro_prioridades import _rotulo_cobertura


def test_rotulo_cobertura():
    assert _rotulo_cobertura(1) == "1 dia"
    assert _rotulo_cobertura(4.9) == "4 dias"
    assert _rotulo_cobertura(None) == "—"


def test_filtros_do_quadro_usam_mesmas_mascaras():
    painel = pd.DataFrame([
        {"codigo": "R", "nome": "R", "status": "Ruptura", "risco_prazo": True,
         "quantidade_sugerida": 10, "requer_revisao": False},
        {"codigo": "E", "nome": "E", "status": "Excesso", "risco_prazo": False,
         "quantidade_sugerida": 0, "requer_revisao": False},
        {"codigo": "S", "nome": "S", "status": "OK", "risco_prazo": False,
         "quantidade_sugerida": 5, "requer_revisao": False},
        {"codigo": "D", "nome": "D", "status": "OK", "risco_prazo": False,
         "quantidade_sugerida": 0, "requer_revisao": True},
    ])
    assert set(selecionar_indicador(painel, "ruptura")["codigo"]) == {"R"}
    assert set(selecionar_indicador(painel, "risco")["codigo"]) == {"R"}
    assert set(selecionar_indicador(painel, "reposicao")["codigo"]) == {"R", "S"}
    assert set(selecionar_indicador(painel, "excesso")["codigo"]) == {"E"}
    assert set(selecionar_indicador(painel, "revisao")["codigo"]) == {"D"}
