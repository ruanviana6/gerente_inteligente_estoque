"""Quadro geral de reposição na interface real e gravação das regras em lote (serviço fictício)."""
import pandas as pd
import pytest

from reposicao.regras_lote import Alteracao
from tests.test_gestor_fluxo_interface import abrir_com
from web.errors import AppError, AuthorizationError
from web.quadro_geral_ui import apresentar, salvar_alteracoes

PERMISSOES = ("dashboard.view", "inventory.view", "replenishment.view", "parameters.edit")


def _textos(app):
    partes = [x.value for x in app.markdown] + [x.value for x in app.caption] + [x.value for x in app.subheader]
    partes += [x.value for x in app.warning] + [x.value for x in app.info] + [x.label for x in app.expander]
    return "\n".join(str(p) for p in partes)


def _abrir_reposicao(monkeypatch, permissoes=PERMISSOES):
    app, (servico,) = abrir_com(monkeypatch, permissoes)
    app.radio(key="_pagina").set_value("Reposição Inteligente").run()
    app.radio(key="reposicao_area").set_value("Planejamento").run()
    return app, servico


def test_quadro_aparece_sem_selecionar_produto(monkeypatch):
    app, _ = _abrir_reposicao(monkeypatch)
    assert not app.exception
    textos = _textos(app)
    assert "O que pedir" in textos
    assert "Produtos a repor" in "\n".join(str(m.label) for m in app.metric)
    assert "Por que cada item entrou" in textos or "Nenhum produto precisa de reposição" in textos
    assert any("Completar prazo e unidades por caixa" in str(e.label) for e in app.expander)


def test_quadro_ja_mostra_os_itens_sem_nenhuma_confirmacao_e_marca_a_incerteza(monkeypatch):
    app, _ = _abrir_reposicao(monkeypatch)
    assert "ficaram de fora: histórico curto" in _textos(app)
    assert [m.value for m in app.metric if m.label == "Produtos a repor"] == ["0"]


def test_com_aceite_o_quadro_lista_produtos_quantidades_e_motivos_sem_selecionar(monkeypatch):
    app, servico = _abrir_reposicao(monkeypatch)
    assert not app.exception
    assert app.radio(key="_pagina").value == "Reposição Inteligente"
    assert app.radio(key="reposicao_area").value == "Planejamento"
    assert servico.context().can("replenishment.view")
    assert "replenishment.view" in servico.consultas
    assert not servico.dados["panel"].empty
    assert "snapshot_date" in servico.dados["metadata"]
    assert not any("A data do estoque não está disponível" in str(x.value) for x in app.warning)
    assert getattr(servico, "regras_consultas", [])
    assert any("Ciclo de reposição" in str(x.label) for x in app.radio), [x.label for x in app.radio]
    assert any("Quando solicitar" in str(x.label) for x in app.selectbox), [x.label for x in app.selectbox]
    app.checkbox(key="reposicao_aceitar_incerteza").check().run()
    assert not app.exception
    itens = int(next(m.value for m in app.metric if m.label == "Produtos a repor"))
    unidades = int(next(m.value for m in app.metric if m.label == "Unidades"))
    assert itens > 0 and unidades > 0
    quadros = [d.value for d in app.dataframe if {"quantidade", "motivo", "urgencia"} <= set(d.value.columns)]
    assert len(quadros) == 1 and len(quadros[0]) == itens
    assert quadros[0]["motivo"].str.contains("Estimativa incerta").any()
    legendas = "\n".join(str(c.value) for e in app.expander for c in e.caption)
    assert "Necessidade líquida:" in legendas and "Conciliação:" in legendas
    assert "ficaram de fora: histórico curto" not in _textos(app)   # aviso some após o aceite


def test_editor_de_regras_so_com_permissao_de_parametros(monkeypatch):
    app, _ = _abrir_reposicao(monkeypatch)
    assert any("Completar prazo e unidades por caixa" in str(e.label) for e in app.expander) or \
        "Nenhum produto precisa" in _textos(app)
    app2, _ = _abrir_reposicao(monkeypatch, ("dashboard.view", "inventory.view", "replenishment.view"))
    assert not app2.exception
    assert not any("Completar prazo e unidades por caixa" in str(e.label) for e in app2.expander)


def test_apresentacao_nao_inventa_numeros():
    q = pd.DataFrame([{"urgencia": "Pedir no prazo", "codigo": "A", "nome": "Produto A", "estoque": 30,
                       "cobertura_dias": float("nan"), "prazo_entrega_dias": 5, "demanda_prazo": float("nan"),
                       "quantidade": 40, "caixas": float("nan"), "solicitar_ate": None, "chegada": "2026-12-06",
                       "motivo": "x"}])
    t = apresentar(q).iloc[0]
    assert t["caixas"] == "Cadastrar caixa" and t["cobertura_dias"] == "—" and t["demanda_prazo"] == "—"
    assert t["solicitar_ate"] == "—" and t["chegada"] == "06/12/2026"
    assert t["unidades_por_caixa"] == "Cadastrar" and t["metodo"] == "Média de 30 dias × prazo"


class Gravador:
    """Serviço fictício que registra o que seria salvo; nada vai a banco ou ERP."""

    def __init__(self, falha_em=None):
        self.chamadas, self.falha_em = [], falha_em

    def load_inventory(self, modulo):
        assert modulo == "parameters.edit"
        produtos = pd.DataFrame({"codigo": ["A", "B"], "estoque_seguranca": [7, 3], "cobertura_alvo_dias": [45, 30]})
        return {"products": produtos, "_access_context": {}}

    def update_parameters(self, codigo, valores):
        if codigo == self.falha_em:
            raise AppError("Valor recusado pelo banco.")
        self.chamadas.append(("parametros", codigo, valores))

    def save_replenishment_packaging(self, *args):
        self.chamadas.append(("embalagem", *args))


def test_gravar_prazo_preserva_seguranca_e_alvo_e_caixa_preserva_lote():
    from datetime import date
    g = Gravador()
    regras = {"rules": [{"sku": "A", "units_per_box": 6, "minimum_lot": 24, "production_multiple": 12,
                         "maximum_units": 960, "note": "lote da fábrica"}], "revisions": {"A": "rev-3"}}
    mudancas = [Alteracao("A", prazo_dias=9, unidades_por_caixa=8), Alteracao("B", unidades_por_caixa=20)]
    feitos, falhas = salvar_alteracoes(g, lambda *a: None, mudancas, regras, date(2026, 12, 8))
    assert (feitos, falhas) == (2, [])
    assert g.chamadas[0] == ("parametros", "A", {"prazo_entrega_dias": 9, "estoque_seguranca": 7, "cobertura_alvo_dias": 45})
    assert g.chamadas[1] == ("embalagem", "A", date(2026, 12, 8), 8, 24, 12, 960, "lote da fábrica", "rev-3")
    assert g.chamadas[2] == ("embalagem", "B", date(2026, 12, 8), 20, 0, 1, None, "", None)   # sem regra anterior


def test_falha_de_um_produto_nao_interrompe_os_outros():
    from datetime import date
    g = Gravador(falha_em="A")
    feitos, falhas = salvar_alteracoes(g, lambda *a: None, [Alteracao("A", prazo_dias=3), Alteracao("B", prazo_dias=4)],
                                       {"rules": []}, date(2026, 12, 8))
    assert feitos == 1 and len(falhas) == 1 and falhas[0].startswith("A:")
    assert [c[1] for c in g.chamadas] == ["B"]


def test_perda_de_autorizacao_interrompe_a_gravacao():
    from datetime import date

    def negar(*_):
        raise AuthorizationError("Sessão mudou.")
    g = Gravador()
    with pytest.raises(AuthorizationError):
        salvar_alteracoes(g, negar, [Alteracao("A", prazo_dias=3)], {"rules": []}, date(2026, 12, 8))
    assert g.chamadas == []
