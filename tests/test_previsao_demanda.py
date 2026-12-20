"""Previsão: valores esperados calculados à mão, independentes da implementação."""
import pytest

from previsao.demanda import avaliar_backtest, classificar_padrao, croston_sba, media_movel, prever_demanda


def test_media_movel_valor_manual():
    # últimas 3 observações: (4 + 5 + 6) / 3 = 5
    assert media_movel([1, 1, 4, 5, 6], 3) == 5.0


def test_produto_saudavel_regular_previsao_igual_media_vezes_horizonte():
    vendas = [10] * 60
    r = prever_demanda(vendas, [False] * 60, horizonte=9, janela=30)
    assert r.padrao == "regular" and r.metodo == "media_movel"
    assert r.demanda_esperada == pytest.approx(90.0)          # 10 un/dia × 9 dias
    assert r.avaliacao.wape == pytest.approx(0.0)              # série constante: erro zero
    assert r.motivo_insuficiente is None


def test_sem_historico_suficiente_explica_motivo():
    r = prever_demanda([3] * 10, [False] * 10, horizonte=7)
    assert r.demanda_esperada is None and "10" in r.motivo_insuficiente


def test_so_zeros_nao_prova_ausencia_de_demanda():
    r = prever_demanda([0] * 60, [False] * 60, horizonte=7)
    assert r.demanda_esperada is None and "não prova" in r.motivo_insuficiente


def test_ruptura_nao_vira_demanda_zero():
    # 30 dias com 10/dia, 30 dias de ruptura (venda 0) e 10 dias com 10/dia
    vendas = [10] * 30 + [0] * 30 + [10] * 10
    ruptura = [False] * 30 + [True] * 30 + [False] * 10
    r = prever_demanda(vendas, ruptura, horizonte=7, janela=30)
    assert r.dias_ruptura == 30 and r.dias_elegiveis == 40
    assert r.demanda_esperada == pytest.approx(70.0)           # ruptura fora da média
    assert any("ruptura" in x for x in r.limitacoes)


def test_janela_alvo_com_ruptura_e_descartada_no_backtest():
    vendas = [10] * 28 + [0] * 7
    ruptura = [False] * 28 + [True] * 7
    ev = avaliar_backtest("media_movel", vendas, ruptura, horizonte=7, janela=28)
    assert ev.origens == 0 and ev.wape is None


def test_vendas_esporadicas_classificadas_como_intermitentes():
    serie = ([0] * 9 + [5]) * 6                                # ADI = 10, CV² = 0
    assert classificar_padrao(serie) == "intermitente"
    assert croston_sba(serie) == pytest.approx(0.5 * 0.95)     # 5/10 × (1 - 0.1/2)


def test_metodo_complexo_so_vence_com_ganho_medido():
    serie = ([0] * 9 + [5]) * 12
    r = prever_demanda(serie, [False] * len(serie), horizonte=10, janela=30)
    assert r.metodo in ("media_movel", "croston_sba")
    if r.metodo == "croston_sba":
        assert r.avaliacao.wape <= r.referencia.wape * 0.95
    else:
        assert any("não superou" in x for x in r.limitacoes)


def test_backtest_usa_somente_passado():
    # Degrau no fim: a média móvel prevê com o passado (10) e erra o futuro (20).
    vendas = [10] * 56 + [20] * 7
    ev = avaliar_backtest("media_movel", vendas, [False] * 63, horizonte=7, janela=28, min_treino=28)
    # origens em t=28,35,42,49,56: só a última vê o degrau → |70-140| / (4*70+140) = 70/420
    assert ev.origens == 5 and ev.wape == pytest.approx(70 / 420)


def test_entrada_invalida():
    with pytest.raises(ValueError):
        prever_demanda([1, 2], [False], horizonte=7)
