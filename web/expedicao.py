"""Fila interna da loja com autoria e horário atribuídos pelo banco."""
from datetime import datetime
from zoneinfo import ZoneInfo

import streamlit as st

from web.theme import page_header


def expedicao(servico, contexto):
    page_header("Expedição", "Pedidos em separação na última sincronização. Os registros de despacho ficam no Gerente.")
    historico = st.radio("Fila", ["A separar e despachar", "Despachados"], horizontal=True) == "Despachados"
    pagina = st.number_input("Página", value=1, min_value=1, step=1, key=f"pagina_expedicao_{historico}")
    linhas = servico.auth.rpc("expedicao_listar", {"p_historico": historico, "p_offset": (pagina-1)*50}, "shipping.manage")
    if not linhas:
        st.info("Nenhum despacho nesta página." if historico else "Nenhum pedido em separação nesta página da base sincronizada.")
        return
    if historico:
        for linha in linhas:
            linha["despachado_em"] = datetime.fromisoformat(linha["despachado_em"]).astimezone(
                ZoneInfo("America/Fortaleza")).strftime("%d/%m/%Y %H:%M")
        st.dataframe(linhas, hide_index=True)
        return
    st.caption("Atraso a partir do segundo dia útil após a data do pedido. Contagem de segunda a sexta, horário de Fortaleza.")
    for linha in linhas:
        fonte, loja, pedido = linha["source_id"], linha["loja"], linha["pedido"]
        chave = f"exp_{fonte}_{loja}_{pedido}"
        with st.expander(f"{'Atrasado · ' if linha['atrasado'] else ''}Pedido {pedido} · Loja {loja} · {linha['data_pedido']}"):
            args = {"p_fonte": fonte, "p_loja": loja, "p_pedido": pedido}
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
            obs = st.text_area("Justificativa do atraso" if linha["atrasado"] else "Observação (opcional)",
                               max_chars=500, key=chave+"_obs")
            if st.button("Confirmar despacho", key=chave+"_confirmar",
                         disabled=not envio or (detalhe is not None and not detalhe.strip())
                         or (linha["atrasado"] and not obs.strip())):
                servico.auth.rpc("expedicao_registrar", args | {"p_acao": "despachar", "p_envio": envio,
                                 "p_detalhe": detalhe, "p_observacao": obs}, "shipping.manage")
                st.rerun()
