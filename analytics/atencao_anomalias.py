"""Central de atenção priorizada e detector determinístico de anomalias operacionais.

Módulo Python puro (sem dependência do Streamlit) que cruza vendas sincronizadas,
catálogo de estoque e fila de expedição do Supabase para destacar apenas o que
exige decisão imediata — sem envolver planejamento de fábrica/produção e sem
inventar dados ausentes.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

from analytics.expedicao_inteligencia import (
    detectar_skus_sem_categoria,
    parse_data_fortaleza,
    resumir_expedicao_operacional,
)
from analytics.giro_abc import (
    analisar_abc_giro_previsao,
    formatar_decimal_br,
    formatar_inteiro_br,
)

FUSO_FORTALEZA = ZoneInfo("America/Fortaleza")

_STATUS_DEMANDA_FECHADA = {"completed", "separating"}


def _qtd_liquida(row: dict[str, Any]) -> float:
    try:
        q = float(row.get("quantity") or 0)
    except (TypeError, ValueError):
        q = 0.0
    try:
        ret = float(row.get("returned_quantity") or 0)
    except (TypeError, ValueError):
        ret = 0.0
    return max(0.0, q - ret)


def _mapa_catalogo(linhas_catalogo: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Indexa o catálogo sincronizado por código interno/SKU normalizado."""
    mapa: dict[str, dict[str, Any]] = {}
    for row in linhas_catalogo or []:
        sku = str(row.get("Código interno") or row.get("codigo_interno") or row.get("sku") or "").strip()
        prod_id = str(row.get("Produto (ID)") or row.get("product_id") or "").strip()
        nome = str(row.get("Produto") or row.get("product_name") or sku or prod_id or "Sem nome").strip()
        saldo_raw = row.get("Saldo na fotografia (não atual)", row.get("stock_qty", 0))
        try:
            saldo = float(saldo_raw or 0)
        except (TypeError, ValueError):
            saldo = 0.0
        info = {"sku": sku or prod_id, "nome": nome, "saldo": saldo}
        if sku:
            mapa[sku.casefold()] = info
        if prod_id and prod_id.casefold() not in mapa:
            mapa[prod_id.casefold()] = info
    return mapa


def detectar_anomalias_operacionais(
    linhas_vendas: list[dict[str, Any]],
    linhas_catalogo: list[dict[str, Any]],
    *,
    hoje: date | None = None,
) -> dict[str, Any]:
    """Detecta picos, quedas com estoque, demanda censurada e pedidos atípicos (7d vs 21d)."""
    datas_validas: list[date] = []
    for row in linhas_vendas or []:
        if str(row.get("status") or "") not in _STATUS_DEMANDA_FECHADA:
            continue
        d = parse_data_fortaleza(row.get("sale_date"))
        if d is not None:
            datas_validas.append(d)

    ref = hoje or (max(datas_validas) if datas_validas else datetime.now(FUSO_FORTALEZA).date())
    inicio_recente = ref - timedelta(days=6)
    inicio_base = ref - timedelta(days=27)
    fim_base = inicio_recente - timedelta(days=1)

    catalogo = _mapa_catalogo(linhas_catalogo)

    vendas_recente: dict[str, float] = defaultdict(float)
    vendas_base: dict[str, float] = defaultdict(float)
    vendas_30d: dict[str, float] = defaultdict(float)
    em_separacao_por_sku: dict[str, float] = defaultdict(float)
    nome_por_sku: dict[str, str] = {}
    sku_original: dict[str, str] = {}

    pedidos_qtd: dict[str, dict[str, Any]] = {}

    for row in linhas_vendas or []:
        status = str(row.get("status") or "")
        if status not in _STATUS_DEMANDA_FECHADA:
            continue
        qtd = _qtd_liquida(row)
        if qtd <= 0:
            continue
        d = parse_data_fortaleza(row.get("sale_date"))
        if d is None or d > ref or d < inicio_base:
            continue

        sku = str(row.get("sku") or row.get("product_id") or "").strip()
        if not sku:
            continue
        chave = sku.casefold()
        sku_original.setdefault(chave, sku)
        cat_info = catalogo.get(chave)
        if cat_info:
            nome_por_sku[chave] = cat_info["nome"]
        elif chave not in nome_por_sku:
            nome_por_sku[chave] = str(row.get("product_name") or sku).strip()

        vendas_30d[chave] += qtd
        if status == "separating":
            em_separacao_por_sku[chave] += qtd
        if inicio_recente <= d <= ref:
            vendas_recente[chave] += qtd
        elif inicio_base <= d <= fim_base:
            vendas_base[chave] += qtd

        doc_id = str(row.get("document_id") or "").strip()
        if doc_id:
            reg = pedidos_qtd.setdefault(
                doc_id,
                {
                    "pedido_codigo": str(row.get("document_code") or doc_id).strip(),
                    "data": d,
                    "unidades": 0.0,
                    "skus": set(),
                    "status": status,
                },
            )
            reg["unidades"] += qtd
            reg["skus"].add(sku)
            if d > reg["data"]:
                reg["data"] = d

    picos: list[dict[str, Any]] = []
    quedas: list[dict[str, Any]] = []
    demanda_censurada: list[dict[str, Any]] = []

    for chave, total_30 in vendas_30d.items():
        rec = vendas_recente.get(chave, 0.0)
        media_sem_base = vendas_base.get(chave, 0.0) / 3.0
        cat_info = catalogo.get(chave)
        saldo = cat_info["saldo"] if cat_info is not None else None
        sku_lbl = sku_original[chave]
        nome_lbl = nome_por_sku.get(chave, sku_lbl)
        em_sep = em_separacao_por_sku.get(chave, 0.0)

        # 1. Pico atípico de demanda (últimos 7d >= 1,8x média semanal dos 21d anteriores)
        if rec >= 10 and media_sem_base >= 3 and (rec / media_sem_base) >= 1.8:
            variacao_pct = round(((rec / media_sem_base) - 1.0) * 100.0, 0)
            picos.append({
                "SKU": sku_lbl,
                "Produto": nome_lbl,
                "Últimos 7d": int(round(rec)),
                "Média sem. (21d)": round(media_sem_base, 1),
                "Variação": f"+{int(variacao_pct)}%",
                "Saldo atual": int(round(saldo)) if saldo is not None else None,
                "_razao": rec / media_sem_base,
            })

        # 2. Queda brusca COM estoque disponível (descarta falta de produto)
        if saldo is not None and saldo > 0 and media_sem_base >= 10 and (rec / media_sem_base) <= 0.45:
            queda_pct = round((1.0 - (rec / media_sem_base)) * 100.0, 0)
            quedas.append({
                "SKU": sku_lbl,
                "Produto": nome_lbl,
                "Últimos 7d": int(round(rec)),
                "Média sem. (21d)": round(media_sem_base, 1),
                "Queda": f"-{int(queda_pct)}%",
                "Saldo atual": int(round(saldo)),
                "_impacto": media_sem_base - rec,
            })

        # 3. Demanda censurada (vendeu na janela mas está zerado agora)
        if saldo is not None and saldo <= 0 and total_30 >= 3:
            causa = (
                f"{int(round(em_sep))} un. em separação na fila"
                if em_sep > 0
                else "Saldo zerado após vendas recentes"
            )
            demanda_censurada.append({
                "SKU": sku_lbl,
                "Produto": nome_lbl,
                "Vendas (28d)": int(round(total_30)),
                "Em separação": int(round(em_sep)),
                "Diagnóstico": causa,
            })

    # 4. Pedidos com quantidade atípica nos últimos 7 dias
    pedidos_atipicos: list[dict[str, Any]] = []
    if len(pedidos_qtd) >= 4:
        med = median([p["unidades"] for p in pedidos_qtd.values()])
        limite = max(20.0, med * 3.0)
        for p in pedidos_qtd.values():
            if inicio_recente <= p["data"] <= ref and p["unidades"] >= limite:
                pedidos_atipicos.append({
                    "Pedido": f"#{p['pedido_codigo']}",
                    "Data": p["data"].strftime("%d/%m/%Y"),
                    "Unidades": int(round(p["unidades"])),
                    "SKUs": len(p["skus"]),
                    "Referência": f"{formatar_decimal_br(p['unidades'] / med if med > 0 else 1.0, 1)}x mediana",
                })

    picos.sort(key=lambda r: (-r["_razao"], -r["Últimos 7d"]))
    quedas.sort(key=lambda r: (-r["_impacto"], r["Últimos 7d"]))
    demanda_censurada.sort(key=lambda r: (-r["Vendas (28d)"], -r["Em separação"]))
    pedidos_atipicos.sort(key=lambda r: -r["Unidades"])

    for r in picos:
        r.pop("_razao", None)
    for r in quedas:
        r.pop("_impacto", None)

    return {
        "referencia": ref.strftime("%d/%m/%Y"),
        "picos": picos[:15],
        "quedas": quedas[:15],
        "demanda_censurada": demanda_censurada[:15],
        "pedidos_atipicos": pedidos_atipicos[:10],
        "total": len(picos) + len(quedas) + len(demanda_censurada) + len(pedidos_atipicos),
    }


def montar_central_atencao(
    linhas_vendas: list[dict[str, Any]],
    linhas_catalogo: list[dict[str, Any]],
    fila_expedicao: list[dict[str, Any]],
    *,
    hoje: date | None = None,
) -> dict[str, Any]:
    """Monta até 4 cards priorizados (o quê, por quê, impacto e ação) + anomalias."""
    anomalias = detectar_anomalias_operacionais(linhas_vendas, linhas_catalogo, hoje=hoje)
    cards: list[dict[str, Any]] = []

    # 1. Risco de ruptura / falta em produtos Classe A (com diagnóstico de causa)
    if linhas_vendas and linhas_catalogo:
        analise = analisar_abc_giro_previsao(
            linhas_vendas,
            30,
            catalogo_rows=linhas_catalogo,
            data_referencia=hoje,
        )
        df_skus = analise.skus
        classe_a_risco: list[dict[str, Any]] = []
        if df_skus is not None and not df_skus.empty:
            for row in df_skus.to_dict(orient="records"):
                classe = str(row.get("classe") or "")
                disp = row.get("estoque_disponivel")
                cob = row.get("cobertura_dias")
                zerado = disp is not None and float(disp) <= 0
                cob_baixa = cob is not None and cob == cob and float(cob) < 7.0
                if classe == "A" and (zerado or cob_baixa):
                    classe_a_risco.append(row)
        if classe_a_risco:
            zerados_a = [s for s in classe_a_risco if (s.get("estoque_disponivel") or 0) <= 0]
            com_sep = [s for s in classe_a_risco if (s.get("em_separacao") or 0) > 0]
            exemplos = ", ".join(str(s.get("sku") or s.get("produto") or "") for s in classe_a_risco[:3])
            causas: list[str] = []
            if zerados_a:
                causas.append(f"{len(zerados_a)} já zerado(s)")
            if com_sep:
                causas.append(f"{len(com_sep)} com unidades comprometidas em separação")
            detalhe_causa = " · ".join(causas) if causas else "cobertura abaixo de 7 dias no ritmo atual"
            cards.append({
                "id": "classe_a_risco",
                "prioridade": 1,
                "severidade": "danger" if zerados_a else "warning",
                "titulo": "Produtos Classe A em risco de ruptura",
                "metrica": f"{len(classe_a_risco)} SKU(s)",
                "porque": f"Itens de maior giro ({exemplos}): {detalhe_causa}.",
                "acao_label": "Ver Curva ABC e cobertura",
                "destino_pagina": "Inteligência Comercial",
            })

    # 2. Gargalo na Expedição (aging crítico >= 4 dias úteis)
    if fila_expedicao:
        resumo_exp = resumir_expedicao_operacional(fila_expedicao, [], hoje=hoje)
        criticos = resumo_exp["faixas"]["critico"]
        atencao = resumo_exp["faixas"]["atencao"]
        if criticos > 0 or atencao > 0:
            cards.append({
                "id": "expedicao_aging",
                "prioridade": 2 if criticos > 0 else 4,
                "severidade": "danger" if criticos > 0 else "warning",
                "titulo": "Pedidos parados na expedição",
                "metrica": f"{criticos} crítico(s)" if criticos > 0 else f"{atencao} em atenção",
                "porque": (
                    f"Fila atual com {resumo_exp['total_fila']} pedido(s); "
                    f"mais antigo há {resumo_exp['aging_max_dias_uteis']}d úteis "
                    f"(média {formatar_decimal_br(resumo_exp['aging_medio_dias_uteis'], 1)}d)."
                ),
                "acao_label": "Abrir Expedição",
                "destino_pagina": "Expedição",
            })

    # 3. Anomalias de consumo (picos, quedas com estoque ou pedidos atípicos)
    n_picos = len(anomalias["picos"])
    n_quedas = len(anomalias["quedas"])
    n_atip = len(anomalias["pedidos_atipicos"])
    if n_picos or n_quedas or n_atip:
        partes: list[str] = []
        if n_picos:
            topo = anomalias["picos"][0]
            partes.append(f"{n_picos} pico(s) de venda (ex.: {topo['SKU']} {topo['Variação']})")
        if n_quedas:
            topo_q = anomalias["quedas"][0]
            partes.append(f"{n_quedas} queda(s) com estoque livre (ex.: {topo_q['SKU']} {topo_q['Queda']})")
        if n_atip:
            topo_p = anomalias["pedidos_atipicos"][0]
            partes.append(f"{n_atip} pedido(s) atípico(s) (ex.: {topo_p['Pedido']} com {formatar_inteiro_br(topo_p['Unidades'])} un.)")
        cards.append({
            "id": "anomalias_vendas",
            "prioridade": 3,
            "severidade": "warning",
            "titulo": "Anomalias detectadas (últimos 7d)",
            "metrica": f"{n_picos + n_quedas + n_atip} sinal(is)",
            "porque": "; ".join(partes) + ".",
            "acao_label": "Conferir Inteligência Comercial",
            "destino_pagina": "Inteligência Comercial",
        })

    # 4. Demanda censurada ou qualidade cadastral no ERP
    n_cens = len(anomalias["demanda_censurada"])
    sem_cat = detectar_skus_sem_categoria(linhas_catalogo) if linhas_catalogo else []
    if n_cens > 0:
        ex_c = ", ".join(r["SKU"] for r in anomalias["demanda_censurada"][:3])
        cards.append({
            "id": "demanda_censurada",
            "prioridade": 4,
            "severidade": "warning",
            "titulo": "Demanda censurada (zerados com venda)",
            "metrica": f"{n_cens} SKU(s)",
            "porque": f"Venderam recentemente mas estão sem saldo ({ex_c}); queda de venda não indica perda de interesse.",
            "acao_label": "Abrir Estoque",
            "destino_pagina": "Estoque",
        })
    elif sem_cat:
        cards.append({
            "id": "cadastro_sem_categoria",
            "prioridade": 5,
            "severidade": "info",
            "titulo": "Produtos sem categoria no GestãoClick",
            "metrica": f"{len(sem_cat)} SKU(s)",
            "porque": "Ajustar a categoria no ERP melhora os filtros de estoque e relatórios; a sync atualiza em até 15 min.",
            "acao_label": "Ver em Expedição → Divergências",
            "destino_pagina": "Expedição",
        })

    cards.sort(key=lambda c: c["prioridade"])
    return {
        "cards": cards[:4],
        "anomalias": anomalias,
    }
