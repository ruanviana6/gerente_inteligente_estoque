"""O clique deve renovar a consulta mesmo com a atualização periódica ligada."""
from types import SimpleNamespace

import pytest
from streamlit.testing.v1 import AppTest


@pytest.mark.parametrize("fila", [True, False])
def test_atualizar_agora(monkeypatch, fila):
    """Conta leituras sem usar rede, credenciais ou dados da empresa."""
    from web import estoque_direto, fila_nativa, integration_page

    chamadas = []
    monkeypatch.setattr(integration_page, "_secrets", dict)
    monkeypatch.setattr(fila_nativa, "validated_scope", lambda *_: ("org", "fonte", "L"))

    def pedidos(*args):
        chamadas.append("pedidos")
        return "L", []

    def catalogo(*args, **kwargs):
        chamadas.append("estoque")
        return SimpleNamespace(produtos=[], loja_solicitada="L")

    estados = [{"id": "1", "nome": "Em separação"}, {"id": "2", "nome": "Concretizada"}]
    monkeypatch.setattr(fila_nativa, "consultar", pedidos)
    monkeypatch.setattr(estoque_direto, "consultar_conta", lambda *a, **kw: SimpleNamespace(situacoes=estados))
    monkeypatch.setattr(estoque_direto, "consultar_catalogo_completo", catalogo)
    monkeypatch.setattr(estoque_direto, "consultar_vendas_integrais", lambda *a, **kw: SimpleNamespace(documentos=[]))
    monkeypatch.setattr(estoque_direto, "validar_conta", lambda *a: None)
    for modulo in (estoque_direto, fila_nativa):
        monkeypatch.setattr(modulo, "access_stamp", lambda *a: 1)
    app = AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from web import estoque_direto, fila_nativa
ctx = SimpleNamespace(profile=SimpleNamespace(role="Master", organization_id="org"), can=lambda p: True)
servico = SimpleNamespace(auth=SimpleNamespace(require=lambda p: ctx, generation=1))
if st.session_state.fila:
    fila_nativa.painel(servico, ctx)
else:
    estoque_direto.painel_estoque(servico, ctx, "L")
""")
    app.session_state.fila = fila
    app.run()
    if fila:
        assert app.button[0].disabled and not chamadas
        app.checkbox[0].check().run()
    else:
        assert not app.button[0].disabled and not chamadas
    assert app.button[0].label == "Atualizar agora"
    app.button[0].click().run()
    assert len(chamadas) == 1
    app.toggle[0].set_value(True).run()
    assert len(chamadas) == 1
    app.button[0].click().run()
    assert len(chamadas) == 2 and not app.exception
