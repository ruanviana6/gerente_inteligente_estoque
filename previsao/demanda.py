"""Previsão de demanda avaliável: referência simples primeiro, complexidade só se provar valor.

Este módulo é puro (sem rede, banco ou Streamlit) e deve ser chamado em processos
explícitos, nunca durante a navegação. Regras principais:

* A referência é a média móvel dos últimos ``janela`` dias corridos, sem os dias de
  ruptura comprovada (mesmo critério do motor, para painel e previsão coincidirem).
* Dias de ruptura comprovada não entram como "demanda zero": são excluídos do
  treino e janelas de avaliação que os contenham são descartadas, pois a venda
  observada naquele período foi limitada pelo saldo.
* Demanda intermitente (muitos dias sem venda) é classificada pelo critério de
  Syntetos-Boylan (ADI e CV²) e, nesse caso, o método de Croston/SBA concorre
  com a referência.
* Qualquer método alternativo só substitui a referência se reduzir o erro
  (WAPE) em origens POSTERIORES ao treino, com margem mínima. Empate ou dúvida
  mantém a média móvel.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Sequence

import numpy as np

# Limiares clássicos de Syntetos-Boylan para classificar o padrão de demanda.
ADI_INTERMITENTE = 1.32
CV2_IRREGULAR = 0.49
# Mínimos para falar em erro observado; abaixo disso a previsão é só indicativa.
MIN_DIAS_ELEGIVEIS = 28
MIN_ORIGENS_BACKTEST = 3
# Ganho relativo mínimo de WAPE para trocar a referência por um método complexo.
GANHO_MINIMO_TROCA = 0.05


@dataclass(frozen=True)
class AvaliacaoBacktest:
    """Erro observado de um método em origens posteriores ao treino de cada uma."""

    metodo: str
    origens: int
    wape: float | None
    vies: float | None


@dataclass(frozen=True)
class Previsao:
    """Resultado explicável de uma previsão por produto e horizonte."""

    horizonte_dias: int
    demanda_esperada: float | None
    metodo: str
    padrao: str
    historico_dias: int
    dias_elegiveis: int
    dias_ruptura: int
    avaliacao: AvaliacaoBacktest | None
    referencia: AvaliacaoBacktest | None
    limitacoes: tuple[str, ...]
    motivo_insuficiente: str | None = None


def classificar_padrao(demanda_elegivel: Sequence[float]) -> str:
    """Classifica em regular, errática, intermitente ou irregular (lumpy).

    ADI é o intervalo médio entre dias com venda; CV² é o coeficiente de variação
    ao quadrado só dos tamanhos de venda positivos. Sem vendas positivas, o padrão
    é "sem vendas", que NÃO prova ausência de demanda.
    """
    valores = np.asarray(list(demanda_elegivel), dtype=float)
    positivos = valores[valores > 0]
    if len(valores) == 0 or len(positivos) == 0:
        return "sem vendas"
    adi = len(valores) / len(positivos)
    media = positivos.mean()
    cv2 = float((positivos.std() / media) ** 2) if media > 0 else 0.0
    if adi < ADI_INTERMITENTE:
        return "errática" if cv2 >= CV2_IRREGULAR else "regular"
    return "irregular" if cv2 >= CV2_IRREGULAR else "intermitente"


def media_movel(valores: Sequence[float], janela: int) -> float:
    """Média diária das últimas ``janela`` observações (referência reproduzível)."""
    if janela <= 0:
        raise ValueError("A janela da média móvel deve ser positiva.")
    ultimos = list(valores)[-janela:]
    return float(np.mean(ultimos)) if ultimos else 0.0


def media_movel_calendario(vendas: Sequence[float], ruptura: Sequence[bool], janela: int) -> float:
    """Média diária dos últimos ``janela`` dias CORRIDOS, sem os dias de ruptura comprovada.

    É o mesmo critério do motor (``medias_por_produto``): o denominador são os dias
    elegíveis da janela de calendário, então painel e previsão não divergem.
    """
    if janela <= 0:
        raise ValueError("A janela da média móvel deve ser positiva.")
    ultimos = [v for v, r in zip(list(vendas)[-janela:], list(ruptura)[-janela:]) if not r]
    return float(np.mean(ultimos)) if ultimos else 0.0


def croston_sba(valores: Sequence[float], alfa: float = 0.1) -> float:
    """Taxa diária por Croston com correção de Syntetos-Boylan (SBA).

    Suaviza separadamente o tamanho das vendas e o intervalo entre elas. O fator
    (1 - alfa/2) reduz o viés conhecido do Croston original.
    """
    tamanho = intervalo = None
    desde_ultima = 1
    for valor in valores:
        if valor > 0:
            if tamanho is None:
                tamanho, intervalo = float(valor), float(desde_ultima)
            else:
                tamanho += alfa * (valor - tamanho)
                intervalo += alfa * (desde_ultima - intervalo)
            desde_ultima = 1
        else:
            desde_ultima += 1
    if tamanho is None or not intervalo:
        return 0.0
    return (1 - alfa / 2) * tamanho / intervalo


def _prever_taxa(metodo: str, vendas: Sequence[float], ruptura: Sequence[bool], janela: int) -> float:
    """Taxa diária prevista pelo método nomeado, usando apenas o treino dado."""
    if metodo == "media_movel":
        return media_movel_calendario(vendas, ruptura, janela)
    if metodo == "croston_sba":
        return croston_sba([v for v, r in zip(vendas, ruptura) if not r])
    raise ValueError(f"Método desconhecido: {metodo}")


def avaliar_backtest(
    metodo: str, vendas: Sequence[float], ruptura: Sequence[bool],
    horizonte: int, janela: int, min_treino: int = MIN_DIAS_ELEGIVEIS,
) -> AvaliacaoBacktest:
    """Avalia o método com origem móvel: treina só no passado e mede o futuro.

    Para cada origem t, o treino usa apenas dias elegíveis (sem ruptura) até t e a
    meta é a soma real das vendas em (t, t+horizonte]. Janelas-alvo com qualquer
    dia de ruptura são descartadas: a venda ali foi limitada pelo saldo.
    """
    total = len(vendas)
    erros_abs = reais = erros = 0.0
    origens = 0
    # Passo igual ao horizonte evita janelas-alvo sobrepostas contadas duas vezes.
    for t in range(min_treino, total - horizonte + 1, horizonte):
        alvo = slice(t, t + horizonte)
        if any(ruptura[alvo]):
            continue
        if sum(1 for r in ruptura[:t] if not r) < min_treino:
            continue
        previsto = _prever_taxa(metodo, vendas[:t], ruptura[:t], janela) * horizonte
        real = float(sum(vendas[alvo]))
        erros_abs += abs(previsto - real)
        erros += previsto - real
        reais += real
        origens += 1
    if origens == 0 or reais <= 0:
        return AvaliacaoBacktest(metodo, origens, None, None)
    return AvaliacaoBacktest(metodo, origens, erros_abs / reais, erros / reais)


def prever_demanda(
    vendas: Sequence[float], ruptura: Sequence[bool], horizonte: int, janela: int = 30,
) -> Previsao:
    """Prevê a demanda do horizonte e informa método, erro observado e limitações.

    ``vendas`` e ``ruptura`` são séries diárias alinhadas (mais antigo primeiro).
    O horizonte deve ser alinhado ao prazo de abastecimento do produto.
    """
    if horizonte <= 0 or len(vendas) != len(ruptura):
        raise ValueError("Horizonte positivo e séries alinhadas são obrigatórios.")
    vendas = [float(v) for v in vendas]
    ruptura = [bool(r) for r in ruptura]
    elegivel = [v for v, r in zip(vendas, ruptura) if not r]
    dias_ruptura = len(vendas) - len(elegivel)
    padrao = classificar_padrao(elegivel)
    limitacoes: list[str] = []
    if dias_ruptura:
        limitacoes.append(f"{dias_ruptura} dia(s) de ruptura excluídos; a demanda perdida não é estimada.")
    if len(elegivel) < MIN_DIAS_ELEGIVEIS:
        return Previsao(horizonte, None, "indisponível", padrao, len(vendas), len(elegivel), dias_ruptura,
                        None, None, tuple(limitacoes),
                        f"Apenas {len(elegivel)} dia(s) elegíveis; são necessários {MIN_DIAS_ELEGIVEIS}.")
    if padrao == "sem vendas":
        return Previsao(horizonte, None, "indisponível", padrao, len(vendas), len(elegivel), dias_ruptura,
                        None, None, tuple(limitacoes),
                        "Sem venda positiva no histórico elegível; isso não prova ausência de demanda.")
    referencia = avaliar_backtest("media_movel", vendas, ruptura, horizonte, janela)
    escolhido, avaliacao = "media_movel", referencia
    if padrao in ("intermitente", "irregular"):
        alternativa = avaliar_backtest("croston_sba", vendas, ruptura, horizonte, janela)
        if (alternativa.wape is not None and referencia.wape is not None
                and alternativa.origens >= MIN_ORIGENS_BACKTEST
                and alternativa.wape <= referencia.wape * (1 - GANHO_MINIMO_TROCA)):
            escolhido, avaliacao = "croston_sba", alternativa
        else:
            limitacoes.append("Croston/SBA avaliado e não superou a média móvel; mantida a referência simples.")
    if avaliacao.wape is None or avaliacao.origens < MIN_ORIGENS_BACKTEST:
        limitacoes.append("Histórico curto para medir o erro com segurança; use a previsão como indicativa.")
    if padrao in ("intermitente", "irregular"):
        limitacoes.append("Demanda intermitente: o erro percentual por período curto tende a ser alto.")
    taxa = _prever_taxa(escolhido, vendas, ruptura, janela)
    esperada = taxa * horizonte
    if not math.isfinite(esperada):
        raise ValueError("A previsão não é finita.")
    return Previsao(horizonte, esperada, escolhido, padrao, len(vendas), len(elegivel), dias_ruptura,
                    avaliacao, referencia, tuple(limitacoes))
