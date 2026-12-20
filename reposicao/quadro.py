"""Quadro geral de reposição: o que repor, quanto e por quê, sem escolher produto a produto.

Puro e determinístico. Parte da projeção por ciclo (``projetar_painel``), que já respeita
prazo, segurança, caixa, lote e múltiplo, e do painel do motor. Não inventa conversão: sem
regra de caixa, a quantidade mostrada é a necessidade em unidades, marcada como não arredondada.
"""
from __future__ import annotations

from datetime import date

import pandas as pd

URGENCIAS = {0: "Ruptura antes da chegada", 1: "Prazo de pedido vencido", 2: "Pedir no prazo", 3: "Planejar"}
COLUNAS_QUADRO = ["codigo", "nome", "urgencia", "urgencia_rank", "estoque", "cobertura_dias", "prazo_entrega_dias",
                  "demanda_prazo", "necessidade_liquida", "quantidade", "arredondada", "caixas", "unidades_por_caixa",
                  "solicitar_ate", "chegada", "motivo", "requer_revisao", "sugestao_estoque"]


def _dia(texto: object) -> str:
    return pd.Timestamp(texto).strftime("%d/%m/%Y") if isinstance(texto, str) and texto else ""


def _urgencia(linha: pd.Series, hoje: date) -> int:
    if bool(linha["risco"]):
        return 0
    limite = linha["solicitar_ate"]
    if isinstance(limite, str) and limite:
        return 1 if pd.Timestamp(limite).date() <= hoje else 2
    return 3


def _motivo(linha: pd.Series, rank: int) -> str:
    if rank == 0:
        base = f"Ruptura prevista em {_dia(linha['ruptura'])}, antes da chegada em {_dia(linha['chegada'])}."
    elif rank == 1:
        base = f"O prazo para pedir era {_dia(linha['solicitar_ate'])}; pedindo hoje chega em {_dia(linha['chegada'])}."
    elif rank == 2:
        base = f"Pedir até {_dia(linha['solicitar_ate'])} para chegar antes de atingir o estoque de segurança."
    else:
        base = "Reposição para cobrir o ciclo; sem ruptura prevista no horizonte analisado."
    if pd.notna(linha["cobertura_dias"]):
        base += f" O saldo de {int(linha['estoque'])} un. cobre {int(linha['cobertura_dias'])} dias e o fornecedor leva {int(linha['prazo_entrega_dias'])} dias."
    return base


def montar_quadro(projecao: pd.DataFrame, painel: pd.DataFrame, hoje: date) -> pd.DataFrame:
    """Produtos com necessidade positiva, do mais urgente ao menos, já com quantidade e motivo."""
    if projecao.empty:
        return pd.DataFrame(columns=COLUNAS_QUADRO)
    extras = painel[["codigo", "cobertura_dias", "venda_media_diaria", "prazo_entrega_dias", "requer_revisao"]].copy()
    extras["sugestao_estoque"] = painel["quantidade_sugerida"] if "quantidade_sugerida" in painel else pd.NA
    base = projecao.merge(extras, on="codigo", how="left")
    base = base.loc[base["necessidade_liquida"].notna() & base["necessidade_liquida"].gt(0)].copy()
    if base.empty:
        return pd.DataFrame(columns=COLUNAS_QUADRO)
    base["arredondada"] = base["unidades"].notna()
    base["quantidade"] = base["unidades"].where(base["arredondada"], base["necessidade_liquida"]).astype(int)
    base["demanda_prazo"] = (base["venda_media_diaria"].astype(float) * base["prazo_entrega_dias"].astype(float)).round(1)
    base["urgencia_rank"] = base.apply(lambda linha: _urgencia(linha, hoje), axis=1)
    base["urgencia"] = base["urgencia_rank"].map(URGENCIAS)
    base["motivo"] = [_motivo(linha, linha["urgencia_rank"]) + (
        " Estimativa incerta: histórico curto ou disponibilidade incerta; confira antes de pedir." if bool(linha["requer_revisao"]) else "")
        for _, linha in base.iterrows()]
    ordenado = base.sort_values(["urgencia_rank", "cobertura_dias", "nome"], na_position="last")
    return ordenado[COLUNAS_QUADRO].reset_index(drop=True)


def resumo_quadro(quadro: pd.DataFrame, projecao: pd.DataFrame) -> dict[str, int]:
    """Totais para o topo do quadro; itens sem cálculo ficam separados e nunca somados."""
    sem_calculo = int(projecao["necessidade_liquida"].isna().sum()) if not projecao.empty else 0
    return {
        "itens": len(quadro),
        "unidades": int(quadro["quantidade"].sum()) if len(quadro) else 0,
        "caixas": int(pd.to_numeric(quadro["caixas"], errors="coerce").fillna(0).sum()) if len(quadro) else 0,
        "sem_embalagem": int((~quadro["arredondada"].astype(bool)).sum()) if len(quadro) else 0,
        "em_risco": int(quadro["urgencia_rank"].eq(0).sum()) if len(quadro) else 0,
        "sem_calculo": sem_calculo,
    }


def itens_sem_calculo(projecao: pd.DataFrame) -> pd.DataFrame:
    """Produtos que não entram no quadro por falta de dado, com o motivo informado pela projeção."""
    if projecao.empty:
        return projecao
    return projecao.loc[projecao["necessidade_liquida"].isna(), ["codigo", "nome", "observacao"]]


def passos(linha: pd.Series, item: pd.Series, ciclo: int) -> tuple[str, ...]:
    """Como a quantidade do quadro foi obtida, e como ela se concilia com a sugestão do Estoque."""
    alvo = item.get("cobertura_alvo_dias")
    cobertura = max(int(ciclo), int(alvo)) if pd.notna(alvo) else int(ciclo)
    etapas = [
        f"Demanda média elegível: {float(item['venda_media_diaria']):.2f} un./dia (dias de ruptura comprovada ficam de fora).",
        f"Saldo observado: {int(item['estoque'])} un., reservas {int(item['reservas'])} un. Prazo do fornecedor: "
        f"{int(item['prazo_entrega_dias'])} dias; estoque de segurança: {int(item['estoque_seguranca'])} un.",
        f"Cobertura usada: {cobertura} dias (o maior entre o ciclo de {int(ciclo)} dias e a cobertura-alvo do produto).",
        f"Necessidade líquida: {int(linha['necessidade_liquida'])} un. = consumo projetado na cobertura + segurança, "
        "menos o saldo que resta na chegada. Só recebimentos confirmados entram; compra pendente sem data não conta.",
    ]
    if bool(linha["arredondada"]):
        etapas.append(f"Quantidade: {int(linha['quantidade'])} un. = necessidade arredondada para caixas de "
                      f"{int(linha['unidades_por_caixa'])} un. e pelas regras de lote e múltiplo ({int(linha['caixas'])} caixas).")
    else:
        etapas.append(f"Quantidade: {int(linha['quantidade'])} un. (necessidade). Falta cadastrar as unidades por caixa "
                      "para arredondar e calcular as caixas.")
    if pd.notna(linha.get("sugestao_estoque")):
        etapas.append(f"Conciliação: a sugestão do Estoque ({int(linha['sugestao_estoque'])} un.) usa alvo menos posição "
                      "(estoque + pendentes − reservas), sem projetar o consumo até a chegada nem arredondar por caixa; "
                      "por isso os dois números podem diferir.")
    etapas.append("A decisão de compra é do gestor; nada é enviado ao ERP.")
    return tuple(etapas)


def fora_por_confirmacao(projecao: pd.DataFrame, painel: pd.DataFrame) -> int:
    """Produtos que só ficaram fora porque a estimativa incerta ainda não foi aceita.

    Têm demanda estimável e histórico, mas exigem revisão (histórico curto ou disponibilidade
    incerta). Marcar a confirmação os inclui; os demais não têm dado para calcular de nenhuma forma.
    """
    if projecao.empty:
        return 0
    sem_calculo = projecao.loc[projecao["necessidade_liquida"].isna(), "codigo"]
    p = painel.set_index("codigo")
    candidatos = p.loc[p.index.intersection(sem_calculo)]
    return int((candidatos["demanda_estimavel"].astype(bool) & ~candidatos["sem_historico_vendas"].astype(bool)
                & candidatos["requer_revisao"].astype(bool)).sum())


def resumo_do_dia(quadro: pd.DataFrame, resumo: dict[str, int]) -> list[str]:
    """Frases curtas, em linguagem simples, com o que fazer hoje. Vazio quando não há o que dizer.

    Só usa números do próprio quadro: nada é estimado aqui. Os três primeiros nomes servem
    de ponto de partida; a ordem é a de urgência do quadro.
    """
    if quadro.empty:
        return ["Nenhum produto precisa de reposição agora, entre os que têm dados para calcular."]
    linhas = []
    if resumo["em_risco"]:
        palavra = "produto pode" if resumo["em_risco"] == 1 else "produtos podem"
        linhas.append(f"{resumo['em_risco']} {palavra} acabar antes de a entrega chegar. Esses vêm primeiro.")
    pedido = f"{resumo['unidades']} unidades"
    if resumo["caixas"]:
        pedido += f" ({resumo['caixas']} caixas)"
    linhas.append(f"Para cobrir o ciclo, avalie pedir {pedido} em {resumo['itens']} produto(s).")
    nomes = [str(n) for n in quadro["nome"].head(3)]
    linhas.append("Comece por: " + ", ".join(nomes) + ".")
    if resumo["sem_embalagem"]:
        linhas.append(f"{resumo['sem_embalagem']} item(ns) estão em unidades porque falta cadastrar as unidades por caixa.")
    return linhas
