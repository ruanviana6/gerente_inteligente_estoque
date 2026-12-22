"""Sincronização manual Master: prévia separada da confirmação de persistência."""
from __future__ import annotations

import os
from datetime import timedelta
from uuid import uuid4

import streamlit as st

from dados import hoje_local
from sincronizacao.periodos import validar_periodo
from sincronizacao.service import SyncCoordinator
from web.errors import (
    AppError,
    AuthenticationError,
    AuthorizationError,
    RateLimited,
    ServiceUnavailable,
)
from web.integration_account_page import account_setup_controls
from web.integration_automation_page import automation_controls
from web.rotulos import tabela_legivel
from web.sales_service import access_stamp
from web.theme import page_header


def _secrets():
    """Lê configuração protegida só no servidor, sem imprimir valores."""
    valores = {k: v for k, v in os.environ.items() if k.startswith("GESTAOCLICK_")}
    try:
        valores.update({k: v for k, v in st.secrets.items() if k.startswith("GESTAOCLICK_")})
    except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
        pass
    return valores


def _verificar_conexao(servico, contexto):
    """Oferece diagnóstico explícito sem ler Secrets ou chamar o ERP ao navegar."""
    with st.expander("Verificar conexão com o GestãoClick"):
        st.caption("Uma consulta limitada de lojas testa a autenticação. Não importa dados, "
                   "não confirma o histórico completo e não executa automação fiscal.")
        st.caption("Para vincular os Secrets a esta organização, use o identificador abaixo "
                   "em GESTAOCLICK_ORGANIZATION_ID.")
        st.code(contexto.profile.organization_id, language=None)
        with st.form("diagnostico_gestaoclick"):
            autorizado = st.checkbox(
                "Autorizo uma consulta real de lojas para verificar a conexão",
                key="consentimento_diagnostico_gestaoclick",
            )
            verificar = st.form_submit_button("Verificar conexão")
        if verificar:
            from integracoes.diagnostico import diagnosticar_conexao
            from integracoes.gestaoclick import GestaoClickError

            try:
                with st.spinner("Verificando conexão protegida…"):
                    resultado = diagnosticar_conexao(servico.auth, _secrets, autorizado=autorizado)
            except GestaoClickError as erro:
                st.warning(str(erro))
            else:
                st.success("O GestãoClick aceitou a autenticação para a consulta de lojas. "
                           "Nenhum dado foi importado.")
                if not resultado["records_received"]:
                    st.warning("A consulta veio vazia. Confira a loja e as permissões da chave no ERP.")
                st.caption("Antes de sincronizar, ainda é necessário conferir os campos, "
                           "as situações, a loja e a abrangência do período.")


def integracoes(servico, contexto):
    """Exige Master em cada ação e não oferece edição de credenciais pelo navegador."""
    atual = servico.auth.require("integrations.manage")
    if atual.profile.role != "Master":
        raise AuthorizationError("Somente o Master gerencia sincronizações.")
    page_header("Integrações", "Consulte e importe dados do GestãoClick para os relatórios do Gerente.")
    st.info("Consulte o agendamento abaixo ou prepare uma prévia manual. Nenhum fluxo realiza "
            "baixa ou outra escrita no GestãoClick.")
    account_setup_controls(servico, _secrets)
    automation_controls(servico, _secrets)
    assinatura = access_stamp(atual, servico.auth.generation)
    if not sincronizar_vendas(servico):
        return
    st.caption("Fontes reais são registradas pelo procedimento administrativo protegido. "
               "Endereços, mapeamentos e chaves não são configuráveis pelo navegador.")
    with st.expander("Histórico de sincronização"):
        fonte_historico = st.text_input("UUID da fonte para consultar", max_chars=36)
        loja_historico = st.text_input("Identificador da loja para consultar", max_chars=120)
        st.caption("Use os identificadores da configuração protegida. O banco verifica o escopo.")
        if st.button("Consultar histórico de sincronização"):
            from uuid import UUID

            try:
                identificador = str(UUID(fonte_historico))
            except ValueError:
                st.warning("Informe o UUID válido da fonte autorizada.")
                return
            historico = servico.auth.rpc("sync_history", {
                "p_source_id": identificador, "p_store_id": loja_historico}, "integrations.manage")
            if assinatura != access_stamp(servico.auth.require("integrations.manage"), servico.auth.generation):
                raise AuthorizationError("O acesso mudou durante a consulta do histórico.")
            if historico:
                tabela_legivel(historico, hide_index=True, width="stretch")
            else:
                st.info("Nenhuma execução registrada.")
    _verificar_conexao(servico, atual)


def sincronizar_vendas(servico, *, expedicao=False):
    """Reutiliza a mesma prévia e confirmação na administração e na expedição."""
    atual = servico.auth.require("integrations.manage")
    if atual.profile.role != "Master" or (expedicao and not atual.can("shipping.manage")):
        raise AuthorizationError("Sem permissão para sincronizar vendas.")
    if expedicao:
        st.info("A consulta abrange todas as vendas da loja configurada no período. "
                "Inclua a data do pedido pendente mais antigo. A confirmação também atualiza os relatórios.")
    assinatura = access_stamp(atual, servico.auth.generation)
    previa = st.session_state.get("_sync_preview")
    if previa and previa["signature"] != assinatura:
        del st.session_state["_sync_preview"]
        previa = None
    with st.form("preparar_sincronizacao"):
        datas = st.date_input("Período da consulta", (hoje_local().date() - timedelta(days=59), hoje_local().date()),
                             max_value=hoje_local().date())
        st.caption("Somente API GestãoClick real e autorizada. Período máximo: 732 dias, incluindo início e fim.")
        autorizado = st.checkbox(
            "Confirmo autorização da empresa, contrato e permissões de leitura (consulta real)",
            key="consentimento_sincronizacao_gestaoclick",
        )
        preparar = st.form_submit_button("Preparar prévia", type="primary")
    coordenador = SyncCoordinator(servico.auth)
    if preparar:
        try:
            if len(datas) != 2:
                raise ValueError("Escolha as datas inicial e final da consulta.")
            validar_periodo(*datas)
        except ValueError as erro:
            st.warning(str(erro))
            return
        chave = str(uuid4())
        # A chave de repetição não muda em uma tentativa interrompida do mesmo escopo.
        escopo = (tuple(str(d) for d in datas), "api-v1")
        tentativa = st.session_state.get("_sync_attempt")
        if tentativa and tentativa["scope"] == escopo:
            chave = tentativa["key"]
        st.session_state["_sync_attempt"] = {"scope": escopo, "key": chave}
        try:
            if not autorizado:
                st.warning("A consulta real exige autorização explícita e contrato conferido.")
                return
            from integracoes.configuration import missing_configuration, validated_scope
            from integracoes.runtime import build_reader

            values = _secrets()
            missing = missing_configuration(values)
            if missing:
                st.warning(
                    "A consulta real ainda não foi configurada. Confira a origem e os campos "
                    "diretamente no contrato da API, sem inventar mapeamentos."
                )
                st.caption("Configurações pendentes: " + ", ".join(missing))
                return
            validated_scope(values, atual.profile.organization_id)
            reader = build_reader(values)
            fonte_id, loja = reader.config.source_id, reader.config.store_id

            contagem = {}

            def leitor():
                """Consulta apenas dados reais pelo contrato protegido, sem escrita no ERP."""
                from sincronizacao.fila import resumir_fila

                linhas = list(reader.read(*datas))
                contagem.update(resumir_fila(linhas))
                return linhas
            with st.spinner("Consultando, validando e preparando lote interno…"):
                resultado = coordenador.prepare(source_id=fonte_id, store_id=loja,
                    request_key=chave, start=datas[0], end=datas[1], read_all=leitor)
            if resultado["status"] == "completed":
                st.success("Esta execução já foi consolidada. Nenhuma duplicação realizada.")
            else:
                st.session_state["_sync_preview"] = {"signature": assinatura, "fila": contagem,
                    "id": resultado["id"], "claim_token": resultado["claim_token"]}
                previa = st.session_state["_sync_preview"]
        except (AuthenticationError, AuthorizationError):
            raise
        except RateLimited:
            st.warning("O serviço limitou as consultas. Aguarde antes de tentar novamente; "
                       "os dados consolidados foram preservados.")
            return
        except ServiceUnavailable:
            st.warning("A comunicação com o Supabase foi interrompida. Tente novamente com o mesmo período "
                       "para retomar o lote; nenhuma carga parcial foi consolidada.")
            return
        except AppError:
            st.warning("O banco recusou a preparação da prévia. Confira o histórico de sincronização: "
                       "pode haver um lote em andamento ou dados incompatíveis. Nenhuma carga parcial foi consolidada.")
            return
        except (ValueError, RuntimeError) as erro:
            st.warning(str(erro))
            return
        except Exception as erro:
            from integracoes.gestaoclick import GestaoClickError

            if isinstance(erro, GestaoClickError):
                st.warning(str(erro))
                return
            raise
    if previa:
        controle = {"p_run_id": previa["id"], "p_claim_token": previa["claim_token"]}
        resumo = servico.auth.rpc("sync_preview", controle, "integrations.manage")
        final = servico.auth.require("integrations.manage")
        if assinatura != access_stamp(final, servico.auth.generation):
            raise AuthorizationError("O acesso mudou durante a prévia.")
        st.subheader("Conferir prévia")
        fila = previa.get("fila")
        if expedicao and fila and fila["linhas"] == resumo.get("row_count"):
            st.write(f"Em separação no lote: {fila['pedidos']} pedidos · {fila['itens']} linhas de produto")
            if fila["mistos"]:
                st.warning(f"{fila['mistos']} pedidos têm situações diferentes entre itens e ficam fora da contagem.")
            if not fila["pedidos"]:
                st.warning("Sem pedidos integralmente em separação. Confira loja, período, filtros e mapa de situações.")
            st.caption("O total da fila pode ser menor porque pedidos já despachados ficam no histórico.")
        st.write({k: resumo.get(k) for k in ("status", "row_count", "net_quantity", "changed_rows",
                                            "period_start", "period_end", "checkpoint")})
        st.caption("A contagem reconciliada comprova o lote recebido; não prova que o ERP liberou todos os registros.")
        tabela_legivel(resumo.get("sample", []), hide_index=True, width="stretch")
        confirmado = st.checkbox("Conferi a amostra, quantidades, totais e abrangência completa do período")
        if st.button("Confirmar sincronização interna", disabled=not confirmado, type="primary"):
            coordenador.commit(previa["id"], previa["claim_token"], coverage_confirmed=True)
            st.session_state.pop("_sync_preview", None)
            st.session_state.pop("_sync_attempt", None)
            st.success("Vendas consolidadas. Consulte a fila de expedição.")
            st.rerun()
        if st.button("Cancelar esta prévia"):
            coordenador.cancel(previa["id"], previa["claim_token"])
            st.session_state.pop("_sync_preview", None)
            st.session_state.pop("_sync_attempt", None)
            st.rerun()
    return True
