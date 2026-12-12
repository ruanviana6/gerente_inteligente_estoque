"""Guardas para o agente: consulta nasce desligada e o ERP analítico não aceita escrita."""
from pathlib import Path

import pytest

from integracoes.flags import (
    ALTERAR_CADASTRO_ERP,
    ALTERAR_ESTOQUE_ERP,
    EMISSAO_NOTA,
    ESCRITA_PEDIDO,
    exigir_desligado,
)
from integracoes.gestaoclick import GestaoClickConfig


def test_flags_de_escrita_nascem_desligadas():
    for nome, valor in (
        ("ESCRITA_PEDIDO", ESCRITA_PEDIDO),
        ("EMISSAO_NOTA", EMISSAO_NOTA),
        ("ALTERAR_ESTOQUE_ERP", ALTERAR_ESTOQUE_ERP),
        ("ALTERAR_CADASTRO_ERP", ALTERAR_CADASTRO_ERP),
    ):
        exigir_desligado(nome, valor)
    with pytest.raises(RuntimeError):
        exigir_desligado("ESCRITA_PEDIDO", True)


def test_consulta_gestaoclick_nasce_desligada_sem_secret():
    config = GestaoClickConfig.from_mapping({})
    assert config.enabled is False


def test_cliente_analitico_fixa_get_na_requisicao():
    texto = Path("integracoes/gestaoclick.py").read_text(encoding="utf-8")
    assert 'method="GET"' in texto
    assert 'method="POST"' not in texto
    assert 'method="PUT"' not in texto
    assert 'method="PATCH"' not in texto
    assert 'method="DELETE"' not in texto
