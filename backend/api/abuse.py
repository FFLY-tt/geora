"""
The checks against abuse and runaway cost on the public routes (docs/02_decisions.md, D20 and D34):

1. Cloudflare Turnstile: a new free diagnosis needs a token the page got from Turnstile, checked here with Cloudflare. A request with no valid
   token is refused before any job and any spend. With no secret key set the check is skipped (development only; production refuses to start).
2. The free diagnoses together may spend FREE_DIAGNOSIS_DAILY_BUDGET_USD a UTC day, read from the call records. At the limit nothing new is
   queued. A result that is already stored is still returned: it costs nothing.
3. One IP may start FREE_DIAGNOSIS_PER_IP_PER_DAY new free diagnoses a day. The IP is kept only as a salted hash. A request that joins a job that
   exists gives its place back.
4. Emails and review requests have their own limit per IP (LEAD_PER_IP_PER_DAY).
The sentences are for visitors: plain English, short, no promise.
"""

import hashlib
import logging

import requests
from fastapi import HTTPException, Request

from shared import outbound_http
from shared.config import settings
from shared.db.repositories import usage

logger = logging.getLogger(__name__)

TURNSTILE_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"
BUDGET_MESSAGE = "We have reached today's limit for free checks. Please try again tomorrow."
IP_MESSAGE = "You have used your free checks for today. Please try again tomorrow."
LEAD_MESSAGE = "We have had too many requests from your network today. Please try again tomorrow."
NO_TOKEN_MESSAGE = "Please confirm that you are a person, then try again."
CHECK_DOWN_MESSAGE = "We could not check this just now. Please try again in a minute."
SCOPE_FREE = "free_diagnosis"
SCOPE_LEAD = "lead"


def client_ip(request: Request) -> str:
    """The address of the visitor. Behind our own proxy (TRUST_FORWARDED_FOR) it is the last address in X-Forwarded-For, which the proxy added."""
    if settings.trust_forwarded_for:
        forwarded = request.headers.get("x-forwarded-for", "")
        parts = [p.strip() for p in forwarded.split(",") if p.strip()]
        if parts:
            return parts[-1]
    return request.client.host if request.client else "unknown"


def ip_key(ip: str) -> str:
    """The salted hash that is stored in place of the address. The address itself is never written anywhere."""
    return hashlib.sha256(f"{settings.ip_salt_value()}:{ip}".encode()).hexdigest()


def verify_turnstile(token: str | None, ip: str) -> None:
    """Raise HTTPException unless Cloudflare says the token is good. Fails closed: when Cloudflare cannot be asked, the answer is no."""
    secret = settings.turnstile_secret_value()
    if not secret:
        return  # development without keys
    if not token or len(token) > 2048:
        raise HTTPException(status_code=403, detail=NO_TOKEN_MESSAGE)
    try:
        response = outbound_http.post(TURNSTILE_URL, provider="turnstile", json={"secret": secret, "response": token, "remoteip": ip}, retry_429=False)
        verdict = response.json() if response.status_code == 200 else None
    except (requests.RequestException, ValueError):
        logger.warning("Turnstile could not be asked")
        raise HTTPException(status_code=503, detail=CHECK_DOWN_MESSAGE) from None
    if not isinstance(verdict, dict):
        logger.warning("Turnstile answered with status %s", response.status_code)
        raise HTTPException(status_code=503, detail=CHECK_DOWN_MESSAGE)
    if verdict.get("success") is not True:
        logger.info("Turnstile refused a token: %s", ",".join(str(c) for c in (verdict.get("error-codes") or [])[:3]))
        raise HTTPException(status_code=403, detail=NO_TOKEN_MESSAGE)


def guard_new_diagnosis(token: str | None, ip: str) -> str:
    """
    All the checks before a new free diagnosis is queued. Returns the key of the IP (give the place back with `give_back` when the request
    turns out to join a job that exists). Raises HTTPException 403, 429 or 503 with a plain sentence.
    """
    verify_turnstile(token, ip)
    limit = settings.free_diagnosis_daily_budget_usd
    spent = usage.free_spend_today() + usage.in_flight_estimate()
    if spent >= limit:
        logger.warning("Free diagnosis refused: today's budget is used up (%s of %s dollars)", spent, limit)
        raise HTTPException(status_code=429, detail=BUDGET_MESSAGE)
    key = ip_key(ip)
    if not usage.consume(SCOPE_FREE, key, settings.free_diagnosis_per_ip_per_day):
        logger.info("Free diagnosis refused: an IP used its places today (hash %s)", key[:8])
        raise HTTPException(status_code=429, detail=IP_MESSAGE)
    return key


def give_back(key: str) -> None:
    usage.release(SCOPE_FREE, key)


def guard_lead(ip: str) -> None:
    """The limit per IP for emails and review requests."""
    key = ip_key(ip)
    if not usage.consume(SCOPE_LEAD, key, settings.lead_per_ip_per_day):
        logger.info("Lead refused: an IP used its places today (hash %s)", key[:8])
        raise HTTPException(status_code=429, detail=LEAD_MESSAGE)
