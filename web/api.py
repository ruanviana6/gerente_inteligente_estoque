"""Cliente HTTP mínimo para Supabase Auth e RPC, sem acesso ao ERP."""

import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from threading import Lock
from typing import Any

from web.errors import (
    AppError,
    AuthenticationError,
    AuthorizationError,
    ConfigurationError,
    RateLimited,
    ServiceUnavailable,
)
from web.settings import Settings, _jwt_role, _valid_key

MAX_RESPONSE_BYTES = 50 * 1024 * 1024


@dataclass(frozen=True, repr=False)
class HTTPResponse:
    """Transporta status e bytes; repr não revela uma resposta que contenha tokens."""

    status: int
    body: bytes
    sqlstate: str | None = None


def _http_app_error(error: AppError, response: HTTPResponse) -> AppError:
    """Anexa somente metadados técnicos já extraídos e validados da resposta HTTP."""
    error.http_status = response.status
    error.sqlstate = response.sqlstate
    error.reason_code = f"http_{response.status}"
    return error


def _transport_error(message: str, reason_code: str) -> ServiceUnavailable:
    """Cria erro de transporte com código técnico fixo, sem URL, corpo ou token."""
    error = ServiceUnavailable(message)
    error.reason_code = reason_code
    return error


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Impede que um redirecionamento encaminhe headers secretos para outra origem."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        """Recusa redirecionamento em vez de repetir credenciais automaticamente."""
        return None


def _http_request(
    opener, method: str, url: str, headers: Mapping[str, str], payload: bytes | None, timeout: int,
) -> HTTPResponse:
    """Usa headers novos por requisição e mantém TLS, timeout e limite de resposta."""
    request = urllib.request.Request(url, data=payload, headers=dict(headers), method=method)
    try:
        with opener.open(request, timeout=timeout) as response:
            body = response.read(MAX_RESPONSE_BYTES + 1)
            if len(body) > MAX_RESPONSE_BYTES:
                raise _transport_error(
                    "A resposta excedeu o limite permitido. Reduza o período consultado.",
                    "response_too_large",
                )
            return HTTPResponse(response.status, body)
    except urllib.error.HTTPError as exc:
        # O corpo pode conter informações internas. Extrair somente SQLSTATE
        # (código de cinco caracteres) e descartar todo o restante.
        status = exc.code
        sqlstate = None
        try:
            body = exc.read(65537)
            if len(body) <= 65536:
                parsed = json.loads(body)
                candidate = parsed.get("code") if isinstance(parsed, dict) else None
                if isinstance(candidate, str) and re.fullmatch(r"[0-9A-Z]{5}", candidate):
                    sqlstate = candidate
        except (ValueError, TypeError, UnicodeError, OSError):
            pass
        finally:
            exc.close()
        return HTTPResponse(status, b"", sqlstate)
    except TimeoutError:
        raise _transport_error("Não foi possível acessar o Supabase. Tente novamente.", "timeout") from None
    except urllib.error.URLError as exc:
        is_timeout = isinstance(getattr(exc, "reason", None), TimeoutError)
        raise _transport_error(
            "Não foi possível acessar o Supabase. Tente novamente.",
            "timeout" if is_timeout else "network_error",
        ) from None
    except OSError:
        raise _transport_error("Não foi possível acessar o Supabase. Tente novamente.", "network_error") from None


class _HTTPTransport:
    """Reutiliza configuração TLS/proxy somente dentro de um cliente Supabase.

    Não é um pool de conexões. Não há CookieProcessor, tokens, headers padrão
    de autenticação ou cache de respostas no opener. Cada navegador recebe
    seu próprio cliente; o lock protege os handlers de chamadas concorrentes.
    """

    def __init__(self) -> None:
        """Adia a configuração do opener até a primeira requisição desta instância."""
        self._opener = None
        self._lock = Lock()

    def __call__(self, method, url, headers, payload, timeout) -> HTTPResponse:
        """Envia uma requisição com credenciais explícitas, sem reter seus headers."""
        with self._lock:
            if self._opener is None:
                self._opener = urllib.request.build_opener(_NoRedirect())
            return _http_request(self._opener, method, url, headers, payload, timeout)


def http_transport(
    method: str, url: str, headers: Mapping[str, str], payload: bytes | None, timeout: int,
) -> HTTPResponse:
    """Executa uma chamada isolada, conservando o contrato usado nos testes HTTP."""
    return _HTTPTransport()(method, url, headers, payload, timeout)


Transport = Callable[[str, str, Mapping[str, str], bytes | None, int], HTTPResponse]


def _reject_constant(value: str) -> None:
    """JSON da API não admite NaN nem infinito, mesmo que o parser padrão aceite."""
    raise ValueError("Número inválido no JSON.")


class SupabaseAPI:
    """Isola transporte e chaves; consultas normais sempre usam a identidade do usuário."""

    def __init__(self, settings: Settings, transport: Transport | None = None,
                 administrative_key_provider: Callable[[], str | None] | None = None) -> None:
        """Cria um cliente sem sessão compartilhada nem cache de resultados."""
        self.settings = settings
        self._transport = transport if transport is not None else _HTTPTransport()
        self._administrative_key_provider = administrative_key_provider

    def _request(
        self, method: str, path: str, payload: dict | None = None,
        access_token: str | None = None, *, administrative: bool = False,
    ) -> Any:
        """Serializa JSON estrito e converte falhas externas em mensagens seguras."""
        key = (self._administrative_key_provider() if self._administrative_key_provider
               else self.settings.service_role_key) if administrative else self.settings.publishable_key
        if key is None or (administrative and not _valid_key(key, administrative=True)):
            raise ConfigurationError("A criação de contas exige a configuração administrativa protegida.")
        headers = {"apikey": key, "Content-Type": "application/json", "Accept": "application/json"}
        # Chaves legadas anon são JWTs: PostgREST precisa recebê-las também
        # em Authorization para selecionar o papel anon. Chaves sb_publishable
        # não são JWTs e devem permanecer exclusivamente no header apikey.
        bearer = key if administrative else (
            access_token if access_token is not None else key if _jwt_role(key) == "anon" else None
        )
        if bearer:
            if not isinstance(bearer, str) or not re.fullmatch(r"[A-Za-z0-9_.-]{1,16384}", bearer):
                raise AuthenticationError("Sessão inválida. Entre novamente.")
            headers["Authorization"] = f"Bearer {bearer}"
        try:
            data = json.dumps(payload, allow_nan=False).encode("utf-8") if payload is not None else None
        except (ValueError, TypeError, OverflowError):
            raise AppError("Os dados enviados contêm um valor inválido.") from None
        try:
            response = self._transport(method, self.settings.supabase_url + path, headers, data, self.settings.timeout_seconds)
        except TimeoutError:
            raise _transport_error("Não foi possível acessar o Supabase. Tente novamente.", "timeout") from None
        except OSError:
            raise _transport_error("Não foi possível acessar o Supabase. Tente novamente.", "network_error") from None
        if response.status == 429:
            raise _http_app_error(RateLimited("Muitas tentativas. Aguarde alguns minutos antes de tentar novamente."), response)
        if response.status in {401, 403}:
            error = AuthenticationError if response.status == 401 else AuthorizationError
            raise _http_app_error(error("Acesso negado ou sessão encerrada. Entre novamente ou consulte o Master."), response)
        if 400 <= response.status < 500:
            if path.startswith("/auth/v1/") and not administrative:
                raise _http_app_error(AuthenticationError("Não foi possível autenticar ou atualizar a conta. Confira os dados."), response)
            raise _http_app_error(AppError("A operação foi recusada. Confira os dados e as permissões."), response)
        if not 200 <= response.status < 300:
            raise _http_app_error(ServiceUnavailable("O serviço está indisponível. Tente novamente mais tarde."), response)
        if len(response.body) > MAX_RESPONSE_BYTES:
            raise _transport_error("A resposta excedeu o limite permitido.", "response_too_large")
        if not response.body:
            return None
        try:
            return json.loads(response.body, parse_constant=_reject_constant)
        except (ValueError, UnicodeError):
            raise _transport_error("O serviço retornou uma resposta inválida.", "invalid_json") from None

    def auth(
        self, method: str, path: str, payload: dict | None = None, access_token: str | None = None,
    ) -> Any:
        """Permite somente os endpoints de autenticação utilizados pela aplicação."""
        allowed = {
            ("POST", "token?grant_type=password"), ("POST", "token?grant_type=refresh_token"),
            ("GET", "user"), ("PUT", "user"), ("POST", "logout?scope=global"),
            ("POST", "logout?scope=local"),
            ("POST", "recover"), ("POST", "verify"),
        }
        if (method, path) not in allowed:
            raise AuthorizationError("Endpoint de autenticação não permitido.")
        return self._request(method, "/auth/v1/" + path, payload, access_token)

    def rpc(self, name: str, payload: dict | None, access_token: str) -> Any:
        """Chama uma função publicada com JWT do usuário; RLS continua aplicada."""
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,62}", name):
            raise AppError("Nome de operação inválido.")
        if not access_token:
            raise AuthenticationError("Entre para continuar.")
        if payload is not None and not isinstance(payload, dict):
            raise AppError("Os parâmetros da operação devem formar um objeto.")
        parameters = dict(payload or {})
        # Somente a configuração do servidor pode identificar este backend. O
        # segredo não concede permissões; o banco também exige identidade ativa.
        parameters.pop("p_backend_secret", None)
        if name == "load_inventory":
            parameters["p_backend_secret"] = self.settings.backend_secret
        return self._request("POST", "/rest/v1/rpc/" + name, parameters, access_token)

    def session_rpc(self, name: str, payload: dict, access_token: str | None = None) -> Any:
        """Restringe retomada aos RPCs próprios e injeta somente o segredo do servidor."""
        allowed = {"persistent_register", "persistent_claim", "persistent_finish", "persistent_release", "persistent_forget"}
        if name not in allowed or not isinstance(payload, dict):
            raise AuthorizationError("Operação de sessão não permitida.")
        if not self.settings.backend_secret:
            raise ConfigurationError("O acesso persistente exige o segredo protegido do backend.")
        if name in {"persistent_register", "persistent_finish"} and not access_token:
            raise AuthenticationError("Entre para continuar.")
        params = dict(payload)
        params["p_backend_secret"] = self.settings.backend_secret
        return self._request("POST", "/rest/v1/rpc/" + name, params, access_token)

    def _create_auth_user(self, email: str, password: str) -> dict:
        """Usa a chave administrativa somente neste endpoint, após autorização no AuthService."""
        return self._request(
            "POST", "/auth/v1/admin/users",
            {"email": email, "password": password, "email_confirm": True}, administrative=True,
        )

    def _reset_auth_password(self, user_id: str, password: str) -> dict:
        """Altera somente a senha de uma identidade validada pelo serviço Master."""
        if not re.fullmatch(r"[0-9a-f-]{36}", user_id):
            raise AppError("Identificador de conta inválido.")
        return self._request("PUT", "/auth/v1/admin/users/" + user_id,
                             {"password": password}, administrative=True)

    def fiscal_demo(self, request_id: str, reconcile: bool, access_token: str):
        """Invoca somente a função DEMO autenticada, com identidade do funcionário."""
        if not re.fullmatch(r"[0-9a-f-]{36}", request_id) or type(reconcile) is not bool or not access_token:
            raise AuthorizationError("Solicitação fiscal inválida.")
        return self._request("POST", "/functions/v1/fiscal-demo", {
            "request_id": request_id, "action": "reconcile_demo" if reconcile else "execute_demo",
        }, access_token)

    def job_rpc(self, name: str, payload: dict) -> Any:
        """Limita o worker sem sessão às três funções protegidas pelo segredo dedicado."""
        if name not in {"report_job_claim", "report_job_authorize", "report_job_finish"}:
            raise AuthorizationError("Operação não permitida para o agendador.")
        secret = payload.get("p_job_secret") if isinstance(payload, dict) else None
        if not isinstance(secret, str) or len(secret) < 32:
            raise ConfigurationError("Configure o segredo dedicado do agendador em ambiente protegido.")
        # A credencial do job fica no corpo HTTPS, nunca na URL, nos logs ou no bearer.
        return self._request("POST", "/rest/v1/rpc/" + name, payload)

    def sync_job_rpc(self, name: str, payload: dict) -> Any:
        """Restringe a sincronização agendada a três RPCs e um segredo dedicado.

        Não reutiliza JWT do Master, chave administrativa ou segredo de sessão.
        O banco vincula o segredo à organização e revalida a autorização em
        cada etapa; o cliente não permite escolher outro endpoint pelo job.
        """
        if name not in {"sync_job_claim", "sync_job_step", "sync_job_catalog"} or not isinstance(payload, dict):
            raise AuthorizationError("Operação não permitida para o agendador de sincronização.")
        if name == "sync_job_claim":
            expected = {"p_secret", "p_contract_hash"}
        elif name == "sync_job_step":
            expected = {"p_secret", "p_claim", "p_action", "p_payload"}
        else:
            expected = {
                "p_secret", "p_claim", "p_run_id", "p_run_claim_token",
                "p_snapshot_at", "p_expected_rows", "p_expected_stock", "p_rows",
            }
        if set(payload) != expected:
            raise AppError("Parâmetros inválidos para sincronização agendada.")
        secret = payload["p_secret"]
        if not isinstance(secret, str) or not re.fullmatch(r"[a-f0-9]{64}", secret):
            raise ConfigurationError("Configure o segredo dedicado da sincronização em ambiente protegido.")
        if name == "sync_job_claim":
            if not isinstance(payload["p_contract_hash"], str) or not re.fullmatch(r"[a-f0-9]{64}", payload["p_contract_hash"]):
                raise AppError("Contrato de sincronização inválido.")
        elif name == "sync_job_step":
            if (not isinstance(payload["p_claim"], str)
                    or not re.fullmatch(r"[a-f0-9-]{36}", payload["p_claim"])
                    or not isinstance(payload["p_action"], str)
                    or payload["p_action"] not in {"authorize", "begin", "stage", "preview", "commit", "finish", "fail"}
                    or not isinstance(payload["p_payload"], dict)):
                raise AppError("Etapa de sincronização inválida.")
        else:
            if (not isinstance(payload["p_claim"], str)
                    or not re.fullmatch(r"[a-f0-9-]{36}", payload["p_claim"])
                    or any(not isinstance(payload[key], str) or not re.fullmatch(r"[a-f0-9-]{36}", payload[key])
                           for key in ("p_run_id", "p_run_claim_token"))
                    or not isinstance(payload["p_snapshot_at"], str)
                    or len(payload["p_snapshot_at"]) > 40
                    or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|\+00:00)", payload["p_snapshot_at"])
                    or type(payload["p_expected_rows"]) is not int
                    or not 1 <= payload["p_expected_rows"] <= 10000
                    or not isinstance(payload["p_expected_stock"], str)
                    or not re.fullmatch(r"-?[0-9]{1,13}(?:\.[0-9]{1,6})?", payload["p_expected_stock"])
                    or not isinstance(payload["p_rows"], list)
                    or len(payload["p_rows"]) != payload["p_expected_rows"]):
                raise AppError("Lote de catálogo inválido para sincronização agendada.")
        try:
            size = len(json.dumps(payload, allow_nan=False).encode("utf-8"))
        except (ValueError, TypeError, OverflowError):
            raise AppError("Dados inválidos para sincronização agendada.") from None
        if size > 2 * 1024 * 1024:
            raise AppError("O lote de sincronização excedeu o limite permitido.")
        return self._request("POST", "/rest/v1/rpc/" + name, payload)
