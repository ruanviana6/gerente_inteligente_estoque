"""Cenários fictícios de ponta a ponta (painel → alerta → indicador → previsão → reposição).

Os resultados esperados foram calculados à mão no comentário de cada produto e
NÃO derivam do código testado. Nenhum dado real é usado.
"""
from datetime import date

import pandas as pd
import pytest

from analytics.sales import normalizar_linhas
from motor import gerar_painel
from previsao.demanda import prever_demanda
from reposicao.explicacao import explicar
from web.alertas_produto import estado_saldo, gerar_alertas, selecionar_indicador

REF = pd.Timestamp("2026-12-01")      # data do saldo usada pelo motor (janela de 30 dias: 02/11 a 01/12)
HOJE = date(2026, 12, 5)              # "hoje" do gestor: o saldo tem 4 dias, logo está desatualizado


def _prod(codigo, estoque, prazo, reservas=0, pend=0, seg=0):
    return {"codigo": codigo, "nome": f"Produto {codigo}", "estoque": estoque, "custo_unitario": 10.0,
            "prazo_entrega_dias": prazo, "estoque_seguranca": seg, "pedidos_pendentes": pend,
            "reservas": reservas, "cobertura_alvo_dias": 30}


def _dias(n):
    return [REF - pd.Timedelta(days=i) for i in range(n)]


@pytest.fixture(scope="module")
def cenario():
    produtos, vendas = [], []
    def vende(cod, dias, qtd):
        vendas.extend({"codigo": cod, "data": d, "quantidade": qtd} for d in dias)
    # SAUDAVEL: 10/dia por 90 dias, saldo 450 → cobertura 45 dias (OK), alvo 300 < posição 450, sugerida 0.
    produtos.append(_prod("SAUDAVEL", 450, 7))
    vende("SAUDAVEL", _dias(90), 10)
    # RUPTURA: 5/dia em 20 dias (02/11–21/11), saldo zero fotografado nos últimos 10 dias sem venda.
    # Elegíveis 20, vendas 100 → média 5,0. Alvo 5×max(10,30)=150, posição 0 → sugerida 150.
    produtos.append(_prod("RUPTURA", 0, 10))
    vende("RUPTURA", _dias(30)[10:], 5)
    # ACABA_ANTES: 9/dia, saldo 36, prazo 9 → cobertura 36/9 = 4 dias < 9. Alvo 270, sugerida 270−36 = 234.
    produtos.append(_prod("ACABA_ANTES", 36, 9))
    vende("ACABA_ANTES", _dias(90), 9)
    # PENDENTE: igual ao anterior com 100 un. pendentes → risco continua (pendente não chegou); posição 136, sugerida 134.
    produtos.append(_prod("PENDENTE", 36, 9, pend=100))
    vende("PENDENTE", _dias(90), 9)
    # EXCESSO: 2/dia, saldo 1000 → cobertura 500 dias (> 90) → Excesso; sugerida 0.
    produtos.append(_prod("EXCESSO", 1000, 5))
    vende("EXCESSO", _dias(90), 2)
    # ESPORADICO: 6 un. a cada 10 dias (9 vendas em 90 dias) → 3 vendas na janela de 30 → média 18/30 = 0,6.
    produtos.append(_prod("ESPORADICO", 20, 10))
    vende("ESPORADICO", _dias(90)[::10], 6)
    # SEM_HISTORICO: nenhuma venda; saldo 50 → sem venda registrada, requer revisão, sem sugestão.
    produtos.append(_prod("SEM_HISTORICO", 50, 10))
    fotos = [{"codigo": "RUPTURA", "data": d, "estoque": 0} for d in _dias(10)]
    painel = gerar_painel(pd.DataFrame(produtos), pd.DataFrame(vendas), pd.DataFrame(fotos), hoje=REF)
    return painel.set_index("codigo", drop=False), pd.DataFrame(vendas), pd.DataFrame(fotos)


def test_valores_do_motor_batem_com_o_calculo_manual(cenario):
    p = cenario[0]
    assert p.loc["SAUDAVEL", ["status", "quantidade_sugerida", "risco_prazo"]].tolist() == ["OK", 0, False]
    r = p.loc["RUPTURA"]
    assert (r.status, r.venda_media_diaria, r.dias_elegiveis, r.dias_ruptura_conhecidos, r.quantidade_sugerida) == \
           ("Ruptura", 5.0, 20, 10, 150)
    a = p.loc["ACABA_ANTES"]
    assert (a.cobertura_dias, bool(a.risco_prazo), a.quantidade_sugerida) == (4.0, True, 234)
    d = p.loc["PENDENTE"]
    assert (d.posicao_estoque, bool(d.risco_prazo), d.quantidade_sugerida) == (136, True, 134)
    assert p.loc["EXCESSO", "status"] == "Excesso" and p.loc["EXCESSO", "quantidade_sugerida"] == 0
    assert p.loc["ESPORADICO", "venda_media_diaria"] == pytest.approx(0.6)
    s = p.loc["SEM_HISTORICO"]
    assert bool(s.sem_historico_vendas) and bool(s.requer_revisao) and s.quantidade_sugerida == 0


def test_indicadores_lista_e_contagem_vem_da_mesma_regra(cenario):
    p = cenario[0]
    assert set(selecionar_indicador(p, "ruptura").codigo) == {"RUPTURA"}
    assert set(selecionar_indicador(p, "risco").codigo) == {"ACABA_ANTES", "PENDENTE", "RUPTURA"}
    assert set(selecionar_indicador(p, "excesso").codigo) == {"EXCESSO"}
    assert "SEM_HISTORICO" in set(selecionar_indicador(p, "revisao").codigo)
    # Os números do resumo atual são exatamente o tamanho dessas listas.
    assert len(selecionar_indicador(p, "ruptura")) == int(p["status"].eq("Ruptura").sum())
    assert len(selecionar_indicador(p, "risco")) == int(p["risco_prazo"].sum())
    assert len(selecionar_indicador(p, "reposicao")) == int(p["quantidade_sugerida"].gt(0).sum())
    with pytest.raises(ValueError):
        selecionar_indicador(p, "inexistente")


def test_estoque_baixo_respeita_o_limite_e_nao_toma_o_lugar_do_risco(cenario):
    """SAUDAVEL cobre 45 dias e o prazo é 7. Só entra no aviso quando o limite alcança 45."""
    p = cenario[0]
    curto = gerar_alertas(p, date(2026, 12, 1), date(2026, 12, 1), dias_estoque_baixo=7)
    assert "SAUDAVEL" not in {a.codigo for a in curto}
    longo = {a.codigo: a for a in gerar_alertas(p, date(2026, 12, 1), date(2026, 12, 1), dias_estoque_baixo=50, limite=20)}
    assert longo["SAUDAVEL"].tipo == "baixo" and "cobre 45 dias" in longo["SAUDAVEL"].evidencia
    assert "aviso que você definiu é de 50 dias" in longo["SAUDAVEL"].evidencia
    assert longo["ACABA_ANTES"].tipo == "risco"
    assert set(selecionar_indicador(p, "baixo", 50).codigo) == {"SAUDAVEL", "ESPORADICO"}
    assert selecionar_indicador(p, "baixo", 7).empty
    with pytest.raises(ValueError):
        gerar_alertas(p, date(2026, 12, 1), date(2026, 12, 1), dias_estoque_baixo=0)


def test_alerta_explica_saldo_cobertura_e_prazo(cenario):
    alertas = gerar_alertas(cenario[0], date(2026, 12, 1), date(2026, 12, 1))
    por_cod = {a.codigo: a for a in alertas}
    a = por_cod["ACABA_ANTES"]
    assert "cobre 4 dias" in a.evidencia and "leva 9 dias" in a.evidencia
    assert "01/12/2026" in a.evidencia and a.periodo == "02/11/2026 a 01/12/2026"
    assert "234 un." in a.acao and "não é compra automática" in a.acao
    assert "pendentes" in por_cod["PENDENTE"].acao and "NÃO é" not in por_cod["PENDENTE"].acao
    assert por_cod["PENDENTE"].acao.count("134 un.") == 1
    assert alertas[0].codigo == "RUPTURA" and alertas[0].saldo_estado == "zero"
    assert "SAUDAVEL" not in por_cod and "ESPORADICO" not in por_cod


def test_saldo_desatualizado_e_desconhecido_sao_distintos_de_zero():
    assert estado_saldo(0, date(2026, 12, 1), date(2026, 12, 1)) == ("zero", False)
    assert estado_saldo(0, date(2026, 12, 1), HOJE) == ("zero", True)          # zero, mas com 4 dias
    assert estado_saldo(float("nan"), date(2026, 12, 1), date(2026, 12, 1))[0] == "desconhecido"
    assert estado_saldo(10, None, HOJE) == ("conhecido", True)


def test_alerta_com_saldo_velho_avisa_idade(cenario):
    a = next(x for x in gerar_alertas(cenario[0], date(2026, 12, 1), HOJE) if x.codigo == "ACABA_ANTES")
    assert a.saldo_desatualizado and "4 dias" in a.evidencia and "confira no ERP" in a.evidencia


def test_reposicao_explicada_usa_os_termos_do_calculo(cenario):
    e = explicar(cenario[0].loc["PENDENTE"], date(2026, 12, 1))
    assert (e.saldo, e.reservas, e.pendentes, e.prazo_dias, e.estoque_alvo, e.posicao, e.quantidade_sugerida) == \
           (36.0, 0, 100, 9, 270, 136, 134)
    assert any("NÃO é mercadoria recebida" in passo for passo in e.passos)
    faltando = cenario[0].loc["PENDENTE"].copy()
    faltando["prazo_entrega_dias"] = float("nan")
    f = explicar(faltando, None)
    assert f.quantidade_sugerida is None and "prazo do fornecedor" in f.dados_faltantes


def test_previsao_coerente_com_o_painel(cenario):
    _, vendas, fotos = cenario
    def serie(cod, n=90):
        dias = pd.date_range(REF - pd.Timedelta(days=n - 1), REF)
        v = vendas[vendas.codigo == cod].groupby("data").quantidade.sum().reindex(dias, fill_value=0)
        z = fotos[fotos.codigo == cod].set_index("data").estoque.reindex(dias)
        return v.tolist(), ((z == 0) & (v == 0)).tolist()
    v, r = serie("ACABA_ANTES")
    prev = prever_demanda(v, r, horizonte=9)                      # horizonte = prazo do fornecedor
    assert prev.demanda_esperada == pytest.approx(81.0)           # 9 un./dia × 9 dias, igual ao painel
    v, r = serie("RUPTURA")
    prev = prever_demanda(v, r, horizonte=10)
    assert prev.dias_ruptura == 10 and prev.demanda_esperada == pytest.approx(50.0)   # 5/dia × 10, sem zerar a ruptura
    v, r = serie("ESPORADICO")
    assert prever_demanda(v, r, horizonte=10).padrao == "intermitente"
    v, r = serie("SEM_HISTORICO")
    assert prever_demanda(v, r, horizonte=10).demanda_esperada is None


def test_venda_duplicada_nao_infla_a_demanda():
    linha = {"source_id": "s", "store_id": "1", "document_id": "D1", "line_id": "1", "product_id": "9",
             "sku": "X", "product_name": "X", "sale_date": "2026-11-20", "status": "completed",
             "quantity": "4", "returned_quantity": "0"}
    linhas, duplicadas = normalizar_linhas([linha, dict(linha)])
    assert len(linhas) == 1 and duplicadas == 1


def test_mesmo_produto_em_duas_lojas_nao_se_mistura():
    base = dict(source_id="s", document_id="D1", line_id="1", product_id="9", sku="X", product_name="X",
                sale_date="2026-11-20", status="completed", quantity="4", returned_quantity="0")
    linhas, duplicadas = normalizar_linhas([dict(base, store_id="1"), dict(base, store_id="2")])
    assert len(linhas) == 2 and duplicadas == 0
    painel = pd.DataFrame([{"codigo": "X", "nome": "X", "loja": loja, "estoque": 20, "prazo_entrega_dias": 9,
                            "reservas": 0, "pedidos_pendentes": 0, "quantidade_sugerida": 10, "risco_prazo": True,
                            "status": "Crítico", "demanda_estimavel": True, "venda_media_diaria": 5.0,
                            "dias_elegiveis": 30} for loja in ("Loja 1", "Loja 2")])
    alertas = gerar_alertas(painel, date(2026, 12, 1), date(2026, 12, 1))
    assert sorted(a.loja for a in alertas) == ["Loja 1", "Loja 2"]


def test_referencia_da_previsao_coincide_com_a_media_do_painel(cenario):
    """Painel, insight e previsão precisam usar a MESMA demanda diária elegível."""
    painel, vendas, fotos = cenario
    dias = pd.date_range(REF - pd.Timedelta(days=89), REF)
    for cod in ("SAUDAVEL", "RUPTURA", "ACABA_ANTES", "EXCESSO", "ESPORADICO"):
        v = vendas[vendas.codigo == cod].groupby("data").quantidade.sum().reindex(dias, fill_value=0)
        z = fotos[fotos.codigo == cod].set_index("data").estoque.reindex(dias)
        prev = prever_demanda(v.tolist(), ((z == 0) & (v == 0)).tolist(), horizonte=1)
        if prev.demanda_esperada is not None and prev.metodo == "media_movel":
            assert prev.demanda_esperada == pytest.approx(painel.loc[cod, "venda_media_diaria"]), cod
