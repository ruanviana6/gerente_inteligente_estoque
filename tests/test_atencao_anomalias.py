"""Testes da Central de Atenção priorizada e do Detector de Anomalias na Visão Geral."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from analytics.atencao_anomalias import (
    detectar_anomalias_operacionais,
    montar_central_atencao,
)
from web.auth import AccessContext


def _vendas_cenario() -> list[dict]:
    """Cria cenário determinístico (ref. 2026-12-30) com pico, queda, censura e pedido atípico."""
    linhas: list[dict] = []
    # SKU-PICO: 15 un. nos 21d anteriores (média 5/sem) -> 20 un. nos últimos 7d (+300%)
    for dia in ("2026-12-05", "2026-12-12", "2026-12-19"):
        linhas.append({
            "document_id": f"p-{dia}", "document_code": f"100{dia[-2:]}",
            "sku": "SKU-PICO", "product_name": "Perfume Pico",
            "status": "completed", "quantity": 5, "returned_quantity": 0, "sale_date": dia,
        })
    linhas.append({
        "document_id": "p-recente", "document_code": "21500",
        "sku": "SKU-PICO", "product_name": "Perfume Pico",
        "status": "completed", "quantity": 20, "returned_quantity": 0, "sale_date": "2026-12-28",
    })

    # SKU-QUEDA: 45 un. nos 21d anteriores (média 15/sem) -> 2 un. nos últimos 7d, COM estoque=80
    for dia in ("2026-12-06", "2026-12-13", "2026-12-20"):
        linhas.append({
            "document_id": f"q-{dia}", "document_code": f"200{dia[-2:]}",
            "sku": "SKU-QUEDA", "product_name": "Perfume Queda",
            "status": "completed", "quantity": 15, "returned_quantity": 0, "sale_date": dia,
        })
    linhas.append({
        "document_id": "q-recente", "document_code": "21501",
        "sku": "SKU-QUEDA", "product_name": "Perfume Queda",
        "status": "completed", "quantity": 2, "returned_quantity": 0, "sale_date": "2026-12-29",
    })

    # SKU-CENS: vendeu 72 un. nos 21d anteriores, 0 nos últimos 7d, ESTOQUE=0 -> Classe A zerada + censurada
    for dia in ("2026-12-07", "2026-12-14", "2026-12-21"):
        linhas.append({
            "document_id": f"c-{dia}", "document_code": f"300{dia[-2:]}",
            "sku": "SKU-CENS", "product_name": "Perfume Zerado",
            "status": "completed", "quantity": 24, "returned_quantity": 0, "sale_date": dia,
        })
    linhas.append({
        "document_id": "c-sep", "document_code": "21502",
        "sku": "SKU-CENS", "product_name": "Perfume Zerado",
        "status": "separating", "quantity": 4, "returned_quantity": 0, "sale_date": "2026-12-27",
    })

    # Pedido atípico: 90 un. em um único pedido nos últimos 7d (muito acima da mediana ~15)
    linhas.append({
        "document_id": "atip-1", "document_code": "21599",
        "sku": "SKU-NORMAL", "product_name": "Perfume Atacado",
        "status": "completed", "quantity": 90, "returned_quantity": 0, "sale_date": "2026-12-29",
    })
    return linhas


def _catalogo_cenario() -> list[dict]:
    return [
        {"Produto (ID)": "1", "Código interno": "SKU-PICO", "Produto": "Perfume Pico", "Categoria": "Perfumes", "Saldo na fotografia (não atual)": 5.0},
        {"Produto (ID)": "2", "Código interno": "SKU-QUEDA", "Produto": "Perfume Queda", "Categoria": "Perfumes", "Saldo na fotografia (não atual)": 80.0},
        {"Produto (ID)": "3", "Código interno": "SKU-CENS", "Produto": "Perfume Zerado", "Categoria": "Perfumes", "Saldo na fotografia (não atual)": 0.0},
        {"Produto (ID)": "4", "Código interno": "SKU-NORMAL", "Produto": "Perfume Atacado", "Categoria": "Perfumes", "Saldo na fotografia (não atual)": 300.0},
    ]


def test_detector_anomalias_separa_pico_queda_com_estoque_censura_e_pedido_atipico():
    """Queda em item zerado vira demanda censurada e não queda de interesse."""
    res = detectar_anomalias_operacionais(_vendas_cenario(), _catalogo_cenario(), hoje=date(2026, 12, 30))
    assert [p["SKU"] for p in res["picos"]] == ["SKU-PICO"]
    assert [q["SKU"] for q in res["quedas"]] == ["SKU-QUEDA"]
    assert [c["SKU"] for c in res["demanda_censurada"]] == ["SKU-CENS"]
    assert "4 un. em separação" in res["demanda_censurada"][0]["Diagnóstico"]
    assert any(p["Pedido"] == "#21599" for p in res["pedidos_atipicos"])


def test_montar_central_atencao_prioriza_ate_4_cards_acionaveis():
    """Central de Atenção destaca Classe A em risco, expedição crítica, anomalias e demanda censurada."""
    fila_exp = [
        {"pedido": "1", "data_pedido": "2026-12-18", "separado_em": None},
        {"pedido": "2", "data_pedido": "2026-12-29", "separado_em": None},
    ]
    central = montar_central_atencao(_vendas_cenario(), _catalogo_cenario(), fila_exp, hoje=date(2026, 12, 30))
    cards = central["cards"]
    assert 1 <= len(cards) <= 4
    ids = [c["id"] for c in cards]
    assert "classe_a_risco" in ids
    assert "expedicao_aging" in ids
    assert "anomalias_vendas" in ids


def test_visao_geral_renderiza_central_de_atencao_e_anomalias_sem_csv(monkeypatch):
    """Visão Geral exibe Central de Atenção e Detector de Anomalias ao vivo sobre o Supabase."""
    import web.commercial_page as comm_mod
    import web.dashboard_page as dash_mod

    ctx = AccessContext(
        SimpleNamespace(user_id="m1", organization_id="org1", role="Master", active=True),
        frozenset({
            "dashboard.view", "inventory.view", "trends.view",
            "commercial.view", "shipping.manage", "integrations.manage",
        }),
    )

    class AuthDash:
        generation = 1

        def require(self, perm):
            return ctx

        def rpc(self, nome, payload, perm):
            if nome == "expedicao_fila":
                return [{"pedido": "1", "data_pedido": "2026-12-18", "separado_em": None}]
            if nome == "inactive_products_list":
                return []
            if nome == "integration_sources":
                return []
            return []

    class ServicoDash:
        auth = AuthDash()

        def dashboard(self):
            return {"summary": None, "metadata": {}}

    monkeypatch.setattr(dash_mod, "_coletar_fontes_reais", lambda s, c: [("src-1", "416023")])
    monkeypatch.setattr(
        dash_mod,
        "consultar_catalogo_real",
        lambda auth, loja=None: {
            "store_id": "416023",
            "created_at": datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc),
            "total_stock": Decimal("385"),
            "rows": _catalogo_cenario(),
        },
    )
    monkeypatch.setattr(dash_mod, "painel_pedidos_abertos", lambda *a, **k: None)
    monkeypatch.setattr(dash_mod, "secao_atencao_hoje", lambda *a, **k: None)
    monkeypatch.setattr(
        comm_mod,
        "_carregar_dados_abc_supabase",
        lambda s, c: (_vendas_cenario(), 30, "Loja 416023", None, None),
    )

    app = AppTest.from_string("""
import streamlit as st
from web.dashboard_page import visao_geral
visao_geral(st.session_state["s"], st.session_state["c"])
""")
    app.session_state["s"] = ServicoDash()
    app.session_state["c"] = ctx
    app.run()
    assert not app.exception
    assert any("Central de atenção agora" in h.value for h in app.subheader)
    assert any("Produtos Classe A em risco de ruptura" in m.value for m in app.markdown)
    assert any("Pedidos parados na expedição" in m.value for m in app.markdown)

    # Clicar em ação de um card define _pagina_pendente sem erro de widget
    btn_exp = next(b for b in app.button if b.key == "central_acao_expedicao_aging")
    btn_exp.click().run()
    assert not app.exception
    assert app.session_state["_pagina_pendente"] == "Expedição"
