"""
The health checks.

/api/health/live  the process answers. Docker uses it to decide whether to restart a container. It touches nothing else.
/api/health       the service can really work: the database answers, the tables are at the newest migration, the WordPress plugin zip
                  is not empty and, in production, the last good backup is not too old and the Gemini service account file can be read. Any failure answers 503. From the internet the
                  answer is only {"status": "ok"} or {"status": "fail"}. The names of the failed checks (no address, no key, no path) are
                  shown only when caddy says the request came through the tunnel door (the header X-Geora-Door, which caddy removes from
                  every other request, see deploy/Caddyfile).
"""

import asyncio
import logging
import os
from datetime import timedelta
from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from sqlalchemy import text

from api.customer_routes import plugin_zip
from shared.config import running_in_production, settings
from shared.db import DatabaseUnavailable, session_scope
from shared.db.repositories import backups

logger = logging.getLogger(__name__)
router = APIRouter()

# Set by caddy for a request that came through the tunnel door and removed by caddy from every other request.
DOOR_HEADER = "x-geora-door"
DOOR_VALUE = "tunnel"

_ALEMBIC_INI = Path(__file__).resolve().parents[1] / "alembic.ini"


def newest_migration() -> str:
    """The revision of the newest migration file."""
    config = Config(str(_ALEMBIC_INI))
    config.set_main_option("script_location", str(_ALEMBIC_INI.parent / "migrations"))
    heads = ScriptDirectory.from_config(config).get_heads()
    return heads[0] if len(heads) == 1 else ",".join(sorted(heads))


def check_database() -> str:
    """'ok', or a short reason. Also reads the migration of the database, so one connection answers both."""
    try:
        with session_scope() as session:
            session.execute(text("SELECT 1"))
    except DatabaseUnavailable:
        return "database cannot be reached"
    return "ok"


def check_migrations() -> str:
    try:
        with session_scope() as session:
            current = session.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
    except DatabaseUnavailable:
        return "database cannot be reached"
    except Exception:  # the table is missing: the migrations never ran
        return "migrations have not run"
    return "ok" if sorted(current) == sorted(newest_migration().split(",")) else "migrations are not the newest"


def check_plugin() -> str:
    try:
        return "ok" if len(plugin_zip()) > 0 else "plugin zip is empty"
    except OSError:
        return "plugin files are missing"


def check_backup() -> str:
    """Only in production, where a backup is expected. Not run for a development machine."""
    if not running_in_production():
        return "ok"
    try:
        age = backups.last_good_age()
    except DatabaseUnavailable:
        return "database cannot be reached"
    if age is None:
        return "no backup yet"
    return "ok" if age <= timedelta(hours=settings.backup_max_age_hours) else "backup is too old"


def check_service_account() -> str:
    """Only when Gemini is used on a server: the service account file can be opened and read by the user this process runs as."""
    if not running_in_production() or "vertex_gemini" not in (settings.answer_engine, settings.draft_writer):
        return "ok"
    path = (os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if not path:
        return "service account file is not set"
    try:
        with open(path, "rb") as handle:
            return "ok" if handle.read(1) else "service account file is empty"
    except FileNotFoundError:
        return "service account file is missing"
    except PermissionError:
        return "service account file cannot be read by the service"
    except OSError:
        return "service account file cannot be opened"


def run_checks() -> dict[str, str]:
    database = check_database()
    if database != "ok":  # the other checks need it, and a closed database must not be asked three more times
        skipped = "not checked"
        return {"database": database, "migrations": skipped, "plugin": check_plugin(), "backup": skipped,
                "service_account": check_service_account()}
    return {"database": database, "migrations": check_migrations(), "plugin": check_plugin(), "backup": check_backup(),
            "service_account": check_service_account()}


@router.get("/api/health/live")
async def live() -> dict:
    return {"status": "ok"}


@router.get("/api/health")
async def health(request: Request) -> JSONResponse:
    checks = await asyncio.to_thread(run_checks)
    failed = {name: reason for name, reason in checks.items() if reason not in ("ok", "not checked")}
    if failed:
        logger.error("Health check failed: %s", failed)
        content: dict = {"status": "fail"}
        if request.headers.get(DOOR_HEADER) == DOOR_VALUE:
            content["failed"] = failed
        return JSONResponse(status_code=503, content=content, headers={"Retry-After": "30"})
    return JSONResponse(content={"status": "ok"})
