"""Fila interna da loja com autoria e horário atribuídos pelo banco."""
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from web.rotulos import tabela_legivel
from web.theme import page_header


def expedicao(servico, contexto):
    """Apresenta o estado persistido da loja e registra uma etapa por vez."""
    from web.pages import _validar_contexto

    page_header("Expedição", "Pedidos em separação na última sincronização. Os registros de despacho ficam no Gerente.")
    filtro = st.radio("Fila", ["Pedidos aguardando despacho", "Em atraso", "Despachados"], horizontal=True)
    historico = filtro == "Despachados"
    pagina = st.number_input("Página", value=1, min_value=1, step=1, key=f"pagina_expedicao_{filtro}")
    offset = (pagina - 1) * 50
    if historico:
        linhas = servico.auth.rpc("expedicao_listar", {"p_historico": True, "p_offset": offset}, "shipping.manage")
    else:
        linhas = servico.auth.rpc("expedicao_fila", {"p_atrasados": filtro == "Em atraso", "p_offset": offset}, "shipping.manage")
    _validar_contexto(contexto, servico.auth.require("shipping.manage"))
    if not linhas:
        st.info("Nenhum despacho nesta página." if historico else "Nenhum pedido em separação nesta página da base sincronizada.")
        return
    if historico:
        for linha in linhas:
            linha["despachado_em"] = datetime.fromisoformat(linha["despachado_em"]).astimezone(
                ZoneInfo("America/Fortaleza")).strftime("%d/%m/%Y %H:%M")
        colunas = {"loja": "Loja", "pedido": "Pedido", "despachado_em": "Data e hora do despacho (Fortaleza)",
                   "responsavel": "Quem despachou", "envio": "Forma de envio", "detalhe": "Quem retirou ou qual excursão",
                   "observacao": "Observação"}
        tabela_legivel([{titulo: linha.get(campo) for campo, titulo in colunas.items()} for linha in linhas],
                     hide_index=True, width="stretch")
        return
    st.caption("Atraso a partir do segundo dia útil após a data do pedido. Contagem de segunda a sexta, horário de Fortaleza.")
    for linha in linhas:
        fonte, loja, pedido = linha["source_id"], linha["loja"], linha["pedido"]
        chave = f"exp_{fonte}_{loja}_{pedido}"
        etapa = "Pronto para despacho" if linha["separado_em"] else "A separar"
        with st.expander(f"{'Atrasado · ' if linha['atrasado'] else ''}Pedido {pedido} · Loja {loja} · {linha['data_pedido']} · {etapa}"):
            args = {"p_fonte": fonte, "p_loja": loja, "p_pedido": pedido}
            obs = None
            if linha["atrasado"]:
                obs = st.text_area("Justificativa do atraso", value=linha.get("observacao") or "",
                                   max_chars=500, key=chave+"_obs")
                if st.button("Salvar justificativa", key=chave+"_salvar_obs", disabled=not obs.strip()):
                    servico.auth.rpc("expedicao_justificar", args | {"p_observacao": obs}, "shipping.manage")
                    st.success("Justificativa salva.")
            if not linha["separado_em"]:
                if st.button("Marcar como separado", key=chave):
                    servico.auth.rpc("expedicao_registrar", args | {"p_acao": "separar"}, "shipping.manage")
                    st.rerun()
                continue
            envio = st.selectbox("Forma de envio", ["Correios", "Entrega", "Retirada", "Excursão", "Presencial"],
                                 index=None, key=chave+"_envio")
            detalhe = None
            if envio in ("Retirada", "Excursão"):
                detalhe = st.text_input("Quem retirou?" if envio == "Retirada" else "Qual excursão?",
                                        max_chars=120, key=chave+envio)
            if obs is None:
                obs = st.text_area("Observação (opcional)", max_chars=500, key=chave+"_obs")
            if st.button("Confirmar despacho", key=chave+"_confirmar",
                         disabled=not envio or (detalhe is not None and not detalhe.strip())
                         or (linha["atrasado"] and not obs.strip())):
                servico.auth.rpc("expedicao_registrar", args | {"p_acao": "despachar", "p_envio": envio,
                                 "p_detalhe": detalhe, "p_observacao": obs}, "shipping.manage")
                st.rerun()
