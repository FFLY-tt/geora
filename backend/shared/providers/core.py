"""Calls to model APIs, with the cost record and the workspace cap. See shared/providers/__init__.py."""

import contextvars
import logging
import time
from contextlib import contextmanager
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


def _usage(provider: str, body: object) -> tuple[int | None, int | None]:
    """(tokens in, tokens out) from the answer, or (None, None) when it does not say."""
    usage = body.get("usage") if isinstance(body, dict) else None
    if not isinstance(usage, dict):
        return None, None
    keys = ("input_tokens", "output_tokens") if provider == "anthropic" else ("prompt_tokens", "completion_tokens")
    values = tuple(usage.get(key) for key in keys)
    return tuple(value if isinstance(value, int) and not isinstance(value, bool) else None for value in values)  # type: ignore[return-value]


def _call(provider: str, url: str, headers: dict, payload: dict, purpose: str) -> requests.Response:
    model = payload.get("model")
    workspace_id = _workspace_id.get()
    diagnosis_id = _diagnosis_id()
    if workspace_id is not None:
        _check_cap(provider, model, purpose, workspace_id, diagnosis_id)
    headers = {**headers, "Content-Type": "application/json", "User-Agent": settings.http_user_agent}
    started = time.monotonic()
    try:
        response = outbound_http.post(url, provider=provider, headers=headers, json=payload)
    except requests.RequestException:
        _record(
            provider=provider, model=model, purpose=purpose, status="error", diagnosis_id=diagnosis_id,
            workspace_id=workspace_id, duration_ms=int((time.monotonic() - started) * 1000),
        )
        raise
    duration_ms = int((time.monotonic() - started) * 1000)
    tokens_in = tokens_out = cost = None
    if response.ok:
        try:
            tokens_in, tokens_out = _usage(provider, response.json())
        except ValueError:
            pass
        cost = estimate_cost_usd(provider, model, tokens_in, tokens_out)
    _record(
        provider=provider, model=model, purpose=purpose, status="ok" if response.ok else f"http_{response.status_code}",
        diagnosis_id=diagnosis_id, workspace_id=workspace_id, duration_ms=duration_ms, tokens_in=tokens_in,
        tokens_out=tokens_out, response_bytes=len(response.content or b""), cost_usd=cost,
    )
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
