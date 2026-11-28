"""
The one place that builds the database engine and hands out sessions.

Business code never creates a connection and never writes SQL. It calls a
function in shared.db.repositories, which uses `session_scope()` here.

The connection string is read only from settings.database_url. It is never
logged and never put in an error text: a failed connection is reported as
`DatabaseUnavailable` with a fixed short reason.
"""

import logging
import threading
from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine
from sqlalchemy import exc as sa_exc
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from sqlalchemy.engine import make_url

from shared.config import running_in_test, settings
from shared.db.errors import DatabaseUnavailable

logger = logging.getLogger(__name__)

# Pool limits: at most POOL_SIZE + MAX_OVERFLOW connections per process, and a caller waits at
# most POOL_TIMEOUT_SECONDS for a free one before it gets DatabaseUnavailable.
POOL_SIZE = 5
MAX_OVERFLOW = 5
POOL_TIMEOUT_SECONDS = 10
CONNECT_TIMEOUT_SECONDS = 5
# No single statement may run longer than this.
STATEMENT_TIMEOUT_MS = 15000

_lock = threading.Lock()
_engine: Engine | None = None
_url_override: str | None = None


def database_url() -> str:
    """
    The connection string to use. Raises DatabaseUnavailable when there is none. When GEORA_ENV=test,
    only a database whose name ends with _test is accepted, and one must be chosen with set_database_url.
    """
    url = _url_override
    if not url:
        if running_in_test():
            # A test must never touch the real database: it has to call set_database_url first.
            raise DatabaseUnavailable("no test database was chosen")
        url = settings.database_url_value()
        if not url:
            raise DatabaseUnavailable("DATABASE_URL is not set")
    if running_in_test():
        try:
            name = make_url(url).database or ""
        except Exception:
            raise DatabaseUnavailable("the database connection string is not valid") from None
        if not name.endswith("_test"):
            raise DatabaseUnavailable("a test run may only use a database whose name ends with _test")
    return url


def set_database_url(url: str | None) -> None:
    """Use `url` instead of the settings (tests and migrations). None goes back to the settings. The old engine is closed."""
    global _url_override
    with _lock:
        _url_override = url
        _dispose_locked()


def _dispose_locked() -> None:
    global _engine
    if _engine is not None:
        _engine.dispose()
        _engine = None


def dispose_engine() -> None:
    """Close every pooled connection. Used by tests and when a worker stops."""
    with _lock:
        _dispose_locked()


def get_engine() -> Engine:
    """The shared engine, built on first use."""
    global _engine
    with _lock:
        if _engine is None:
            try:
                _engine = create_engine(
                    database_url(),
                    pool_size=POOL_SIZE,
                    max_overflow=MAX_OVERFLOW,
                    pool_timeout=POOL_TIMEOUT_SECONDS,
                    pool_pre_ping=True,
                    connect_args={
                        "connect_timeout": CONNECT_TIMEOUT_SECONDS,
                        "options": f"-c statement_timeout={STATEMENT_TIMEOUT_MS} -c timezone=UTC",
                    },
                )
            except DatabaseUnavailable:
                raise
            except Exception:
                # A malformed connection string. The driver text may echo it, so it is not kept.
                raise DatabaseUnavailable("the database connection string is not valid") from None
        return _engine


@contextmanager
def session_scope() -> Iterator[Session]:
    """
    One unit of work: commit when the block ends, roll back when it raises.
    A connection problem becomes DatabaseUnavailable. Any other error passes through unchanged.
    """
    try:
        session = Session(get_engine(), expire_on_commit=False)
    except sa_exc.SQLAlchemyError:
        raise DatabaseUnavailable("could not open a session") from None
    try:
        yield session
        session.commit()
    except (sa_exc.OperationalError, sa_exc.InterfaceError, sa_exc.TimeoutError) as error:
        session.rollback()
        # Only the class name is logged: the driver text can name the host or the user.
        logger.error("Database unavailable (%s)", type(error).__name__)
        raise DatabaseUnavailable() from None
    except sa_exc.DBAPIError as error:
        session.rollback()
        if error.connection_invalidated:
            logger.error("Database connection lost (%s)", type(error).__name__)
            raise DatabaseUnavailable("the database connection was lost") from None
        raise
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
