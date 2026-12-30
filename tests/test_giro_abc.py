"""Testes puros e de interface para Curva ABC, giro, 3 saldos, demanda censurada e previsão 30d."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from analytics.giro_abc import (
    analisar_abc_giro_previsao,
    calcular_saldos_sku,
    formatar_cobertura_br,
    formatar_decimal_br,
    formatar_inteiro_br,
    formatar_percentual_br,
)
from web.auth import AccessContext


def test_formatacao_pt_br():
    assert formatar_inteiro_br(14307) == "14.307"
    assert formatar_inteiro_br(2799) == "2.799"
    assert formatar_inteiro_br(-0.0) == "0"
    assert formatar_decimal_br(621.23, 1) == "621,2"
    assert formatar_decimal_br(1234.5, 1) == "1.234,5"
    assert formatar_percentual_br(0.79, 0) == "79%"
    assert formatar_percentual_br(0.794, 1) == "79,4%"
    assert formatar_cobertura_br(0) == "Zerado"
    assert formatar_cobertura_br(None) == "Sem dado"
    assert formatar_cobertura_br(4.24) == "4,2 d"
    assert formatar_cobertura_br(18.6) == "19 d"


def test_calcular_saldos_sku_sem_baixa_dupla():
    # Loja 416023: 6548068 (separação) já reduz saldo_erp; 6548069 (andamento) não reduz.
    s_true = calcular_saldos_sku(100, 20, 35, separacao_ja_baixa_estoque=True)
    assert s_true["estoque_fisico"] == 120.0
    assert s_true["comprometido_confirmado"] == 20.0
    assert s_true["demanda_potencial"] == 35.0
    assert s_true["estoque_disponivel"] == 100.0
    assert s_true["disponivel_apos_potencial"] == 65.0

    # Caso futuro em que separação ainda não baixa o saldo retornado pelo ERP.
    s_false = calcular_saldos_sku(100, 20, 35, separacao_ja_baixa_estoque=False)
    assert s_false["estoque_fisico"] == 100.0
    assert s_false["estoque_disponivel"] == 80.0
    assert s_false["disponivel_apos_potencial"] == 45.0

    # Sem catálogo informado, não inventa saldos.
    s_none = calcular_saldos_sku(None, 20, 35)
    assert s_none["estoque_fisico"] is None
    assert s_none["estoque_disponivel"] is None
    assert s_none["disponivel_apos_potencial"] is None
    assert s_none["comprometido_confirmado"] == 20.0
    assert s_none["demanda_potencial"] == 35.0


def test_previsao_30d_eixo_cronologico_e_sem_d1_d10():
    linhas = [
        {"sku": "SKU-A", "product_id": "101", "status": "completed", "quantity": 300,
         "returned_quantity": 0, "sale_date": "2026-12-01"},
        {"sku": "SKU-B", "product_id": "102", "status": "separating", "quantity": 60,
         "returned_quantity": 0, "sale_date": "2026-12-30"},
        # potential (6548069) não pode entrar na demanda fechada nem na Curva ABC.
        {"sku": "SKU-POT", "product_id": "103", "status": "potential", "quantity": 500,
         "returned_quantity": 0, "sale_date": "2026-12-30"},
    ]
    analise = analisar_abc_giro_previsao(linhas, 30, data_referencia=date(2026, 12, 30))

    assert analise.total_vendido == 360.0
    assert analise.em_separacao_total == 60.0
    assert analise.em_andamento_total == 500.0
    assert analise.media_diaria == 12.0
    assert analise.previsao_30d == 360
    assert "SKU-POT" not in set(analise.skus["sku"])

    serie = analise.serie_previsao
    assert len(serie) == 30
    assert list(serie["dia_num"]) == list(range(1, 31))
    assert list(serie["data"]) == sorted(serie["data"])
    assert serie["data"].is_unique
    assert serie["data"].iloc[0] == date(2026, 12, 31)
    assert serie["data"].iloc[-1] == date(2027, 1, 29)
    assert serie["demanda_acumulada"].is_monotonic_increasing
    assert not any(str(v).startswith("D") for v in serie["data_br"])
    assert serie["demanda_acumulada"].iloc[-1] == 360


def test_curva_abc_demanda_censurada_e_risco_classe_a():
    linhas = [
        {"sku": "FLT-A1", "product_id": "1", "status": "completed", "quantity": 500,
         "returned_quantity": 0, "sale_date": "2026-12-20"},
        {"sku": "FLT-A2", "product_id": "2", "status": "separating", "quantity": 300,
         "returned_quantity": 0, "sale_date": "2026-12-29"},
        {"sku": "FLT-B1", "product_id": "3", "status": "completed", "quantity": 150,
         "returned_quantity": 0, "sale_date": "2026-12-25"},
        {"sku": "FLT-C1", "product_id": "4", "status": "completed", "quantity": 50,
         "returned_quantity": 0, "sale_date": "2026-12-28"},
        {"sku": "FLT-P1", "product_id": "5", "status": "potential", "quantity": 200,
         "returned_quantity": 0, "sale_date": "2026-12-29"},
    ]
    catalogo = [
        {"Produto (ID)": "1", "Código interno": "FLT-A1", "Produto": "Perfume Alfa",
         "Categoria": "Perfumes", "Saldo na fotografia (não atual)": 0.0},
        {"Produto (ID)": "2", "Código interno": "FLT-A2", "Produto": "Body Mist Beta",
         "Categoria": "Body Mist", "Saldo na fotografia (não atual)": 60.0},
        {"Produto (ID)": "3", "Código interno": "FLT-B1", "Produto": "Creme Gama",
         "Categoria": "Cremes", "Saldo na fotografia (não atual)": 200.0},
        {"Produto (ID)": "4", "Código interno": "FLT-C1", "Produto": "Sabonete Delta",
         "Categoria": "Banho", "Saldo na fotografia (não atual)": 300.0},
    ]
    analise = analisar_abc_giro_previsao(
        linhas,
        10,
        catalogo_rows=catalogo,
        data_referencia=date(2026, 12, 29),
        limite_cobertura_critica=14.0,
    )

    assert analise.possui_catalogo is True
    assert analise.estoque_disponivel_total == 560.0
    assert analise.estoque_fisico_total == 860.0  # 560 + 300 em separação
    assert analise.em_separacao_total == 300.0
    assert analise.em_andamento_total == 200.0
    assert analise.skus_demanda_censurada == 1
    assert analise.skus_classe_a_risco == 2

    skus = analise.skus.set_index("sku")
    assert skus.loc["FLT-A1", "classe"] == "A"
    assert bool(skus.loc["FLT-A1", "demanda_censurada"]) is True
    assert skus.loc["FLT-A1", "alerta"] == "Zerado · demanda censurada"
    assert skus.loc["FLT-A2", "classe"] == "A"
    assert bool(skus.loc["FLT-A2", "risco_ruptura"]) is True
    assert skus.loc["FLT-A2", "cobertura_dias"] == 2.0
    assert skus.loc["FLT-B1", "classe"] == "B"
    assert skus.loc["FLT-C1", "classe"] == "C"
    assert list(analise.resumo_abc["Participação"]) == ["80%", "15%", "5%"]

    # dias_ruptura_por_sku também sinaliza demanda censurada mesmo com saldo positivo atual.
    analise_rup = analisar_abc_giro_previsao(
        linhas,
        10,
        catalogo_rows=catalogo,
        dias_ruptura_por_sku={"FLT-B1": 3},
    )
    assert analise_rup.skus_demanda_censurada == 2
    assert bool(analise_rup.skus.set_index("sku").loc["FLT-B1", "demanda_censurada"]) is True


def test_comercial_master_exibe_abc_giro_censurada_e_filtros(monkeypatch):
    import web.real_catalog_stock_page as cat_mod

    ctx = AccessContext(
        SimpleNamespace(user_id="m1", organization_id="o1", role="Master", active=True),
        frozenset({"trends.view", "commercial.view", "integrations.manage", "inventory.view"}),
    )
    source_id = "30000000-0000-4000-8000-000000000001"

    class AuthMaster:
        generation = 1

        def rpc(self, name, payload, perm):
            if name == "integration_sources":
                return [{
                    "id": source_id,
                    "name": "GestãoClick: Loja 416023",
                    "stores": ["416023"],
                    "active": True,
                    "last_sync": {"finished_at": "2026-12-29T18:00:00Z", "rows": 4, "period_end": "2026-12-29"},
                }]
            if name == "sales_payload":
                return {
                    "source_id": source_id,
                    "store_id": "416023",
                    "metadata": {"coverage_verified": False, "period_end_coverage_verified": False},
                    "rows": [
                        {"source_id": source_id, "store_id": "416023", "product_id": "1", "sku": "FLT-A1",
                         "status": "completed", "quantity": 14307, "returned_quantity": 0, "sale_date": "2026-12-20"},
                        {"source_id": source_id, "store_id": "416023", "product_id": "2", "sku": "FLT-B1",
                         "status": "separating", "quantity": 2799, "returned_quantity": 0, "sale_date": "2026-12-29"},
                        {"source_id": source_id, "store_id": "416023", "product_id": "3", "sku": "FLT-C1",
                         "status": "completed", "quantity": 910, "returned_quantity": 0, "sale_date": "2026-12-28"},
                        {"source_id": source_id, "store_id": "416023", "product_id": "4", "sku": "FLT-P1",
                         "status": "potential", "quantity": 120, "returned_quantity": 0, "sale_date": "2026-12-29"},
                    ],
                }
            if name == "inactive_products_list":
                return []
            return []

    class ServicoMaster:
        auth = AuthMaster()

        def context(self):
            return ctx

        def commercial_sources(self):
            return []

    monkeypatch.setattr(
        cat_mod,
        "consultar_catalogo_real",
        lambda auth, loja=None: {
            "store_id": "416023",
            "created_at": datetime(2026, 12, 29, 20, 0, tzinfo=timezone.utc),
            "total_stock": Decimal("15000"),
            "rows": [
                {"Produto": "Perfume Líder", "Categoria": "Perfumes", "Código interno": "FLT-A1",
                 "Produto (ID)": "1", "Saldo na fotografia (não atual)": 0.0},
                {"Produto": "Colônia Média", "Categoria": "Perfumes", "Código interno": "FLT-B1",
                 "Produto (ID)": "2", "Saldo na fotografia (não atual)": 10000.0},
                {"Produto": "Aromatizador", "Categoria": "Casa", "Código interno": "FLT-C1",
                 "Produto (ID)": "3", "Saldo na fotografia (não atual)": 5000.0},
            ],
        },
    )

    app = AppTest.from_string("""
import streamlit as st
from web.commercial_page import comercial
comercial(st.session_state["s"], st.session_state["c"])
""")
    app.session_state["s"] = ServicoMaster()
    app.session_state["c"] = ctx
    app.run()

    assert not app.exception
    # Formatação pt-BR visível nos cards da Curva ABC.
    markdowns = [m.value for m in app.markdown]
    assert any("14.307 un." in txt for txt in markdowns)
    assert any("2.799 un." in txt for txt in markdowns)
    assert any("910 un." in txt for txt in markdowns)
    # Badges de demanda censurada e Classe A em risco.
    badges = [b.body for b in app.badge] if hasattr(app, "badge") else []
    if badges:
        assert any("Demanda censurada" in b for b in badges)
        assert any("Classe A com baixa cobertura" in b for b in badges)
    # Filtro e busca funcionam sem erro.
    radio_filtro = next(r for r in app.radio if r.key == "comercial_abc_filtro")
    assert radio_filtro.value == "Classe A em risco"
    radio_filtro.set_value("Todos").run()
    assert not app.exception
    assert len(app.dataframe[0].value) == 3
    next(t for t in app.text_input if t.key == "comercial_abc_busca").set_value("Colônia").run()
    assert not app.exception
    assert len(app.dataframe[0].value) == 1
    assert app.dataframe[0].value.iloc[0]["SKU"] == "FLT-B1"


def test_comercial_sem_integrations_manage_nao_consulta_catalogo(monkeypatch):
    import web.real_catalog_stock_page as cat_mod

    def proibido(*args, **kwargs):
        raise AssertionError("Não deve consultar catálogo sem integrations.manage.")

    monkeypatch.setattr(cat_mod, "consultar_catalogo_real", proibido)

    ctx = AccessContext(
        SimpleNamespace(user_id="u1", organization_id="o1", role="Operador", active=True),
        frozenset({"trends.view"}),
    )
    source_id = "30000000-0000-4000-8000-000000000001"

    from contextlib import nullcontext

    class AuthOp:
        generation = 1

        def operation(self):
            return nullcontext()

        def require(self, perm):
            return ctx

        def rpc(self, name, payload, perm):
            if name == "integration_sources":
                return [{
                    "id": source_id,
                    "name": "GestãoClick: Loja 416023",
                    "stores": ["416023"],
                    "active": True,
                    "last_sync": {"finished_at": "2026-12-29T18:00:00Z", "rows": 1, "period_end": "2026-12-29"},
                }]
            if name == "sales_payload":
                return {
                    "source_id": source_id,
                    "store_id": "416023",
                    "metadata": {"coverage_verified": False, "period_end_coverage_verified": False},
                    "rows": [
                        {"source_id": source_id, "store_id": "416023", "sku": "FLT-1", "status": "completed",
                         "quantity": 10, "returned_quantity": 0, "sale_date": "2026-12-29"},
                    ],
                }
            return []

    class ServicoOp:
        auth = AuthOp()

        def context(self):
            return ctx

        def commercial_sources(self):
            return []

    app = AppTest.from_string("""
import streamlit as st
from web.commercial_page import comercial
comercial(st.session_state["s"], st.session_state["c"])
""")
    app.session_state["s"] = ServicoOp()
    app.session_state["c"] = ctx
    app.run()
    assert not app.exception
    assert any("Saldos e cobertura por SKU ficam disponíveis para o perfil Master" in c.value for c in app.caption)
