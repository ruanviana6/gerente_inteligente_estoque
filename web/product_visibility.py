"""Controle de visibilidade de produtos somente no app (persistido no Supabase).

Inativar um produto aqui oculta o SKU nas visões analíticas e operacionais do app
sem nunca enviar escrita ao GestãoClick (integração estritamente somente leitura).
"""
from __future__ import annotations

from decimal import Decimal
from typing import Any

import pandas as pd
import streamlit as st

from web.errors import AppError, AuthenticationError, AuthorizationError
from web.theme import metric_card


def _norm(valor: Any) -> str:
    """Normaliza identificadores de produto/SKU para comparação consistente."""
    if valor is None:
        return ""
    texto = str(valor).strip()
    if texto.casefold() in {"", "none", "nan", "não informado"}:
        return ""
    return texto.casefold()


def listar_produtos_inativos(auth: Any) -> list[dict[str, Any]]:
    """Consulta os produtos inativados no app para a organização atual."""
    if auth is None or not hasattr(auth, "rpc"):
        return []
    try:
        bruto = auth.rpc("inactive_products_list", {}, "inventory.view")
    except (AuthenticationError, AuthorizationError):
        return []
    except (AppError, AttributeError, KeyError, TypeError, ValueError):
        return []
    if not isinstance(bruto, list):
        return []
    return [item for item in bruto if isinstance(item, dict) and item.get("product_id")]


def chaves_inativas(inativos: list[dict[str, Any]]) -> set[str]:
    """Extrai o conjunto normalizado de IDs e códigos internos inativos."""
    chaves: set[str] = set()
    for item in inativos:
        pid = _norm(item.get("product_id"))
        cod = _norm(item.get("codigo_interno"))
        if pid:
            chaves.add(pid)
        if cod:
            chaves.add(cod)
    return chaves


def obter_chaves_inativas(auth: Any) -> set[str]:
    """Atalho seguro para obter o conjunto de chaves inativas da organização."""
    return chaves_inativas(listar_produtos_inativos(auth))


def salvar_visibilidade_produtos(auth: Any, alteracoes: list[dict[str, Any]]) -> dict[str, Any]:
    """Persiste no Supabase as alterações de inativação/reativação."""
    if not alteracoes:
        return {"inactivated": 0, "reactivated": 0, "total_inactive": 0}
    resultado = auth.rpc("inactive_products_set", {"p_items": alteracoes}, "parameters.edit")
    return resultado if isinstance(resultado, dict) else {}


def _linha_foto_inativa(row: dict[str, Any], inativos: set[str]) -> bool:
    """Retorna True se o produto da fotografia estiver inativo no app."""
    if not inativos:
        return False
    pid = _norm(row.get("Produto (ID)"))
    cod = _norm(row.get("Código interno"))
    return (pid in inativos) or (cod in inativos)


def filtrar_fotografia_ativos(foto: dict[str, Any] | None, inativos: set[str]) -> dict[str, Any] | None:
    """Remove produtos inativos da fotografia do catálogo e recalcula o total."""
    if foto is None or not inativos:
        return foto
    originais = foto.get("rows") or []
    ativas = [row for row in originais if not _linha_foto_inativa(row, inativos)]
    ocultos = len(originais) - len(ativas)
    if ocultos == 0:
        return foto
    total = sum(
        (Decimal(str(row.get("Saldo na fotografia (não atual)", 0))) for row in ativas),
        Decimal(0),
    )
    return {
        **foto,
        "rows": ativas,
        "total_stock": total,
        "inactive_hidden": ocultos,
    }


def aplicar_filtro_inativos_foto(auth: Any, foto: dict[str, Any] | None) -> dict[str, Any] | None:
    """Consulta os produtos inativos no Supabase e filtra a fotografia do catálogo."""
    if foto is None:
        return None
    return filtrar_fotografia_ativos(foto, obter_chaves_inativas(auth))


def filtrar_linhas_vendas_ativas(linhas: list[dict[str, Any]], inativos: set[str]) -> list[dict[str, Any]]:
    """Remove linhas de venda sincronizadas pertencentes a produtos inativos."""
    if not linhas or not inativos:
        return linhas
    return [
        linha
        for linha in linhas
        if _norm(linha.get("product_id")) not in inativos
        and _norm(linha.get("sku")) not in inativos
    ]


def filtrar_dataframe_ativos(df: pd.DataFrame, inativos: set[str]) -> pd.DataFrame:
    """Remove linhas de produtos inativos de DataFrames de painel/estoque/relatórios."""
    if df is None or df.empty or not inativos:
        return df
    colunas_id = [
        col
        for col in ("codigo", "sku", "Produto (ID)", "Código interno", "product_id", "ID")
        if col in df.columns
    ]
    if not colunas_id:
        return df
    mascara_inativa = pd.Series(False, index=df.index)
    for col in colunas_id:
        mascara_inativa = mascara_inativa | df[col].map(lambda v: _norm(v) in inativos)
    return df.loc[~mascara_inativa].copy()


def filtrar_linhas_estoque_direto(linhas: list[dict[str, Any]], inativos: set[str]) -> list[dict[str, Any]]:
    """Remove produtos inativos das linhas do painel de estoque direto."""
    if not linhas or not inativos:
        return linhas
    return [
        linha
        for linha in linhas
        if _norm(linha.get("ID")) not in inativos
        and _norm(linha.get("Código")) not in inativos
        and _norm(linha.get("Produto (ID)")) not in inativos
        and _norm(linha.get("Código interno")) not in inativos
    ]


def painel_visibilidade_produtos(servico: Any, contexto: Any) -> None:
    """Subaba da Administração para inativar ou reativar produtos somente no app."""
    from web.real_catalog_stock_page import consultar_catalogo_real

    st.subheader("Produtos no app (ativar / inativar)")
    st.caption(
        "Selecione os produtos que deseja ocultar das abas do app. "
        "A configuração fica salva no Supabase da sua conta e não altera nada no GestãoClick."
    )

    inativos_lista = listar_produtos_inativos(servico.auth)
    inativos_por_id = {str(item["product_id"]).strip(): item for item in inativos_lista}

    foto = None
    try:
        foto = consultar_catalogo_real(servico.auth)
    except (AuthenticationError, AuthorizationError):
        foto = None
    except Exception:
        foto = None

    registros: list[dict[str, Any]] = []
    vistos: set[str] = set()
    for row in (foto or {}).get("rows") or []:
        pid = str(row.get("Produto (ID)") or "").strip()
        if not pid:
            continue
        vistos.add(pid)
        cod = str(row.get("Código interno") or "").strip()
        cod_limpo = "" if cod.casefold() == "não informado" else cod
        registros.append({
            "Inativo no app": pid in inativos_por_id,
            "Produto": str(row.get("Produto") or pid),
            "Categoria": str(row.get("Categoria") or "Não informada"),
            "Código": cod_limpo,
            "ID": pid,
            "Saldo": float(row.get("Saldo na fotografia (não atual)", 0.0)),
        })

    # Inclui produtos inativados anteriormente que não estão na fotografia atual para permitir reativação.
    for pid, item in inativos_por_id.items():
        if pid in vistos:
            continue
        registros.append({
            "Inativo no app": True,
            "Produto": str(item.get("product_name") or pid),
            "Categoria": "Fora do catálogo atual",
            "Código": str(item.get("codigo_interno") or ""),
            "ID": pid,
            "Saldo": 0.0,
        })

    if not registros:
        st.info(
            "Nenhum produto sincronizado encontrado no Supabase ainda. "
            "Assim que o catálogo for sincronizado, você poderá inativar ou reativar itens aqui."
        )
        return

    registros.sort(key=lambda r: (not r["Inativo no app"], r["Produto"].casefold(), r["ID"]))
    total_inativos = sum(1 for r in registros if r["Inativo no app"])
    total_ativos = len(registros) - total_inativos

    k1, k2 = st.columns(2, gap="small")
    with k1:
        metric_card(
            "Produtos ativos no app",
            str(total_ativos),
            key="vis_kpi_ativos",
            note="Visíveis em Visão Geral, Estoque, Reposição e Comercial",
            tone="success",
            width="stretch",
        )
    with k2:
        metric_card(
            "Produtos inativos (ocultos)",
            str(total_inativos),
            key="vis_kpi_inativos",
            note="Salvos no Supabase até serem reativados",
            tone="warning" if total_inativos else "neutral",
            width="stretch",
        )

    c_busca, c_filtro = st.columns([2.4, 1.2], gap="small", vertical_alignment="bottom")
    with c_busca:
        busca = st.text_input(
            "Buscar produto",
            placeholder="Filtrar por nome, código ou ID…",
            key="admin_vis_busca",
        ).strip().casefold()
    with c_filtro:
        filtro = st.selectbox(
            "Mostrar",
            ["Todos", "Somente ativos", "Somente inativos"],
            key="admin_vis_filtro",
        )

    filtrados = [
        r for r in registros
        if (
            filtro == "Todos"
            or (filtro == "Somente ativos" and not r["Inativo no app"])
            or (filtro == "Somente inativos" and r["Inativo no app"])
        )
        and (
            not busca
            or busca in r["Produto"].casefold()
            or busca in r["Código"].casefold()
            or busca in r["ID"].casefold()
            or busca in r["Categoria"].casefold()
        )
    ]

    if not filtrados:
        st.info("Nenhum produto corresponde ao filtro informado.")
        return

    df_original = pd.DataFrame(filtrados)
    editado = st.data_editor(
        df_original,
        hide_index=True,
        width="stretch",
        key=f"admin_vis_editor_{filtro}_{busca}",
        disabled=["Produto", "Categoria", "Código", "ID", "Saldo"],
        column_config={
            "Inativo no app": st.column_config.CheckboxColumn(
                "Inativo no app",
                help="Marque para ocultar este produto nas demais abas do app.",
            ),
            "Saldo": st.column_config.NumberColumn("Saldo", format="%.0f"),
        },
    )

    alteracoes: list[dict[str, Any]] = []
    for (_, orig), (_, novo) in zip(df_original.iterrows(), editado.iterrows(), strict=True):
        antes = bool(orig["Inativo no app"])
        depois = bool(novo["Inativo no app"])
        if antes != depois:
            item_payload: dict[str, Any] = {
                "product_id": str(orig["ID"]),
                "inactive": depois,
            }
            if orig["Código"]:
                item_payload["codigo_interno"] = str(orig["Código"])
            if orig["Produto"]:
                item_payload["product_name"] = str(orig["Produto"])[:200]
            alteracoes.append(item_payload)

    b1, b2 = st.columns([1.4, 1.0], gap="small")
    with b1:
        if st.button(
            f"Salvar alterações ({len(alteracoes)})" if alteracoes else "Salvar alterações",
            key="admin_vis_salvar",
            type="primary",
            disabled=not alteracoes,
            width="stretch",
        ):
            res = salvar_visibilidade_produtos(servico.auth, alteracoes)
            st.success(
                f"Configuração salva no Supabase: {res.get('inactivated', 0)} inativado(s), "
                f"{res.get('reactivated', 0)} reativado(s). Total ocultos: {res.get('total_inactive', 0)}."
            )
            st.rerun()
    with b2:
        if total_inativos > 0 and st.button(
            f"Reativar todos ({total_inativos})",
            key="admin_vis_reativar_todos",
            width="stretch",
        ):
            reativar = [
                {"product_id": str(item["product_id"]), "inactive": False}
                for item in inativos_lista
            ]
            salvar_visibilidade_produtos(servico.auth, reativar)
            st.success("Todos os produtos foram reativados no app.")
            st.rerun()
