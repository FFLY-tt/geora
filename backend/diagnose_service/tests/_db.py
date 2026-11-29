"""
Test database helper. Tests never touch the real database: they use geora_test (or TEST_DATABASE_URL),
and the name must end with "_test" or nothing runs. The tables are emptied before every test.
"""

import sys
import unittest
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[2]
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

import os  # noqa: E402

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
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
        with db_session.get_engine().begin() as connection:
            connection.execute(text(f"TRUNCATE {TABLES} RESTART IDENTITY CASCADE"))
