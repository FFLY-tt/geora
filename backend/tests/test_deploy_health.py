"""
The production start check (shared/config.py), the health check (api/health_routes.py) and the backup record
(shared/db/repositories/backups.py). The deploy files are checked in tests/test_deploy_files.py.
"""

import dataclasses
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from pydantic import SecretStr

from api import health_routes
from api import main as api_main
from shared import config
from shared.config import Settings
from shared.db import session as db_session
from shared.db.repositories import backups
from tests._asgi import call
from tests._db import DatabaseTestCase

TUNNEL = {"X-Geora-Door": "tunnel"}
COMPLETE_ENV = {
    "ENABLED_WORK_LINES": "content,technical", "TRUST_FORWARDED_FOR": "true",
}


def _complete(**overrides) -> Settings:
    values = dict(
        perplexity_api_key=SecretStr("p"), deepseek_api_key=SecretStr("d"), database_url=SecretStr("postgresql+psycopg://u:p@db/geora"),
        secrets_key=SecretStr("k"), google_oauth_client_id="id", google_oauth_client_secret=SecretStr("s"),
        oauth_redirect_url="https://app.example.com/api/auth/callback", owner_emails=("founder@example.com",),
        contact_url="https://example.com/talk", answer_engine="perplexity", draft_writer="anthropic",
    )
    values.update(overrides)
    return Settings(**values)


class ProductionStartTests(unittest.TestCase):
    def test_a_service_account_file_that_the_user_cannot_read_stops_the_start(self):
        import tempfile
        with tempfile.NamedTemporaryFile() as sa:
            env = {**COMPLETE_ENV, "GOOGLE_APPLICATION_CREDENTIALS": sa.name}
            settings_ = _complete(answer_engine="vertex_gemini", vertex_project_id="p")
            self.assertEqual(config.production_problems(settings_, env), [])
            with patch("os.access", return_value=False):
                self.assertIn("cannot read", " ".join(config.production_problems(settings_, env)))

    def test_a_complete_production_setup_has_no_problem(self):
        self.assertEqual(config.production_problems(_complete(), COMPLETE_ENV), [])

    def test_each_missing_setting_is_named_and_all_are_named_at_once(self):
        problems = config.production_problems(Settings(perplexity_api_key=None, deepseek_api_key=None), {})
        text = " | ".join(problems)
        for name in ("DATABASE_URL", "SECRETS_KEY", "GOOGLE_OAUTH_CLIENT_ID", "GOOGLE_OAUTH_CLIENT_SECRET", "OAUTH_REDIRECT_URL", "OWNER_EMAILS",
                     "CONTACT_URL", "ENABLED_WORK_LINES", "TRUST_FORWARDED_FOR", "PERPLEXITY_API_KEY", "DEEPSEEK_API_KEY"):
            self.assertIn(name, text)

    def test_one_missing_setting_gives_one_problem(self):
        problems = config.production_problems(_complete(contact_url=""), COMPLETE_ENV)
        self.assertEqual(len(problems), 1)
        self.assertIn("CONTACT_URL", problems[0])
        self.assertEqual(len(config.production_problems(_complete(), {"ENABLED_WORK_LINES": "content"})), 1)

    def test_production_refuses_to_start_and_development_does_not(self):
        with patch.dict(os.environ, {"GEORA_ENV": "production"}), self.assertRaises(ValueError) as caught:
            config._check_production_settings(Settings(perplexity_api_key=None, deepseek_api_key=None))
        self.assertIn("SECRETS_KEY", str(caught.exception))
        with patch.dict(os.environ, {"GEORA_ENV": "development"}):
            config._check_production_settings(Settings(perplexity_api_key=None, deepseek_api_key=None))

    def test_the_turnstile_and_salt_problems_come_in_the_same_message(self):
        with patch.dict(os.environ, {"GEORA_ENV": "production"}), self.assertRaises(ValueError) as caught:
            config._check_production_settings(Settings(perplexity_api_key=None, deepseek_api_key=None))
        message = str(caught.exception)
        self.assertIn("TURNSTILE_SITE_KEY", message)
        self.assertIn("SECRETS_KEY", message)

    def test_the_message_has_no_value_of_a_secret(self):
        with patch.dict(os.environ, {"GEORA_ENV": "production"}), self.assertRaises(ValueError) as caught:
            config._check_production_settings(_complete(contact_url="", secrets_key=None))
        self.assertNotIn("postgresql", str(caught.exception))


class BackupRecordTests(DatabaseTestCase):
    def test_no_backup_yet_has_no_age(self):
        self.assertIsNone(backups.last_good_age())

    def test_a_failed_run_does_not_count(self):
        backups.record(False, "upload failed")
        self.assertIsNone(backups.last_good_age())

    def test_the_age_is_counted_from_the_newest_good_run(self):
        backups.record(True, "ok")
        age = backups.last_good_age(now=datetime.now(timezone.utc) + timedelta(hours=5))
        self.assertGreater(age, timedelta(hours=4, minutes=59))
        self.assertLess(age, timedelta(hours=5, minutes=1))


class HealthTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self._url = db_session.database_url()

    def test_a_healthy_service_answers_ok(self):
        status, _, body = call(api_main.app, "GET", "/api/health")
        self.assertEqual((status, body), (200, {"status": "ok"}))

    def test_live_does_not_need_the_database(self):
        with patch.object(health_routes, "check_database", side_effect=AssertionError("must not be called")):
            self.assertEqual(call(api_main.app, "GET", "/api/health/live")[::2], (200, {"status": "ok"}))

    def test_a_database_that_is_down_fails_the_check_and_shows_no_address(self):
        db_session.set_database_url("postgresql+psycopg://geora_app:secretpw@127.0.0.1:1/geora_test")
        try:
            status, headers, body = call(api_main.app, "GET", "/api/health")
        finally:
            db_session.set_database_url(self._url)
        self.assertEqual((status, body), (503, {"status": "fail"}))  # from the internet: nothing but the word
        db_session.set_database_url("postgresql+psycopg://geora_app:secretpw@127.0.0.1:1/geora_test")
        try:
            status, _, body = call(api_main.app, "GET", "/api/health", headers={"X-Geora-Door": "tunnel"})
        finally:
            db_session.set_database_url(self._url)
        self.assertEqual(status, 503)
        self.assertEqual(body["failed"], {"database": "database cannot be reached"})
        self.assertNotIn("secretpw", str(body))
        self.assertNotIn("127.0.0.1", str(body))

    def test_migrations_that_are_not_the_newest_fail(self):
        with patch.object(health_routes, "newest_migration", return_value="9999"):
            status, _, body = call(api_main.app, "GET", "/api/health", headers=TUNNEL)
        self.assertEqual((status, body["failed"]), (503, {"migrations": "migrations are not the newest"}))

    def test_tables_that_were_never_migrated_fail(self):
        with patch.object(health_routes, "session_scope", side_effect=_missing_table):
            self.assertEqual(health_routes.check_migrations(), "migrations have not run")

    def test_an_empty_plugin_zip_fails(self):
        with patch.object(health_routes, "plugin_zip", return_value=b""):
            status, _, body = call(api_main.app, "GET", "/api/health", headers=TUNNEL)
        self.assertEqual((status, body["failed"]), (503, {"plugin": "plugin zip is empty"}))

    def test_missing_plugin_files_fail(self):
        with patch.object(health_routes, "plugin_zip", side_effect=FileNotFoundError):
            self.assertEqual(health_routes.check_plugin(), "plugin files are missing")

    def test_the_backup_is_only_checked_in_production(self):
        self.assertEqual(health_routes.check_backup(), "ok")
        with patch.dict(os.environ, {"GEORA_ENV": "production"}):
            self.assertEqual(health_routes.check_backup(), "no backup yet")
            backups.record(True, "ok")
            self.assertEqual(health_routes.check_backup(), "ok")
            with patch.object(backups, "last_good_age", return_value=timedelta(hours=40)):
                self.assertEqual(health_routes.check_backup(), "backup is too old")

    def test_a_service_account_file_that_cannot_be_read_makes_the_health_check_fail(self):
        import tempfile
        gemini = {"GEORA_ENV": "production"}
        with patch.dict(os.environ, gemini), patch.object(health_routes, "settings", dataclasses.replace(health_routes.settings, answer_engine="vertex_gemini")), \
                patch.object(backups, "last_good_age", return_value=timedelta(hours=1)):
            with patch.dict(os.environ, {"GOOGLE_APPLICATION_CREDENTIALS": "/nonexistent/sa.json"}):
                self.assertEqual(health_routes.check_service_account(), "service account file is missing")
            with patch.dict(os.environ, {"GOOGLE_APPLICATION_CREDENTIALS": ""}):
                self.assertEqual(health_routes.check_service_account(), "service account file is not set")
            with tempfile.NamedTemporaryFile() as good:
                good.write(b"{}"); good.flush()
                with patch.dict(os.environ, {"GOOGLE_APPLICATION_CREDENTIALS": good.name}):
                    self.assertEqual(health_routes.check_service_account(), "ok")
                    with patch("builtins.open", side_effect=PermissionError):
                        self.assertEqual(health_routes.check_service_account(), "service account file cannot be read by the service")
                        status, _, body = call(api_main.app, "GET", "/api/health", headers=TUNNEL)
                        self.assertEqual((status, body["failed"]),
                                         (503, {"service_account": "service account file cannot be read by the service"}))
                        self.assertEqual(call(api_main.app, "GET", "/api/health")[::2], (503, {"status": "fail"}))

    def test_the_service_account_is_not_checked_without_gemini_or_outside_production(self):
        self.assertEqual(health_routes.check_service_account(), "ok")
        with patch.dict(os.environ, {"GEORA_ENV": "production"}), patch.object(health_routes, "settings", dataclasses.replace(health_routes.settings, answer_engine="perplexity", draft_writer="anthropic")):
            self.assertEqual(health_routes.check_service_account(), "ok")

    def test_a_stale_backup_makes_the_health_check_fail(self):
        with patch.dict(os.environ, {"GEORA_ENV": "production"}), patch.object(backups, "last_good_age", return_value=timedelta(hours=40)), \
                patch.object(health_routes, "check_service_account", return_value="ok"):
            status, _, body = call(api_main.app, "GET", "/api/health", headers=TUNNEL)
        self.assertEqual((status, body["failed"]), (503, {"backup": "backup is too old"}))

    def test_a_header_that_says_tunnel_is_the_only_way_to_see_the_names(self):
        with patch.object(health_routes, "plugin_zip", return_value=b""):
            for headers in (None, {"X-Geora-Door": "yes"}, {"X-Geora-Door": ""}):
                self.assertEqual(call(api_main.app, "GET", "/api/health", headers=headers)[::2], (503, {"status": "fail"}))


def _missing_table(*args, **kwargs):
    from contextlib import contextmanager

    from sqlalchemy import text

    @contextmanager
    def scope():
        with db_session.session_scope() as session:
            session.execute(text("SELECT version_num FROM table_that_does_not_exist"))
            yield session
    return scope()
