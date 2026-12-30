"""Testes da Etapa 2: inteligência de expedição (aging, tempos reais, divergências, linha do tempo)
e persistência de Transportadoras no Supabase via RPCs fechadas."""

from __future__ import annotations

from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

from streamlit.testing.v1 import AppTest

from analytics.expedicao_inteligencia import (
    classificar_aging,
    detectar_skus_sem_categoria,
    dias_uteis_entre,
    montar_linha_tempo_pedido,
    resumir_expedicao_operacional,
)
from web.auth import AccessContext
from web.transportadoras import (
    gerar_csv_transportadoras,
    parse_csv_transportadoras,
    validar_transportadora,
)


def test_dias_uteis_e_classificacao_aging():
    """Aging conta apenas dias úteis (seg–sex) e classifica corretamente em 3 faixas."""
    # Sexta 2026-12-25 -> Segunda 2026-12-28 = 1 dia útil (ignora sáb 26 e dom 27)
    assert dias_uteis_entre(date(2026, 12, 25), date(2026, 12, 28)) == 1
    assert dias_uteis_entre(date(2026, 12, 28), date(2026, 12, 28)) == 0
    assert dias_uteis_entre(date(2026, 12, 21), date(2026, 12, 28)) == 5

    assert classificar_aging(0)[1] == "success"
    assert classificar_aging(1)[1] == "success"
    assert classificar_aging(2)[1] == "warning"
    assert classificar_aging(3)[1] == "warning"
    assert classificar_aging(4)[1] == "danger"


def test_resumo_expedicao_nao_inventa_tempos_sem_despachos_confirmados():
    """Sem registros confirmados em despachos, indicadores de tempo permanecem None."""
    fila = [
        {"pedido": "1", "data_pedido": "2026-12-29", "separado_em": None},
        {"pedido": "2", "data_pedido": "2026-12-24", "separado_em": "2026-12-28T15:00:00Z"},
        {"pedido": "3", "data_pedido": "2026-12-18", "separado_em": None},
    ]
    resumo = resumir_expedicao_operacional(fila, [], hoje=date(2026, 12, 30))
    assert resumo["total_fila"] == 3
    assert resumo["prontos"] == 1
    assert resumo["a_separar"] == 2
    assert resumo["faixas"] == {"no_prazo": 1, "atencao": 0, "critico": 2}
    assert resumo["total_despachados_confirmados"] == 0
    assert resumo["tempo_medio_separacao_horas"] is None
    assert resumo["tempo_medio_despacho_dias_uteis"] is None
    assert resumo["taxa_no_prazo_pct"] is None

    despachos = [
        {
            "pedido": "10",
            "data_pedido": "2026-12-28",
            "em_separacao_em": "2026-12-28T12:00:00Z",
            "separado_em": "2026-12-28T15:00:00Z",
            "despachado_em": "2026-12-29T18:00:00Z",
        },
        {
            "pedido": "11",
            "data_pedido": "2026-12-22",
            "em_separacao_em": "2026-12-22T12:00:00Z",
            "separado_em": "2026-12-22T17:00:00Z",
            "despachado_em": "2026-12-29T18:00:00Z",
        },
    ]
    resumo_com = resumir_expedicao_operacional(fila, despachos, hoje=date(2026, 12, 30))
    assert resumo_com["total_despachados_confirmados"] == 2
    assert resumo_com["tempo_medio_separacao_horas"] == 4.0
    assert resumo_com["tempo_medio_despacho_dias_uteis"] == 3.0
    assert resumo_com["taxa_no_prazo_pct"] == 50.0


def test_detectar_skus_sem_categoria_e_linha_tempo_pedido():
    """Detecta SKUs sem categoria ordenados por saldo e monta linha do tempo em pt-BR."""
    linhas = [
        {"Produto": "Perfume Ok", "Categoria": "Perfumes", "Código interno": "OK-1", "Saldo na fotografia (não atual)": 50},
        {"Produto": "Kit Sem Cat A", "Categoria": "", "Código interno": "SC-1", "Saldo na fotografia (não atual)": 10},
        {"Produto": "Kit Sem Cat B", "Categoria": "Sem categoria", "Código interno": "SC-2", "Saldo na fotografia (não atual)": 40},
    ]
    sem_cat = detectar_skus_sem_categoria(linhas)
    assert [r["Código interno"] for r in sem_cat] == ["SC-2", "SC-1"]

    hist = {
        "data_pedido": "2026-12-28",
        "prazo_data": "2026-12-29",
        "status_observados": [
            {"status": "separating", "primeira_observacao": "2026-12-28T15:30:00Z"},
        ],
        "conferencia": {"atualizado_em": "2026-12-28T16:00:00Z", "itens_esperados": 5, "itens_conferidos": 5},
        "ocorrencia": {"observacao": "Cliente pediu entrega manhã", "atualizado_em": "2026-12-28T16:10:00Z"},
        "expedicao": {"separado_em": "2026-12-28T16:15:00Z", "despachado_em": None},
    }
    eventos = montar_linha_tempo_pedido(hist)
    assert len(eventos) == 5
    assert eventos[0]["Quando (Fortaleza)"] == "28/12/2026"
    assert eventos[1]["Quando (Fortaleza)"] == "28/12/2026 12:30"
    assert "5 de 5" in eventos[2]["Detalhe"]
    assert eventos[-1]["Etapa"] == "Separação marcada como pronta"


def test_parse_csv_transportadoras_roundtrip_e_validacao():
    """CSV exportado por gerar_csv_transportadoras é reimportado com validação linha a linha."""
    orig = [
        validar_transportadora("Expresso Norte", ["CE", "PI"], "Sobral, Teresina", "Seg 8h", "Ter", "Box 12", "(85) 99999-0000"),
    ]
    csv_bytes = gerar_csv_transportadoras(orig)
    validos, erros = parse_csv_transportadoras(csv_bytes)
    assert erros == []
    assert len(validos) == 1
    assert validos[0]["nome"] == "Expresso Norte"
    assert validos[0]["estados"] == ["CE", "PI"]
    assert validos[0]["cidades"] == ["Sobral", "Teresina"]

    csv_invalido = "Nome;Estados;Cidades atendidas\n;CE;Sobral\nBoa;CE;Fortaleza\n"
    val2, err2 = parse_csv_transportadoras(csv_invalido)
    assert len(val2) == 1
    assert len(err2) == 1


def test_transportadoras_interface_persiste_via_rpc_supabase():
    """Aba Transportadoras lista, cadastra e exclui usando RPCs Supabase (sem disco local)."""
    ctx = AccessContext(
        SimpleNamespace(user_id="op1", organization_id="org1", role="Operador", active=True),
        frozenset({"shipping.manage"}),
    )
    banco = [
        {
            "id": "11111111-1111-4111-8111-111111111111",
            "nome": "Expresso Sertão",
            "telefone": "(85) 99999-1111",
            "estados": ["CE"],
            "cidades": ["Sobral", "Tianguá"],
            "recebimento": "Seg a Sex",
            "entrega": "Ter e Qui",
            "endereco": "Box 05",
            "observacoes": "",
            "atualizado_em": "30/12/2026 10:00",
        }
    ]
    chamadas: list[tuple[str, dict]] = []

    class AuthCarriers:
        def rpc(self, nome, payload, perm):
            chamadas.append((nome, payload))
            if nome == "carriers_list":
                return list(banco)
            if nome == "carriers_upsert":
                item = dict(payload["p_item"])
                item.setdefault("id", "22222222-2222-4222-8222-222222222222")
                item["atualizado_em"] = "30/12/2026 11:00"
                banco.append(item)
                return item
            if nome == "carriers_delete":
                banco[:] = [b for b in banco if b["id"] != payload["p_id"]]
                return True
            return []

    app = AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from web.transportadoras import transportadoras
transportadoras(SimpleNamespace(auth=st.session_state["a"]), st.session_state["c"])
""")
    app.session_state["a"] = AuthCarriers()
    app.session_state["c"] = ctx
    app.run()
    assert not app.exception
    assert any(nome == "carriers_list" for nome, _ in chamadas)
    assert any("1 de 1 transportadora" in c.value for c in app.caption)


def test_expedicao_painel_indicadores_divergencias_e_linha_tempo(monkeypatch):
    """Expedição exibe aba Indicadores & Divergências e linha do tempo sob demanda."""
    import web.real_catalog_stock_page as cat_mod

    ctx = AccessContext(
        SimpleNamespace(user_id="m1", organization_id="org1", role="Master", active=True),
        frozenset({"shipping.manage", "inventory.view"}),
    )
    fila = [
        {
            "source_id": "30000000-0000-4000-8000-000000000001",
            "loja": "416023",
            "pedido": "4140099",
            "pedido_codigo": "21200",
            "cliente": "CLIENTE DEMO",
            "data_pedido": "2026-12-20",
            "prazo_data": "2026-12-21",
            "em_separacao_em": "2026-12-20T14:00:00Z",
            "separado_em": None,
            "observacao": None,
            "atrasado": True,
            "itens_qtd": 6,
            "skus_qtd": 2,
        }
    ]
    chamadas: list[str] = []

    class AuthExp2:
        generation = 1

        def require(self, perm):
            return ctx

        def rpc(self, nome, args, perm):
            chamadas.append(nome)
            if nome == "expedicao_fila":
                return list(fila)
            if nome == "expedicao_listar":
                return []
            if nome == "expedicao_divergencias":
                return [{
                    "pedido": "4140099",
                    "data_pedido": "2026-12-20",
                    "esperado_qtd": 6,
                    "conferido_qtd": 4,
                    "atualizado_em": "2026-12-29T15:00:00Z",
                    "observacao": "Faltaram 2 un.",
                }]
            if nome == "expedicao_historico_pedido":
                return {
                    "data_pedido": "2026-12-20",
                    "prazo_data": "2026-12-21",
                    "status_observados": [{"status": "separating", "primeira_observacao": "2026-12-20T14:00:00Z"}],
                }
            if nome == "expedicao_itens":
                return {"itens": {"l1": {"sku": "SKU-1", "qtd": 6}}, "salvos": {}, "revisao": "r0", "mudou": False}
            return []

    monkeypatch.setattr(
        cat_mod,
        "consultar_catalogo_real",
        lambda auth, loja=None: {
            "store_id": "416023",
            "created_at": datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc),
            "total_stock": Decimal("25"),
            "rows": [
                {"Produto": "Produto Sem Cat", "Categoria": "", "Código interno": "FLT-99", "Saldo na fotografia (não atual)": 25.0},
            ],
        },
    )

    app = AppTest.from_string("""
import streamlit as st
from types import SimpleNamespace
from web.expedicao import expedicao
expedicao(SimpleNamespace(auth=st.session_state["a"]), st.session_state["c"])
""")
    app.session_state["a"] = AuthExp2()
    app.session_state["c"] = ctx
    app.run()
    assert not app.exception

    # Abre card do pedido e consulta linha do tempo
    app.button(key="exp_30000000-0000-4000-8000-000000000001_416023_4140099_toggle_itens").click().run()
    assert not app.exception
    app.button(key="exp_30000000-0000-4000-8000-000000000001_416023_4140099_toggle_hist").click().run()
    assert not app.exception
    assert "expedicao_historico_pedido" in chamadas

    # Abre aba Indicadores & Divergências
    app.button(key="exp_tab_indicadores").click().run()
    assert not app.exception
    assert "expedicao_divergencias" in chamadas
    assert any("1 produto(s) ativo(s) sem categoria" in c.value for c in app.caption)
