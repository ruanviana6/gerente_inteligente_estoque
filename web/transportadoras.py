"""Cadastro e consulta rápida de transportadoras e excursões por cidade e estado.

Mantém o visual nativo atual do aplicativo (Streamlit). Os registros são salvos
em um arquivo JSON local por organização; quando executado em nuvem efêmera, use
a exportação CSV para backup ou migre para tabela no Supabase.
"""

from __future__ import annotations

import csv
import io
import json
import unicodedata
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import streamlit as st

from web.theme import metric_card, page_header

FUSO_FORTALEZA = ZoneInfo("America/Fortaleza")

UFS_BRASIL = (
    "AC", "AL", "AP", "AM", "BA", "CE", "DF", "ES", "GO", "MA",
    "MT", "MS", "MG", "PA", "PB", "PR", "PE", "PI", "RJ", "RN",
    "RS", "RO", "RR", "SC", "SP", "SE", "TO",
)

ARQUIVO_PADRAO = Path(__file__).resolve().parents[1] / "data" / "transportadoras.json"


def normalizar_texto(texto: str) -> str:
    """Remove acentos, espaços extras e converte para minúsculas para busca flexível."""
    if not isinstance(texto, str):
        return ""
    decomposicao = unicodedata.normalize("NFKD", texto)
    sem_acentos = "".join(ch for ch in decomposicao if not unicodedata.combining(ch))
    return " ".join(sem_acentos.lower().split())


def separar_itens(texto: str) -> list[str]:
    """Divide uma lista separada por vírgula ou ponto e vírgula, removendo vazios e duplicados."""
    vistos: set[str] = set()
    resultado: list[str] = []
    for parte in str(texto or "").replace(";", ",").split(","):
        limpo = " ".join(parte.strip().split())
        chave = normalizar_texto(limpo)
        if limpo and chave not in vistos:
            vistos.add(chave)
            resultado.append(limpo)
    return resultado


def validar_transportadora(
    nome: str,
    estados: list[str] | tuple[str, ...],
    cidades_texto: str,
    recebimento: str,
    entrega: str,
    endereco: str,
    telefone: str = "",
    observacoes: str = "",
    *,
    registro_id: str | None = None,
) -> dict[str, Any]:
    """Valida e normaliza um registro de transportadora/excursão antes de salvar."""
    nome_limpo = " ".join(str(nome or "").strip().split())
    if not nome_limpo:
        raise ValueError("Informe o nome da transportadora ou excursão.")

    ufs_validas = []
    vistos_uf: set[str] = set()
    for uf in estados or []:
        sigla = str(uf).strip().upper()
        if sigla in UFS_BRASIL and sigla not in vistos_uf:
            vistos_uf.add(sigla)
            ufs_validas.append(sigla)
    if not ufs_validas:
        raise ValueError("Selecione pelo menos um estado (UF) atendido.")

    cidades = separar_itens(cidades_texto)
    if not cidades:
        raise ValueError("Informe pelo menos uma cidade atendida (separada por vírgula).")

    return {
        "id": registro_id or str(uuid.uuid4()),
        "nome": nome_limpo,
        "telefone": " ".join(str(telefone or "").strip().split()),
        "estados": sorted(ufs_validas),
        "cidades": cidades,
        "recebimento": " ".join(str(recebimento or "").strip().split()),
        "entrega": " ".join(str(entrega or "").strip().split()),
        "endereco": " ".join(str(endereco or "").strip().split()),
        "observacoes": str(observacoes or "").strip(),
        "atualizado_em": datetime.now(FUSO_FORTALEZA).strftime("%d/%m/%Y %H:%M"),
    }


def filtrar_transportadoras(
    registros: list[dict[str, Any]],
    *,
    uf: str = "",
    cidade: str = "",
    nome: str = "",
) -> list[dict[str, Any]]:
    """Filtra transportadoras automaticamente por UF, cidade (sem acento) e nome."""
    uf_norm = str(uf or "").strip().upper()
    cidade_norm = normalizar_texto(cidade)
    nome_norm = normalizar_texto(nome)

    filtradas: list[dict[str, Any]] = []
    for item in registros:
        estados = [str(e).strip().upper() for e in item.get("estados", [])]
        if uf_norm and uf_norm != "TODOS" and uf_norm not in estados:
            continue
        if nome_norm and nome_norm not in normalizar_texto(item.get("nome", "")):
            continue
        if cidade_norm:
            cidades_norm = [normalizar_texto(c) for c in item.get("cidades", [])]
            if not any(cidade_norm in c for c in cidades_norm):
                continue
        filtradas.append(item)
    return sorted(filtradas, key=lambda r: normalizar_texto(r.get("nome", "")))


def carregar_transportadoras(caminho: Path | None = None) -> list[dict[str, Any]]:
    """Lê a lista salva em JSON local; se não existir, retorna lista vazia."""
    alvo = caminho or ARQUIVO_PADRAO
    if not alvo.exists():
        return []
    try:
        dados = json.loads(alvo.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    return dados if isinstance(dados, list) else []


def salvar_transportadoras(registros: list[dict[str, Any]], caminho: Path | None = None) -> bool:
    """Grava a lista em JSON local. Retorna False se o disco estiver somente leitura."""
    alvo = caminho or ARQUIVO_PADRAO
    try:
        alvo.parent.mkdir(parents=True, exist_ok=True)
        alvo.write_text(json.dumps(registros, ensure_ascii=False, indent=2), encoding="utf-8")
        return True
    except OSError:
        return False


def gerar_csv_transportadoras(registros: list[dict[str, Any]]) -> bytes:
    """Exporta as transportadoras em CSV UTF-8 para backup ou compartilhamento."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";")
    writer.writerow([
        "Nome", "Telefone", "Estados", "Cidades atendidas",
        "Dias de recebimento", "Dias de entrega", "Endereço / Box",
        "Observações", "Atualizado em",
    ])
    for item in registros:
        writer.writerow([
            item.get("nome", ""),
            item.get("telefone", ""),
            ", ".join(item.get("estados", [])),
            ", ".join(item.get("cidades", [])),
            item.get("recebimento", ""),
            item.get("entrega", ""),
            item.get("endereco", ""),
            item.get("observacoes", ""),
            item.get("atualizado_em", ""),
        ])
    return buffer.getvalue().encode("utf-8-sig")


def _obter_registros() -> list[dict[str, Any]]:
    """Carrega os registros em session_state uma vez e sincroniza após alterações."""
    if "_transportadoras_registros" not in st.session_state:
        st.session_state["_transportadoras_registros"] = carregar_transportadoras()
    return st.session_state["_transportadoras_registros"]


def _persistir_registros(registros: list[dict[str, Any]]) -> None:
    """Atualiza a sessão e tenta salvar em disco, avisando se estiver somente leitura."""
    st.session_state["_transportadoras_registros"] = registros
    if not salvar_transportadoras(registros):
        st.warning(
            "Os dados ficaram salvos nesta sessão, mas não foi possível gravar em disco. "
            "Use o botão Exportar CSV para guardar um backup."
        )


def transportadoras(servico: Any, contexto: Any) -> None:
    """Tela de consulta e cadastro de transportadoras e excursões (aba 9)."""
    page_header(
        "Transportadoras",
        "Consulta rápida de transportadoras e excursões por cidade e estado, além de Correios, motoboy e retirada.",
    )

    registros = _obter_registros()

    # --- Filtros de consulta imediata ---
    col_uf, col_cidade, col_nome, col_limpar = st.columns([1.2, 2.2, 2.0, 0.9])
    with col_uf:
        uf_escolhida = st.selectbox(
            "Estado (UF)",
            options=["Todos", *UFS_BRASIL],
            key="transp_filtro_uf",
        )
    with col_cidade:
        cidade_busca = st.text_input(
            "Cidade do cliente",
            placeholder="Ex.: Sobral, Juazeiro do Norte, Teresina...",
            key="transp_filtro_cidade",
        )
    with col_nome:
        nome_busca = st.text_input(
            "Nome da transportadora",
            placeholder="Buscar excursão ou transportadora...",
            key="transp_filtro_nome",
        )
    with col_limpar:
        st.write("")
        st.write("")
        if st.button("Limpar", key="transp_limpar_filtros", width="stretch"):
            st.session_state["transp_filtro_uf"] = "Todos"
            st.session_state["transp_filtro_cidade"] = ""
            st.session_state["transp_filtro_nome"] = ""
            st.rerun()

    filtradas = filtrar_transportadoras(
        registros,
        uf=uf_escolhida,
        cidade=cidade_busca,
        nome=nome_busca,
    )

    # --- KPIs Stitch ---
    estados_unicos = sorted({uf for item in registros for uf in item.get("estados", [])})
    cidades_unicas = {normalizar_texto(c) for item in registros for c in item.get("cidades", []) if normalizar_texto(c)}
    tk1, tk2, tk3 = st.columns(3, gap="small")
    with tk1:
        metric_card("Transportadoras", str(len(registros)), key="transp_kpi_total", note="Cadastradas na base", tone="info", width="stretch")
    with tk2:
        metric_card("Estados atendidos", str(len(estados_unicos)), key="transp_kpi_ufs", note=", ".join(estados_unicos[:5]) or "Nenhum UF ainda", tone="success", width="stretch")
    with tk3:
        metric_card("Cidades mapeadas", str(len(cidades_unicas)), key="transp_kpi_cidades", note="No filtro atual: " + str(len(filtradas)), tone="warning", width="stretch")

    # --- Resultados da consulta ---
    st.caption(f"{len(filtradas)} de {len(registros)} transportadora(s) / excursão(ões) exibida(s).")
    if not registros:
        st.info(
            "Nenhuma transportadora ou excursão cadastrada ainda. "
            "Abra a seção **Cadastrar nova transportadora / excursão** abaixo para adicionar a primeira."
        )
    elif not filtradas:
        st.warning("Nenhuma transportadora encontrada para essa cidade/estado.")
    else:
        linhas_tabela = [
            {
                "Transportadora / Excursão": item.get("nome", ""),
                "Telefone": item.get("telefone", "") or "—",
                "Estados": ", ".join(item.get("estados", [])),
                "Cidades atendidas": ", ".join(item.get("cidades", [])),
                "Recebimento": item.get("recebimento", "") or "—",
                "Entrega no destino": item.get("entrega", "") or "—",
                "Endereço / Box": item.get("endereco", "") or "—",
                "Observações": item.get("observacoes", "") or "—",
                "Atualizado em": item.get("atualizado_em", "") or "—",
            }
            for item in filtradas
        ]
        st.dataframe(linhas_tabela, hide_index=True, width="stretch")

        st.download_button(
            "Exportar lista filtrada (CSV)",
            data=gerar_csv_transportadoras(filtradas),
            file_name="transportadoras_flatter.csv",
            mime="text/csv",
            key="transp_exportar_csv",
        )

    # --- Cadastro de nova transportadora ---
    with st.expander("Cadastrar nova transportadora / excursão", expanded=not registros):
        with st.form("form_nova_transportadora", clear_on_submit=True):
            c1, c2 = st.columns([2, 1])
            with c1:
                novo_nome = st.text_input("Nome da transportadora / excursão *")
            with c2:
                novo_telefone = st.text_input("Telefone / WhatsApp", placeholder="(85) 99999-9999")
            c3, c4 = st.columns([1.3, 2.7])
            with c3:
                novos_estados = st.multiselect("Estados atendidos (UF) *", options=list(UFS_BRASIL))
            with c4:
                novas_cidades = st.text_input(
                    "Cidades atendidas (separe por vírgula) *",
                    placeholder="Ex.: Sobral, Tianguá, Camocim, Parnaíba",
                )
            c5, c6 = st.columns(2)
            with c5:
                novo_recebimento = st.text_input(
                    "Dias e horário de recebimento",
                    placeholder="Ex.: Seg, Qua e Sex · 08h às 16h",
                )
            with c6:
                nova_entrega = st.text_input(
                    "Dias de entrega no destino",
                    placeholder="Ex.: Ter, Qui e Sáb",
                )
            novo_endereco = st.text_input(
                "Endereço / box de despacho",
                placeholder="Ex.: Rua José Avelino, 412 · Box 18 · Fortaleza/CE",
            )
            novas_obs = st.text_area("Observações (opcional)", height=70)
            enviado = st.form_submit_button("Salvar transportadora", type="primary")
            if enviado:
                try:
                    registro = validar_transportadora(
                        novo_nome,
                        novos_estados,
                        novas_cidades,
                        novo_recebimento,
                        nova_entrega,
                        novo_endereco,
                        novo_telefone,
                        novas_obs,
                    )
                except ValueError as erro:
                    st.error(str(erro))
                else:
                    atualizada = [*registros, registro]
                    _persistir_registros(atualizada)
                    st.success(f"Transportadora **{registro['nome']}** cadastrada com sucesso.")
                    st.rerun()

    # --- Edição e exclusão ---
    if registros:
        with st.expander("Editar ou excluir transportadora cadastrada"):
            opcoes = {item["id"]: f"{item['nome']} ({', '.join(item.get('estados', []))})" for item in registros}
            selecionado_id = st.selectbox(
                "Selecione uma transportadora",
                options=list(opcoes.keys()),
                format_func=lambda rid: opcoes[rid],
                key="transp_editar_select",
            )
            atual = next((r for r in registros if r["id"] == selecionado_id), None)
            if atual is not None:
                with st.form(f"form_editar_transportadora_{selecionado_id}"):
                    e1, e2 = st.columns([2, 1])
                    with e1:
                        ed_nome = st.text_input("Nome *", value=atual.get("nome", ""))
                    with e2:
                        ed_tel = st.text_input("Telefone / WhatsApp", value=atual.get("telefone", ""))
                    e3, e4 = st.columns([1.3, 2.7])
                    with e3:
                        ed_ufs = st.multiselect(
                            "Estados (UF) *",
                            options=list(UFS_BRASIL),
                            default=[u for u in atual.get("estados", []) if u in UFS_BRASIL],
                        )
                    with e4:
                        ed_cidades = st.text_input(
                            "Cidades atendidas *",
                            value=", ".join(atual.get("cidades", [])),
                        )
                    e5, e6 = st.columns(2)
                    with e5:
                        ed_rec = st.text_input("Dias de recebimento", value=atual.get("recebimento", ""))
                    with e6:
                        ed_ent = st.text_input("Dias de entrega", value=atual.get("entrega", ""))
                    ed_end = st.text_input("Endereço / box", value=atual.get("endereco", ""))
                    ed_obs = st.text_area("Observações", value=atual.get("observacoes", ""), height=70)
                    col_salvar, col_excluir = st.columns(2)
                    salvar_ed = col_salvar.form_submit_button("Salvar alterações", type="primary")
                    excluir_ed = col_excluir.form_submit_button("Excluir cadastro")
                    if salvar_ed:
                        try:
                            novo_item = validar_transportadora(
                                ed_nome, ed_ufs, ed_cidades, ed_rec, ed_ent, ed_end, ed_tel, ed_obs,
                                registro_id=selecionado_id,
                            )
                        except ValueError as erro:
                            st.error(str(erro))
                        else:
                            nova_lista = [novo_item if r["id"] == selecionado_id else r for r in registros]
                            _persistir_registros(nova_lista)
                            st.success("Alterações salvas.")
                            st.rerun()
                    if excluir_ed:
                        nova_lista = [r for r in registros if r["id"] != selecionado_id]
                        _persistir_registros(nova_lista)
                        st.success("Cadastro excluído.")
                        st.rerun()
