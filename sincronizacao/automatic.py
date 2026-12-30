"""Executor de uma janela autorizada, sem sessão humana ou escrita no ERP."""

from __future__ import annotations

import json
import re
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from decimal import Decimal
from hashlib import sha256
from typing import Any
from uuid import UUID

from integracoes.catalog_full import consultar_catalogo_automatico
from integracoes.configuration import contract_fingerprint
from integracoes.gestaoclick import ContratoInvalido, GestaoClickError, TransporteConsulta, TransporteHTTPS
from integracoes.runtime import GestaoClickReader, build_reader
from sincronizacao.periodos import validar_periodo
from sincronizacao.service import reconcile
from web.errors import AppError, ServiceUnavailable
from web.settings import Settings

MAX_BATCH_DAYS = 30
MAX_JOB_SECONDS = 180
STAGE_PAGE_SIZE = 50
TRANSIENT_HTTP_STATUSES = frozenset({502, 503, 504})
TRANSIENT_REASON_CODES = frozenset({"timeout", "network_error"})
TRANSIENT_RETRY_DELAYS = (1.0, 2.0)
_ALLOWED_REASON_CODES = frozenset({"timeout", "network_error", "response_too_large", "invalid_json"})


def _is_transient_rpc_error(exc: Exception) -> bool:
    """Identifica apenas falhas transitórias de rede/gateway (502/503/504/timeout)."""
    if not isinstance(exc, ServiceUnavailable):
        return False
    http_status = getattr(exc, "http_status", None)
    reason_code = getattr(exc, "reason_code", None)
    if type(http_status) is int:
        return http_status in TRANSIENT_HTTP_STATUSES
    return reason_code in TRANSIENT_REASON_CODES


def _safe_app_reason(exc: AppError) -> str:
    """Formata apenas códigos técnicos validados (HTTP, SQLSTATE ou timeout/rede)."""
    parts: list[str] = []
    http_status = getattr(exc, "http_status", None)
    sqlstate = getattr(exc, "sqlstate", None)
    reason_code = getattr(exc, "reason_code", None)
    if type(http_status) is int and 100 <= http_status <= 599:
        parts.append(f"http={http_status}")
    if isinstance(sqlstate, str) and re.fullmatch(r"[0-9A-Z]{5}", sqlstate):
        parts.append(f"sqlstate={sqlstate}")
    if isinstance(reason_code, str) and reason_code in _ALLOWED_REASON_CODES:
        parts.append(reason_code)
    return " ".join(parts) if parts else type(exc).__name__.lower()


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
    allowed = {"SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SUPABASE_ANON_KEY", "SYNC_JOB_SECRET"}
    if any(not isinstance(key, str) or key not in allowed and not key.startswith("GESTAOCLICK_") for key in values):
        raise ValueError("Use somente a configuração dedicada da sincronização, sem chaves administrativas.")
    secret = values.get("SYNC_JOB_SECRET")
    if not isinstance(secret, str) or not re.fullmatch(r"[a-f0-9]{64}", secret):
        raise ValueError("O segredo dedicado da sincronização é inválido.")
    settings = Settings(supabase_url=values.get("SUPABASE_URL", ""),
                        publishable_key=values.get("SUPABASE_PUBLISHABLE_KEY") or values.get("SUPABASE_ANON_KEY", ""), timeout_seconds=60)
    organization_id = _uuid(values.get("GESTAOCLICK_ORGANIZATION_ID"))
    reader = build_reader(values, transport)
    _uuid(reader.config.source_id)
    # Limites menores por execução. Falha conserva o checkpoint e aguarda outro
    # ciclo, sem repetir a carga completa nem aguardar retries longos no mesmo job.
    reader = replace(reader, config=replace(reader.config, timeout_seconds=10, interval_seconds=1,
                     max_attempts=1, max_pages=100, max_records=10000, max_requests=150))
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
        self.requests = 0
        self.max_requests = 150

    def get(self, url: str, headers: Mapping[str, str], timeout: float):
        """Recusa novo GET quando o orçamento termina, preservando o checkpoint."""
        remaining = self.deadline - self.clock()
        if remaining <= 0:
            raise SyncJobError("O orçamento de execução terminou.")
        if self.requests >= self.max_requests:
            raise SyncJobError("O limite de consultas do job foi atingido.")
        self.requests += 1
        if self.delegate is None:
            self.delegate = TransporteHTTPS()
        return self.delegate.get(url, headers, min(timeout, remaining))


def executar_sincronizacao(
    api: Any,
    config: JobConfiguration,
    *,
    clock: Callable[[], float] = time.monotonic,
    sleep: Callable[[float], None] = time.sleep,
) -> dict:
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
    reader = replace(
        config.reader,
        _transport=_TransporteComPrazo(config.reader._transport, clock, deadline),
    )

    def step(job: dict, action: str, payload: dict | None = None):
        """Encaminha somente ações fechadas, respeita prazo e aplica retry transitório."""
        retryable = action in {"authorize", "stage", "preview"}
        attempt = 0
        while True:
            if clock() >= deadline:
                raise SyncJobError("O orçamento de execução terminou.")
            try:
                return api.sync_job_rpc(
                    "sync_job_step",
                    {
                        "p_secret": config.secret,
                        "p_claim": job["claim"],
                        "p_action": action,
                        "p_payload": payload or {},
                    },
                )
            except Exception as exc:
                if not retryable or attempt >= len(TRANSIENT_RETRY_DELAYS) or not _is_transient_rpc_error(exc):
                    raise
                delay = TRANSIENT_RETRY_DELAYS[attempt]
                if clock() + delay >= deadline:
                    raise
                sleep(delay)
                attempt += 1

    def authorize(job: dict) -> None:
        """Revalida autorização e vínculo, sem solicitar uma sessão humana."""
        _validar_autorizacao(step(job, "authorize", {"p_source_id": job["source_id"],
                            "p_store_id": job["store_id"]}), job)

    def finish(job: dict) -> None:
        """Só considera o checkpoint avançado após confirmação explícita do banco."""
        result = step(job, "finish")
        if not isinstance(result, dict) or result.get("status") != "completed" or result.get("finished") is not True:
            raise SyncJobError("A conclusão do checkpoint não foi confirmada.")

    def sync_catalog(job: dict, completed_run: dict) -> None:
        """Atualiza a fotografia do catálogo somente após vendas consolidadas."""
        authorize(job)
        catalog = consultar_catalogo_automatico(
            config.reader.config, job["store_id"], transporte=reader._transport,
        )
        rows = catalog.linhas_snapshot()
        rows_size = len(json.dumps(
            rows, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False,
        ).encode("utf-8"))
        if (not rows or len(rows) != catalog.total_informado or len(rows) > 10000
                or rows_size > 700000 or catalog.soma_estoque is None
                or any(product.nome is None for product in catalog.produtos)
                or any(product.estoque is None or product.estoque < 0 for product in catalog.produtos)):
            raise SyncJobError("A fotografia completa do catálogo não pôde ser reconciliada.")
        run_id = _uuid(completed_run.get("id"))
        run_claim_token = _uuid(completed_run.get("claim_token"))
        snapshot_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        result = api.sync_job_rpc("sync_job_catalog", {
            "p_secret": config.secret,
            "p_claim": job["claim"],
            "p_run_id": run_id,
            "p_run_claim_token": run_claim_token,
            "p_snapshot_at": snapshot_at,
            "p_expected_rows": len(rows),
            "p_expected_stock": format(catalog.soma_estoque, "f"),
            "p_rows": rows,
        })
        if (not isinstance(result, dict)
                or result.get("status") != "updated"
                or result.get("product_count") != len(rows)
                or Decimal(str(result.get("total_stock"))) != catalog.soma_estoque):
            raise SyncJobError("A fotografia do catálogo não foi confirmada pelo banco.")
        _uuid(result.get("snapshot_id"))
        authorize(job)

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
        if job.get("completed_run") is not None:
            _validar_resultado(job["completed_run"], job, completed=True)
            stage = "catalog"
            sync_catalog(job, job["completed_run"])
            finish(job)
            return {"status": "completed", "resumed": True}
        stage = "read"
        raw_rows = reader.read(job["start"], job["end"])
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
            _validar_resultado(run, job, completed=True, count=len(rows), quantity=quantity)
            stage = "catalog"
            sync_catalog(job, run)
            finish(job)
            return {"status": "completed", "resumed": True}
        if run.get("status") not in {"staging", "previewed"}:
            raise SyncJobError("O estado do lote não permite preparar a sincronização.")
        control = {"p_run_id": _uuid(run.get("id")), "p_claim_token": _uuid(run.get("claim_token"))}
        stage = "stage"
        for offset in range(0, len(rows), STAGE_PAGE_SIZE):
            step(
                job,
                "stage",
                {**control, "p_page": offset // STAGE_PAGE_SIZE + 1, "p_rows": rows[offset:offset + STAGE_PAGE_SIZE]},
            )
        stage = "preview"
        preview = step(job, "preview", control)
        _validar_resultado(preview, job, completed=False, count=len(rows), quantity=quantity, control=control)
        authorize(job)
        stage = "commit"
        completed = step(job, "commit", {**control, "p_coverage_confirmed": False})
        _validar_resultado(completed, job, completed=True, count=len(rows), quantity=quantity, control=control)
        stage = "catalog"
        sync_catalog(job, completed)
        stage = "finish"
        finish(job)
        return {"status": "completed", "resumed": False}
    except Exception as exc:
        # Registra apenas estágio, tipo e motivo técnico validado (sem tokens/PII).
        if isinstance(exc, (ContratoInvalido, GestaoClickError, SyncJobError, ValueError)):
            safe_reason = str(exc)[:180]
        elif isinstance(exc, AppError):
            safe_reason = _safe_app_reason(exc)[:180]
        else:
            safe_reason = ""
        diagnostic = {"diag_stage": stage, "diag_type": type(exc).__name__, "diag_reason": safe_reason}
        if isinstance(exc, AppError):
            # Somente metadados técnicos validados; nunca incluir texto/corpo da resposta.
            http_status = getattr(exc, "http_status", None)
            sqlstate = getattr(exc, "sqlstate", None)
            if type(http_status) is int and 100 <= http_status <= 599:
                diagnostic["diag_http_status"] = http_status
            if isinstance(sqlstate, str) and re.fullmatch(r"[0-9A-Z]{5}", sqlstate):
                diagnostic["diag_sqlstate"] = sqlstate
            diagnostic["diag_internal_type"] = type(exc).__name__
        print(json.dumps(diagnostic, ensure_ascii=False), file=sys.stderr)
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
