"""
Who is asking, and may they see this workspace.

A request is signed in by the session cookie (see api/auth_routes.py). The header X-Admin-Token with ADMIN_TOKEN still works as
a back door for the founder's own tools on this machine; it is switched off when GEORA_ENV=production.

- `require_admin`: only an owner (or the token). It is the one check for every action that costs money or changes how a workspace is
  tracked (a tracking round, a brand check, a draft, the questions, the competitors). A member gets 403 before anything is written.
  Every route under /api/admin uses it (api/main.py adds it to the whole router), so a member never reaches the admin page. A customer
  works only through the routes of api/customer_routes.py, which use the two checks below.
- `require_workspace`: an owner (or the token), or a member of the workspace in the address. Anyone else gets 404, the same
  answer as for a workspace that does not exist, so nobody learns which workspaces exist.
- `require_task`: the same for a route that names a task: the task's workspace decides.
- `acting_person`: who is doing it, taken from the session. A name written in the request body is never used.
"""

import asyncio
import logging
import secrets
from dataclasses import dataclass, replace
from urllib.parse import urlsplit

from fastapi import Depends, Header, HTTPException, Request

from shared.config import running_in_production, settings
from shared.db.repositories import tasks, users

logger = logging.getLogger(__name__)

SESSION_COOKIE = "geora_session"
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")
NOT_FOUND = "We could not find this workspace."


def token_is_valid(x_admin_token: str | None) -> bool:
    expected = settings.admin_token_value()
    if running_in_production() or not expected or not x_admin_token:
        return False
    return secrets.compare_digest(x_admin_token.encode(), expected.encode())


def _origin_ok(request: Request) -> bool:
    """A change made with the cookie must come from our own pages: the Origin header, when there is one, must be a known origin."""
    origin = request.headers.get("origin")
    if not origin:
        return True
    defaults = () if running_in_production() else ("http://localhost:3000", "http://127.0.0.1:3000", "http://localhost:5173", "http://127.0.0.1:5173", "http://localhost:5174", "http://127.0.0.1:5174")
    allowed = settings.cors_origins(defaults)
    if origin in allowed:
        return True
    redirect = urlsplit(settings.oauth_redirect_url)
    return bool(redirect.scheme and origin == f"{redirect.scheme}://{redirect.netloc}")


async def current_user(request: Request) -> users.UserView | None:
    token = request.cookies.get(SESSION_COOKIE, "")
    if not token:
        return None
    user = await asyncio.to_thread(users.user_of_session, token)
    if user is None:
        return None
    # The owner list of the settings decides at every request, so a person taken off it loses the role at once.
    role = "owner" if user.email in settings.owner_emails else "member"
    return replace(user, role=role)


async def _who(request: Request, x_admin_token: str | None):
    """("token", None), ("user", UserView) or raises 401 and 503."""
    if token_is_valid(x_admin_token):
        return "token", None
    user = await current_user(request)
    if user is not None:
        if request.method not in SAFE_METHODS and not _origin_ok(request):
            raise HTTPException(status_code=403, detail="This request does not come from our page.")
        return "user", user
    if not settings.google_login_ready() and not (settings.admin_token_value() and not running_in_production()):
        raise HTTPException(status_code=503, detail="This is not turned on.")
    if x_admin_token:
        raise HTTPException(status_code=401, detail="The admin token is wrong.")
    raise HTTPException(status_code=401, detail="Please sign in.")


async def require_admin(request: Request, x_admin_token: str | None = Header(default=None)) -> None:
    kind, user = await _who(request, x_admin_token)
    if kind == "user" and not user.is_owner:
        raise HTTPException(status_code=403, detail="This page is only for the geora team.")


async def _need_access(request: Request, x_admin_token: str | None, workspace_id: int) -> None:
    kind, user = await _who(request, x_admin_token)
    if kind == "token":
        return
    if not await asyncio.to_thread(users.is_member, user, workspace_id):
        logger.info("Workspace %s refused for user %s", workspace_id, user.id)
        raise HTTPException(status_code=404, detail=NOT_FOUND)


async def require_workspace(workspace_id: int, request: Request, x_admin_token: str | None = Header(default=None)) -> None:
    await _need_access(request, x_admin_token, workspace_id)


async def require_task(task_id: str, request: Request, x_admin_token: str | None = Header(default=None)) -> None:
    kind, user = await _who(request, x_admin_token)
    if kind == "token":
        return
    try:
        task = await asyncio.to_thread(tasks.get, task_id)
    except tasks.TaskNotFound:
        raise HTTPException(status_code=404, detail="We could not find this task.") from None
    if not await asyncio.to_thread(users.is_member, user, task.workspace_id):
        raise HTTPException(status_code=404, detail="We could not find this task.")


@dataclass(frozen=True)
class Person:
    name: str
    user_id: int | None


async def acting_person(request: Request, x_admin_token: str | None = Header(default=None)) -> Person:
    """The signed in person: their email and id. A request with the admin token is "admin" with no id."""
    kind, user = await _who(request, x_admin_token)
    if kind == "token":
        return Person("admin", None)
    # The name of the Google account when there is one, the email when there is not. The user id is stored next to it.
    return Person(user.name.strip() or user.email, user.id)


ActingPerson = Depends(acting_person)
