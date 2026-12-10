"""Quadro geral de reposição e edição de regras em lote, com valores calculados à mão."""
from datetime import date

import pandas as pd
import pytest

from reposicao.apresentacao import projetar_painel
from reposicao.quadro import (
    fora_por_confirmacao,
    itens_sem_calculo,
    montar_quadro,
    passos,
    resumo_do_dia,
    resumo_quadro,
)
from reposicao.regras_lote import LIMITE_ALTERACOES, alteracoes, tabela_regras

REF = date(2026, 12, 1)


def _item(codigo, estoque, media, prazo, seguranca=0, cobertura=None, historico=True):
    return {"codigo": codigo, "nome": f"Produto {codigo}", "estoque": estoque, "status": "OK", "prioridade": 1,
            "prazo_entrega_dias": prazo, "estoque_seguranca": seguranca, "cobertura_alvo_dias": 30, "reservas": 0,
            "venda_media_diaria": media, "demanda_estimavel": historico, "sem_historico_vendas": not historico,
            "requer_revisao": False, "cobertura_dias": cobertura, "quantidade_sugerida": 99}


@pytest.fixture(scope="module")
def cenario():
    painel = pd.DataFrame([
        _item("RUPT", 20, 5.0, 10, cobertura=4.0),          # ruptura no dia 4, antes da chegada (dia 10)
        _item("SEMCAIXA", 30, 2.0, 5, cobertura=15.0),      # necessidade 40, sem regra de caixa
        _item("VENCIDO", 50, 5.0, 8, 20, cobertura=10.0),   # segurança atingida no dia 6; prazo de pedido vencido
        _item("FOLGA", 1000, 1.0, 5, cobertura=1000.0),     # cobre o ciclo: não entra no quadro
        _item("SEMHIST", 10, 0.0, 5, historico=False),      # sem histórico: não calculável
    ])
    regras = {"rules": [{"sku": "RUPT", "units_per_box": 12}, {"sku": "VENCIDO", "units_per_box": 10}]}
    projecao = projetar_painel(painel, regras, REF, 30)
    return painel, regras, projecao, montar_quadro(projecao, painel, REF)


def test_quadro_mostra_so_o_que_repor_na_ordem_de_urgencia(cenario):
    quadro = cenario[3]
    assert quadro["codigo"].tolist() == ["RUPT", "VENCIDO", "SEMCAIXA"]
    assert quadro["urgencia"].tolist() == ["Ruptura antes da chegada", "Prazo de pedido vencido", "Pedir no prazo"]


def test_quantidades_conferidas_a_mao(cenario):
    q = cenario[3].set_index("codigo")
    # RUPT: necessidade 5/dia × 30 = 150 → caixas de 12 → 156 un. = 13 caixas
    assert (q.at["RUPT", "quantidade"], q.at["RUPT", "caixas"], bool(q.at["RUPT", "arredondada"])) == (156, 13, True)
    # VENCIDO: saldo na chegada 10; 150 + 20 de segurança − 10 = 160 → caixas de 10 = 16
    assert (q.at["VENCIDO", "quantidade"], q.at["VENCIDO", "caixas"]) == (160, 16)
    # SEMCAIXA: saldo na chegada 20; 60 − 20 = 40 un., sem caixa e sem arredondar
    assert q.at["SEMCAIXA", "quantidade"] == 40 and not q.at["SEMCAIXA", "arredondada"]
    assert pd.isna(q.at["SEMCAIXA", "caixas"])
    assert q.at["RUPT", "demanda_prazo"] == 50.0                      # 5 un./dia × 10 dias


def test_motivo_explica_data_saldo_e_prazo(cenario):
    q = cenario[3].set_index("codigo")
    assert q.at["RUPT", "motivo"].startswith("Ruptura prevista em 05/12/2026, antes da chegada em 11/12/2026.")
    assert "saldo de 20 un. cobre 4 dias" in q.at["RUPT", "motivo"] and "leva 10 dias" in q.at["RUPT", "motivo"]
    assert "O prazo para pedir era" in q.at["VENCIDO", "motivo"]
    assert q.at["SEMCAIXA", "motivo"].startswith("Pedir até 11/12/2026")


def test_resumo_nao_soma_o_que_nao_foi_calculado(cenario):
    r = resumo_quadro(cenario[3], cenario[2])
    assert r == {"itens": 3, "unidades": 356, "caixas": 29, "sem_embalagem": 1, "em_risco": 1, "sem_calculo": 1}
    sem = itens_sem_calculo(cenario[2])
    assert sem["codigo"].tolist() == ["SEMHIST"] and "Histórico insuficiente" in sem["observacao"].iloc[0]


def test_quadro_vazio_quando_tudo_coberto():
    painel = pd.DataFrame([_item("A", 1000, 1.0, 5, cobertura=1000.0)])
    proj = projetar_painel(painel, {"rules": []}, REF, 30)
    assert montar_quadro(proj, painel, REF).empty
    assert resumo_quadro(montar_quadro(proj, painel, REF), proj)["itens"] == 0


def test_tabela_de_regras_traz_prazo_e_caixa_vigentes(cenario):
    painel, regras, _, quadro = cenario
    t = tabela_regras(quadro, painel, regras).set_index("codigo")
    assert t.at["RUPT", "prazo_dias"] == 10 and t.at["RUPT", "unidades_por_caixa"] == 12
    assert pd.isna(t.at["SEMCAIXA", "unidades_por_caixa"])


def test_alteracoes_detectam_somente_o_que_mudou(cenario):
    t = tabela_regras(cenario[3], cenario[0], cenario[1])
    e = t.copy()
    e.loc[e["codigo"].eq("SEMCAIXA"), "unidades_por_caixa"] = 24
    e.loc[e["codigo"].eq("RUPT"), "prazo_dias"] = 7
    m = {a.codigo: a for a in alteracoes(t, e)}
    assert set(m) == {"SEMCAIXA", "RUPT"}
    assert (m["SEMCAIXA"].unidades_por_caixa, m["SEMCAIXA"].prazo_dias) == (24, None)
    assert (m["RUPT"].prazo_dias, m["RUPT"].unidades_por_caixa) == (7, None)
    assert alteracoes(t, t) == []


@pytest.mark.parametrize("campo,valor", [("prazo_dias", -1), ("prazo_dias", 366), ("unidades_por_caixa", 0),
                                         ("unidades_por_caixa", 1.5), ("unidades_por_caixa", None)])
def test_valores_invalidos_sao_recusados_sem_gravar(cenario, campo, valor):
    t = tabela_regras(cenario[3], cenario[0], cenario[1])
    e = t.copy()
    e[campo] = e[campo].astype(object)
    e.loc[e["codigo"].eq("RUPT"), campo] = valor
    with pytest.raises(ValueError):
        alteracoes(t, e)


def test_limite_de_alteracoes_por_vez(cenario):
    n = LIMITE_ALTERACOES + 1
    t = pd.DataFrame({"codigo": [f"P{i}" for i in range(n)], "nome": "x", "prazo_dias": 5,
                      "unidades_por_caixa": pd.array([None] * n, dtype="Int64")})
    e = t.copy()
    e["unidades_por_caixa"] = pd.array([10] * n, dtype="Int64")
    with pytest.raises(ValueError, match="no máximo"):
        alteracoes(t, e)


def test_passos_explicam_arredondamento_e_conciliam_com_o_estoque(cenario):
    painel, _, _, quadro = cenario
    q = quadro.set_index("codigo", drop=False)
    rupt = "\n".join(passos(q.loc["RUPT"], painel.set_index("codigo", drop=False).loc["RUPT"], 30))
    assert "Necessidade líquida: 150 un." in rupt and "caixas de 12 un." in rupt and "(13 caixas)" in rupt
    assert "sugestão do Estoque (99 un.)" in rupt and "Cobertura usada: 30 dias" in rupt
    sem = "\n".join(passos(q.loc["SEMCAIXA"], painel.set_index("codigo", drop=False).loc["SEMCAIXA"], 30))
    assert "Falta cadastrar as unidades por caixa" in sem


def test_cobertura_alvo_maior_que_o_ciclo_e_a_usada(cenario):
    painel, _, _, quadro = cenario
    item = painel.set_index("codigo", drop=False).loc["RUPT"].copy()
    item["cobertura_alvo_dias"] = 45
    assert "Cobertura usada: 45 dias" in "\n".join(passos(quadro.set_index("codigo", drop=False).loc["RUPT"], item, 30))


def test_itens_que_exigem_aceite_ficam_fora_ate_confirmar_e_entram_marcados():
    curto = _item("CURTO", 30, 2.0, 5, cobertura=15.0)
    curto["requer_revisao"] = True
    painel = pd.DataFrame([curto, _item("SEMHIST", 10, 0.0, 5, historico=False)])
    sem_aceite = projetar_painel(painel, {"rules": []}, REF, 30, 0, False)
    assert montar_quadro(sem_aceite, painel, REF).empty
    assert fora_por_confirmacao(sem_aceite, painel) == 1          # CURTO aguarda aceite; SEMHIST nunca calcula
    com_aceite = projetar_painel(painel, {"rules": []}, REF, 30, 0, True)
    q = montar_quadro(com_aceite, painel, REF)
    assert q["codigo"].tolist() == ["CURTO"] and q.at[0, "quantidade"] == 40
    assert "Estimativa incerta" in q.at[0, "motivo"]
    assert fora_por_confirmacao(com_aceite, painel) == 0


def test_resumo_do_dia_usa_so_numeros_do_quadro(cenario):
    _, _, projecao, quadro = cenario
    frases = resumo_do_dia(quadro, resumo_quadro(quadro, projecao))
    assert frases[0] == "1 produto pode acabar antes de a entrega chegar. Esses vêm primeiro."
    assert "avalie pedir 356 unidades (29 caixas) em 3 produto(s)" in frases[1]
    assert frases[2] == "Comece por: Produto RUPT, Produto VENCIDO, Produto SEMCAIXA."
    assert "1 item(ns) estão em unidades porque falta cadastrar as unidades por caixa." in frases[3]


def test_resumo_do_dia_sem_necessidade_nao_inventa_urgencia():
    vazio = pd.DataFrame(columns=["nome"])
    assert resumo_do_dia(vazio, {"em_risco": 0, "unidades": 0, "caixas": 0, "itens": 0, "sem_embalagem": 0})[0].startswith(
        "Nenhum produto precisa de reposição agora")
