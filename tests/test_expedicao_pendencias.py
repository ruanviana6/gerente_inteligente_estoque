"""Regressões da tela com uma unidade editada antes de avançar."""

from streamlit.testing.v1 import AppTest


def _tela(separado):
    """Exercita os widgets reais com uma conferência já salva e completa."""
    app = AppTest.from_string("""
from types import SimpleNamespace
from unittest.mock import patch

import streamlit as st

from web.expedicao import expedicao


def rpc(nome, args, permissao):
    assert permissao == "shipping.manage"
    if nome == "expedicao_fila":
        return [{"source_id": "F", "loja": "L", "pedido": "P", "data_pedido": "2026-01-10",
                 "atrasado": False, "separado_em": st.session_state.separado}]
    if nome == "expedicao_itens" and "p_valores" not in args:
        return {"itens": {"a": {"sku": "A", "qtd": 3}}, "salvos": {"a": 3},
                "revisao": "v1", "mudou": False}
    raise AssertionError("Uma edição pendente não pode avançar a etapa")


ctx = SimpleNamespace(can=lambda p: p == "shipping.manage")
servico = SimpleNamespace(auth=SimpleNamespace(rpc=rpc, require=lambda p: ctx))
with patch("web.pages._validar_contexto"), patch("web.expedicao.page_header"):
    expedicao(servico, ctx)
""")
    app.session_state.separado = separado
    app.run()
    assert not app.exception
    app.checkbox[0].check().run()
    return app


def test_correcao_pendente_impede_separacao():
    """A edição e o clique saem juntos, sem um rerun intermediário."""
    tela = _tela(False)
    assert tela.button[-1].label == "Marcar como separado"
    tela.number_input[1].set_value(2)
    tela.button[-1].click().run()
    assert not tela.exception
    assert "alterações pendentes" in tela.warning[0].value
    assert [b.label for b in tela.button] == ["Salvar quantidades"]


def test_correcao_pendente_impede_despacho():
    """O mesmo bloqueio se aplica depois de registrar a separação."""
    tela = _tela(True)
    tela.selectbox[0].select("Correios").run()
    assert tela.button[-1].label == "Confirmar despacho"
    assert not tela.button[-1].disabled
    tela.number_input[1].set_value(1)
    tela.button[-1].click().run()
    assert not tela.exception
    assert "alterações pendentes" in tela.warning[0].value
    assert not tela.selectbox
