"""
Sign in with Google: the authorization code flow with PKCE. This module builds the address that sends the person to Google,
trades the code for an id_token, and checks the id_token (signature, audience, issuer, expiry, nonce, verified email).

Every call to Google goes through shared/outbound_http.py (timeouts, limited retries, limited calls at once).
"""

import base64
import hashlib
import logging
import secrets
import threading
import time
from urllib.parse import urlencode

import requests
from google.auth import exceptions as google_exceptions
from google.auth import jwt as google_jwt

from shared import outbound_http
from shared.config import settings

logger = logging.getLogger(__name__)

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
CERTS_URL = "https://www.googleapis.com/oauth2/v1/certs"
ISSUERS = ("accounts.google.com", "https://accounts.google.com")
PROVIDER = "google_login"
CERTS_SECONDS = 3600

_certs: dict = {"at": 0.0, "keys": {}}
_certs_lock = threading.Lock()


class LoginRefused(Exception):
    """The login cannot go on. `reason` is a short code for the log, never shown with details."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def new_login() -> dict:
    """Fresh random values for one login: state, nonce, the PKCE verifier and its challenge."""
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return {"state": secrets.token_urlsafe(32), "nonce": secrets.token_urlsafe(32), "verifier": verifier, "challenge": challenge}


def authorize_url(state: str, nonce: str, challenge: str) -> str:
    """The address that sends the person to Google. The return address is the fixed one of the settings."""
    query = {
        "client_id": settings.google_oauth_client_id,
        "redirect_uri": settings.oauth_redirect_url,
        "response_type": "code",
        "scope": "openid email profile",
        "state": state,
        "nonce": nonce,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
        "access_type": "online",
        "prompt": "select_account",
    }
    return f"{AUTHORIZE_URL}?{urlencode(query)}"


def exchange_code(code: str, verifier: str) -> str:
    """Trade the code for an id_token."""
    try:
        response = outbound_http.post(
            TOKEN_URL, provider=PROVIDER,
            json=outbound_http.FormBody(
                code=code, client_id=settings.google_oauth_client_id, client_secret=settings.google_secret_value(),
                redirect_uri=settings.oauth_redirect_url, grant_type="authorization_code", code_verifier=verifier,
            ),
        )
    except requests.RequestException as error:
        raise LoginRefused(f"token request failed: {type(error).__name__}") from None
    if response.status_code != 200:
        raise LoginRefused(f"token request answered {response.status_code}")
    try:
        token = response.json().get("id_token")
    except ValueError:
        token = None
    if not token or not isinstance(token, str):
        raise LoginRefused("no id_token in the answer")
    return token


def _google_keys(refresh: bool = False) -> dict:
    with _certs_lock:
        if refresh or not _certs["keys"] or time.monotonic() - _certs["at"] > CERTS_SECONDS:
            try:
                response = outbound_http.get(CERTS_URL, provider=PROVIDER)
                response.raise_for_status()
                keys = response.json()
            except (requests.RequestException, ValueError):
                if _certs["keys"]:
                    return _certs["keys"]  # an old list is better than no login while Google is slow
                raise LoginRefused("the signing keys of Google could not be read") from None
            if not isinstance(keys, dict) or not keys:
                raise LoginRefused("the signing keys of Google look wrong")
            _certs.update(at=time.monotonic(), keys=keys)
        return _certs["keys"]


def verify_id_token(token: str, nonce: str) -> dict:
    """The claims of an id_token that passed every check, or LoginRefused."""
    claims = None
    last: Exception = ValueError("no try")
    for refresh in (False, True):  # a key that Google just rotated is fetched once more
        try:
            claims = google_jwt.decode(token, certs=_google_keys(refresh), audience=settings.google_oauth_client_id, clock_skew_in_seconds=10)
            break
        except (google_exceptions.GoogleAuthError, ValueError) as error:
            last = error
    if claims is None:
        raise LoginRefused(f"id_token is not valid: {type(last).__name__}")
    if claims.get("iss") not in ISSUERS:
        raise LoginRefused("wrong issuer")
    if claims.get("aud") != settings.google_oauth_client_id:
        raise LoginRefused("wrong audience")
    if not secrets.compare_digest(str(claims.get("nonce", "")).encode(), nonce.encode()):
        raise LoginRefused("wrong nonce")
    if claims.get("email_verified") is not True or not claims.get("email") or not claims.get("sub"):
        raise LoginRefused("email is not verified")
    return claims
