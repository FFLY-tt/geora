"""
Sign in and sign out. The browser goes to /api/auth/login, Google sends it back to /api/auth/callback, and the callback sets
the session cookie (HttpOnly, SameSite=Lax, Secure on https) and sends the browser to /admin.

The return address is the fixed OAUTH_REDIRECT_URL of the settings. Nothing in the request can change where the person lands.
"""

import asyncio
import logging
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from api.auth import SESSION_COOKIE, _origin_ok, current_user
from shared import google_login
from shared.config import running_in_production, settings
from shared.db.repositories import users

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/auth")

STATE_COOKIE = "geora_login_state"
LANDING = "/admin"
# A customer who signs in goes to their own pages. Only the team goes to the approval page.
CUSTOMER_LANDING = "/workspace"
NOT_SET_UP = "Sign in is not set up yet."


def _secure() -> bool:
    return running_in_production() or settings.oauth_redirect_url.startswith("https://")


def _landing(reason: str = "", to: str = LANDING) -> RedirectResponse:
    """Back to the admin page, or to `to`. A refusal adds a short code to the address; the page turns it into a plain sentence."""
    response = RedirectResponse(f"{LANDING}#login={reason}" if reason else to, status_code=303)
    response.delete_cookie(STATE_COOKIE, path="/api/auth")
    return response


@router.get("/status")
async def status(request: Request) -> dict:
    user = await current_user(request)
    return {
        "configured": settings.google_login_ready(),
        "signed_in": user is not None,
        "email": user.email if user else None,
        "role": user.role if user else None,
        # False where the admin token is switched off (production): the page then shows no field for it.
        "token_login": bool(settings.admin_token_value()) and not running_in_production(),
    }


@router.get("/login")
async def login() -> RedirectResponse:
    if not settings.google_login_ready():
        raise HTTPException(status_code=503, detail=NOT_SET_UP)
    values = google_login.new_login()
    try:
        await asyncio.to_thread(users.begin_login, values["state"], values["verifier"], values["nonce"])
    except users.TooManyLogins:
        raise HTTPException(status_code=503, detail="Too many people are signing in. Please try again in a few minutes.") from None
    response = RedirectResponse(google_login.authorize_url(values["state"], values["nonce"], values["challenge"]), status_code=303)
    # The cookie ties the answer of Google to this browser: someone else's login link cannot be finished here.
    response.set_cookie(STATE_COOKIE, values["state"], max_age=600, httponly=True, secure=_secure(), samesite="lax", path="/api/auth")
    return response


@router.get("/callback")
async def callback(request: Request, code: str = "", state: str = "", error: str = "") -> RedirectResponse:
    if not settings.google_login_ready():
        raise HTTPException(status_code=503, detail=NOT_SET_UP)
    cookie = request.cookies.get(STATE_COOKIE, "")
    if not state or not cookie or not secrets.compare_digest(state.encode(), cookie.encode()):
        logger.warning("Login refused: the state does not match this browser")
        return _landing("again")
    started = await asyncio.to_thread(users.take_login, state)
    if started is None:
        logger.warning("Login refused: the login is unknown, used or too old")
        return _landing("again")
    if error or not code:
        logger.info("Login stopped at Google: %s", (error or "no code")[:40])
        return _landing("again")
    verifier, nonce = started
    try:
        token = await asyncio.to_thread(google_login.exchange_code, code, verifier)
        claims = await asyncio.to_thread(google_login.verify_id_token, token, nonce)
    except google_login.LoginRefused as refused:
        logger.warning("Login refused: %s", refused.reason)
        return _landing("again")
    user = await asyncio.to_thread(users.sign_in_user, claims["email"], claims["sub"], claims.get("name", ""), settings.owner_emails)
    if user is None:
        logger.warning("Login refused: this email was not invited")
        return _landing("not_invited")
    session_token, ends = await asyncio.to_thread(users.create_session, user.id, settings.session_days)
    logger.info("User %s signed in as %s", user.id, user.role)
    response = _landing(to=LANDING if user.is_owner else CUSTOMER_LANDING)
    response.set_cookie(
        SESSION_COOKIE, session_token, max_age=max(1, int((ends - datetime.now(timezone.utc)).total_seconds())),
        httponly=True, secure=_secure(), samesite="lax", path="/",
    )
    return response


@router.post("/logout")
async def logout(request: Request) -> JSONResponse:
    if not _origin_ok(request):
        raise HTTPException(status_code=403, detail="This request does not come from our page.")
    await asyncio.to_thread(users.end_session, request.cookies.get(SESSION_COOKIE, ""))
    response = JSONResponse({"signed_in": False})
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, secure=_secure(), samesite="lax")
    return response
