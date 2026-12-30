"""Cálculos puros de Curva ABC, giro de estoque, 3 saldos, demanda censurada e previsão 30d.

Sem dependências de Streamlit, rede ou banco de dados. Os valores seguem o
contrato de leitura da Loja 416023 no GestãoClick:
- ``completed`` (6548070) e ``separating`` (6548068) compõem a demanda fechada
  observada e já reduzem o saldo oficial no ERP quando ``separacao_ja_baixa_estoque=True``.
- ``potential`` (6548069) representa demanda potencial aberta: nunca entra na
  Curva ABC nem baixa o saldo oficial.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pandas as pd

_FUSO_FORTALEZA = ZoneInfo("America/Fortaleza")


def _norm_chave(valor: object) -> str:
    """Normaliza IDs e SKUs para cruzamento case-insensitive sem rótulos vazios."""
    if valor is None:
        return ""
    texto = str(valor).strip()
    if texto.casefold() in {"", "none", "nan", "não informado"}:
        return ""
    return texto.casefold()


def _num(valor: object) -> float:
    """Converte entrada numérica de payload em float finito não negativo."""
    try:
        numero = float(valor or 0)
    except (TypeError, ValueError):
        return 0.0
    if not math.isfinite(numero):
        return 0.0
    return numero


def formatar_inteiro_br(valor: float | int) -> str:
    """Formata número inteiro no padrão brasileiro (ex.: 14307 -> '14.307')."""
    numero = int(round(float(valor)))
    if numero == 0:
        return "0"
    return f"{numero:,}".replace(",", ".")


def formatar_decimal_br(valor: float, casas: int = 1) -> str:
    """Formata número decimal no padrão brasileiro (ex.: 1234.5 -> '1.234,5')."""
    if casas < 0:
        raise ValueError("O número de casas decimais não pode ser negativo.")
    texto = f"{float(valor):,.{casas}f}"
    return texto.replace(",", "_").replace(".", ",").replace("_", ".")


def formatar_percentual_br(fracao: float, casas: int = 0) -> str:
    """Formata fração (0..1) como percentual pt-BR (ex.: 0.79 -> '79%')."""
    return f"{formatar_decimal_br(float(fracao) * 100.0, casas)}%"


def formatar_cobertura_br(dias: float | None) -> str:
    """Formata cobertura em dias para leitura rápida em desktop e celular."""
    if dias is None or not math.isfinite(dias):
        return "Sem dado"
    if dias <= 0:
        return "Zerado"
    if dias < 10:
        return f"{formatar_decimal_br(dias, 1)} d"
    return f"{formatar_decimal_br(dias, 0)} d"


def calcular_saldos_sku(
    saldo_erp: float | None,
    em_separacao: float,
    em_andamento: float,
    *,
    separacao_ja_baixa_estoque: bool = True,
) -> dict[str, float | None]:
    """Separa estoque físico, comprometido, potencial e disponível sem baixa dupla.

    Na Loja 416023 (padrão ``separacao_ja_baixa_estoque=True``):
    - ``6548068`` (Em separação) já foi descontado do saldo oficial informado pelo ERP;
      portanto, ``estoque_fisico = saldo_erp + em_separacao`` e ``estoque_disponivel = saldo_erp``.
    - ``6548069`` (Em andamento) não baixa estoque oficial; entra apenas em
      ``disponivel_apos_potencial`` como cenário de sensibilidade.
    """
    sep = max(0.0, _num(em_separacao))
    pot = max(0.0, _num(em_andamento))
    if saldo_erp is None:
        return {
            "estoque_fisico": None,
            "comprometido_confirmado": sep,
            "demanda_potencial": pot,
            "estoque_disponivel": None,
            "disponivel_apos_potencial": None,
        }
    saldo = max(0.0, _num(saldo_erp))
    if separacao_ja_baixa_estoque:
        fisico = saldo + sep
        disponivel = saldo
        apos_potencial = max(0.0, saldo - pot)
    else:
        fisico = saldo
        disponivel = max(0.0, saldo - sep)
        apos_potencial = max(0.0, saldo - sep - pot)
    return {
        "estoque_fisico": fisico,
        "comprometido_confirmado": sep,
        "demanda_potencial": pot,
        "estoque_disponivel": disponivel,
        "disponivel_apos_potencial": apos_potencial,
    }


@dataclass(frozen=True)
class AnaliseComercialOperacional:
    """Resultado consolidado da Curva ABC, giro, 3 saldos e previsão linear 30d."""

    resumo_abc: pd.DataFrame
    skus: pd.DataFrame
    serie_previsao: pd.DataFrame
    total_vendido: float
    dias_janela: int
    media_diaria: float
    previsao_30d: int
    possui_catalogo: bool
    estoque_fisico_total: float | None
    estoque_disponivel_total: float | None
    em_separacao_total: float
    em_andamento_total: float
    cobertura_global_dias: float | None
    giro_global_periodo: float | None
    skus_demanda_censurada: int
    skus_classe_a_risco: int


_COLUNAS_RESUMO_ABC = [
    "Classe",
    "CodigoClasse",
    "SKUs",
    "Unidades",
    "ParticipacaoFrac",
    "Participação",
]
_COLUNAS_SKUS = [
    "sku",
    "product_id",
    "produto",
    "categoria",
    "classe",
    "unidades_vendidas",
    "participacao_frac",
    "media_dia",
    "demanda_30d",
    "estoque_fisico",
    "em_separacao",
    "em_andamento",
    "estoque_disponivel",
    "disponivel_apos_potencial",
    "cobertura_dias",
    "giro_periodo",
    "demanda_censurada",
    "risco_ruptura",
    "alerta",
]
_COLUNAS_SERIE = [
    "dia_num",
    "data",
    "data_iso",
    "data_br",
    "demanda_acumulada",
    "demanda_acumulada_br",
    "estoque_disponivel_ref",
]


def _extrair_data_venda(valor: object) -> date | None:
    if not valor:
        return None
    try:
        return date.fromisoformat(str(valor)[:10])
    except ValueError:
        return None


def _indexar_catalogo(
    catalogo_rows: Sequence[Mapping] | None,
) -> tuple[list[dict], dict[str, int], dict[str, int]]:
    """Indexa a fotografia do catálogo por product_id e codigo_interno normalizados."""
    if not catalogo_rows:
        return [], {}, {}
    itens: list[dict] = []
    por_pid: dict[str, int] = {}
    por_codigo: dict[str, int] = {}
    for row in catalogo_rows:
        pid = str(row.get("Produto (ID)") or row.get("product_id") or "").strip()
        cod_raw = row.get("Código interno") or row.get("codigo_interno") or ""
        cod = str(cod_raw).strip()
        if cod.casefold() == "não informado":
            cod = ""
        nome = str(row.get("Produto") or row.get("nome") or cod or pid).strip()
        cat = str(row.get("Categoria") or row.get("categoria") or "Não informada").strip()
        saldo_raw = row.get("Saldo na fotografia (não atual)")
        if saldo_raw is None:
            saldo_raw = row.get("estoque")
        saldo = None if saldo_raw is None else max(0.0, _num(saldo_raw))
        idx = len(itens)
        itens.append({
            "product_id": pid,
            "codigo_interno": cod,
            "produto": nome or pid or cod,
            "categoria": cat or "Não informada",
            "saldo": saldo,
        })
        pid_norm = _norm_chave(pid)
        cod_norm = _norm_chave(cod)
        if pid_norm and pid_norm not in por_pid:
            por_pid[pid_norm] = idx
        if cod_norm and cod_norm not in por_codigo:
            por_codigo[cod_norm] = idx
    return itens, por_pid, por_codigo


def analisar_abc_giro_previsao(
    linhas: Sequence[Mapping],
    dias_janela: int,
    *,
    catalogo_rows: Sequence[Mapping] | None = None,
    data_referencia: date | None = None,
    horizonte_dias: int = 30,
    separacao_ja_baixa_estoque: bool = True,
    limite_cobertura_critica: float = 14.0,
    dias_ruptura_por_sku: Mapping[str, int] | None = None,
) -> AnaliseComercialOperacional:
    """Consolida Curva ABC, 3 saldos, giro, demanda censurada e série cronológica de previsão."""
    dias_validos = int(dias_janela) if dias_janela and dias_janela > 0 else 0
    horizonte = max(1, int(horizonte_dias))
    cat_itens, por_pid, por_codigo = _indexar_catalogo(catalogo_rows)
    possui_catalogo = bool(cat_itens)

    vendido_por_sku: dict[str, float] = {}
    sep_por_sku: dict[str, float] = {}
    pot_por_sku: dict[str, float] = {}
    meta_por_sku: dict[str, dict[str, str]] = {}
    em_separacao_total = 0.0
    em_andamento_total = 0.0
    ultima_data_venda: date | None = None

    for row in linhas or ():
        status = str(row.get("status") or "").strip().casefold()
        qtd_bruta = _num(row.get("quantity"))
        devolvida = _num(row.get("returned_quantity"))
        qtd = max(0.0, qtd_bruta - devolvida)
        if qtd <= 0:
            continue
        dia = _extrair_data_venda(row.get("sale_date"))
        if dia is not None and (ultima_data_venda is None or dia > ultima_data_venda):
            ultima_data_venda = dia

        sku = str(row.get("sku") or row.get("product_id") or "").strip()
        pid = str(row.get("product_id") or "").strip()
        nome = str(row.get("product_name") or "").strip()
        categoria = str(row.get("category") or "").strip()
        if not sku:
            continue

        if status == "separating":
            em_separacao_total += qtd
            sep_por_sku[sku] = sep_por_sku.get(sku, 0.0) + qtd
            vendido_por_sku[sku] = vendido_por_sku.get(sku, 0.0) + qtd
        elif status == "completed":
            vendido_por_sku[sku] = vendido_por_sku.get(sku, 0.0) + qtd
        elif status == "potential":
            em_andamento_total += qtd
            pot_por_sku[sku] = pot_por_sku.get(sku, 0.0) + qtd
        else:
            continue

        info = meta_por_sku.setdefault(sku, {"product_id": pid, "produto": nome, "categoria": categoria})
        if pid and not info["product_id"]:
            info["product_id"] = pid
        if nome and not info["produto"]:
            info["produto"] = nome
        if categoria and not info["categoria"]:
            info["categoria"] = categoria

    if not vendido_por_sku or dias_validos <= 0:
        estoque_disp_vazio = (
            sum(item["saldo"] for item in cat_itens if item["saldo"] is not None)
            if possui_catalogo
            else None
        )
        saldos_vazios = calcular_saldos_sku(
            estoque_disp_vazio,
            em_separacao_total,
            em_andamento_total,
            separacao_ja_baixa_estoque=separacao_ja_baixa_estoque,
        )
        return AnaliseComercialOperacional(
            resumo_abc=pd.DataFrame(columns=_COLUNAS_RESUMO_ABC),
            skus=pd.DataFrame(columns=_COLUNAS_SKUS),
            serie_previsao=pd.DataFrame(columns=_COLUNAS_SERIE),
            total_vendido=0.0,
            dias_janela=dias_validos,
            media_diaria=0.0,
            previsao_30d=0,
            possui_catalogo=possui_catalogo,
            estoque_fisico_total=saldos_vazios["estoque_fisico"],
            estoque_disponivel_total=saldos_vazios["estoque_disponivel"],
            em_separacao_total=em_separacao_total,
            em_andamento_total=em_andamento_total,
            cobertura_global_dias=None,
            giro_global_periodo=None,
            skus_demanda_censurada=0,
            skus_classe_a_risco=0,
        )

    rupturas_norm: dict[str, int] = {}
    if dias_ruptura_por_sku:
        for k, v in dias_ruptura_por_sku.items():
            kn = _norm_chave(k)
            if kn:
                rupturas_norm[kn] = max(rupturas_norm.get(kn, 0), max(0, int(v)))

    # Ordenação determinística por volume decrescente e SKU ascendente.
    ordenados = sorted(vendido_por_sku.items(), key=lambda par: (-par[1], par[0]))
    total_vendido = sum(vol for _, vol in ordenados)
    acumulado = 0.0

    registros_skus: list[dict] = []
    totais_classe: dict[str, float] = {"A": 0.0, "B": 0.0, "C": 0.0}
    cont_classe: dict[str, int] = {"A": 0, "B": 0, "C": 0}
    skus_demanda_censurada = 0
    skus_classe_a_risco = 0

    for idx, (sku, vol) in enumerate(ordenados):
        acumulado += vol
        frac_acum = acumulado / total_vendido
        # O item líder sempre entra na Classe A mesmo que sozinho ultrapasse 80%.
        if idx == 0 or frac_acum <= 0.80:
            classe = "A"
        elif frac_acum <= 0.95:
            classe = "B"
        else:
            classe = "C"
        totais_classe[classe] += vol
        cont_classe[classe] += 1

        info = meta_por_sku.get(sku, {"product_id": "", "produto": "", "categoria": ""})
        pid_norm = _norm_chave(info["product_id"])
        sku_norm = _norm_chave(sku)

        cat_idx = por_pid.get(pid_norm)
        if cat_idx is None:
            cat_idx = por_codigo.get(sku_norm)
        if cat_idx is None and pid_norm:
            cat_idx = por_codigo.get(pid_norm)
        if cat_idx is None and sku_norm:
            cat_idx = por_pid.get(sku_norm)
        cat_match = cat_itens[cat_idx] if cat_idx is not None else None

        saldo_erp = cat_match["saldo"] if cat_match is not None else None
        em_sep = sep_por_sku.get(sku, 0.0)
        em_pot = pot_por_sku.get(sku, 0.0)
        saldos = calcular_saldos_sku(
            saldo_erp,
            em_sep,
            em_pot,
            separacao_ja_baixa_estoque=separacao_ja_baixa_estoque,
        )
        disp = saldos["estoque_disponivel"]
        media_sku = vol / float(dias_validos)
        demanda_30d_sku = round(media_sku * horizonte)
        cobertura = (disp / media_sku) if (disp is not None and media_sku > 0) else None
        giro = (vol / disp) if (disp is not None and disp > 0) else None

        dias_rup = max(
            rupturas_norm.get(sku_norm, 0),
            rupturas_norm.get(pid_norm, 0),
        )
        censurada = bool(
            dias_rup > 0
            or (disp is not None and disp <= 0 and vol > 0)
        )
        risco = bool(
            disp is not None
            and (disp <= 0 or (cobertura is not None and cobertura <= limite_cobertura_critica))
        )
        if censurada:
            skus_demanda_censurada += 1
        if classe == "A" and risco:
            skus_classe_a_risco += 1

        if censurada:
            alerta = "Zerado · demanda censurada"
        elif risco:
            alerta = "Baixa cobertura"
        elif disp is None:
            alerta = "Sem catálogo"
        else:
            alerta = "Saudável"

        registros_skus.append({
            "sku": sku,
            "product_id": info["product_id"] or (cat_match["product_id"] if cat_match else ""),
            "produto": (cat_match["produto"] if cat_match else "") or info["produto"] or sku,
            "categoria": (cat_match["categoria"] if cat_match else "") or info["categoria"] or "Não informada",
            "classe": classe,
            "unidades_vendidas": float(vol),
            "participacao_frac": float(vol / total_vendido),
            "media_dia": float(media_sku),
            "demanda_30d": int(demanda_30d_sku),
            "estoque_fisico": saldos["estoque_fisico"],
            "em_separacao": float(em_sep),
            "em_andamento": float(em_pot),
            "estoque_disponivel": disp,
            "disponivel_apos_potencial": saldos["disponivel_apos_potencial"],
            "cobertura_dias": cobertura,
            "giro_periodo": giro,
            "demanda_censurada": censurada,
            "risco_ruptura": risco,
            "alerta": alerta,
        })

    resumo_abc = pd.DataFrame({
        "Classe": ["Classe A (Alto giro)", "Classe B (Giro médio)", "Classe C (Baixo giro)"],
        "CodigoClasse": ["A", "B", "C"],
        "SKUs": [cont_classe["A"], cont_classe["B"], cont_classe["C"]],
        "Unidades": [
            int(round(totais_classe["A"])),
            int(round(totais_classe["B"])),
            int(round(totais_classe["C"])),
        ],
        "ParticipacaoFrac": [
            totais_classe["A"] / total_vendido,
            totais_classe["B"] / total_vendido,
            totais_classe["C"] / total_vendido,
        ],
        "Participação": [
            formatar_percentual_br(totais_classe["A"] / total_vendido, 0),
            formatar_percentual_br(totais_classe["B"] / total_vendido, 0),
            formatar_percentual_br(totais_classe["C"] / total_vendido, 0),
        ],
    })

    media_diaria = total_vendido / float(dias_validos)
    previsao_30d = round(media_diaria * horizonte)

    if possui_catalogo:
        soma_saldo_erp = sum(item["saldo"] for item in cat_itens if item["saldo"] is not None)
        saldos_globais = calcular_saldos_sku(
            soma_saldo_erp,
            em_separacao_total,
            em_andamento_total,
            separacao_ja_baixa_estoque=separacao_ja_baixa_estoque,
        )
        estoque_fisico_total = saldos_globais["estoque_fisico"]
        estoque_disponivel_total = saldos_globais["estoque_disponivel"]
        cobertura_global_dias = (
            estoque_disponivel_total / media_diaria
            if estoque_disponivel_total is not None and media_diaria > 0
            else None
        )
        giro_global_periodo = (
            total_vendido / estoque_disponivel_total
            if estoque_disponivel_total is not None and estoque_disponivel_total > 0
            else None
        )
        estoque_ref = int(round(estoque_disponivel_total)) if estoque_disponivel_total is not None else None
    else:
        estoque_fisico_total = None
        estoque_disponivel_total = None
        cobertura_global_dias = None
        giro_global_periodo = None
        estoque_ref = None

    data_base = data_referencia or ultima_data_venda or datetime.now(_FUSO_FORTALEZA).date()
    linhas_serie: list[dict] = []
    for i in range(1, horizonte + 1):
        dia_proj = data_base + timedelta(days=i)
        acum_i = round(media_diaria * i)
        linhas_serie.append({
            "dia_num": i,
            "data": dia_proj,
            "data_iso": dia_proj.isoformat(),
            "data_br": dia_proj.strftime("%d/%m"),
            "demanda_acumulada": int(acum_i),
            "demanda_acumulada_br": formatar_inteiro_br(acum_i),
            "estoque_disponivel_ref": estoque_ref,
        })

    return AnaliseComercialOperacional(
        resumo_abc=resumo_abc,
        skus=pd.DataFrame(registros_skus, columns=_COLUNAS_SKUS),
        serie_previsao=pd.DataFrame(linhas_serie, columns=_COLUNAS_SERIE),
        total_vendido=float(total_vendido),
        dias_janela=dias_validos,
        media_diaria=float(media_diaria),
        previsao_30d=int(previsao_30d),
        possui_catalogo=possui_catalogo,
        estoque_fisico_total=estoque_fisico_total,
        estoque_disponivel_total=estoque_disponivel_total,
        em_separacao_total=float(em_separacao_total),
        em_andamento_total=float(em_andamento_total),
        cobertura_global_dias=cobertura_global_dias,
        giro_global_periodo=giro_global_periodo,
        skus_demanda_censurada=skus_demanda_censurada,
        skus_classe_a_risco=skus_classe_a_risco,
    )
