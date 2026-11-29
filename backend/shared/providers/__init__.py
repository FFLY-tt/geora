"""
The one entry point for model APIs (Perplexity, DeepSeek, Anthropic, Gemini).

Business code calls `perplexity_chat`, `deepseek_chat` or `anthropic_message` here and nowhere else makes a model
request. Every call is built on shared/outbound_http.py, is written to the api_call_log table with its tokens, time
and estimated cost, and, for a workspace, is refused when the month's cap is used up.
"""

from shared.providers.core import (
    ProviderAuthError,
    ProviderQuotaError,
    WorkspaceCapExceeded,
    anthropic_batch,
    anthropic_message,
    deepseek_chat,
    gemini_generate,
    gemini_list_models,
    perplexity_chat,
    set_workspace,
    take_auth_failure,
    vertex_gemini_generate,
    workspace_scope,
)

__all__ = [
    "ProviderAuthError",
    "ProviderQuotaError",
    "WorkspaceCapExceeded",
    "anthropic_batch",
    "anthropic_message",
    "deepseek_chat",
    "gemini_generate",
    "gemini_list_models",
    "perplexity_chat",
    "set_workspace",
    "take_auth_failure",
    "vertex_gemini_generate",
    "workspace_scope",
]
