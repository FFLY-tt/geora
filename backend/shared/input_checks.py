"""
Checks for what a visitor types into the forms: website address, company name, email address.

The checks only say yes or no. They never change the text, so the cache keys and results that are built
from what was typed stay exactly as they were. A "no" becomes a 422 answer whose `detail` is one plain
sentence the front end shows as it is (frontend/diagnose/src/api.js). The sentences follow the customer
text rules in CLAUDE.md: short, no brackets, no dashes, no internal words.

The limits are our own choices, not standards: 100 characters for a company name, 300 for what is typed
as an address. A real host name is at most 253 characters (RFC 1035).
"""

import re

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

MAX_COMPANY_NAME_CHARS = 100
MAX_ADDRESS_CHARS = 300
MAX_HOST_CHARS = 253
MAX_EMAIL_CHARS = 254

DOMAIN_MESSAGE = "Please enter a website address like example.com."
COMPANY_NAME_MESSAGE = "Please enter your company name, using 100 characters or fewer."
EMAIL_MESSAGE = "Please enter a valid email address."
GENERIC_MESSAGE = "Please check what you entered and try again."

_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
# Optional http or https, then the host, then an optional path, query or fragment. No port and no user name.
_ADDRESS = re.compile(r"(?:https?://)?(?P<host>[^/?#\s:@]+)(?:[/?#]\S*)?", re.IGNORECASE)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_TLD = re.compile(r"(?:[a-z]{2,63}|xn--[a-z0-9-]{1,59})")
_EMAIL = re.compile(r"[^@\s]{1,64}@(?P<host>[^@\s]{1,253})")


def check_domain(value: str) -> str:
    """`value` unchanged if it looks like a website address on the public internet, else a ValueError with a plain message."""
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > MAX_ADDRESS_CHARS or _CONTROL_CHARS.search(text):
        raise ValueError(DOMAIN_MESSAGE)
    match = _ADDRESS.fullmatch(text)
    if not match:
        raise ValueError(DOMAIN_MESSAGE)
    host = match.group("host").lower().rstrip(".")
    labels = host.split(".")
    if len(host) > MAX_HOST_CHARS or len(labels) < 2:
        raise ValueError(DOMAIN_MESSAGE)
    if not all(_LABEL.fullmatch(label) for label in labels) or not _TLD.fullmatch(labels[-1]):
        raise ValueError(DOMAIN_MESSAGE)
    return value


def check_company_name(value: str) -> str:
    """`value` unchanged if it is a usable company name, else a ValueError with a plain message."""
    text = value.strip() if isinstance(value, str) else ""
    if not text or len(text) > MAX_COMPANY_NAME_CHARS or _CONTROL_CHARS.search(text):
        raise ValueError(COMPANY_NAME_MESSAGE)
    return value


def check_email(value: str) -> str:
    """`value` unchanged if it looks like an email address, else a ValueError with a plain message."""
    text = value.strip() if isinstance(value, str) else ""
    match = _EMAIL.fullmatch(text)
    if not match or len(text) > MAX_EMAIL_CHARS or _CONTROL_CHARS.search(text):
        raise ValueError(EMAIL_MESSAGE)
    labels = match.group("host").lower().split(".")
    if len(labels) < 2 or not all(_LABEL.fullmatch(label) for label in labels) or not _TLD.fullmatch(labels[-1]):
        raise ValueError(EMAIL_MESSAGE)
    return value


def plain_message(error: RequestValidationError) -> str:
    """One plain sentence for a validation error: our own message when a check above failed, else a general one."""
    for item in error.errors():
        message = str((item.get("ctx") or {}).get("error") or "")
        if message in (DOMAIN_MESSAGE, COMPANY_NAME_MESSAGE, EMAIL_MESSAGE):
            return message
    return GENERIC_MESSAGE


def register_validation_handler(app: FastAPI) -> None:
    """Make every request body error answer 422 with `detail` as one plain sentence (a string), which the front end shows."""

    @app.exception_handler(RequestValidationError)
    async def _plain_422(_request: Request, error: RequestValidationError) -> JSONResponse:
        return JSONResponse(status_code=422, content={"detail": plain_message(error)})
