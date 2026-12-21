"""Coordena validação, autorização e cálculos sem compartilhar dados entre sessões."""
from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from copy import deepcopy
from datetime import date
from functools import wraps
from typing import Any, MutableMapping

import pandas as pd

from dados import (
    COLUNAS_PRODUTOS,
    COLUNAS_SNAPSHOTS,
    COLUNAS_VENDAS,
    carregar_de_csv,
    exportar_csv_seguro,
    gerar_dados_exemplo,
    hoje_local,
    validar_produtos,
    validar_snapshots,
    validar_vendas,
)
from motor import gerar_painel
from web.auth import AccessContext, AuthService
from web.commercial_service import commercial_rpc
from web.errors import AuthenticationError, AuthorizationError
from web.exports import filtrar_painel, filtrar_reposicao
from web.telemetry import measure, performance_scope

FINANCEIRO = {"custo_unitario", "capital_estoque", "classe_abc", "abc_parcial",
              "financeiro_limite_excedido"}
MODULOS = {"dashboard.view", "inventory.view", "replenishment.view", "trends.view",
           "reports.view", "parameters.edit", "decisions.write"}


def _dia(valor: object) -> date:
    """Exige uma data civil válida, nunca um instante convertido silenciosamente."""
    if not isinstance(valor, (date, str, pd.Timestamp)):
        raise ValueError("Informe uma data civil válida, sem horário ou fuso.")
    if isinstance(valor, str) and not re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", valor):
        raise ValueError("Informe uma data civil no formato AAAA-MM-DD.")
    data = pd.Timestamp(valor)
    if pd.isna(data) or data.tzinfo is not None or data != data.normalize():
        raise ValueError("Informe uma data civil válida, sem horário ou fuso.")
    return data.date()


def _registros(tabela: pd.DataFrame) -> list[dict[str, Any]]:
    """Converte pandas para JSON padrão, incluindo datas civis e custos nulos."""
    copia = tabela.copy()
    if "data" in copia:
        copia["data"] = pd.to_datetime(copia["data"]).dt.strftime("%Y-%m-%d")
    registros = copia.astype(object).where(pd.notna(copia), None).to_dict(orient="records")
    # to_json do pandas arredonda casas decimais. JSON padrão preserva a precisão
    # do float e rejeita infinito em vez de transformar um custo pequeno em zero.
    return json.loads(json.dumps(registros, allow_nan=False))


def normalizar_payload(payload: dict, financeiro: bool = False, tendencias: bool = True) -> dict:
    """Valida o retorno remoto e prepara DataFrames para o motor já auditado.

    A política do banco já impede leitura de custos indevida. A remoção aqui
    acrescenta defesa contra mudanças futuras no transporte ou nos contratos.
    """
    bruto = pd.DataFrame(payload.get("products", []))
    if not financeiro:
        bruto = bruto.drop(columns=list(FINANCEIRO), errors="ignore")
    if bruto.empty:
        produtos = pd.DataFrame(columns=COLUNAS_PRODUTOS)
        vendas = pd.DataFrame(columns=COLUNAS_VENDAS)
        fotos = pd.DataFrame(columns=COLUNAS_SNAPSHOTS)
        painel = pd.DataFrame()
    else:
        produtos = validar_produtos(bruto)
        vendas = validar_vendas(pd.DataFrame(payload.get("sales", []), columns=COLUNAS_VENDAS), produtos)
        # O histórico pode conter SKUs arquivados, ausentes no catálogo deste lote.
        fotos = pd.DataFrame(payload.get("snapshots", []), columns=COLUNAS_SNAPSHOTS)
        fotos = fotos.loc[fotos["codigo"].isin(produtos["codigo"])]
        fotos = validar_snapshots(fotos, produtos)
        referencia = payload.get("metadata", {}).get("snapshot_date") or hoje_local()
        with measure("motor"):
            painel = gerar_painel(produtos, vendas, fotos, hoje=referencia)
    if not financeiro:
        produtos = produtos.drop(columns=list(FINANCEIRO), errors="ignore")
    painel = filtrar_painel(painel, financeiro, tendencias)
    return {"products": produtos, "sales": vendas, "snapshots": fotos, "panel": painel,
            "imports": payload.get("imports", []), "metadata": payload.get("metadata", {})}


def _operation(method: Callable) -> Callable:
    """Impede troca de identidade local entre etapas de uma operação da fachada."""
    @wraps(method)
    def protected(self, *args, **kwargs):
        """Usa o lock exclusivo da sessão, sem bloquear outros navegadores."""
        with self.auth.operation():
            return method(self, *args, **kwargs)
    return protected


class Service:
    """Fachada de uma sessão: cada operação consulta a autorização vigente."""

    def __init__(self, auth: AuthService):
        """Recebe uma instância exclusiva de autenticação, sem cache global."""
        self.auth = auth

    @contextmanager
    def execution(self) -> Iterator[None]:
        """Mantém a identidade estável até terminar o rerun ou fragmento atual.

        O lock abrange consulta, cálculo e apresentação. Sem isso, um login em
        outra thread poderia trocar a sessão entre a resposta RPC e a saída.
        Não se guardam dados nem permissões entre execuções.
        """
        with self.auth.operation(), self.auth.execution():
            yield

    def context(self):
        """Reconsulta identidade, estado da conta e permissões no servidor."""
        return self.auth.context()

    @_operation
    def dashboard(self):
        """Usa o resumo publicado ou calcula automaticamente a partir da fonte ERP atual."""
        from web.dashboard import preparar_resumo

        result, original = self.auth.rpc_with_context("dashboard_operacional", {}, "dashboard.view")
        atual = self.auth.require("dashboard.view")
        self._same_identity(original, atual)
        if original.permissions != atual.permissions:
            raise AuthorizationError("As permissões mudaram durante a consulta do resumo.")
        if not isinstance(result, dict):
            raise ValueError("Resumo indisponível.")
        if original.profile.role == "Master" and original.can("replenishment.view"):
            data = self.load_inventory("dashboard.view")
            metadata = data.get("metadata", {})
            if metadata.get("live"):
                result = {**result, "metadata": metadata, "live": True}
                if not metadata.get("live_ready"):
                    result.update({"summary": None, "products_repor": 0, "stale": True, "priorities": []})
                    return result
                rules = self.replenishment_rules(metadata["snapshot_date"])
                summary = preparar_resumo(data, rules)
                result.update({"summary": summary, "products_repor": summary.get("products_repor", 0),
                               "stale": False, "priorities": []})
        return result

    @_operation
    def refresh_dashboard(self):
        """Recalcula por ação explícita do Master, fora da navegação normal."""
        from web.dashboard import preparar_resumo

        original = self.auth.require("dashboard.view")
        if original.profile.role != "Master":
            raise AuthorizationError("Somente o Master pode publicar os resumos.")
        data = self.load_inventory("dashboard.view")
        metadata = data.get("metadata", {})
        if metadata.get("live"):
            if not metadata.get("live_ready"):
                raise ValueError("A fonte GestãoClick ainda não está apta para atualizar os indicadores.")
            rules = self.replenishment_rules(metadata["snapshot_date"])
            summary = preparar_resumo(data, rules)
            self._same_identity(original, self.auth.require("dashboard.view"))
            return {"status": "refreshed", "live": True, "summary": summary,
                    "catalog_updated_at": metadata.get("catalog_updated_at"),
                    "sales_synced_at": metadata.get("sales_synced_at")}
        source = self.auth.rpc("dashboard_source", {}, "dashboard.view")
        if not source.get("batch_id"):
            raise ValueError("Importe uma base antes de preparar o resumo.")
        rules = self.replenishment_rules(data["metadata"]["snapshot_date"])
        summary = preparar_resumo(data, rules)
        self._same_identity(original, self.auth.require("dashboard.view"))
        painel = data["panel"]
        elegiveis = painel.loc[painel["demanda_estimavel"] & ~painel["requer_revisao"] & painel["quantidade_sugerida"].gt(0)]
        prioridade = elegiveis.sort_values(["risco_prazo", "cobertura_dias", "codigo"],
                                          ascending=[False, True, True]).head(20)
        itens = [{"codigo": str(r.codigo), "produto": str(r.nome), "quantidade": int(r.quantidade_sugerida)}
                 for r in prioridade.itertuples()]
        return self.auth.rpc("dashboard_publicar_prioridades", {"p_batch": source["batch_id"],
            "p_revision": source["revision"], "p_summary": summary, "p_itens": itens}, "dashboard.view")

    @_operation
    def load_inventory(self, module: str, month: object | None = None) -> dict:
        """Obtém somente o lote permitido e calcula indicadores com o mesmo motor."""
        if module not in MODULOS:
            raise AuthorizationError("Funcionalidade não autorizada.")
        with measure("load_inventory"):
            payload, original = self.auth.rpc_with_context("load_inventory", {
                "p_module": module, "p_month": _dia(month).isoformat() if month is not None else None,
            }, module)
        resultado = normalizar_payload(payload, original.can("finance.view"))
        metadata = resultado.get("metadata", {})
        if metadata.get("live") and metadata.get("live_ready"):
            avisos = []
            if not metadata.get("coverage_confirmed", False):
                avisos.append("A abrangência histórica das vendas ainda não foi confirmada.")
            if metadata.get("unmapped_sales_rows", 0):
                avisos.append(f"{metadata['unmapped_sales_rows']} linhas concluídas não encontraram produto no catálogo.")
            if not metadata.get("sales_precision_valid", True):
                avisos.append("Há quantidades fracionárias fora do contrato atual do motor.")
            if metadata.get("catalog_stale"):
                avisos.append("O saldo do catálogo está há mais de 30 minutos sem confirmação.")
            if metadata.get("sales_stale"):
                avisos.append("As vendas estão há mais de 30 minutos sem sincronização.")
            if avisos:
                painel = resultado["panel"].copy()
                if not painel.empty:
                    painel["requer_revisao"] = True
                    painel["aviso_qualidade"] = painel["aviso_qualidade"].fillna("").map(
                        lambda texto: " | ".join([parte for parte in [texto, *avisos] if parte])
                    )
                resultado["panel"] = painel
                metadata["quality_warnings"] = avisos
                resultado["metadata"] = metadata
        # A consulta final acontece depois do motor: não entregar dados cuja
        # autorização mudou durante uma operação potencialmente demorada.
        contexto = self.auth.require(module)
        self._same_identity(original, contexto)
        colunas_produtos = [coluna for coluna in COLUNAS_PRODUTOS
                            if contexto.can("finance.view") or coluna not in FINANCEIRO]
        resultado["products"] = resultado["products"].loc[:, [
            coluna for coluna in colunas_produtos if coluna in resultado["products"]
        ]].copy()
        resultado["panel"] = filtrar_painel(
            resultado["panel"], contexto.can("finance.view"), contexto.can("trends.view"),
        )
        resultado["_access_context"] = contexto
        return resultado

    @_operation
    def _import_frames(self, produtos, vendas, snapshot_date, period_start, period_end):
        """Valida a abrangência declarada antes de enviar um lote transacional."""
        contexto = self.auth.require("inventory.import")
        foto, inicio, fim = map(_dia, (snapshot_date, period_start, period_end))
        if not inicio <= fim <= foto <= hoje_local().date():
            raise ValueError("O período deve terminar até a data do saldo e não pode estar no futuro.")
        if not vendas.empty and (vendas["data"].min().date() < inicio or vendas["data"].max().date() > fim):
            raise ValueError("Há vendas fora da abrangência declarada.")
        if not contexto.can("finance.view") and produtos["custo_unitario"].notna().any():
            raise AuthorizationError("Importar custos exige permissão financeira.")
        return self.auth.rpc("import_inventory", {
            "p_products": _registros(produtos), "p_sales": _registros(vendas),
            "p_snapshot_date": foto.isoformat(), "p_period_start": inicio.isoformat(),
            "p_period_end": fim.isoformat(),
        }, "inventory.import")

    @_operation
    def import_csv(self, products: bytes, sales: bytes, snapshot_date, period_start, period_end,
                   separator: str = ";", decimal: str = ","):
        """Importa CSV completo usando as validações e limites aprovados no PR #4."""
        self.auth.require("inventory.import")
        produtos, vendas = carregar_de_csv(products, sales, separator, decimal)
        return self._import_frames(produtos, vendas, snapshot_date, period_start, period_end)

    @_operation
    def import_demo(self, snapshot_date, period_start=None, period_end=None):
        """Gera um lote fictício apenas para um Master autenticado e autorizado."""
        contexto = self.auth.require("inventory.import")
        if contexto.profile.role != "Master":
            raise AuthorizationError("Somente o Master pode preparar a demonstração.")
        foto = _dia(snapshot_date)
        inicio = _dia(period_start) if period_start else (pd.Timestamp(foto) - pd.Timedelta(days=119)).date()
        fim = _dia(period_end) if period_end else foto
        if inicio < (pd.Timestamp(foto) - pd.Timedelta(days=119)).date():
            raise ValueError("A demonstração fornece no máximo 120 dias de histórico.")
        produtos, vendas, _ = gerar_dados_exemplo(foto)
        vendas = vendas.loc[vendas["data"].between(pd.Timestamp(inicio), pd.Timestamp(fim))]
        return self._import_frames(produtos, vendas, foto, inicio, fim)

    def update_parameters(self, codigo: str, values: dict):
        """Atualiza parâmetros autorizados, mantendo a validação final no banco."""
        return self.auth.rpc("update_parameters", {"p_codigo": codigo, "p_values": values}, "parameters.edit")

    def save_decision(self, codigo: str, acao: str, quantidade: int, observacao: str):
        """Registra uma decisão interna; nenhuma ação é enviada ao ERP."""
        return self.auth.rpc("save_decision", {"p_codigo": codigo, "p_acao": acao,
                             "p_quantidade": quantidade, "p_observacao": observacao}, "decisions.write")

    def list_decisions(self):
        """Lista decisões com escopo definido no banco, sem identificador manipulável."""
        return self.auth.rpc("list_decisions", {}, "decisions.write")

    def replenishment_rules(self, reference_date):
        """Lê regras internas autorizadas para a data, sem consultar o ERP."""
        contexto = self.auth.context()
        permissao = "replenishment.view" if contexto.can("replenishment.view") else "parameters.edit"
        return self.auth.rpc("replenishment_rules", {"p_date": _dia(reference_date).isoformat()}, permissao)

    def save_replenishment_configuration(self, primary, alternative, reference_boxes):
        """Persiste os ciclos e a referência de caixas, sem criar capacidade fictícia."""
        return self.auth.rpc("save_replenishment_configuration", {
            "p_primary": primary, "p_alternative": alternative, "p_reference": reference_boxes,
        }, "parameters.edit")

    def save_replenishment_packaging(self, sku, effective, units, minimum, multiple, maximum, note, expected):
        """Salva versão de embalagem com detecção de edição concorrente."""
        return self.auth.rpc("save_replenishment_packaging", {
            "p_sku": sku, "p_effective": _dia(effective).isoformat(), "p_units": units,
            "p_minimum": minimum, "p_multiple": multiple, "p_maximum": maximum,
            "p_note": note, "p_expected": expected,
        }, "parameters.edit")

    def save_replenishment_packaging_batch(self, rows):
        """Persiste em uma transação as linhas de embalagem previamente validadas."""
        return self.auth.rpc("save_replenishment_packaging_batch", {"p_rows": rows}, "parameters.edit")

    def save_industry_proposal(self, cycle, reference_date, items):
        """Registra uma proposta interna após confirmação humana e validação no banco."""
        return self.auth.rpc("save_replenishment_proposal", {
            "p_cycle": cycle, "p_reference": _dia(reference_date).isoformat(), "p_items": items,
        }, "decisions.write")

    def list_industry_proposals(self):
        """Consulta versões internas preservadas, limitadas à autorização do usuário."""
        return self.auth.rpc("list_replenishment_proposals", {}, "decisions.write")

    @_operation
    def export_inventory(self) -> bytes:
        """Gera somente as colunas de estoque autorizadas e revalida a sessão ao fim."""
        original = self.auth.require("inventory.export")
        generation = getattr(self.auth, "generation", None)
        dados = self.load_inventory("inventory.view")
        contexto = self.auth.require("inventory.export")
        self._same_identity(original, contexto)
        if not contexto.can("inventory.view"):
            raise AuthorizationError("O acesso ao estoque foi revogado.")
        colunas = ["codigo", "nome", "estoque", "status"]
        if contexto.can("finance.view"):
            colunas.extend(["custo_unitario", "capital_estoque"])
        tabela = dados["panel"].reindex(columns=colunas).copy()
        tabela["data_referencia"] = (dados.get("metadata") or {}).get("snapshot_date", "")
        conteudo = exportar_csv_seguro(tabela)
        self._validate_export(contexto, generation, "inventory.export")
        return conteudo

    @_operation
    def export_industry_proposal(self, filters: dict) -> bytes:
        """Recalcula a proposta solicitada com dados e permissões atuais."""
        from reposicao.apresentacao import projetar_painel

        original = self.auth.require("replenishment.export")
        generation = getattr(self.auth, "generation", None)
        dados = self.load_inventory("replenishment.view")
        contexto = self.auth.require("replenishment.export")
        self._same_identity(original, contexto)
        if not contexto.can("replenishment.view"):
            raise AuthorizationError("O acesso à reposição foi revogado.")
        ciclo = filters.get("ciclo")
        espera = filters.get("espera", 0)
        aceitar = filters.get("aceitar", False)
        if type(ciclo) is not int or type(espera) is not int or type(aceitar) is not bool:
            raise ValueError("Parâmetros do cenário são inválidos.")
        referencia = _dia((dados.get("metadata") or {}).get("snapshot_date"))
        regras = self.replenishment_rules(hoje_local().date())
        painel = dados["panel"]
        if filters.get("status") is not None:
            painel = painel.loc[painel["status"].isin(filters["status"])]
        busca = str(filters.get("busca", "")).strip()
        if busca:
            painel = painel.loc[painel["codigo"].str.contains(busca, case=False, regex=False)
                                | painel["nome"].str.contains(busca, case=False, regex=False)]
        prioridade = filters.get("prioridade")
        if prioridade == "ruptura":
            painel = painel.loc[painel["status"].eq("Ruptura")]
        elif prioridade == "risco":
            painel = painel.loc[painel["risco_prazo"]]
        elif prioridade == "qualidade":
            painel = painel.loc[painel["requer_revisao"]]
        tabela = projetar_painel(painel, regras, referencia, ciclo, espera, aceitar)
        colunas = ["codigo", "nome", "estoque", "status", "previsao_30", "caixas", "unidades",
                   "solicitar_ate", "chegada", "observacao"]
        conteudo = exportar_csv_seguro(tabela.reindex(columns=colunas))
        self._validate_export(contexto, generation, "replenishment.export")
        return conteudo
    def commercial_sources(self):
        """Lista fontes autorizadas sem ler documentos ou consultar o ERP."""
        return commercial_rpc(self.auth, "commercial_sources", {}, "commercial.view")

    def commercial_insights(self, source_id, store_id, dimension, offset=0, customer_ref=None):
        """Consulta uma página de resultados tipados já calculados."""
        if dimension not in {"customer", "city", "pair"} or type(offset) is not int or not 0 <= offset <= 100000:
            raise ValueError("Visão ou página comercial inválida.")
        if dimension == "customer":
            self.auth.require("commercial.customer_detail")
        if customer_ref is not None and (dimension != "customer" or not isinstance(customer_ref, str)
                or not re.fullmatch(r"[0-9a-f]{8,64}", customer_ref)):
            raise ValueError("Informe de 8 a 64 caracteres da referência autorizada.")
        return commercial_rpc(self.auth, "commercial_insights", {"p_source_id": source_id, "p_store_id": store_id,
                              "p_dimension": dimension, "p_offset": offset, "p_customer_ref": customer_ref}, "commercial.view")

    def storage_overview(self):
        """Consulta ocupação somente quando o usuário solicita a medição."""
        return commercial_rpc(self.auth, "storage_overview", {}, "commercial.manage", master=True)

    def record_storage_measurement(self):
        """Guarda no máximo uma medição diária por organização."""
        return commercial_rpc(self.auth, "record_storage_measurement", {}, "commercial.manage", master=True)

    def storage_history(self):
        """Obtém medições agregadas e limitadas do projeto."""
        return commercial_rpc(self.auth, "storage_history", {}, "commercial.manage", master=True)

    def commercial_model_status(self):
        """Consulta manifestos e métricas compactos sem carregar ou treinar modelos."""
        return commercial_rpc(self.auth, "commercial_model_status", {}, "commercial.manage", master=True)

    def publish_commercial_batch(self, prepared):
        """Publica o resultado validado de um processo controlado, fora da navegação."""
        return commercial_rpc(self.auth, "publish_commercial_batch", {
            "p_source_id": prepared["source_id"], "p_store_id": prepared["store_id"],
            "p_start": prepared["period_start"], "p_end": prepared["period_end"],
            "p_city_basis": prepared["city_basis"], "p_items": prepared["items"],
        }, "commercial.manage", master=True)

    def save_commercial_model(self, source, store, city, sku, manifest):
        """Registra uma avaliação temporal concluída e suas previsões numéricas."""
        return commercial_rpc(self.auth, "save_commercial_model", {"p_source_id": source, "p_store_id": store,
            "p_city_code": city, "p_sku": sku or "", "p_manifest": manifest}, "commercial.manage", master=True)

    def rollback_commercial(self, source, store, city=None, sku=None):
        """Reativa a versão anterior preservando todos os resultados já registrados."""
        name = "rollback_commercial_model" if city else "rollback_commercial_batch"
        payload = {"p_source_id": source, "p_store_id": store}
        if city:
            payload.update(p_city_code=city, p_sku=sku or "")
        return commercial_rpc(self.auth, name, payload, "commercial.manage", master=True)

    @_operation
    def export_replenishment(self, filters: dict | None = None) -> bytes:
        """Reconsulta a autorização e os dados antes de gerar um CSV permitido."""
        original = self.auth.require("replenishment.export")
        generation = getattr(self.auth, "generation", None)
        tabela = self.load_inventory("replenishment.view")["panel"]
        contexto = self.auth.require("replenishment.export")
        self._same_identity(original, contexto)
        if not contexto.can("replenishment.view"):
            raise AuthorizationError("O acesso à reposição foi revogado.")
        tabela = filtrar_reposicao(tabela, contexto.permissions)
        filtros = filters or {}
        if not tabela.empty and filtros.get("somente_sugestao", True):
            tabela = tabela.loc[tabela["quantidade_sugerida"].gt(0)].copy()
        for campo in ("fornecedor", "status"):
            if not tabela.empty and campo in filtros and filtros[campo] is not None:
                valores = filtros[campo] if isinstance(filtros[campo], list) else [filtros[campo]]
                tabela = tabela.loc[tabela[campo].isin(valores)]
        busca = str(filtros.get("busca", "")).strip()
        if busca and not tabela.empty:
            tabela = tabela.loc[tabela["nome"].str.contains(busca, case=False, regex=False)
                                | tabela["codigo"].str.contains(busca, case=False, regex=False)]
        prioridade = filtros.get("prioridade")
        if not tabela.empty:
            if prioridade == "ruptura":
                tabela = tabela.loc[tabela["status"].eq("Ruptura")]
            elif prioridade == "risco":
                tabela = tabela.loc[tabela["risco_prazo"]]
            elif prioridade == "qualidade":
                tabela = tabela.loc[tabela["requer_revisao"]]
        conteudo = exportar_csv_seguro(tabela)
        self._validate_export(contexto, generation, "replenishment.export")
        return conteudo

    @_operation
    def monthly_report(self, month):
        """Gera relatório de mês fechado com lotes históricos e permissões atuais."""
        from web.reports import filtrar_relatorio, gerar_relatorio_mensal

        mes = _dia(month).replace(day=1)
        with measure("load_inventory"):
            payload, original = self.auth.rpc_with_context(
                "load_inventory", {"p_module": "reports.view", "p_month": mes.isoformat()}, "reports.view",
            )
        anterior = None
        # Um mês anterior ausente não impede o relatório: apenas a comparação.
        mes_anterior = (pd.Timestamp(mes) - pd.Timedelta(days=1)).date().replace(day=1)
        from web.errors import AppError
        try:
            with measure("load_inventory"):
                anterior = self.auth.rpc("load_inventory", {
                    "p_module": "reports.view", "p_month": mes_anterior.isoformat(),
                }, "reports.view")
        except AppError:
            pass
        contexto = self.auth.require("reports.view")
        with measure("motor"):
            relatorio = gerar_relatorio_mensal(payload, mes, contexto.permissions, anterior=anterior)
        atual = self.auth.require("reports.view")
        self._same_identity(original, atual)
        resultado = filtrar_relatorio(relatorio, atual.permissions)
        resultado["_access_context"] = atual
        return resultado

    @_operation
    def export_monthly_report(self, month):
        """Não exporta conteúdo previamente armazenado sem revalidar permissões."""
        from web.reports import exportar_relatorio_csv

        original = self.auth.require("reports.export")
        generation = getattr(self.auth, "generation", None)
        relatorio = self.monthly_report(month)
        contexto = self.auth.require("reports.export")
        self._same_identity(original, contexto)
        if not contexto.can("reports.view"):
            raise AuthorizationError("O acesso ao relatório foi revogado.")
        conteudo = exportar_relatorio_csv(relatorio, contexto.permissions)
        self._validate_export(contexto, generation, "reports.export")
        return conteudo

    def _validate_export(self, prepared: AccessContext, generation: int | None, permission: str) -> None:
        """Revalida após serializar, bloqueando bytes de uma autorização já alterada.

        A conferência ocorre também nos métodos diretos da fachada. O callback
        da interface mantém sua própria validação de identidade Auth ao fim.
        """
        current = self.auth.require(permission)
        self._same_identity(prepared, current)
        if (getattr(self.auth, "generation", None) != generation
                or self._access_signature(prepared) != self._access_signature(current)):
            raise AuthorizationError("O acesso mudou durante a exportação. Atualize a página.")

    @staticmethod
    def _same_identity(original: AccessContext, current: AccessContext) -> None:
        """Recusa mudança de organização ou identidade entre leitura e entrega."""
        if (original.profile.user_id != current.profile.user_id
                or original.profile.organization_id != current.profile.organization_id):
            raise AuthorizationError("O acesso mudou durante a consulta. Atualize a página.")

    @staticmethod
    def _access_signature(context: AccessContext) -> tuple:
        """Compara os limites de acesso sem conservar resultados ou credenciais."""
        return (context.profile.user_id, context.profile.organization_id,
                context.profile.role, context.permissions)

    def deferred_export(
        self, kind: str, params: dict | None = None, *, context: AccessContext | None = None,
    ) -> Callable[[], bytes]:
        """Prepara download por clique, vinculado à sessão e às permissões da tela.

        A ação é executada pelo rerun autorizado, sem registrá-la no gerenciador
        global de downloads do Streamlit. O fechamento contém somente filtros e
        vínculo de autorização, nunca tabelas ou bytes prontos. Cada execução
        recalcula e revalida Auth e banco antes e depois da geração.
        """
        permissions = {
            "inventory": ("inventory.view", "inventory.export"),
            "industry": ("replenishment.view", "replenishment.export"),
            "replenishment": ("replenishment.view", "replenishment.export"),
            "monthly": ("reports.view", "reports.export"),
        }
        if kind not in permissions or (params is not None and not isinstance(params, dict)):
            raise ValueError("Tipo ou parâmetros de exportação inválidos.")
        parameters = deepcopy(params or {})
        allowed = ({"month"} if kind == "monthly" else set() if kind == "inventory" else
                   {"ciclo", "espera", "aceitar", "status", "busca", "prioridade"} if kind == "industry" else
                   {"fornecedor", "status", "busca", "somente_sugestao", "prioridade"})
        if parameters.keys() - allowed:
            raise ValueError("Há parâmetros desconhecidos na exportação.")
        if kind == "monthly":
            parameters["month"] = _dia(parameters.get("month")).isoformat()
        with self.auth.operation():
            current = context if context is not None else self.context()
            if self.auth.session is None or self.auth.session.user_id != current.profile.user_id:
                raise AuthenticationError("A sessão mudou. Entre novamente.")
            required = permissions[kind]
            if not all(current.can(permission) for permission in required):
                raise AuthorizationError("Seu usuário não tem permissão para exportar este conteúdo.")
            generation = self.auth.generation
            signature = self._access_signature(current)

        def validate() -> None:
            """Recusa sessão anterior ou alteração de acesso, inclusive acesso financeiro."""
            if self.auth.session is None or self.auth.generation != generation:
                raise AuthenticationError("A sessão mudou. Atualize a página antes de exportar.")
            fresh = self.context()
            if (self.auth.generation != generation or self._access_signature(fresh) != signature
                    or not all(fresh.can(permission) for permission in required)):
                raise AuthorizationError("As permissões mudaram. Atualize a página antes de exportar.")

        def generate() -> bytes:
            """Gera um arquivo autorizado por clique, sem reutilizar bytes anteriores."""
            with self.auth.operation(), performance_scope("export"), measure("export"), self.execution():
                validate()
                if kind == "replenishment":
                    content = self.export_replenishment(parameters)
                elif kind == "inventory":
                    content = self.export_inventory()
                elif kind == "industry":
                    content = self.export_industry_proposal(parameters)
                else:
                    content = self.export_monthly_report(parameters["month"])
                # Um novo escopo força GET Auth novamente no fim, mesmo que a
                # geração tenha levado tempo ou a conta tenha sido revogada.
                with self.execution():
                    validate()
                return content

        return generate

    def admin_list_users(self):
        """Obtém somente as contas administráveis da organização do Master."""
        return self.auth.rpc("admin_list_users", {}, "users.manage")

    def admin_set_user(self, user_id, display_name, role, active, permissions):
        """Aplica perfil e exceções individuais; o banco bloqueia alteração de Master."""
        return self.auth.rpc("admin_set_user", {"p_user_id": user_id, "p_display_name": display_name,
                             "p_role": role, "p_active": active, "p_permissions": permissions}, "users.manage")

    def admin_audit(self):
        """Lê a trilha de alterações sem payloads de credenciais."""
        return self.auth.rpc("admin_audit", {}, "audit.view")

    def reports_config(self):
        """Lê a configuração do Master e apresenta simulação como padrão."""
        config = self.auth.rpc("report_settings", {}, "reports.manage")
        return {**config, "dry_run": not config.get("real_enabled", False)}

    def save_reports_config(self, enabled, dry_run, recipients, blocks=None, send_day=1):
        """Configura destinatários sem enviar mensagens nem expor a chave do worker."""
        return self.auth.rpc("admin_report_settings", {
            "p_enabled": enabled, "p_real_enabled": not dry_run, "p_recipients": recipients,
            "p_blocks": blocks if blocks is not None else ["estoque", "reposicao", "tendencias"],
            "p_send_day": send_day,
        }, "reports.manage")

    def report_runs(self):
        """Consulta o histórico sanitizado das execuções, sem tokens de processamento."""
        return self.auth.rpc("report_job_history", {}, "reports.manage")


def _administrative_key_from_secrets() -> str | None:
    """Lê a chave protegida somente no instante de uma operação administrativa."""
    import streamlit as st

    valor = os.environ.get("SUPABASE_SERVICE_ROLE_KEY")
    try:
        valor = st.secrets.get("SUPABASE_SERVICE_ROLE_KEY", valor)
    except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
        pass
    return str(valor) if valor else None


def create_service(state: MutableMapping, settings_mapping: dict | None = None) -> Service:
    """Cria o cliente exclusivo da sessão Streamlit sem armazenar nada em disco."""
    if "_service" in state:
        return state["_service"]
    from web.api import SupabaseAPI
    from web.settings import Settings

    if settings_mapping is None:
        import streamlit as st

        settings_mapping = {nome: os.environ[nome] for nome in (
            "SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_ANON_KEY",
            "SUPABASE_SERVICE_ROLE_KEY", "SUPABASE_BACKEND_SECRET", "AUTH_EMAIL_ENABLED",
        ) if nome in os.environ}
        try:
            settings_mapping.update(dict(st.secrets))
        except (FileNotFoundError, st.errors.StreamlitSecretNotFoundError):
            pass
    # A chave administrativa não fica dentro do serviço persistido na sessão.
    configuracao = dict(settings_mapping)
    configuracao.pop("SUPABASE_SERVICE_ROLE_KEY", None)
    service = Service(AuthService(SupabaseAPI(Settings.from_mapping(configuracao),
                                             administrative_key_provider=_administrative_key_from_secrets)))
    state["_service"] = service
    return service
