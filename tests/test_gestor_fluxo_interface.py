"""Fluxo do gestor na interface real: Visão Geral → alerta → produto → previsão → sugestão.

Usa o serviço fictício do projeto (sem Supabase, ERP ou segredos). A lista de produtos
só pode ser consultada depois do pedido explícito do gestor.
"""
from tests.test_web_interface import ServicoFicticio, abrir

TODAS = ("dashboard.view", "inventory.view", "replenishment.view")


class Servico(ServicoFicticio):
    """Acrescenta as regras de ciclo exigidas pela página de reposição."""

    def replenishment_rules(self, referencia):
        self.regras_consultas = getattr(self, "regras_consultas", []) + [referencia]
        return {"configuration": {"cycle_primary": 30, "cycle_alternative": 60, "reference_boxes": 100},
                "rules": []}


def abrir_com(monkeypatch, permissoes=TODAS, servico=None):
    return abrir(monkeypatch, servico=servico or Servico(permissoes))


def _textos(app):
    partes = [x.value for x in app.markdown] + [x.value for x in app.caption] + [x.value for x in app.subheader]
    partes += [x.value for x in app.warning] + [x.value for x in app.error] + [x.value for x in app.info]
    return "\n".join(str(p) for p in partes)


def test_abrir_a_visao_geral_nao_carrega_produtos(monkeypatch):
    app, (servico,) = abrir_com(monkeypatch)
    assert not app.exception
    assert "dashboard.view" not in servico.consultas          # nada de load_inventory ao abrir
    assert any(b.key == "gestor_carregar" for b in app.button)


def test_fluxo_alerta_ate_previsao_e_sugestao(monkeypatch):
    app, (servico,) = abrir_com(monkeypatch)
    app.button(key="gestor_carregar").click().run()
    assert not app.exception and "dashboard.view" in servico.consultas
    textos = _textos(app)
    assert "Prioridades de hoje" in textos and "LEITURA DO ESTOQUE" in textos
    assert "Produtos por indicador" in textos
    # cada alerta explica motivo e ação, e traz o período analisado
    assert "Próxima ação:" in textos and "Período analisado:" in textos
    primeiro = next(b for b in app.button if b.key == "visao_abrir_0")
    assert primeiro.label == "Ver recomendação e previsão"
    primeiro.click().run()
    assert not app.exception
    assert app.radio(key="_pagina").value == "Reposição Inteligente"
    codigo = app.selectbox(key="reposicao_produto").value        # o produto do alerta chegou selecionado
    assert codigo
    textos = _textos(app)
    assert "Previsão de demanda até a chegada" in textos or "Previsão indisponível" in textos
    assert "Como calculamos a reposição deste produto" in textos


def test_lista_do_indicador_tem_o_mesmo_tamanho_do_numero(monkeypatch):
    app, _ = abrir_com(monkeypatch)
    app.button(key="gestor_carregar").click().run()
    rotulos = list(app.radio(key="gestor_indicador").options)
    assert len(rotulos) == 6 and all(r.endswith(")") for r in rotulos)
    for rotulo in rotulos:
        app.radio(key="gestor_indicador").set_value(rotulo).run()
        assert not app.exception


def test_sem_permissao_de_reposicao_nao_mostra_quantidade_nem_vai_para_reposicao(monkeypatch):
    app, _ = abrir_com(monkeypatch, ("dashboard.view", "inventory.view"))
    app.button(key="gestor_carregar").click().run()
    assert not app.exception
    assert "Avaliar pedido de" not in _textos(app)
    botoes = [b for b in app.button if b.key and b.key.startswith("visao_abrir_")]
    assert botoes and all(b.label == "Ver produto" for b in botoes)
    botoes[0].click().run()
    assert app.radio(key="_pagina").value == "Estoque"
    assert app.selectbox(key="estoque_produto").value


def test_so_dashboard_nao_oferece_lista_de_produtos(monkeypatch):
    app, (servico,) = abrir_com(monkeypatch, ("dashboard.view",))
    assert not any(b.key == "gestor_carregar" for b in app.button)
    assert "dashboard.view" not in servico.consultas


def test_saldo_antigo_e_historico_atrasado_aparecem_como_aviso(monkeypatch):
    servico = Servico(TODAS)
    servico.dados["metadata"].update(snapshot_date="2026-11-20", period_end="2026-11-15")
    app, _ = abrir_com(monkeypatch, servico=servico)
    app.button(key="gestor_carregar").click().run()
    assert not app.exception
    textos = _textos(app)
    assert "Vendas terminam" in textos and "Saldo de 20/11/2026" in textos
    selos = [str(m.value) for m in app.markdown if "-badge[" in str(m.value)]
    assert ":yellow-badge[Dados desatualizados]" in selos       # saldo velho
    assert ":red-badge[Estoque zero]" in selos                  # zero é um selo diferente do anterior


def test_mudanca_de_identidade_descarta_a_lista_em_cache(monkeypatch):
    """Outro usuário na mesma sessão do navegador não pode herdar produtos já carregados."""
    app, (servico,) = abrir_com(monkeypatch)
    app.button(key="gestor_carregar").click().run()
    assert "Prioridades de hoje" in _textos(app)
    servico.usuario = "00000000-0000-0000-0000-0000000000ff"
    app.run()
    assert not app.exception
    assert "Prioridades de hoje" not in _textos(app)
    assert any(b.key == "gestor_carregar" for b in app.button)


def test_lista_nao_expoe_custos(monkeypatch):
    app, _ = abrir_com(monkeypatch, ("dashboard.view", "inventory.view", "replenishment.view"))
    app.button(key="gestor_carregar").click().run()
    assert "custo" not in _textos(app).lower() and "capital" not in _textos(app).lower()
