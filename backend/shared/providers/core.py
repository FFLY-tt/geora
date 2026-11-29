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

    def __init__(self, provider: str, status_code: int):
        super().__init__(f"{provider} refused our key (HTTP {status_code})")
        self.provider = provider
        self.status_code = status_code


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
    usage = body.get("usage") if isinstance(body, dict) else None
    result = {"tokens_in": None, "tokens_out": None, "cache_hit": None, "reported_cost": None}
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


def _call(provider: str, url: str, headers: dict, payload: dict, purpose: str) -> requests.Response:
    model = payload.get("model")
    workspace_id = _workspace_id.get()
    diagnosis_id = _diagnosis_id()
    if workspace_id is not None:
        _check_cap(provider, model, purpose, workspace_id, diagnosis_id)
    headers = {**headers, "Content-Type": "application/json", "User-Agent": settings.http_user_agent}
    started = time.monotonic()
    called_at = datetime.now(timezone.utc)
    try:
        response = outbound_http.post(url, provider=provider, headers=headers, json=payload)
    except requests.RequestException:
        _record(
            provider=provider, model=model, purpose=purpose, status="error", diagnosis_id=diagnosis_id,
            workspace_id=workspace_id, duration_ms=int((time.monotonic() - started) * 1000),
        )
        raise
    duration_ms = int((time.monotonic() - started) * 1000)
    usage = {"tokens_in": None, "tokens_out": None, "cache_hit": None, "reported_cost": None}
    estimated = None
    if response.ok:
        try:
            usage = _usage(provider, response.json())
        except ValueError:
            pass
        estimated = estimate_cost_usd(
            provider, model, usage["tokens_in"], usage["tokens_out"], cache_hit_tokens=usage["cache_hit"], at=called_at,
        )
    reported = usage["reported_cost"]
    cost = reported if reported is not None else estimated
    _record(
        provider=provider, model=model, purpose=purpose, status="ok" if response.ok else f"http_{response.status_code}",
        diagnosis_id=diagnosis_id, workspace_id=workspace_id, duration_ms=duration_ms, tokens_in=usage["tokens_in"],
        tokens_out=usage["tokens_out"], tokens_cache_hit=usage["cache_hit"], response_bytes=len(response.content or b""),
        cost_usd=cost, estimated_cost_usd=estimated,
        cost_source=None if cost is None else ("provider" if reported is not None else "price_table"),
    )
    if response.status_code in (401, 403):
        error = ProviderAuthError(provider, response.status_code)
        logger.error("Diagnosis %s: %s", diagnosis_id, error)
        _note_auth_failure(diagnosis_id, error)
        raise error
    return response


def perplexity_chat(payload: dict, *, purpose: str) -> requests.Response:
    """One Perplexity chat completion. `purpose` is for example "answer". Returns the response, like requests."""
    headers = {"Authorization": f"Bearer {_api_key('perplexity', _workspace_id.get())}"}
    return _call("perplexity", f"{settings.perplexity_api_base_url}/chat/completions", headers, payload, purpose)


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
