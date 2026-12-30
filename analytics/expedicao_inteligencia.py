"""Inteligência pura da Expedição: aging em dias úteis, tempos reais e divergências.

Mantém regras determinísticas e agregações fora da camada Streamlit (`web/`),
sempre preservando a regra de honestidade: nunca inventar tempos de separação,
despacho ou acuracidade quando não houver registros confirmados no Supabase.
"""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

FUSO_FORTALEZA = ZoneInfo("America/Fortaleza")

_ROTULOS_STATUS = {
    "potential": "Em andamento (6548069)",
    "separating": "Em separação (6548068)",
    "completed": "Concretizada (6548070)",
}


def parse_data_fortaleza(valor: Any) -> date | None:
    """Converte data ISO (YYYY-MM-DD) ou timestamp ISO para date no fuso de Fortaleza."""
    if not valor:
        return None
    if isinstance(valor, datetime):
        return (valor.astimezone(FUSO_FORTALEZA) if valor.tzinfo else valor).date()
    if isinstance(valor, date):
        return valor
    texto = str(valor).strip()
    if not texto:
        return None
    try:
        if len(texto) == 10 and texto[4] == "-" and texto[7] == "-":
            return date.fromisoformat(texto)
        dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        return (dt.astimezone(FUSO_FORTALEZA) if dt.tzinfo else dt).date()
    except ValueError:
        return None


def parse_timestamp_fortaleza(valor: Any) -> datetime | None:
    """Converte timestamp ISO para datetime com fuso de Fortaleza."""
    if not valor:
        return None
    if isinstance(valor, datetime):
        return valor.astimezone(FUSO_FORTALEZA) if valor.tzinfo else valor.replace(tzinfo=FUSO_FORTALEZA)
    texto = str(valor).strip()
    if not texto:
        return None
    try:
        dt = datetime.fromisoformat(texto.replace("Z", "+00:00"))
        return dt.astimezone(FUSO_FORTALEZA) if dt.tzinfo else dt.replace(tzinfo=FUSO_FORTALEZA)
    except ValueError:
        return None


def dias_uteis_entre(inicio: date | None, fim: date | None) -> int:
    """Conta dias úteis (seg–sex) decorridos entre `inicio` (exclusivo) e `fim` (inclusivo)."""
    if inicio is None or fim is None or fim <= inicio:
        return 0
    total = 0
    cursor = inicio + timedelta(days=1)
    while cursor <= fim:
        if cursor.weekday() < 5:
            total += 1
        cursor += timedelta(days=1)
    return total


def classificar_aging(dias_uteis: int) -> tuple[str, str]:
    """Classifica o aging em dias úteis em (faixa, tom_visual)."""
    if dias_uteis <= 1:
        return ("No prazo (0–1d)", "success")
    if dias_uteis <= 3:
        return ("Atenção (2–3d)", "warning")
    return ("Crítico (4+ d)", "danger")


def calcular_aging_pedido(linha: dict[str, Any], *, hoje: date | None = None) -> int:
    """Calcula o aging em dias úteis desde `data_pedido` até `hoje` (Fortaleza)."""
    referencia = hoje or datetime.now(FUSO_FORTALEZA).date()
    inicio = parse_data_fortaleza(linha.get("data_pedido")) or parse_data_fortaleza(linha.get("em_separacao_em"))
    return dias_uteis_entre(inicio, referencia)


def resumir_expedicao_operacional(
    fila_aguardando: list[dict[str, Any]],
    fila_despachados: list[dict[str, Any]],
    *,
    hoje: date | None = None,
) -> dict[str, Any]:
    """Consolida aging da fila ativa e indicadores reais apenas sobre despachos confirmados."""
    ref = hoje or datetime.now(FUSO_FORTALEZA).date()

    faixas = {"no_prazo": 0, "atencao": 0, "critico": 0}
    agings: list[int] = []
    prontos = 0
    a_separar = 0

    for item in fila_aguardando or []:
        dias = calcular_aging_pedido(item, hoje=ref)
        agings.append(dias)
        if dias <= 1:
            faixas["no_prazo"] += 1
        elif dias <= 3:
            faixas["atencao"] += 1
        else:
            faixas["critico"] += 1
        if item.get("separado_em"):
            prontos += 1
        else:
            a_separar += 1

    aging_medio = round(sum(agings) / len(agings), 1) if agings else 0.0
    aging_max = max(agings) if agings else 0

    # Indicadores de atendimento e tempos reais: somente sobre registros confirmados
    despachados = [d for d in (fila_despachados or []) if d.get("despachado_em")]
    horas_separacao: list[float] = []
    dias_despacho: list[int] = []
    no_prazo_despacho = 0
    com_data_pedido = 0

    for reg in despachados:
        dt_desp = parse_timestamp_fortaleza(reg.get("despachado_em"))
        dt_sep = parse_timestamp_fortaleza(reg.get("separado_em"))
        dt_em_sep = parse_timestamp_fortaleza(reg.get("em_separacao_em"))
        if dt_sep and dt_em_sep and dt_sep >= dt_em_sep:
            horas_separacao.append((dt_sep - dt_em_sep).total_seconds() / 3600.0)
        d_ped = parse_data_fortaleza(reg.get("data_pedido"))
        if d_ped and dt_desp:
            com_data_pedido += 1
            du = dias_uteis_entre(d_ped, dt_desp.date())
            dias_despacho.append(du)
            if du <= 2:
                no_prazo_despacho += 1

    return {
        "total_fila": len(fila_aguardando or []),
        "prontos": prontos,
        "a_separar": a_separar,
        "aging_medio_dias_uteis": aging_medio,
        "aging_max_dias_uteis": aging_max,
        "faixas": faixas,
        "total_despachados_confirmados": len(despachados),
        "tempo_medio_separacao_horas": (
            round(sum(horas_separacao) / len(horas_separacao), 1) if horas_separacao else None
        ),
        "tempo_medio_despacho_dias_uteis": (
            round(sum(dias_despacho) / len(dias_despacho), 1) if dias_despacho else None
        ),
        "taxa_no_prazo_pct": (
            round(100.0 * no_prazo_despacho / com_data_pedido, 1) if com_data_pedido else None
        ),
    }


def detectar_skus_sem_categoria(linhas_catalogo: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Extrai produtos do catálogo sincronizado sem categoria preenchida no GestãoClick."""
    sem_cat: list[dict[str, Any]] = []
    for row in linhas_catalogo or []:
        cat = str(row.get("Categoria") or row.get("category_name") or "").strip()
        if not cat or cat.lower() in {"sem categoria", "nenhuma", "-", "—", "none", "null"}:
            saldo_raw = row.get("Saldo na fotografia (não atual)", row.get("stock_qty", 0))
            try:
                saldo = float(saldo_raw or 0)
            except (TypeError, ValueError):
                saldo = 0.0
            sem_cat.append({
                "Código interno": str(row.get("Código interno") or row.get("codigo_interno") or "—").strip() or "—",
                "Produto": str(row.get("Produto") or row.get("product_name") or "Sem nome").strip(),
                "Saldo atual": int(round(saldo)),
                "Ação sugerida": "Preencher categoria no GestãoClick",
            })
    return sorted(sem_cat, key=lambda r: (-r["Saldo atual"], r["Produto"].lower()))


def montar_linha_tempo_pedido(historico: dict[str, Any] | None) -> list[dict[str, str]]:
    """Constrói eventos cronológicos reais a partir do retorno de `expedicao_historico_pedido`."""
    if not isinstance(historico, dict):
        return []
    eventos: list[dict[str, str]] = []

    def _fmt_data(val: Any) -> str:
        d = parse_data_fortaleza(val)
        return d.strftime("%d/%m/%Y") if d else "—"

    def _fmt_dt(val: Any) -> str:
        dt = parse_timestamp_fortaleza(val)
        return dt.strftime("%d/%m/%Y %H:%M") if dt else "—"

    if historico.get("data_pedido"):
        eventos.append({
            "Etapa": "Entrada do pedido (GestãoClick)",
            "Quando (Fortaleza)": _fmt_data(historico.get("data_pedido")),
            "Detalhe": f"Prazo previsto: {_fmt_data(historico.get('prazo_data'))}",
        })

    for st_obs in historico.get("status_observados") or []:
        codigo = str(st_obs.get("status") or "")
        rotulo = _ROTULOS_STATUS.get(codigo, codigo or "Status observado")
        eventos.append({
            "Etapa": f"Status observado: {rotulo}",
            "Quando (Fortaleza)": _fmt_dt(st_obs.get("primeira_observacao")),
            "Detalhe": "Primeira detecção pela sincronização automática",
        })

    conf = historico.get("conferencia")
    if isinstance(conf, dict) and conf.get("atualizado_em"):
        esp = int(round(float(conf.get("itens_esperados") or 0)))
        fez = int(round(float(conf.get("itens_conferidos") or 0)))
        eventos.append({
            "Etapa": "Conferência de itens",
            "Quando (Fortaleza)": _fmt_dt(conf.get("atualizado_em")),
            "Detalhe": f"{fez} de {esp} unidade(s) conferida(s)",
        })

    ocorr = historico.get("ocorrencia")
    if isinstance(ocorr, dict) and ocorr.get("observacao"):
        eventos.append({
            "Etapa": "Ocorrência / observação registrada",
            "Quando (Fortaleza)": _fmt_dt(ocorr.get("atualizado_em")),
            "Detalhe": str(ocorr.get("observacao")),
        })

    exp = historico.get("expedicao")
    if isinstance(exp, dict):
        if exp.get("separado_em"):
            eventos.append({
                "Etapa": "Separação marcada como pronta",
                "Quando (Fortaleza)": _fmt_dt(exp.get("separado_em")),
                "Detalhe": "Liberado para despacho",
            })
        if exp.get("despachado_em"):
            forma = str(exp.get("envio") or "Não informada")
            det = str(exp.get("detalhe") or "").strip()
            eventos.append({
                "Etapa": "Despacho confirmado",
                "Quando (Fortaleza)": _fmt_dt(exp.get("despachado_em")),
                "Detalhe": f"{forma} ({det})" if det else forma,
            })

    return eventos
