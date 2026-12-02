"""
Test database helper. Tests never touch the real database: they use geora_test (or TEST_DATABASE_URL),
and the name must end with "_test" or nothing runs. The tables are emptied before every test.
"""

import sys
import unittest
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import os  # noqa: E402

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlalchemy import exc as sa_exc  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

from shared.config import running_in_test, settings  # noqa: E402
from shared.db import session as db_session  # noqa: E402
from shared.db.models import Base  # noqa: E402

TABLES = ", ".join(table.name for table in Base.metadata.sorted_tables)
_migrated_url: str | None = None


def test_database_url() -> str:
    """TEST_DATABASE_URL, else the settings URL pointed at the geora_test database."""
    if not running_in_test():
        raise RuntimeError("Set GEORA_ENV=test to run the tests, for example: GEORA_ENV=test python -m unittest discover tests")
    explicit = os.getenv("TEST_DATABASE_URL")
    if explicit:
        url = make_url(explicit)
    elif settings.database_url_value():
        url = make_url(settings.database_url_value()).set(database="geora_test")
    else:
        raise unittest.SkipTest("No test database: set TEST_DATABASE_URL or DATABASE_URL (see CLAUDE.md, Mac setup)")
    if not (url.database or "").endswith("_test"):
        raise RuntimeError("The test database name must end with _test")
    return url.render_as_string(hide_password=False)


def alembic_config(url: str) -> Config:
    config = Config(str(_BACKEND / "alembic.ini"))
    config.set_main_option("script_location", str(_BACKEND / "migrations"))
    config.attributes["url"] = url
    return config


def migrate(url: str) -> None:
    """Bring the test database to the newest migration, once per process."""
    global _migrated_url
    if _migrated_url != url:
        command.upgrade(alembic_config(url), "head")
        _migrated_url = url


def _other_sessions() -> list[str]:
    """What the other sessions of the test database are doing, so a stuck cleaning names its blocker."""
    try:
        with db_session.get_engine().connect() as connection:
            rows = connection.execute(text(
                "SELECT pid, state, wait_event_type, left(query, 80) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )).all()
        return [str(tuple(row)) for row in rows]
    except sa_exc.SQLAlchemyError:
        return ["could not be read"]


class DatabaseTestCase(unittest.TestCase):
    """Every test starts with empty tables in the test database."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        url = test_database_url()
        migrate(url)
        db_session.set_database_url(url)
        cls.addClassCleanup(db_session.set_database_url, None)

    def setUp(self):
        super().setUp()
        try:
            with db_session.get_engine().begin() as connection:
                # The service limit of 15 seconds per statement is for the service, not for the cleaning of a test database.
                connection.execute(text("SET LOCAL statement_timeout = '60s'"))
                connection.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
        except sa_exc.DBAPIError as error:
            raise AssertionError(f"Cleaning the test database failed ({type(error.orig).__name__}). Other sessions now: {_other_sessions()}") from error
