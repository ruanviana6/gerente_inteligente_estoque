"""Regressões da tela de expedição: alterações pendentes bloqueiam avanço."""

from streamlit.testing.v1 import AppTest


def _tela(separado):
    """Renderiza a interface atual com uma fila e itens inteiramente fictícios."""
    app = AppTest.from_string("""
from types import SimpleNamespace
import streamlit as st
from unittest.mock import patch
from web.expedicao import expedicao

def rpc(nome, args, permissao):
    assert permissao == "shipping.manage"
    if nome == "expedicao_fila":
        return [{"source_id": "F", "loja": "L", "pedido": "P", "data_pedido": "2026-01-10",
                 "atrasado": False, "separado_em": st.session_state.separado}]
    if nome == "expedicao_listar":
        return []
    if nome == "expedicao_itens" and "p_valores" not in args:
        return {"itens": {"a": {"sku": "A", "qtd": 3}}, "salvos": {"a": 3},
                "revisao": "v1", "mudou": False}
    raise AssertionError("Uma edição pendente não pode avançar a etapa")

ctx = SimpleNamespace(can=lambda p: p == "shipping.manage")
servico = SimpleNamespace(auth=SimpleNamespace(rpc=rpc, require=lambda p: ctx))
with patch("web.pages._validar_contexto"):
    expedicao(servico, ctx)
""")
    app.session_state.separado = separado
    app.run()
    assert not app.exception
    app.button(key="exp_F_L_P_toggle_itens").click().run()
    assert not app.exception
    return app


def test_correcao_pendente_impede_separacao():
    """Uma quantidade alterada não pode ser separada antes de salvar."""
    tela = _tela(False)
    assert any(b.label == "Marcar como separado" for b in tela.button)
    next(w for w in tela.number_input if w.label.startswith("SKU A")).set_value(2).run()
    assert not tela.exception
    assert any("alterações não salvas" in c.value.lower() for c in tela.caption)
    assert not any(b.label == "Marcar como separado" for b in tela.button)


def test_correcao_pendente_impede_despacho():
    """Uma quantidade alterada também bloqueia despacho após separação."""
    tela = _tela(True)
    tela.selectbox[0].set_value("Correios").run()
    next(w for w in tela.number_input if w.label.startswith("SKU A")).set_value(1).run()
    assert not tela.exception
    assert any("alterações não salvas" in c.value.lower() for c in tela.caption)
    assert not any(b.label == "Saiu / Despachar" for b in tela.button)
