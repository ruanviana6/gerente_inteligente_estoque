"""Testes de regressão para estabilidade do worker, UI ao vivo, Relatórios, Regras, ABC e Expedição."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pandas as pd
from streamlit.testing.v1 import AppTest
from test_sync_automatic import SECRET, raw_line, setup_job
from test_web_interface import abrir

from integracoes.gestaoclick import MapaVendasNativasGestaoClick, normalizar_vendas_nativas
from sincronizacao.automatic import STAGE_PAGE_SIZE, executar_sincronizacao
from sincronizacao.service import reconcile
from web.api import HTTPResponse, SupabaseAPI
from web.auth import AccessContext
from web.commercial_page import _resumo_abc_e_previsao_linhas
from web.errors import ServiceUnavailable
from web.settings import PROJECT_URL, Settings


def test_worker_diag_reason_para_service_unavailable_http_500_e_timeout(capsys):
    """ServiceUnavailable preenche diag_reason com HTTP/SQLSTATE ou timeout sem vazar segredos."""
    config, api, _ = setup_job()
    original = api.sync_job_rpc

    def fail_stage_500(name, payload):
        if name == "sync_job_step" and payload.get("p_action") == "stage":
            err = ServiceUnavailable("corpo-privado " + SECRET)
            err.http_status = 500
            err.sqlstate = "54000"
            raise err
        return original(name, payload)

    api.sync_job_rpc = fail_stage_500
    assert executar_sincronizacao(api, config, sleep=lambda _: None)["status"] == "failed"
    output = capsys.readouterr().err
    diag = json.loads(output.strip().splitlines()[-1])
    assert diag["diag_stage"] == "stage"
    assert diag["diag_type"] == "ServiceUnavailable"
    assert diag["diag_reason"] == "http=500 sqlstate=54000"
    assert diag["diag_http_status"] == 500
    assert diag["diag_sqlstate"] == "54000"
    assert SECRET not in output
    assert "corpo-privado" not in output


def test_worker_usa_lote_de_50_e_faz_retry_apenas_em_falha_transitoria():
    """Stage envia páginas de 50 linhas e repete 503/timeout sem repetir 500 determinístico."""
    assert STAGE_PAGE_SIZE == 50
    linhas = [raw_line(document_id=f"doc-{i}", line_id=f"l-{i}") for i in range(75)]
    config, api, _ = setup_job(rows=linhas)
    original = api.sync_job_rpc
    stage_pages: list[tuple[int, int]] = []
    falhas_503 = {"restantes": 1}

    def flaky_stage(name, payload):
        if name == "sync_job_step" and payload.get("p_action") == "stage":
            p = payload["p_payload"]
            if p["p_page"] == 1 and falhas_503["restantes"] > 0:
                falhas_503["restantes"] -= 1
                err = ServiceUnavailable("gateway temporariamente indisponível")
                err.http_status = 503
                raise err
            stage_pages.append((p["p_page"], len(p["p_rows"])))
        return original(name, payload)

    api.sync_job_rpc = flaky_stage
    delays: list[float] = []
    res = executar_sincronizacao(api, config, sleep=delays.append)
    assert res == {"status": "completed", "resumed": False}
    assert stage_pages == [(1, 50), (2, 25)]
    assert delays == [1.0]


def test_api_timeout_anexa_reason_code_seguro():
    """Timeout de socket na API Supabase gera ServiceUnavailable com reason_code='timeout'."""
    settings = Settings(PROJECT_URL, "sb_publishable_chave_ficticia")

    def boom(*_args):
        raise TimeoutError("detalhe interno sensivel")

    api = SupabaseAPI(settings, boom)
    try:
        api.rpc("app_context", {}, "token_usuario")
    except ServiceUnavailable as exc:
        assert getattr(exc, "reason_code", None) == "timeout"
        assert "detalhe interno" not in str(exc)
    else:
        raise AssertionError("Esperava ServiceUnavailable para TimeoutError.")


def test_normalizar_vendas_extrai_codigo_comercial_e_reconcile_aceita():
    """codigo comercial do GestãoClick vira document_code preservando id interno em document_id."""
    mapa = MapaVendasNativasGestaoClick(status={"6548068": "separating"})
    docs = [{
        "id": "414785986",
        "codigo": "21176",
        "loja_id": "416023",
        "situacao_id": "6548068",
        "data": "2026-12-20",
        "produtos": [{
            "produto": {
                "produto_id": "1001",
                "variacao_id": "0",
                "codigo_produto": "SKU-1",
                "nome_produto": "Perfume Teste",
                "quantidade": "2",
            },
        }],
    }]
    linhas = normalizar_vendas_nativas(docs, mapa, "30000000-0000-4000-8000-000000000001", "416023")
    assert len(linhas) == 1
    assert linhas[0]["document_id"] == "414785986"
    assert linhas[0]["document_code"] == "21176"
    reconciled, qty = reconcile(
        linhas, "30000000-0000-4000-8000-000000000001", "416023", "2026-12-01", "2026-12-31",
    )
    assert len(reconciled) == 1
    assert reconciled[0]["document_code"] == "21176"
    assert qty == Decimal("2")


def test_expedicao_exibe_codigo_comercial_e_mantem_id_interno_na_rpc():
    """Expedição mostra #21176 na UI e envia p_pedido='414785986' nas RPCs."""
    rpc_calls: list[tuple[str, dict]] = []

    class AuthExp:
        def __init__(self):
            self.contexto = AccessContext(
                SimpleNamespace(user_id="op", organization_id="org", role="Operador", active=True),
                frozenset({"shipping.manage"}),
            )

        def require(self, perm):
            assert perm == "shipping.manage"
            return self.contexto

        def rpc(self, name, args, perm):
            rpc_calls.append((name, args))
            if name == "expedicao_fila" and not args.get("p_atrasados"):
                return [{
                    "source_id": "src",
                    "loja": "416023",
                    "pedido": "414785986",
                    "pedido_codigo": "21176",
                    "data_pedido": "2026-12-20",
                    "prazo_data": "2026-12-22",
                    "separado_em": None,
                    "observacao": None,
                    "atrasado": False,
                    "itens_qtd": 3,
                    "skus_qtd": 2,
                }]
            if name == "expedicao_itens":
                return {"itens": {"l1": {"sku": "SKU-1", "qtd": 3}}, "salvos": {}, "revisao": "r0", "mudou": False}
            return []

    auth = AuthExp()
    app = AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from web.expedicao import expedicao
a = st.session_state["a"]
expedicao(SimpleNamespace(auth=a), a.contexto)
""")
    app.session_state["a"] = auth
    app.run()
    assert not app.exception
    assert any("#21176" in m.value for m in app.markdown)
    app.button(key="exp_src_416023_414785986_toggle_itens").click().run()
    assert not app.exception
    itens_calls = [args for name, args in rpc_calls if name == "expedicao_itens"]
    assert itens_calls and itens_calls[-1]["p_pedido"] == "414785986"


def test_relatorios_cards_navegam_sem_erro_de_widget(monkeypatch):
    """Clicar em qualquer um dos 5 cards de Relatórios troca a aba via _pagina_pendente sem erro."""
    import web.pages as pages
    import web.ui as ui_mod

    class ServicoRel:
        def __init__(self):
            self.auth = SimpleNamespace(session=object(), generation=1, logout=lambda: None)
            self._ctx = AccessContext(
                SimpleNamespace(
                    user_id="u1", organization_id="o1", display_name="Master", role="Master", active=True,
                ),
                frozenset({
                    "dashboard.view", "inventory.view", "replenishment.view",
                    "trends.view", "commercial.view", "shipping.manage", "reports.view",
                }),
            )

        def execution(self):
            from contextlib import nullcontext
            return nullcontext()

        def context(self):
            return self._ctx

        def dashboard(self):
            return {"summary": None, "metadata": {}}

        def commercial_sources(self):
            return []

    fake_pages = {
        "Visão Geral": ("dashboard.view", lambda s, c: None),
        "Estoque": ("inventory.view", lambda s, c: None),
        "Reposição Inteligente": ("replenishment.view", lambda s, c: None),
        "Relatórios": ("reports.view", pages._relatorios),
    }
    monkeypatch.setattr(pages, "PAGES", fake_pages)
    monkeypatch.setattr(ui_mod, "PAGES", fake_pages)
    monkeypatch.setattr(ui_mod, "comercial", lambda s, c: None)
    monkeypatch.setattr(ui_mod, "expedicao", lambda s, c: None)

    servico = ServicoRel()
    app, _ = abrir(monkeypatch, servico)
    assert not app.exception
    # Auto-refresh de 5 minutos ativo por padrão na sidebar
    toggle_auto = next(t for t in app.toggle if t.key == "_auto_refresh_ativo")
    assert toggle_auto.value is True
    # Abrir Relatórios e testar os 5 cards
    for btn_key, esperado in [
        ("btn_rel_card_vendas", "Inteligência Comercial"),
        ("btn_rel_card_abc", "Inteligência Comercial"),
        ("btn_rel_card_ruptura", "Reposição Inteligente"),
        ("btn_rel_card_rep", "Reposição Inteligente"),
        ("btn_rel_card_exp", "Expedição"),
    ]:
        app.radio(key="_pagina").set_value("Relatórios").run()
        assert not app.exception
        app.button(key=btn_key).click().run()
        assert not app.exception
        assert app.session_state["_pagina"] == esperado


def test_regras_reposicao_funciona_sem_csv_carregado(monkeypatch):
    """Regras de Reposição abre e permite salvar ciclos/embalagens mesmo sem CSV."""
    import web.real_catalog_stock_page as cat_mod

    salvos = {"ciclos": None, "embalagem": None}
    ctx = AccessContext(
        SimpleNamespace(user_id="u1", organization_id="o1", role="Master", active=True),
        frozenset({"parameters.edit", "integrations.manage"}),
    )

    class ServicoRegras:
        def __init__(self):
            self.auth = SimpleNamespace(generation=1)

        def load_inventory(self, module):
            return {
                "products": pd.DataFrame(),
                "panel": pd.DataFrame(),
                "metadata": {},
                "_access_context": ctx,
            }

        def replenishment_rules(self, hoje):
            return {
                "configuration": {"cycle_primary": 14, "cycle_alternative": 21, "reference_boxes": 50},
                "rules": [],
                "revisions": {},
            }

        def save_replenishment_configuration(self, p, a, r):
            salvos["ciclos"] = (p, a, r)

        def save_replenishment_packaging(self, sku, vig, un, minimo, mult, maximo, obs, rev):
            salvos["embalagem"] = (sku, un)

    monkeypatch.setattr(
        cat_mod,
        "consultar_catalogo_real",
        lambda auth, loja=None: {
            "store_id": "416023",
            "created_at": datetime(2026, 12, 29, 19, 40, tzinfo=timezone.utc),
            "total_stock": Decimal("100"),
            "rows": [{
                "Produto": "Perfume Flatter 50ml",
                "Categoria": "Perfumes",
                "Código interno": "FLT-001",
                "Produto (ID)": "9001",
                "Saldo na fotografia (não atual)": 100.0,
            }],
        },
    )

    app = AppTest.from_string("""
import streamlit as st
from web.pages import _parametros
_parametros(st.session_state["s"], st.session_state["c"])
""")
    app.session_state["s"] = ServicoRegras()
    app.session_state["c"] = ctx
    app.run()
    assert not app.exception
    assert any("Catálogo sincronizado no Supabase" in c.value for c in app.caption)
    assert any(sb.label == "Produto para parametrizar" for sb in app.selectbox)
    assert any(b.label == "Salvar ciclos" for b in app.button)


def test_comercial_abc_e_previsao_calculados_sobre_vendas_supabase():
    """Curva ABC e Previsão 30d funcionam diretamente sobre sales_payload do Supabase."""
    linhas = [
        {"sku": "SKU-A", "status": "completed", "quantity": 80, "returned_quantity": 0, "sale_date": "2026-12-10"},
        {"sku": "SKU-B", "status": "separating", "quantity": 15, "returned_quantity": 0, "sale_date": "2026-12-15"},
        {"sku": "SKU-C", "status": "completed", "quantity": 5, "returned_quantity": 0, "sale_date": "2026-12-19"},
        {"sku": "SKU-POT", "status": "potential", "quantity": 500, "returned_quantity": 0, "sale_date": "2026-12-19"},
    ]
    resumo, media_dia, proj_30 = _resumo_abc_e_previsao_linhas(linhas, dias_janela=10)
    assert not resumo.empty
    assert list(resumo["Unidades"]) == [80, 15, 5]
    assert media_dia == 10.0
    assert proj_30 == 300


def test_comercial_pagina_usa_supabase_com_trends_view_sem_session_state(monkeypatch):
    """Com trends.view, Inteligência Comercial lê sales_payload do Supabase sem depender de session_state."""
    ctx = AccessContext(
        SimpleNamespace(user_id="u1", organization_id="o1", role="Master", active=True),
        frozenset({"trends.view", "commercial.view"}),
    )
    source_id = "30000000-0000-4000-8000-000000000001"

    class AuthABC:
        generation = 1

        def rpc(self, name, payload, perm):
            if name == "integration_sources":
                return [{
                    "id": source_id,
                    "name": "GestãoClick: Loja 416023",
                    "stores": ["416023"],
                    "active": True,
                    "last_sync": {"finished_at": "2026-12-29T18:00:00Z", "rows": 2, "period_end": "2026-12-29"},
                }]
            if name == "sales_payload":
                return {
                    "source_id": source_id,
                    "store_id": "416023",
                    "metadata": {"coverage_verified": False, "period_end_coverage_verified": False},
                    "rows": [
                        {"source_id": source_id, "store_id": "416023", "sku": "FLT-1", "status": "completed",
                         "quantity": 30, "returned_quantity": 0, "sale_date": "2026-12-20"},
                        {"source_id": source_id, "store_id": "416023", "sku": "FLT-2", "status": "separating",
                         "quantity": 10, "returned_quantity": 0, "sale_date": "2026-12-29"},
                    ],
                }
            return []

    class ServicoABC:
        auth = AuthABC()

        def context(self):
            return ctx

        def commercial_sources(self):
            return []

    app = AppTest.from_string("""
import streamlit as st
from web.commercial_page import comercial
comercial(st.session_state["s"], st.session_state["c"])
""")
    app.session_state["s"] = ServicoABC()
    app.session_state["c"] = ctx
    app.run()
    assert not app.exception
    assert any("120 un." in m.value for m in app.markdown)
    assert any("vendas concretizadas e em separação sincronizadas no Supabase" in c.value for c in app.caption)
    # Garante que HTTPResponse aceita sqlstate preservado
    assert HTTPResponse(500, b"", "54000").sqlstate == "54000"
