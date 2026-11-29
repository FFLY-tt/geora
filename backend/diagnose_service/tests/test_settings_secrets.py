"""Secrets in the settings never show in repr, str, logs or error texts, and the new run ids are full UUIDs."""

import logging
import os
import sys
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

_BACKEND_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(_BACKEND_DIR))

from shared import config, outbound_http  # noqa: E402
from shared.config import Settings  # noqa: E402
from shared.db import DatabaseUnavailable  # noqa: E402
from shared.db import session as db_session  # noqa: E402

SECRETS = {
    "PERPLEXITY_API_KEY": "pplx-REALSECRET-111",
    "DEEPSEEK_API_KEY": "sk-REALSECRET-222",
    "DATABASE_URL": "postgresql+psycopg://geora_app:REALSECRET-333@localhost:5432/geora_test",
}


def _settings_from_env(extra: dict | None = None) -> Settings:
    with patch.dict(os.environ, {**SECRETS, **(extra or {})}):
        return config._load_settings()


class SecretsStayHiddenTests(unittest.TestCase):
    def _assert_hidden(self, text: str):
        for value in SECRETS.values():
            self.assertNotIn(value, text)
            self.assertNotIn("REALSECRET", text)

    def test_printing_the_settings_shows_no_secret(self):
        loaded = _settings_from_env()
        self._assert_hidden(repr(loaded))
        self.assertIn("**********", repr(loaded))

    def test_turning_the_settings_into_text_shows_no_secret(self):
        loaded = _settings_from_env()
        self._assert_hidden(str(loaded))
        self._assert_hidden(f"{loaded}")
        self._assert_hidden(str(loaded.perplexity_api_key) + str(loaded.deepseek_api_key) + str(loaded.database_url))
        self._assert_hidden(f"{loaded.deepseek_api_key!r}")

    def test_a_settings_error_shows_no_secret(self):
        for extra in ({"ALLOWED_ORIGINS": "*"}, {"OUTBOUND_MAX_RETRIES": "abc"}, {"FREE_DIAGNOSIS_PER_IP_PER_DAY": "-1"}):
            with self.assertRaises(ValueError) as caught:
                _settings_from_env(extra)
            self._assert_hidden(str(caught.exception))
            self._assert_hidden(repr(caught.exception))

    def test_a_log_line_with_the_settings_shows_no_secret(self):
        loaded = _settings_from_env()
        with self.assertLogs("secrets-test", level="INFO") as logs:
            logging.getLogger("secrets-test").info("Settings: %s %r", loaded, loaded)
        self._assert_hidden("\n".join(logs.output))

    def test_the_real_values_can_still_be_read_where_they_are_needed(self):
        loaded = _settings_from_env()
        self.assertEqual(loaded.perplexity_key(), SECRETS["PERPLEXITY_API_KEY"])
        self.assertEqual(loaded.deepseek_key(), SECRETS["DEEPSEEK_API_KEY"])
        self.assertEqual(loaded.database_url_value(), SECRETS["DATABASE_URL"])
        self.assertTrue(loaded.has_perplexity_key() and loaded.has_deepseek_key())

    def test_a_plain_string_given_to_the_constructor_is_wrapped(self):
        built = Settings(perplexity_api_key="plain-key", deepseek_api_key=None)
        self.assertNotIn("plain-key", repr(built))
        self.assertEqual(built.perplexity_key(), "plain-key")
        self.assertEqual(built.deepseek_key(), "")

    def test_a_database_error_shows_no_secret(self):
        db_session.set_database_url("postgresql+psycopg://geora_app:REALSECRET-333@127.0.0.1:1/geora_test")
        self.addCleanup(db_session.set_database_url, None)
        with self.assertRaises(DatabaseUnavailable) as caught:
            with db_session.session_scope() as session:
                session.connection()
        self._assert_hidden(str(caught.exception))


class RunIdTests(unittest.TestCase):
    def test_a_new_run_id_is_a_full_uuid(self):
        run_id = outbound_http.set_run_id()
        self.assertEqual(str(uuid.UUID(run_id, version=4)), run_id)

    def test_an_old_short_run_id_is_still_accepted(self):
        self.assertEqual(outbound_http.set_run_id("0123456789ab"), "0123456789ab")


class TestGuardTests(unittest.TestCase):
    def test_with_the_test_flag_no_database_is_used_until_one_is_chosen(self):
        db_session.set_database_url(None)
        with patch.dict(os.environ, {"GEORA_ENV": "test"}), self.assertRaises(DatabaseUnavailable):
            db_session.database_url()

    def test_with_the_test_flag_a_database_not_ending_in_test_is_refused(self):
        db_session.set_database_url("postgresql+psycopg://u:p@localhost/geora")
        self.addCleanup(db_session.set_database_url, None)
        with patch.dict(os.environ, {"GEORA_ENV": "test"}), self.assertRaises(DatabaseUnavailable):
            db_session.database_url()

    def test_without_the_flag_the_settings_url_is_used(self):
        db_session.set_database_url("postgresql+psycopg://u:p@localhost/geora")
        self.addCleanup(db_session.set_database_url, None)
        with patch.dict(os.environ, {"GEORA_ENV": ""}):
            self.assertEqual(db_session.database_url(), "postgresql+psycopg://u:p@localhost/geora")


if __name__ == "__main__":
    unittest.main()
