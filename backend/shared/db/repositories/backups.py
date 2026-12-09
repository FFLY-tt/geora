"""The nightly backup (deploy/backup.sh) leaves one row for each run. The health check asks how old the newest good one is."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import func, select

from shared.db.models import BackupRun
from shared.db.session import session_scope


def record(ok: bool, detail: str = "", started_at: datetime | None = None) -> int:
    """Write one finished run. The detail is a short plain sentence, never a key or a path with a secret in it."""
    with session_scope() as session:
        run = BackupRun(ok=ok, detail=detail[:500], finished_at=datetime.now(timezone.utc))
        if started_at is not None:
            run.started_at = started_at
        session.add(run)
        session.flush()
        return run.id


def last_good_age(now: datetime | None = None) -> timedelta | None:
    """How long ago the newest good backup finished. None when there never was one."""
    with session_scope() as session:
        finished = session.execute(select(func.max(BackupRun.finished_at)).where(BackupRun.ok.is_(True))).scalar()
    if finished is None:
        return None
    return (now or datetime.now(timezone.utc)) - finished
