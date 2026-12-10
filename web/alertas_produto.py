"""Alertas explicáveis por produto e lista de produtos de cada indicador.

Puro e determinístico: recebe o painel já calculado pelo motor e devolve texto e
números rastreáveis. Não consulta rede, banco ou ERP e nunca sugere executar compra.

``selecionar_indicador`` é a ÚNICA definição de cada contagem da Visão Geral; o
número exibido e a lista que o compõe saem da mesma máscara, então não divergem.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

# Idade máxima do saldo para ser tratado como atual (dias corridos).
IDADE_MAXIMA_SALDO_DIAS = 2

INDICADORES = {
    "ruptura": "Em ruptura (saldo zero com demanda)",
    "risco": "Pode acabar antes da entrega",
    "baixo": "Estoque baixo (saldo cobre poucos dias)",
    "reposicao": "Com quantidade sugerida",
    "excesso": "Parado ou em excesso",
    "revisao": "Dados a revisar",
}
DIAS_ESTOQUE_BAIXO_PADRAO = 7


def selecionar_indicador(painel: pd.DataFrame, nome: str, dias_baixo: int = DIAS_ESTOQUE_BAIXO_PADRAO) -> pd.DataFrame:
    """Subconjunto de produtos que compõe o indicador, com as mesmas regras do resumo."""
    if nome not in INDICADORES:
        raise ValueError(f"Indicador desconhecido: {nome}")
    _validar_dias_baixo(dias_baixo)
    if painel.empty:
        return painel
    if nome == "baixo":
        mascara = _mascara_estoque_baixo(painel, dias_baixo)
    else:
        mascara = {
            "ruptura": painel["status"].eq("Ruptura"),
            "risco": painel["risco_prazo"].astype(bool),
            "reposicao": painel["quantidade_sugerida"].gt(0),
            "excesso": painel["status"].isin(["Parado", "Excesso"]),
            "revisao": painel["requer_revisao"].astype(bool),
        }[nome]
    return painel.loc[mascara]


def _validar_dias_baixo(dias: int) -> None:
    if isinstance(dias, bool) or not isinstance(dias, int) or not 1 <= dias <= 90:
        raise ValueError("O aviso de estoque baixo usa de 1 a 90 dias.")


def _mascara_estoque_baixo(painel: pd.DataFrame, dias: int) -> pd.Series:
    """Saldo conhecido que ainda cobre mais que o prazo, mas menos que o aviso definido."""
    media = painel["venda_media_diaria"].astype(float)
    reservas = painel["reservas"].fillna(0).astype(float) if "reservas" in painel else 0
    cobertura = (painel["estoque"].astype(float) - reservas) / media.where(media > 0)
    return (painel["demanda_estimavel"].astype(bool) & painel["estoque"].notna() & painel["estoque"].astype(float).gt(0)
            & ~painel["risco_prazo"].astype(bool) & ~painel["status"].eq("Ruptura")
            & ~painel["status"].isin(["Excesso", "Parado"])
            & cobertura.notna() & cobertura.le(dias))


@dataclass(frozen=True)
class AlertaProduto:
    """Um alerta com produto, loja, evidência, período, estado do saldo e próxima ação."""

    codigo: str
    produto: str
    loja: str
    tipo: str            # ruptura | risco | excesso | dados
    prioridade: int      # menor = mais urgente
    saldo_estado: str    # zero | desconhecido | conhecido
    saldo_desatualizado: bool
    data_saldo: date | None
    cobertura_liquida_dias: float | None
    prazo_dias: int | None
    evidencia: str
    periodo: str
    acao: str


def _num(valor: float, casas: int = 1) -> str:
    """Formata no padrão brasileiro (vírgula decimal, ponto de milhar)."""
    texto = f"{valor:,.{casas}f}"
    return texto.replace(",", "X").replace(".", ",").replace("X", ".")


def _dias(valor: float) -> str:
    """Dias de cobertura arredondados para baixo: nunca prometer mais do que o saldo cobre."""
    inteiro = int(valor)
    return f"{inteiro} dia" if inteiro == 1 else f"{inteiro} dias"


def estado_saldo(estoque: object, data_saldo: date | None, hoje: date) -> tuple[str, bool]:
    """Distingue saldo zero, desconhecido e conhecido; informa à parte se está desatualizado."""
    if estoque is None or pd.isna(estoque):
        return "desconhecido", data_saldo is None or (hoje - data_saldo).days > IDADE_MAXIMA_SALDO_DIAS
    desatualizado = data_saldo is None or (hoje - data_saldo).days > IDADE_MAXIMA_SALDO_DIAS
    return ("zero" if float(estoque) == 0 else "conhecido"), desatualizado


def gerar_alertas(
    painel: pd.DataFrame, data_saldo: date | None, hoje: date,
    janela_dias: int = 30, limite: int = 10, mostrar_quantidade: bool = True,
    dias_estoque_baixo: int | None = None,
) -> list[AlertaProduto]:
    """Poucos alertas relevantes, do mais urgente ao menos, com evidência numérica.

    A cobertura usada na explicação é líquida de reservas, a mesma base do
    indicador ``risco_prazo`` do motor, para texto e indicador concordarem.
    Sem permissão de reposição (``mostrar_quantidade=False``) nenhuma quantidade
    sugerida aparece no texto. ``dias_estoque_baixo`` inclui quem ainda cobre
    mais que o prazo do fornecedor, mas menos que o limite escolhido.
    """
    if painel.empty:
        return []
    if dias_estoque_baixo is not None:
        _validar_dias_baixo(dias_estoque_baixo)
    periodo = ""
    if data_saldo is not None:
        inicio = data_saldo - timedelta(days=janela_dias - 1)
        periodo = f"{inicio:%d/%m/%Y} a {data_saldo:%d/%m/%Y}"
    saldo_txt = f"{data_saldo:%d/%m/%Y}" if data_saldo else "data não informada"
    alertas: list[AlertaProduto] = []
    for linha in painel.itertuples(index=False):
        estoque = getattr(linha, "estoque", None)
        estado, velho = estado_saldo(estoque, data_saldo, hoje)
        media = float(linha.venda_media_diaria) if linha.demanda_estimavel else 0.0
        prazo = int(linha.prazo_entrega_dias)
        reservas = int(getattr(linha, "reservas", 0) or 0)
        loja = str(getattr(linha, "loja", "") or "Loja única")
        nome = str(getattr(linha, "nome", linha.codigo))
        aviso_velho = f" Atenção: o saldo tem {(hoje - data_saldo).days} dias; confira no ERP." \
            if velho and data_saldo else ""
        if estado == "desconhecido":
            alertas.append(AlertaProduto(
                str(linha.codigo), nome, loja, "dados", 4, estado, velho, data_saldo, None, prazo,
                "Saldo desconhecido: sem leitura de estoque para este produto. Zero NÃO é presumido.",
                periodo, "Atualizar o saldo antes de decidir; nenhuma sugestão é calculada."))
            continue
        liquido = float(estoque) - reservas
        cobertura = liquido / media if media > 0 else None
        base = (f"Demanda média de {_num(media)} un./dia nos dias elegíveis de {periodo} "
                f"({int(linha.dias_elegiveis)} dias).")
        sugerida = int(linha.quantidade_sugerida)
        pendente = int(getattr(linha, "pedidos_pendentes", 0) or 0)
        acao_compra = (f"Avaliar pedido de {sugerida} un. (sugestão do gestor, não é compra automática)."
                       if sugerida > 0 and mostrar_quantidade else "Avaliar a necessidade de compra.")
        if pendente:
            acao_compra += (f" Há {pendente} un. pendentes: confirme a chegada, pendente ainda não é saldo "
                            "recebido.")
        if estado == "zero" and media > 0:
            alertas.append(AlertaProduto(
                str(linha.codigo), nome, loja, "ruptura", 0, estado, velho, data_saldo, 0.0, prazo,
                f"Saldo zero em {saldo_txt}; o fornecedor leva {prazo} dias para entregar. {base}{aviso_velho}",
                periodo, acao_compra))
        elif bool(linha.risco_prazo) and cobertura is not None:
            alertas.append(AlertaProduto(
                str(linha.codigo), nome, loja, "risco", 1, estado, velho, data_saldo, cobertura, prazo,
                f"O saldo de {_num(float(estoque), 0)} un. em {saldo_txt} (reservas: {reservas}) cobre "
                f"{_dias(cobertura)} e o fornecedor leva {prazo} dias para entregar. {base}{aviso_velho}",
                periodo, acao_compra))
        elif (dias_estoque_baixo is not None and cobertura is not None and estado == "conhecido"
              and linha.status not in ("Excesso", "Parado") and cobertura <= dias_estoque_baixo):
            alertas.append(AlertaProduto(
                str(linha.codigo), nome, loja, "baixo", 2, estado, velho, data_saldo, cobertura, prazo,
                f"Estoque baixo: o saldo de {_num(float(estoque), 0)} un. em {saldo_txt} cobre {_dias(cobertura)}. "
                f"O aviso que você definiu é de {dias_estoque_baixo} dias. O fornecedor leva {prazo} dias. "
                f"{base}{aviso_velho}",
                periodo, acao_compra))
        elif linha.status in ("Excesso", "Parado") and cobertura is not None:
            alertas.append(AlertaProduto(
                str(linha.codigo), nome, loja, "excesso", 3, estado, velho, data_saldo, cobertura, prazo,
                f"O saldo de {_num(float(estoque), 0)} un. em {saldo_txt} cobre {_dias(cobertura)} "
                f"(status {linha.status}). {base}{aviso_velho}",
                periodo, "Avaliar pausar novas compras e ações para dar giro; nada é alterado no ERP."))
        elif not linha.demanda_estimavel:
            alertas.append(AlertaProduto(
                str(linha.codigo), nome, loja, "dados", 4, estado, velho, data_saldo, None, prazo,
                "Sem dias elegíveis na janela: demanda não estimável. Ausência de venda não prova ausência de "
                f"demanda.{aviso_velho}", periodo, "Revisar histórico e disponibilidade antes de decidir."))
    # Mais urgente primeiro; entre iguais, menor cobertura e nome para ordem estável.
    alertas.sort(key=lambda a: (a.prioridade, a.cobertura_liquida_dias if a.cobertura_liquida_dias is not None
                                else float("inf"), a.produto, a.loja))
    return alertas[:limite]
