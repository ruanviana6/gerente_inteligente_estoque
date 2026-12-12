"""A consulta nativa não mistura situações nem aceita IDs ambíguos."""
from types import SimpleNamespace

import pytest

from integracoes.gestaoclick import ContratoInvalido
from web.fila_nativa import em_separacao


def test_filtro_exclusivo():
    """Os identificadores da loja governam a seleção."""
    estados = [{"id": "9", "nome": " Em separação "}, {"id": "4", "nome": "Em andamento"}]
    docs = [SimpleNamespace(id=n, data=n, situacao_id=s) for n, s in enumerate(["4", "9", "7", "8"])]
    assert em_separacao(docs, estados) == [docs[1]]
    for invalido in ([], estados * 2, estados + [{"id": "9", "nome": "Concretizada"}]):
        with pytest.raises(ContratoInvalido):
            em_separacao(docs, invalido)
