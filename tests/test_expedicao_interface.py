"""Fluxo de expedição com pedido fictício e transporte local da sessão."""
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from web.auth import AccessContext


class FilaTeste:
    def __init__(self):
        self.contexto = AccessContext(SimpleNamespace(user_id="operador", organization_id="org",
            role="Operador", active=True), frozenset({"shipping.manage"}))
        self.acoes = []
        self.separado = False
        self.despachado = False
        self.obs = None
        self.salvos = {}
        self.revisao = "r0"

    def require(self, permissao):
        assert self.contexto.can(permissao)
        return self.contexto

    def rpc(self, nome, args, permissao):
        self.require(permissao)
        if nome == "expedicao_fila":
            return [] if self.despachado else [dict(source_id="fonte", loja="loja", pedido="001",
                separado_em=self.separado, data_pedido="2026-11-01", atrasado=True, observacao=self.obs)]
        if nome == "expedicao_itens":
            if "p_valores" in args:
                assert args["p_revisao"] == self.revisao
                self.salvos = args["p_valores"]
                self.revisao = "r1"
                return {"salvo": True}
            return {"itens": {"001": {"sku": "A", "qtd": 2}}, "salvos": self.salvos,
                    "revisao": self.revisao, "mudou": False}
        self.acoes.append((nome, args))
        if nome == "expedicao_justificar":
            self.obs = args["p_observacao"]
        elif args["p_acao"] == "separar":
            self.separado = True
        elif args["p_acao"] == "despachar":
            self.despachado = True
        return True


def test_retira_somente_apos_separar_justificar_e_identificar():
    fila = FilaTeste()
    app = AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from web.expedicao import expedicao
f = st.session_state["fila"]
expedicao(SimpleNamespace(auth=f), f.contexto)
""")
    app.session_state["fila"] = fila
    app.run()
    assert not app.exception
    app.radio[0].set_value("Em atraso").run()
    app.text_area[0].set_value("Cliente reagendou").run()
    app.button(key="exp_fonte_loja_001_salvar_obs").click().run()
    assert fila.obs == "Cliente reagendou"
    app.checkbox(key="exp_fonte_loja_001_abrir").check().run()
    assert not any(b.label == "Marcar como separado" for b in app.button)
    app.number_input(key="exp_fonte_loja_001_r0_001").set_value(2)
    app.button(key="salvar_exp_fonte_loja_001_r0").click().run()
    assert fila.salvos == {"001": 2}
    app.button(key="exp_fonte_loja_001r1").click().run()
    assert fila.separado
    app.selectbox[0].set_value("Retirada").run()
    assert app.button(key="exp_fonte_loja_001_confirmar_r1").disabled
    app.text_input[0].set_value("Pessoa fictícia").run()
    app.button(key="exp_fonte_loja_001_confirmar_r1").click().run()
    assert fila.despachado and not app.exception
    assert fila.acoes[-1][1]["p_detalhe"] == "Pessoa fictícia"
