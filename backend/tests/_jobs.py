"""Helpers for tests of the queue: ask for a diagnosis through the real routes and let a real worker round do the work."""

import threading
from urllib.parse import quote

from dataclasses import replace
from unittest.mock import patch

from api import abuse
from api import main as api_main
from shared.db.repositories import jobs
from tests._asgi import call
from worker import runner

NO_STOP = threading.Event()


def start(body: dict) -> tuple[int, dict]:
    """POST /api/diagnoses. Returns (status code, body). The limit of places per IP is lifted: one test starts many diagnoses from one fake address."""
    with patch.object(abuse, "settings", replace(abuse.settings, free_diagnosis_per_ip_per_day=10_000)):
        status, _, payload = call(api_main.app, "POST", "/api/diagnoses", body)
    return status, payload


def read(diagnosis_id: str, competitors: str = "") -> tuple[int, dict]:
    """GET /api/diagnoses/{id}. `competitors` is the list the asker typed, as the page sends it."""
    query = f"?competitors={quote(competitors)}" if competitors else ""
    status, _, payload = call(api_main.app, "GET", f"/api/diagnoses/{diagnosis_id}{query}")
    return status, payload


def work_until_finished(diagnosis_id: str, worker_id: str = "test-worker", rounds: int = 10, competitors: str = "") -> dict:
    """Run worker rounds until the job is done or failed. Returns the GET body."""
    for _ in range(rounds):
        _, body = read(diagnosis_id, competitors)
        if body["status"] in ("done", "failed"):
            return body
        runner.run_once(worker_id, NO_STOP, heartbeat_seconds=60)
    return read(diagnosis_id, competitors)[1]


def diagnose(body: dict) -> dict:
    """The whole path of one request: POST, a worker does the job, GET. Returns the GET body. A 4xx raises."""
    status, started = start(body)
    if status not in (200, 202):
        raise AssertionError(f"POST answered {status}: {started}")
    if started["status"] == "done":
        return started
    return work_until_finished(started["id"], competitors=body.get("competitors") or "")


def force_stale(job_id: str) -> None:
    """Make a running job look as if its worker died long ago."""
    from datetime import datetime, timedelta, timezone

    from sqlalchemy import update

    from shared.db.models import DiagnosisJob
    from shared.db.session import session_scope

    with session_scope() as session:
        session.execute(update(DiagnosisJob).where(DiagnosisJob.id == job_id).values(heartbeat_at=datetime.now(timezone.utc) - timedelta(hours=1)))


__all__ = ["diagnose", "force_stale", "jobs", "read", "start", "work_until_finished"]
