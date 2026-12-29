"""Atualidade das fontes e ponte painel → previsão, com valores calculados à mão."""
from datetime import date

import pandas as pd
import pytest

from previsao.lote import demanda_no_prazo, prever_produto, resumo_erro, series_produto
from web.atualidade import avaliar_atualidade, nivel_geral

HOJE = date(2026, 12, 3)


def test_tudo_atual_fica_ok():
    meta = {"snapshot_date": "2026-12-03", "period_start": "2026-09-04", "period_end": "2026-12-03"}
    sinais = avaliar_atualidade(meta, HOJE)
    assert nivel_geral(sinais) == "ok" and {s.fonte for s in sinais} == {"saldo", "vendas"}


def test_vendas_terminando_antes_do_saldo_avisa_subestimacao():
    meta = {"snapshot_date": "2026-12-03", "period_start": "2026-09-01", "period_end": "2026-11-28"}
    s = next(x for x in avaliar_atualidade(meta, HOJE) if x.fonte == "vendas")
    assert s.nivel == "critico" and "5 dia(s) antes" in s.titulo and "subestimar" in s.detalhe
    meta["period_end"] = "2026-12-01"                       # lacuna de 2 dias → atenção
    assert next(x for x in avaliar_atualidade(meta, HOJE) if x.fonte == "vendas").nivel == "atencao"


@pytest.mark.parametrize("saldo,esperado", [("2026-12-01", "ok"), ("2026-11-30", "atencao"),
                                            ("2026-11-26", "atencao"), ("2026-11-25", "critico")])
def test_idade_do_saldo(saldo, esperado):
    s = next(x for x in avaliar_atualidade({"snapshot_date": saldo, "period_end": saldo,
                                            "period_start": "2026-01-01"}, HOJE) if x.fonte == "saldo")
    assert s.nivel == esperado


def test_sem_metadados_e_critico_e_historico_curto_avisa():
    assert nivel_geral(avaliar_atualidade({}, HOJE)) == "critico"
    assert nivel_geral([]) == "critico"
    meta = {"snapshot_date": "2026-12-03", "period_start": "2026-11-20", "period_end": "2026-12-03"}
    assert any("Histórico curto (14 dias)" in s.titulo for s in avaliar_atualidade(meta, HOJE))


def test_resumo_antigo_e_sinalizado():
    meta = {"snapshot_date": "2026-12-03", "period_start": "2026-09-01", "period_end": "2026-12-03"}
    assert any(s.fonte == "resumo" for s in avaliar_atualidade(meta, HOJE, "2026-11-25T10:00:00Z"))


def test_serie_e_previsao_do_produto():
    fim = date(2026, 12, 1)
    dias = pd.date_range(end="2026-12-01", periods=90)
    vendas = pd.DataFrame({"codigo": "A", "data": dias, "quantidade": 10})
    snaps = pd.DataFrame({"codigo": ["A"] * 3, "data": pd.date_range(end="2026-12-01", periods=3), "estoque": [0] * 3})
    vendas = vendas[~vendas["data"].isin(snaps["data"])]          # 3 últimos dias: saldo zero sem venda
    serie, ruptura = series_produto(vendas, snaps, "A", fim)
    assert len(serie) == 90 and sum(ruptura) == 3 and ruptura[-1] and not ruptura[-4]
    p = prever_produto(vendas, snaps, "A", fim, horizonte=5)
    assert p.dias_ruptura == 3 and p.demanda_esperada == pytest.approx(50.0)   # 10/dia × 5, ruptura fora


def test_demanda_no_prazo_e_resumo():
    painel = pd.DataFrame({"venda_media_diaria": [2.0, 3.0], "prazo_entrega_dias": [10, 4],
                           "demanda_estimavel": [True, False]})
    r = demanda_no_prazo(painel)
    assert r.iloc[0] == 20.0 and pd.isna(r.iloc[1])
    assert resumo_erro({})["avaliados"] == 0 and resumo_erro({})["wape_metodo"] is None


def test_script_de_avaliacao_resume_o_portfolio_ficticio():
    import sys
    from pathlib import Path
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
    from avaliar_previsoes import avaliar

    from dados import gerar_dados_exemplo
    produtos, vendas, snaps = gerar_dados_exemplo()
    r = avaliar(produtos, vendas, snaps, pd.Timestamp(vendas["data"].max()))
    assert r["produtos"] == len(produtos)
    assert sum(g["produtos"] for g in r["por_padrao"].values()) + r["sem_dados_suficientes"] == r["produtos"]
    assert "nome" not in str(r)                                  # sem identificação de produto
