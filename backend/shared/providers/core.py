"""Calls to model APIs, with the cost record and the workspace cap. See shared/providers/__init__.py."""

import contextvars
import logging
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal

import requests

from shared import outbound_http
from shared.config import settings
from shared.db.repositories import api_calls
from shared.providers import prices as prices_module
from shared.providers.prices import estimate_cost_usd

logger = logging.getLogger(__name__)

_workspace_id: contextvars.ContextVar[int | None] = contextvars.ContextVar("providers_workspace_id", default=None)


class WorkspaceCapExceeded(Exception):
    """The workspace has used its monthly cost cap. The call was not made."""

    def __init__(self, workspace_id: int, cap: Decimal, spent: Decimal):
        super().__init__(f"Workspace {workspace_id} has used its monthly cap")
        self.workspace_id = workspace_id
        self.cap = cap
        self.spent = spent


class ProviderAuthError(Exception):
    """
    A provider refused our key (HTTP 401 or 403). It is never retried: another try with the same key fails the same
    way and costs time. The message names the provider and the status, never the key.
    """

    def __init__(self, provider: str, status_code: int, hint: str = ""):
        super().__init__(hint or f"{provider} refused our key (HTTP {status_code})")
        self.provider = provider
        self.status_code = status_code


class ProviderDailyLimitReached(ProviderAuthError):
    """
    The provider got as many calls today as PROVIDER_DAILY_CALL_LIMITS allows (the last guard after every other limit). The call was not made.
    It stops the job at once like a used up quota, and the log shows an error so that someone looks.
    """

    def __init__(self, provider: str, limit: int):
        super().__init__(provider, 429)
        self.args = (f"{provider} has had its {limit} calls of today",)


class ProviderQuotaError(ProviderAuthError):
    """
    A provider says our quota is used up (HTTP 429, RESOURCE_EXHAUSTED). It is handled like a refused key: the
    job fails at once with a plain reason and nothing is retried, because the quota does not come back in seconds.
    """

    def __init__(self, provider: str):
        super().__init__(provider, 429)
        self.args = (f"{provider} says its quota is used up (HTTP 429)",)


VERTEX_LOGIN_HINT = (
    "Google Cloud login is not valid or has no permission. Run gcloud auth application-default login again."
)
_VERTEX_SCOPES = ["https://www.googleapis.com/auth/cloud-platform"]
_VERTEX_TOKEN_TIMEOUT_SECONDS = 15

_vertex_credentials = None
_vertex_lock = threading.Lock()


# The whole getting of a token, the lock and the look for the login included, may take this long. Past it the call is given up as not
# answered (a network problem), never as a refused login.
_VERTEX_TOKEN_TOTAL_SECONDS = 30


def _vertex_token() -> str:
    """
    An access token from the Application Default Credentials (the login made with
    `gcloud auth application-default login`). It is refreshed when it has run out. The token is never logged.
    A login that is refused or missing is a ProviderAuthError with the plain hint, and no retry. A token that cannot be had in time
    or because the network is down is a requests.Timeout or ConnectionError: this one answer is lost, the login is not blamed.
    """
    box: dict = {}

    def get() -> None:
        try:
            box["token"] = _vertex_token_now()
        except BaseException as error:  # noqa: BLE001 - handed to the caller below
            box["error"] = error

    thread = threading.Thread(target=get, name="vertex-token", daemon=True)
    thread.start()
    thread.join(_VERTEX_TOKEN_TOTAL_SECONDS)
    if thread.is_alive():
        logger.error("Diagnosis %s: Google Cloud login did not answer in %s seconds", _diagnosis_id(), _VERTEX_TOKEN_TOTAL_SECONDS)
        raise requests.Timeout(f"Google Cloud login did not answer in {_VERTEX_TOKEN_TOTAL_SECONDS} seconds")
    if "error" in box:
        raise box["error"]
    return box["token"]


def _vertex_token_now() -> str:
    global _vertex_credentials
    import google.auth
    import google.auth.exceptions
    from google.auth.transport.requests import Request

    class _TimedRequest(Request):
        def __call__(self, url, method="GET", body=None, headers=None, timeout=_VERTEX_TOKEN_TIMEOUT_SECONDS, **kwargs):
            return super().__call__(url, method=method, body=body, headers=headers, timeout=timeout, **kwargs)

    if not _vertex_lock.acquire(timeout=_VERTEX_TOKEN_TOTAL_SECONDS):
        raise requests.Timeout("Another call has been getting the Google Cloud login for too long")
    try:
        try:
            if _vertex_credentials is None:
                _vertex_credentials, _ = google.auth.default(scopes=_VERTEX_SCOPES)
            if not _vertex_credentials.valid:
                _vertex_credentials.refresh(_TimedRequest())
            return _vertex_credentials.token
        except google.auth.exceptions.TransportError as error:
            logger.error("Diagnosis %s: Google Cloud login could not be reached (%s)", _diagnosis_id(), type(error).__name__)
            raise requests.ConnectionError("Google Cloud login could not be reached") from None
        except google.auth.exceptions.GoogleAuthError as error:
            _vertex_credentials = None
            # The class of the error only: its text can name files of the login.
            logger.error("Diagnosis %s: Google Cloud login failed (%s)", _diagnosis_id(), type(error).__name__)
            raise ProviderAuthError("vertex_gemini", 401, VERTEX_LOGIN_HINT) from None
    finally:
        _vertex_lock.release()


# Auth failures seen during a diagnosis, by diagnosis id. The job runner reads them after every step, so a
# failure that an engine swallowed with a broad `except` still stops the diagnosis before more money is spent.
_auth_failures: dict[str, ProviderAuthError] = {}
_auth_lock = threading.Lock()


def take_auth_failure(diagnosis_id: str) -> ProviderAuthError | None:
    """The first auth failure noted for this diagnosis, once. None when there was none."""
    with _auth_lock:
        return _auth_failures.pop(diagnosis_id, None)


def _note_auth_failure(diagnosis_id: str | None, error: ProviderAuthError) -> None:
    if diagnosis_id is None:
        return
    with _auth_lock:
        _auth_failures.setdefault(diagnosis_id, error)


def set_workspace(workspace_id: int | None) -> None:
    """Say which workspace the calls of the current request or task belong to. None means no workspace (the free diagnosis)."""
    _workspace_id.set(workspace_id)


@contextmanager
def workspace_scope(workspace_id: int | None):
    """Calls inside the block belong to `workspace_id`."""
    token = _workspace_id.set(workspace_id)
    try:
        yield
    finally:
        _workspace_id.reset(token)


def _diagnosis_id() -> str | None:
    run_id = outbound_http.get_run_id()
    return None if run_id == "-" else run_id


def _api_key(provider: str, workspace_id: int | None) -> str:
    """
    The key for this call. Today it is always our own key. The place for a key of the customer's own per workspace
    is here (decision D14). It is not built, so asking for it stops the call.
    """
    if workspace_id is not None and settings.workspace_own_keys_enabled:
        raise NotImplementedError("Keys of the customer's own are not built yet")
    return {"perplexity": settings.perplexity_key, "deepseek": settings.deepseek_key, "anthropic": settings.anthropic_key}[provider]()


def _record(**fields) -> None:
    """Write the call record. A failure here is logged and never stops the business call."""
    try:
        api_calls.add_call(**fields)
    except Exception as error:
        logger.error(
            "Diagnosis %s: could not write the call record for %s (%s)",
            fields.get("diagnosis_id"), fields.get("provider"), type(error).__name__,
        )


def _check_daily_calls(provider: str, model: str | None, purpose: str, diagnosis_id: str | None, workspace_id: int | None) -> None:
    """Count this call against the day of its provider. Over the limit it is refused and an error is logged."""
    limit = settings.provider_daily_call_limits.get(provider)
    if limit is None:
        return
    from shared.db import DatabaseUnavailable
    from shared.db.repositories import usage

    try:
        allowed = usage.consume("provider_calls", provider, limit)
    except DatabaseUnavailable:
        # Like the cost records: a database that is down does not stop the call. The other limits still apply.
        logger.warning("The daily count of %s could not be kept (database unavailable)", provider)
        return
    if not allowed:
        _record(provider=provider, model=model, purpose=purpose, status="refused_daily_limit", diagnosis_id=diagnosis_id, workspace_id=workspace_id)
        logger.error("ALERT: %s has had its %d calls of today, so this call was not made (diagnosis %s)", provider, limit, diagnosis_id)
        raise ProviderDailyLimitReached(provider, limit)


def _check_cap(provider: str, model: str | None, purpose: str, workspace_id: int, diagnosis_id: str | None) -> None:
    cap, spent = api_calls.cap_status(workspace_id)
    if cap is not None and spent >= cap:
        _record(provider=provider, model=model, purpose=purpose, status="refused_cap", diagnosis_id=diagnosis_id, workspace_id=workspace_id)
        logger.warning("Diagnosis %s: call refused, workspace %s has used its monthly cap", diagnosis_id, workspace_id)
        raise WorkspaceCapExceeded(workspace_id, cap, spent)


def _int(value: object) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 0 else None


def _usage(provider: str, body: object) -> dict:
    """
    What the answer says about use: tokens_in (every prompt token), tokens_out, cache_hit (prompt tokens served from the
    cache), and reported_cost (the money the provider says the call cost). A missing value is None.
    """
    result = {"tokens_in": None, "tokens_out": None, "cache_hit": None, "reported_cost": None, "search_queries": None}
    if provider == "vertex_gemini":
        meta = body.get("usageMetadata") if isinstance(body, dict) else None
        if isinstance(meta, dict):
            result["tokens_in"] = _int(meta.get("promptTokenCount"))
            candidates = _int(meta.get("candidatesTokenCount"))
            # Thinking tokens are billed as output tokens.
            result["tokens_out"] = None if candidates is None else candidates + (_int(meta.get("thoughtsTokenCount")) or 0)
            result["cache_hit"] = _int(meta.get("cachedContentTokenCount"))
        # The searches of a grounded answer, as the answer lists them. No grounding means no search.
        candidates_list = body.get("candidates") if isinstance(body, dict) else None
        grounding = (candidates_list[0].get("groundingMetadata") if candidates_list and isinstance(candidates_list[0], dict) else None) or {}
        queries = grounding.get("webSearchQueries")
        result["search_queries"] = len(queries) if isinstance(queries, list) else 0
        return result
    usage = body.get("usage") if isinstance(body, dict) else None
    if not isinstance(usage, dict):
        return result
    if provider == "anthropic":
        # Anthropic counts cache reads apart from input_tokens. Both are prompt tokens.
        plain, read = _int(usage.get("input_tokens")), _int(usage.get("cache_read_input_tokens")) or 0
        result["tokens_in"] = None if plain is None else plain + read
        result["tokens_out"] = _int(usage.get("output_tokens"))
        result["cache_hit"] = read
    else:
        result["tokens_in"] = _int(usage.get("prompt_tokens"))
        result["tokens_out"] = _int(usage.get("completion_tokens"))
        details = usage.get("prompt_tokens_details")
        result["cache_hit"] = _int(usage.get("prompt_cache_hit_tokens"))
        if result["cache_hit"] is None and isinstance(details, dict):
            result["cache_hit"] = _int(details.get("cached_tokens"))
    cost = usage.get("cost")
    reported = cost.get("total_cost") if isinstance(cost, dict) else cost
    if isinstance(reported, (int, float, str)) and not isinstance(reported, bool):
        try:
            value = Decimal(str(reported))
            result["reported_cost"] = value if value >= 0 else None
        except ArithmeticError:
            pass
    return result


def _billable_searches(provider: str, model: str | None, searches: int | None, at: datetime) -> int | None:
    """
    How many of this call's web searches are paid for. The first `search_free_per_month` searches of a provider in a UTC
    month are free (counted over every model of the provider), so only the searches beyond that count. None when it
    cannot be known (the count of earlier searches could not be read).
    """
    entry = prices_module.load_prices().get(f"{provider}/{model}") or {}
    free = entry.get("search_free_per_month")
    if not searches or free is None:
        return 0 if searches is not None or free is None else None
    try:
        before = api_calls.search_queries_this_month(provider, at)
    except Exception as error:
        logger.error("Diagnosis %s: could not read the searches of the month (%s)", _diagnosis_id(), type(error).__name__)
        return None
    return max(0, before + searches - free) - max(0, before - free)


def _call(
    provider: str, url: str, headers: dict, payload: dict, purpose: str, model: str | None = None, quota_stops: bool = False,
    auth_hint: str = "",
) -> requests.Response:
    model = model or payload.get("model")
    workspace_id = _workspace_id.get()
    diagnosis_id = _diagnosis_id()
    if workspace_id is not None:
        _check_cap(provider, model, purpose, workspace_id, diagnosis_id)
    _check_daily_calls(provider, model, purpose, diagnosis_id, workspace_id)
    headers = {**headers, "Content-Type": "application/json", "User-Agent": settings.http_user_agent}
    started = time.monotonic()
    called_at = datetime.now(timezone.utc)
    try:
        extra = {"retry_429": False} if quota_stops else {}
        response = outbound_http.post(url, provider=provider, headers=headers, json=payload, **extra)
    except requests.RequestException:
        _record(
            provider=provider, model=model, purpose=purpose, status="error", diagnosis_id=diagnosis_id,
            workspace_id=workspace_id, duration_ms=int((time.monotonic() - started) * 1000),
        )
        raise
    duration_ms = int((time.monotonic() - started) * 1000)
    usage = {"tokens_in": None, "tokens_out": None, "cache_hit": None, "reported_cost": None, "search_queries": None}
    estimated = None
    if response.ok:
        try:
            usage = _usage(provider, response.json())
        except ValueError:
            pass
        estimated = estimate_cost_usd(
            provider, model, usage["tokens_in"], usage["tokens_out"], cache_hit_tokens=usage["cache_hit"], at=called_at,
            search_queries_billable=_billable_searches(provider, model, usage["search_queries"], called_at),
        )
    reported = usage["reported_cost"]
    cost = reported if reported is not None else estimated
    _record(
        provider=provider, model=model, purpose=purpose, status="ok" if response.ok else f"http_{response.status_code}",
        diagnosis_id=diagnosis_id, workspace_id=workspace_id, duration_ms=duration_ms, tokens_in=usage["tokens_in"],
        tokens_out=usage["tokens_out"], tokens_cache_hit=usage["cache_hit"], search_queries=usage["search_queries"], response_bytes=len(response.content or b""),
        cost_usd=cost, estimated_cost_usd=estimated,
        cost_source=None if cost is None else ("provider" if reported is not None else "price_table"),
    )
    if response.status_code in (401, 403) or (quota_stops and response.status_code == 429):
        error = ProviderQuotaError(provider) if response.status_code == 429 else ProviderAuthError(provider, response.status_code, auth_hint)
        logger.error("Diagnosis %s: %s", diagnosis_id, error)
        _note_auth_failure(diagnosis_id, error)
        raise error
    return response


def perplexity_chat(payload: dict, *, purpose: str) -> requests.Response:
    """One Perplexity chat completion. `purpose` is for example "answer". Returns the response, like requests."""
    headers = {"Authorization": f"Bearer {_api_key('perplexity', _workspace_id.get())}"}
    return _call("perplexity", f"{settings.perplexity_api_base_url}/chat/completions", headers, payload, purpose)


def vertex_gemini_generate(payload: dict, *, purpose: str) -> requests.Response:
    """
    One Vertex AI generateContent call with the project, region and model of the settings. It signs in with the
    Application Default Credentials, so there is no key. A 401 or 403 stops the diagnosis at once with a plain hint,
    and a 429 (too many requests in a minute) is retried by the client with a pause, then left to the caller as an error of that one answer. Used by the owner's Mac only; the engine of the VPS is decided later.
    """
    if not (settings.vertex_project_id and settings.vertex_model):
        raise RuntimeError("VERTEX_PROJECT_ID and VERTEX_GEMINI_MODEL must be set")
    location = settings.vertex_location
    host = "aiplatform.googleapis.com" if location == "global" else f"{location}-aiplatform.googleapis.com"
    url = (
        f"https://{host}/v1/projects/{settings.vertex_project_id}/locations/{location}"
        f"/publishers/google/models/{settings.vertex_model}:generateContent"
    )
    headers = {"Authorization": f"Bearer {_vertex_token()}"}
    return _call(
        "vertex_gemini", url, headers, payload, purpose, model=settings.vertex_model,
        auth_hint=VERTEX_LOGIN_HINT,
    )


def deepseek_chat(payload: dict, *, purpose: str) -> requests.Response:
    """One DeepSeek chat completion. `purpose` is for example "judgment" or "draft"."""
    headers = {"Authorization": f"Bearer {_api_key('deepseek', _workspace_id.get())}"}
    return _call("deepseek", f"{settings.deepseek_api_base_url}/v1/chat/completions", headers, payload, purpose)


def anthropic_message(payload: dict, *, purpose: str) -> requests.Response:
    """One Anthropic message. `payload` is the Messages API body, with its own model and max_tokens."""
    headers = {"x-api-key": _api_key("anthropic", _workspace_id.get()), "anthropic-version": "2023-06-01"}
    return _call("anthropic", f"{settings.anthropic_api_base_url}/v1/messages", headers, payload, purpose)


def anthropic_batch(requests_body: list[dict], *, purpose: str):
    """The place for the Anthropic Batch API. Not built: it comes with the writing tasks that need it."""
    raise NotImplementedError("The Anthropic Batch API is not built yet")
