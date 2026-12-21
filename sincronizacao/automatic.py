"""Executor de uma janela autorizada, sem sessão humana ou escrita no ERP."""

from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from decimal import Decimal
from datetime import date, datetime, timedelta, timezone
from hashlib import sha256
from typing import Any
from uuid import UUID

from integracoes.configuration import contract_fingerprint
from integracoes.gestaoclick import ContratoInvalido, GestaoClickError, TransporteConsulta, TransporteHTTPS
from integracoes.runtime import GestaoClickReader, build_reader
from sincronizacao.periodos import validar_periodo
from sincronizacao.service import reconcile
from web.errors import AuthenticationError, AuthorizationError
from web.settings import Settings

MAX_BATCH_DAYS = 30
MAX_JOB_SECONDS = 180


class SyncJobError(RuntimeError):
    """Interrompe o job com mensagem fixa, sem dados da origem ou credenciais."""


def _uuid(value: Any) -> str:
    """Exige identificador textual canônico antes de comparar escopos protegidos."""
    if not isinstance(value, str):
        raise ValueError("Identificador da sincronização inválido.")
    try:
        result = str(UUID(value))
    except ValueError:
        raise ValueError("Identificador da sincronização inválido.") from None
    if result != value:
        raise ValueError("Identificador da sincronização inválido.")
    return result


@dataclass(frozen=True, repr=False)
class JobConfiguration:
    """Agrupa configuração validada sem deixar segredos aparecerem no repr."""

    settings: Settings
    reader: GestaoClickReader
    secret: str
    contract_hash: str
    organization_id: str


def validar_configuracao(values: Mapping[str, Any], transport: TransporteConsulta | None = None) -> JobConfiguration:
    """Confere configuração completa sem rede, sem autenticar ou reservar trabalho."""
    if not isinstance(values, Mapping):
        raise ValueError("Configuração protegida da sincronização inválida.")
    allowed = {"SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SYNC_JOB_SECRET"}
    if any(not isinstance(key, str) or key not in allowed and not key.startswith("GESTAOCLICK_") for key in values):
        raise ValueError("Use somente a configuração dedicada da sincronização, sem chaves administrativas.")
    secret = values.get("SYNC_JOB_SECRET")
    if not isinstance(secret, str) or not re.fullmatch(r"[a-f0-9]{64}", secret):
        raise ValueError("O segredo dedicado da sincronização é inválido.")
    settings = Settings(supabase_url=values.get("SUPABASE_URL", ""),
                        publishable_key=values.get("SUPABASE_PUBLISHABLE_KEY", ""), timeout_seconds=10)
    organization_id = _uuid(values.get("GESTAOCLICK_ORGANIZATION_ID"))
    reader = build_reader(values, transport)
    _uuid(reader.config.source_id)
    # Limites menores por execução. Falha conserva o checkpoint e aguarda outro
    # ciclo, sem repetir a carga completa nem aguardar retries longos no mesmo job.
    reader = replace(reader, config=replace(reader.config, timeout_seconds=10, interval_seconds=1,
                     max_attempts=1, max_pages=100, max_records=10000, max_requests=100))
    fingerprint = contract_fingerprint(values)
    if not re.fullmatch(r"[a-f0-9]{64}", fingerprint):
        raise ValueError("A impressão do contrato é inválida.")
    return JobConfiguration(settings, reader, secret, fingerprint, organization_id)


def _validar_trabalho(raw: Any, config: JobConfiguration) -> dict:
    """Confere janela, loja, organização e contrato antes de consultar o ERP."""
    if not isinstance(raw, dict):
        raise SyncJobError("Reserva de sincronização inválida.")
    job = dict(raw)
    for key in ("automation_id", "claim", "source_id", "organization_id", "actor_id", "request_key"):
        _uuid(job.get(key))
    if (job["source_id"] != config.reader.config.source_id
            or job["organization_id"] != config.organization_id
            or job.get("store_id") != config.reader.config.store_id
            or job.get("contract_hash") != config.contract_hash):
        raise SyncJobError("O escopo autorizado não corresponde à configuração protegida.")
    first, last = validar_periodo(job.get("start"), job.get("end"))
    if (last - first).days + 1 > MAX_BATCH_DAYS:
        raise SyncJobError("A janela reservada excede trinta dias.")
    job["start"], job["end"] = first.isoformat(), last.isoformat()
    return job


def _validar_autorizacao(response: Any, job: dict) -> None:
    """Não aceita sucesso genérico nem alteração de identidade durante o job."""
    if (not isinstance(response, dict) or response.get("allowed") is not True
            or any(response.get(key) != job[key] for key in
                   ("organization_id", "actor_id", "source_id", "store_id", "contract_hash"))):
        raise SyncJobError("A autorização atual da sincronização foi recusada.")


def _validar_resultado(result: Any, job: dict, *, completed: bool, count: int | None = None,
                       quantity: Decimal | None = None, control: dict | None = None) -> dict:
    """Confere a reconciliação devolvida pelo banco antes de avançar o checkpoint."""
    expected = "completed" if completed else "previewed"
    if (not isinstance(result, dict) or result.get("status") != expected
            or result.get("period_start") != job["start"] or result.get("period_end") != job["end"]):
        raise SyncJobError("O resultado da sincronização não foi confirmado.")
    _uuid(result.get("id"))
    _uuid(result.get("claim_token"))
    if control is not None and (result["id"] != control["p_run_id"] or result["claim_token"] != control["p_claim_token"]):
        raise SyncJobError("O banco retornou outro lote durante a sincronização.")
    if count is not None and (type(result.get("row_count")) is not int or result["row_count"] != count):
        raise SyncJobError("A contagem reconciliada não foi confirmada.")
    if quantity is not None and Decimal(str(result.get("net_quantity"))) != quantity:
        raise SyncJobError("A quantidade reconciliada não foi confirmada.")
    if completed and result.get("coverage_confirmed") is not False:
        raise SyncJobError("O job não pode declarar conferência humana de abrangência.")
    return result


class _TransporteComPrazo:
    """Limita o GET ao orçamento restante sem introduzir qualquer método de escrita."""

    def __init__(self, delegate: TransporteConsulta | None, clock: Callable[[], float], deadline: float):
        """Guarda o transporte sem criar conexão até uma leitura autorizada."""
        self.delegate, self.clock, self.deadline = delegate, clock, deadline

    def get(self, url: str, headers: Mapping[str, str], timeout: float):
        """Recusa novo GET quando o orçamento termina, preservando o checkpoint."""
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise SyncJobError("O orçamento de execução terminou.")
        if self.delegate is None:
            self.delegate = TransporteHTTPS()
        return self.delegate.get(url, headers, min(timeout, remaining))


def agregar_pedidos_abertos(raw_rows: list[dict], period_start: str, period_end: str) -> list[dict]:
    """Agrega pedidos recentes sem misturar unidades nem alterar o payload versionado de vendas."""
    inicio = max(date.fromisoformat(period_start), date.fromisoformat(period_end) - timedelta(days=6))
    fim = date.fromisoformat(period_end)
    acumulados: dict[tuple[str, str], dict[str, Any]] = {}
    for row in raw_rows:
        status = row.get("status")
        if status not in {"separating", "potential"}:
            continue
        product_id = str(row.get("product_id") or "")
        if not re.fullmatch(r"[0-9]{1,30}", product_id):
            continue
        try:
            dia = date.fromisoformat(str(row.get("sale_date")))
            if dia < inicio or dia > fim:
                continue
            quantidade = Decimal(str(row["quantity"]))
            devolvida = Decimal(str(row["returned_quantity"]))
        except (KeyError, TypeError, ValueError, ArithmeticError):
            raise SyncJobError("Linha de pedido inválida para o quadro de pedidos.")
        chave = (product_id, status)
        item = acumulados.setdefault(chave, {"count": 0, "all_units": True, "quantity": Decimal("0")})
        item["count"] += 1
        if str(row.get("sigla_unidade") or "").strip().upper() != "UN":
            item["all_units"] = False
        else:
            item["quantity"] += quantidade - devolvida

    produtos: dict[str, dict[str, str | None]] = {}
    for (product_id, status), item in acumulados.items():
        campo = "separacao" if status == "separating" else "andamento"
        produtos.setdefault(product_id, {})[campo] = (
            format(item["quantity"], "f") if item["all_units"] else None
        )
    result = []
    for product_id, values in produtos.items():
        result.append({
            "id": product_id,
            "separacao": values.get("separacao", "0"),
            "andamento": values.get("andamento", "0"),
        })
    return sorted(result, key=lambda item: item["id"])


def executar_sincronizacao(api: Any, config: JobConfiguration, *, clock: Callable[[], float] = time.monotonic) -> dict:
    """Processa no máximo uma janela e retorna somente códigos técnicos.

    Cada etapa é autorizada pelo segredo delegado no banco. A configuração do
    Master e o contrato devem continuar vigentes antes do GET e do commit.
    Falhas nunca imprimem exceções externas nem promovem dados parciais; finish
    é o único passo que avança o checkpoint após commit comprovado. A retomada
    de um commit já concluído não consulta novamente o ERP.
    """
    deadline = clock() + MAX_JOB_SECONDS
    claim_token = None
    stage = "claim"

    def step(job: dict, action: str, payload: dict | None = None):
        """Encaminha somente ações fechadas e respeita o prazo antes de cada RPC."""
        if clock() >= deadline:
            raise SyncJobError("O orçamento de execução terminou.")
        return api.sync_job_rpc("sync_job_step", {"p_secret": config.secret, "p_claim": job["claim"],
                                "p_action": action, "p_payload": payload or {}})

    def authorize(job: dict) -> None:
        """Revalida autorização e vínculo, sem solicitar uma sessão humana."""
        _validar_autorizacao(step(job, "authorize", {"p_source_id": job["source_id"],
                            "p_store_id": job["store_id"]}), job)

    def finish(job: dict) -> None:
        """Só considera o checkpoint avançado após confirmação explícita do banco."""
        result = step(job, "finish")
        if not isinstance(result, dict) or result.get("status") != "completed" or result.get("finished") is not True:
            raise SyncJobError("A conclusão do checkpoint não foi confirmada.")

    try:
        raw = api.sync_job_rpc("sync_job_claim", {"p_secret": config.secret, "p_contract_hash": config.contract_hash})
        if raw is None:
            return {"status": "not_due"}
        # Só usar um claim estruturalmente válido para registrar falha. Nunca
        # encaminhar identificadores arbitrários de uma resposta incompleta.
        if isinstance(raw, dict):
            claim_token = _uuid(raw.get("claim"))
        stage = "validate_job"
        job = _validar_trabalho(raw, config)
        stage = "authorize"
        authorize(job)
        reader = replace(config.reader, _transport=_TransporteComPrazo(config.reader._transport, clock, deadline))
        client = reader.new_client()

        def update_catalog(control: dict) -> dict:
            """Atualiza o saldo agregado por produto; falha não invalida vendas já consolidadas."""
            if "produtos" not in reader._contrato.recursos:
                return {"status": "not_configured"}
            if "loja_id" not in reader._contrato.recursos["produtos"].filtros:
                return {"status": "not_configured"}
            if clock() >= deadline:
                return {"status": "skipped_budget"}
            try:
                catalog = reader.read_catalog(client=client)
                snapshot_at = datetime.fromtimestamp(clock(), timezone.utc).isoformat()
                result = api.sync_job_rpc("sync_job_catalog", {
                    "p_secret": config.secret,
                    "p_claim": job["claim"],
                    "p_run_id": control["p_run_id"],
                    "p_run_claim_token": control["p_claim_token"],
                    "p_snapshot_at": snapshot_at,
                    "p_expected_rows": catalog["product_count"],
                    "p_expected_stock": catalog["total_stock"],
                    "p_rows": catalog["rows"],
                })
                if (not isinstance(result, dict) or result.get("status") != "updated"
                        or result.get("product_count") != catalog["product_count"]):
                    raise SyncJobError("O banco não confirmou a fotografia automática do catálogo.")
                return {"status": "updated", "product_count": catalog["product_count"],
                        "total_stock": catalog["total_stock"], "snapshot_at": snapshot_at}
            except Exception as exc:
                print(json.dumps({"diag_stage": "catalog", "diag_type": type(exc).__name__},
                                 ensure_ascii=False), file=sys.stderr)
                return {"status": "failed", "error_code": "CATALOG_SYNC_FAILED"}

        def update_open_orders(control: dict, rows: list[dict] | None = None) -> dict:
            """Atualiza pedidos recentes com unidades lidas do ERP, sem versionar esse metadado."""
            if clock() >= deadline:
                return {"status": "skipped_budget"}
            try:
                if rows is None:
                    inicio = max(date.fromisoformat(job["start"]), date.fromisoformat(job["end"]) - timedelta(days=6))
                    reader = replace(config.reader, _transport=_TransporteComPrazo(
                        config.reader._transport, clock, deadline
                    ))
                    rows = reader.read(inicio.isoformat(), job["end"])
                produtos = agregar_pedidos_abertos(rows, job["start"], job["end"])
                result = api.sync_job_rpc("sync_job_pedidos_abertos", {
                    "p_secret": config.secret,
                    "p_claim": job["claim"],
                    "p_run_id": control["p_run_id"],
                    "p_run_claim_token": control["p_claim_token"],
                    "p_produtos": produtos,
                })
                if not isinstance(result, dict) or result.get("status") not in {
                    "updated", "skipped", "preserved_newer"
                }:
                    raise SyncJobError("O banco não confirmou o quadro automático de pedidos.")
                return {"status": result["status"], "product_count": result.get("product_count")}
            except Exception as exc:
                print(json.dumps({"diag_stage": "open_orders", "diag_type": type(exc).__name__},
                                 ensure_ascii=False), file=sys.stderr)
                return {"status": "failed", "error_code": "OPEN_ORDERS_SYNC_FAILED"}

        def report_partial_failure(open_orders_status: dict, catalog_status: dict) -> bool:
            """Mantém o lote concluído em retomada e agenda nova tentativa em 15 minutos."""
            partial = (
                open_orders_status.get("status") in {"failed", "skipped_budget"}
                or catalog_status.get("status") in {"failed", "skipped_budget", "not_configured"}
            )
            if not partial:
                return False
            result = api.sync_job_rpc("sync_job_partial_failure", {
                "p_secret": config.secret, "p_claim": job["claim"],
            })
            if not isinstance(result, dict) or result.get("status") != "retry_scheduled":
                raise SyncJobError("O banco não confirmou o reagendamento da sincronização parcial.")
            return True

        if job.get("completed_run") is not None:
            completed_run = _validar_resultado(job["completed_run"], job, completed=True)
            control = {"p_run_id": completed_run["id"], "p_claim_token": completed_run["claim_token"]}
            open_orders_status = update_open_orders(control)
            catalog_status = update_catalog(control)
            stage = "partial_failure"
            retry_scheduled = report_partial_failure(open_orders_status, catalog_status)
            if not retry_scheduled:
                finish(job)
            return {"status": "completed", "resumed": True, "retry_scheduled": retry_scheduled,
                    "open_orders": open_orders_status, "catalog": catalog_status}
        stage = "read"
        raw_rows = reader.read(job["start"], job["end"], client=client)
        stage = "reconcile"
        rows, quantity = reconcile(raw_rows, job["source_id"],
                                   job["store_id"], job["start"], job["end"])
        rows.sort(key=lambda row: (row["document_id"], row["line_id"]))
        content_hash = sha256(json.dumps(rows, sort_keys=True, separators=(",", ":"),
                            ensure_ascii=False, allow_nan=False).encode("utf-8")).hexdigest()
        stage = "begin"
        run = step(job, "begin", {"p_source_id": job["source_id"], "p_store_id": job["store_id"],
                   "p_request_key": job["request_key"], "p_period_start": job["start"], "p_period_end": job["end"],
                   "p_expected_rows": len(rows), "p_expected_quantity": str(quantity), "p_content_hash": content_hash})
        if not isinstance(run, dict):
            raise SyncJobError("O banco não confirmou a reserva do lote.")
        if run.get("status") == "completed":
            completed_run = _validar_resultado(run, job, completed=True, count=len(rows), quantity=quantity)
            control = {"p_run_id": completed_run["id"], "p_claim_token": completed_run["claim_token"]}
            open_orders_status = update_open_orders(control, raw_rows)
            catalog_status = update_catalog(control)
            stage = "partial_failure"
            retry_scheduled = report_partial_failure(open_orders_status, catalog_status)
            if not retry_scheduled:
                finish(job)
            return {"status": "completed", "resumed": True, "retry_scheduled": retry_scheduled,
                    "open_orders": open_orders_status, "catalog": catalog_status}
        if run.get("status") not in {"staging", "previewed"}:
            raise SyncJobError("O estado do lote não permite preparar a sincronização.")
        control = {"p_run_id": _uuid(run.get("id")), "p_claim_token": _uuid(run.get("claim_token"))}
        stage = "stage"
        for offset in range(0, len(rows), 100):
            step(job, "stage", {**control, "p_page": offset // 100 + 1, "p_rows": rows[offset:offset + 100]})
        stage = "preview"
        preview = step(job, "preview", control)
        _validar_resultado(preview, job, completed=False, count=len(rows), quantity=quantity, control=control)
        authorize(job)
        stage = "commit"
        completed = step(job, "commit", {**control, "p_coverage_confirmed": False})
        _validar_resultado(completed, job, completed=True, count=len(rows), quantity=quantity, control=control)
        stage = "open_orders"
        open_orders_status = update_open_orders(control, raw_rows)
        stage = "catalog"
        catalog_status = update_catalog(control)
        stage = "partial_failure"
        retry_scheduled = report_partial_failure(open_orders_status, catalog_status)
        if not retry_scheduled:
            stage = "finish"
            finish(job)
        return {"status": "completed", "resumed": False, "retry_scheduled": retry_scheduled,
                "open_orders": open_orders_status, "catalog": catalog_status}
    except Exception as exc:
        # Registra apenas estágio, tipo e mensagem fixa interna (sem tokens/PII).
        if isinstance(exc, AuthenticationError):
            safe_reason = "SUPABASE_API_KEY_OR_URL_REJECTED"
        elif isinstance(exc, AuthorizationError):
            safe_reason = "SYNC_JOB_SECRET_OR_APPROVAL_REJECTED"
        else:
            safe_reason = str(exc)[:180] if isinstance(
                exc, (ContratoInvalido, GestaoClickError, SyncJobError, ValueError)
            ) else ""
        print(json.dumps({"diag_stage": stage, "diag_type": type(exc).__name__,
                          "diag_reason": safe_reason}, ensure_ascii=False), file=sys.stderr)
        # Mensagem externa pode conter tokens, PII ou parâmetros. Nada disso é
        # impresso, retornado ou enviado ao banco. Falha ao registrar fail mantém
        # o lease até expirar; a mesma janela será retomada sem avanço antecipado.
        if claim_token:
            try:
                api.sync_job_rpc("sync_job_step", {"p_secret": config.secret, "p_claim": claim_token,
                                 "p_action": "fail", "p_payload": {}})
            except Exception:
                pass
        return {"status": "failed", "error_code": "SYNC_FAILED"}
