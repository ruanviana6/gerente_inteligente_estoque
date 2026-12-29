"""Controles Master do agendamento, sem executar leituras do ERP ao navegar."""

from __future__ import annotations

from datetime import timedelta

import streamlit as st

from dados import hoje_local
from integracoes.configuration import contract_fingerprint, missing_configuration, validated_scope
from integracoes.gestaoclick import GestaoClickError
from sincronizacao.periodos import validar_periodo
from web.errors import AppError, AuthenticationError, AuthorizationError
from web.real_home_status import consultar_fontes_reais
from web.sales_service import access_stamp


def _protected_settings(auth, loader):
    """Lê Secrets só na ação Master e invalida troca de identidade durante a leitura."""
    initial = auth.require("integrations.manage")
    stamp = access_stamp(initial, auth.generation)
    if initial.profile.role != "Master":
        raise AuthorizationError("Somente o Master configura a sincronização.")
    values = loader()
    current = auth.require("integrations.manage")
    if stamp != access_stamp(current, auth.generation):
        raise AuthorizationError("A autorização mudou durante a configuração.")
    source_key, store_key = "GESTAOCLICK_SOURCE_ID", "GESTAOCLICK_STORE_ID"
    if (values.get("GESTAOCLICK_ORGANIZATION_ID") == current.profile.organization_id
            and current.can("trends.view") and (not values.get(source_key) or not values.get(store_key))):
        sources = [(source, store) for source, store in consultar_fontes_reais(auth)
                   if (not values.get(source_key) or values[source_key] == source)
                   and (not values.get(store_key) or values[store_key] == store)]
        if len(sources) == 1:
            source, store = sources[0]
            values = {**values, source_key: source, store_key: store}
            st.caption(f"Fonte ativa da loja {store} identificada no Gerente. "
                       f"Configuração do executor: {source_key} = {source}, {store_key} = {store}.")
        if stamp != access_stamp(auth.require("integrations.manage"), auth.generation):
            raise AuthorizationError("A autorização mudou durante a identificação da fonte.")
    return values, current, stamp


def _rpc(auth, stamp, name, payload):
    """Revalida a sessão antes e depois de cada operação administrativa."""
    if stamp != access_stamp(auth.require("integrations.manage"), auth.generation):
        raise AuthorizationError("A autorização mudou durante a operação.")
    result = auth.rpc(name, payload, "integrations.manage")
    if stamp != access_stamp(auth.require("integrations.manage"), auth.generation):
        raise AuthorizationError("A autorização mudou durante a operação.")
    return result


def _failure(error):
    """Mantém revogação na fronteira global e nunca imprime resposta remota bruta."""
    if isinstance(error, (AuthenticationError, AuthorizationError)):
        raise error
    if isinstance(error, (GestaoClickError, ValueError)):
        st.warning(str(error))
    else:
        st.warning("Não foi possível consultar ou salvar o agendamento no banco. "
                   "Confira a migração de sincronização automática e a disponibilidade do Supabase.")


def _mostrar_pendencias(campos):
    rotulos = {
        "GESTAOCLICK_BASE_URL": "Endereço da API do GestãoClick",
        "GESTAOCLICK_ACCESS_TOKEN": "Chave de acesso do GestãoClick",
        "GESTAOCLICK_SECRET_ACCESS_TOKEN": "Chave secreta do GestãoClick",
        "GESTAOCLICK_ORGANIZATION_ID": "Empresa vinculada ao Gerente",
        "GESTAOCLICK_SOURCE_ID": "Fonte dos pedidos no Gerente",
        "GESTAOCLICK_STORE_ID": "Loja de origem no GestãoClick",
        "GESTAOCLICK_FIELD_MAP_JSON": "Dados de cada item do pedido, incluindo quantidades e devoluções",
        "GESTAOCLICK_STATUS_MAP_JSON": "Situações dos pedidos, como em separação, concluído ou cancelado",
        "GESTAOCLICK_PERIOD_FILTERS_JSON": "Datas de início e fim da consulta de vendas",
        "GESTAOCLICK_READ_CONTRACT_JSON ou GESTAOCLICK_OPENAPI_JSON": "Regras de leitura dos pedidos na API do GestãoClick",
    }
    st.warning("Para importar as vendas, falta configurar:")
    st.markdown("\n".join(f"- {rotulos[campo]}" for campo in campos))
    st.caption("Para conferir um pedido, use Conferir lojas e situações da conta e depois Conferir amostra de vendas. "
               "Para importar o histórico, a integração precisa identificar itens, alterações e devoluções de forma confiável.")
    with st.expander("Detalhes técnicos para configurar a integração"):
        for campo in campos:
            st.write(f"{rotulos[campo]} — `{campo}`")
        if "GESTAOCLICK_PERIOD_FILTERS_JSON" in campos:
            st.caption("Filtros de datas documentados pelo GestãoClick, no formato dos Secrets do Streamlit.")
            st.code("""GESTAOCLICK_PERIOD_FILTERS_JSON = '{"start":"data_inicio","end":"data_fim"}'""", language="toml")


def automation_controls(servico, loader):
    """Oferece diagnóstico, aprovação e pausa sem trabalho automático no Streamlit."""
    auth = servico.auth
    with st.expander("Configuração e sincronização automática"):
        st.write("A atualização agendada funciona fora do navegador. A carga inicial é dividida "
                 "em períodos menores; depois o processo revisita vendas recentes e o histórico.")
        st.caption("Esta integração atualiza linhas de vendas. O catálogo e o saldo de estoque "
                   "continuam sendo importados por CSV. Não cadastra nem emite notas fiscais.")
        if st.button("Verificar configuração da sincronização"):
            try:
                values, context, stamp = _protected_settings(auth, loader)
                missing = missing_configuration(values)
                if missing:
                    _mostrar_pendencias(missing)
                else:
                    _, source, store = validated_scope(values, context.profile.organization_id)
                    contract_fingerprint(values)
                    _rpc(auth, stamp, "sync_authorize_source", {"p_source_id": source, "p_store_id": store})
                    st.success("Configuração local e acesso à fonte conferidos. Nenhuma consulta ao ERP foi feita.")
                    st.caption("Ainda é necessário validar uma amostra real antes de aprovar o agendamento.")
            except (AppError, GestaoClickError, ValueError) as error:
                _failure(error)

        if st.button("Consultar estado da atualização automática"):
            try:
                values, context, stamp = _protected_settings(auth, loader)
                _, source, store = validated_scope(values, context.profile.organization_id)
                status = _rpc(auth, stamp, "sync_automation_status", {"p_source_id": source, "p_store_id": store})
                if status:
                    etapas = {"backfill": "Importando o histórico", "incremental": "Atualizando as vendas recentes"}
                    st.write({
                        "Agendamento": "Ativo" if status.get("enabled") else "Pausado",
                        "Início do histórico": status.get("history_start"),
                        "Fim do histórico": status.get("history_end"),
                        "Etapa": etapas.get(status.get("phase"), "Não informada"),
                        "Próxima execução prevista": status.get("next_due"),
                        "Frequência após a carga histórica": f"A cada {status.get('interval_minutes', 15)} minutos",
                        "Última atualização concluída": status.get("last_success") or "Ainda não registrada",
                        "Código do último erro": status.get("last_error_code"),
                        "Execuções realizadas": status.get("run_count"),
                        "Limite de execuções": status.get("max_runs"),
                    })
                    st.caption("Ativação no banco não comprova executor configurado. Confira a última execução "
                               "bem-sucedida. Cobertura integral não é presumida pelo agendamento.")
                else:
                    st.info("Nenhuma atualização automática configurada para esta fonte e loja.")
            except (AppError, GestaoClickError, ValueError) as error:
                _failure(error)

        with st.form("configurar_sync_automatica"):
            dates = st.date_input("Histórico inicial da atualização automática",
                                  (hoje_local().date() - timedelta(days=731), hoje_local().date()),
                                  max_value=hoje_local().date())
            st.caption("Frequência automática após a carga histórica: a cada 15 minutos, dentro do horário comercial (08h–18h, Fortaleza). Durante a carga histórica, os blocos continuam espaçados em 60 minutos para controlar o volume.")
            approved = st.checkbox("Conferi uma amostra real, loja, campos e situações; autorizo a atualização automática")
            rotate = st.checkbox("Gerar nova credencial do executor e invalidar a anterior")
            save = st.form_submit_button("Ativar atualização automática")
        if save:
            try:
                if not approved:
                    raise ValueError("Confira a amostra e marque a autorização antes de ativar o agendamento.")
                if len(dates) != 2:
                    raise ValueError("Escolha as datas inicial e final do histórico.")
                first, last = validar_periodo(*dates)
                values, context, stamp = _protected_settings(auth, loader)
                missing = missing_configuration(values)
                if missing:
                    _mostrar_pendencias(missing)
                    return
                _, source, store = validated_scope(values, context.profile.organization_id)
                fingerprint = contract_fingerprint(values)
                result = _rpc(auth, stamp, "sync_automation_configure_15m", {
                    "p_source_id": source, "p_store_id": store, "p_contract_hash": fingerprint,
                    "p_history_start": first.isoformat(), "p_history_end": last.isoformat(),
                    "p_interval_minutes": 15, "p_enabled": True, "p_approved": True,
                    "p_rotate_secret": rotate,
                })
                st.success("Autorização salva. O executor agendado precisa estar configurado para iniciar as leituras.")
                if result.get("secret"):
                    st.warning("Credencial exclusiva do executor, exibida somente nesta ação. "
                               "Salve no GitHub Actions como SYNC_JOB_SECRET dentro do Secret JSON protegido. "
                               "Não publique nem envie por mensagem.")
                    st.code(result["secret"], language=None)
                st.caption("Consulte docs/SINCRONIZACAO_AUTOMATICA.md para configurar o executor gratuito. "
                           "Nenhuma consulta de vendas é disparada ao salvar este formulário.")
            except (AppError, GestaoClickError, ValueError) as error:
                _failure(error)
        if st.button("Pausar atualização automática"):
            try:
                values, context, stamp = _protected_settings(auth, loader)
                _, source, store = validated_scope(values, context.profile.organization_id)
                _rpc(auth, stamp, "sync_automation_pause", {"p_source_id": source, "p_store_id": store})
                st.success("Atualização automática pausada. O histórico foi preservado.")
            except (AppError, GestaoClickError, ValueError) as error:
                _failure(error)
