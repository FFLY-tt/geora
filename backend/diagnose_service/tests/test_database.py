"""
Tests for the database layer (shared/db) against the test database: results survive a restart and are
seen by a second process, expired results are not served, unique constraints stop duplicates, a database
that is down gives a plain 503, the connection string never leaks, the migrations go up and down, the
import script can run twice, and no service code writes to state/ or data/.
"""

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

_THIS_DIR = Path(__file__).resolve().parent
_SERVICE_DIR = _THIS_DIR.parent
_BACKEND_DIR = _SERVICE_DIR.parent
sys.path.insert(0, str(_BACKEND_DIR))
sys.path.insert(0, str(_SERVICE_DIR))
sys.path.insert(0, str(_THIS_DIR))
sys.path.insert(0, str(_BACKEND_DIR / "scripts"))

import _db  # noqa: E402
import import_local_state  # noqa: E402
import result_cache  # noqa: E402
import server  # noqa: E402
from _asgi import call  # noqa: E402
from alembic import command  # noqa: E402
from shared.config import Settings  # noqa: E402
from shared.db import DatabaseUnavailable  # noqa: E402
from shared.db import session as db_session  # noqa: E402
from shared.db.repositories import categories, judgments, leads, results  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.engine import make_url  # noqa: E402

DOMAIN = "acme.com"
RESULT = {"company_name": "Acme", "domain": DOMAIN, "dimensions": [{"dimension": "citation_visibility", "score": 40}]}


def _count(table: str) -> int:
    with db_session.get_engine().connect() as connection:
        return connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()


class ResultStorageTests(_db.DatabaseTestCase):
    def test_result_is_still_there_after_a_restart(self):
        saved = result_cache.save_result(DOMAIN, RESULT)

        db_session.dispose_engine()  # every connection gone, like a restart of the service

        self.assertEqual(result_cache.get_cached_result(DOMAIN), saved)

    def test_a_second_process_sees_the_same_result(self):
        saved = result_cache.save_result(DOMAIN, RESULT)
        code = (
            "import sys, json; sys.path[:0] = [%r, %r];"
            "import result_cache; print(json.dumps(result_cache.get_cached_result(%r)))"
        ) % (str(_BACKEND_DIR), str(_SERVICE_DIR), DOMAIN)
        env = {**os.environ, "TEST_DATABASE_URL": _db.test_database_url(), "PYTHONPATH": str(_THIS_DIR)}
        # The child chooses the test database by itself, because it is not a unittest process.
        child = (
            "import sys; sys.path.insert(0, %r); import _db; from shared.db import session; "
            "session.set_database_url(_db.test_database_url());" % str(_THIS_DIR)
        ) + code
        output = subprocess.run([sys.executable, "-c", child], env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(output.returncode, 0, output.stderr[-500:])
        self.assertEqual(json.loads(output.stdout.strip().splitlines()[-1]), saved)

    def test_expired_result_is_not_served_but_stays_as_the_previous_one(self):
        old = datetime.now(timezone.utc) - timedelta(hours=30)
        results.add_result(DOMAIN, RESULT, timedelta(hours=24), created_at=old)

        self.assertIsNone(result_cache.get_cached_result(DOMAIN))
        self.assertEqual(result_cache.get_previous_scores(DOMAIN), {"citation_visibility": 40})
        self.assertEqual(_count("diagnosis_results"), 1)  # nothing deleted it

    def test_the_newest_result_wins(self):
        now = datetime.now(timezone.utc)
        results.add_result(DOMAIN, {**RESULT, "company_name": "Old"}, timedelta(hours=24), created_at=now - timedelta(hours=2))
        results.add_result(DOMAIN, {**RESULT, "company_name": "New"}, timedelta(hours=24), created_at=now - timedelta(hours=1))

        self.assertEqual(result_cache.get_cached_result(DOMAIN)["company_name"], "New")

    def test_saving_the_same_diagnosis_twice_adds_one_row(self):
        first = result_cache.save_result(DOMAIN, RESULT, "run-1")
        second = result_cache.save_result(DOMAIN, {**RESULT, "company_name": "Other"}, "run-1")

        self.assertEqual(first, second)
        self.assertEqual(_count("diagnosis_results"), 1)

    def test_two_saves_of_the_same_diagnosis_at_once_add_one_row(self):
        barrier = threading.Barrier(4)

        def save():
            barrier.wait()
            result_cache.save_result(DOMAIN, RESULT, "run-race")

        threads = [threading.Thread(target=save) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(_count("diagnosis_results"), 1)

    def test_changing_competitors_keeps_the_time_and_the_rest(self):
        saved = result_cache.save_result(DOMAIN, RESULT)

        updated = result_cache.update_cached_competitors(DOMAIN, [{"name": "Rival"}], {"x": 1})

        self.assertEqual(updated["cached_at"], saved["cached_at"])
        self.assertEqual(updated["competitors"], [{"name": "Rival"}])
        self.assertEqual(updated["dimensions"], RESULT["dimensions"])
        self.assertIsNone(result_cache.update_cached_competitors("none.com", [], None))

    def test_times_are_stored_with_a_time_zone_in_utc(self):
        saved = result_cache.save_result(DOMAIN, RESULT)
        self.assertEqual(datetime.fromisoformat(saved["cached_at"]).utcoffset(), timedelta(0))
        with db_session.get_engine().connect() as connection:
            types = connection.execute(text(
                "SELECT data_type FROM information_schema.columns WHERE table_schema = 'public' "
                "AND (column_name LIKE '%\\_at' OR column_name = 'captured_at')"
            )).scalars().all()
        self.assertTrue(types)
        self.assertEqual(set(types), {"timestamp with time zone"})


class UniqueConstraintTests(_db.DatabaseTestCase):
    def test_the_same_email_for_one_domain_is_stored_once_in_any_letter_case(self):
        self.assertTrue(leads.add_lead("Jo@Example.com", "Acme", DOMAIN, []))
        self.assertFalse(leads.add_lead("jo@example.com", "Acme", DOMAIN, []))
        self.assertTrue(leads.add_lead("jo@example.com", "Acme", "other.com", []))
        self.assertEqual(_count("leads"), 2)

    def test_two_double_clicks_at_once_add_one_lead(self):
        barrier = threading.Barrier(4)

        def add():
            barrier.wait()
            leads.add_lead("jo@example.com", "Acme", DOMAIN, [])

        threads = [threading.Thread(target=add) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(_count("leads"), 1)

    def test_a_bad_email_is_refused_by_the_database(self):
        from sqlalchemy.exc import IntegrityError

        with self.assertRaises(IntegrityError):
            leads.add_lead("not-an-email", "Acme", DOMAIN, [])

    def test_a_company_keeps_its_first_category(self):
        self.assertTrue(categories.add_assignment(DOMAIN, {"category_id": "crm", "company_name": "Acme"}))
        self.assertFalse(categories.add_assignment(DOMAIN, {"category_id": "other", "company_name": "Acme"}))
        self.assertEqual(categories.get_assignment(DOMAIN)["category_id"], "crm")
        self.assertEqual(categories.list_assignments_in_category("crm"), [{"domain": DOMAIN, "company_name": "Acme"}])

    def test_a_judgment_key_is_stored_once(self):
        self.assertTrue(judgments.add_judgment("topic", "k", {"a": 1}))
        self.assertFalse(judgments.add_judgment("topic", "k", {"a": 2}))
        self.assertEqual(judgments.get_judgment("topic", "k"), {"a": 1})


class DatabaseDownTests(unittest.TestCase):
    """No database needed: the connection goes to a port where nothing listens."""

    SECRET = "s3cret-pw-9x"

    def setUp(self):
        patcher = patch.dict(os.environ, {"GEORA_ENV": "test"})
        patcher.start()
        self.addCleanup(patcher.stop)
        db_session.set_database_url(f"postgresql+psycopg://geora_app:{self.SECRET}@127.0.0.1:1/geora_test")
        self.addCleanup(db_session.set_database_url, None)

    def test_the_diagnose_api_answers_503_with_one_plain_sentence(self):
        with self.assertLogs(level=logging.WARNING) as logs:
            status, headers, body = call(server.app, "POST", "/api/diagnose", {"company_name": "Acme", "domain": DOMAIN})

        self.assertEqual(status, 503)
        self.assertEqual(body, {"detail": DatabaseUnavailable.PUBLIC_MESSAGE})
        self.assertIn("retry-after", headers)
        self.assertNotIn(self.SECRET, json.dumps(body))
        self.assertNotIn(self.SECRET, "\n".join(logs.output))

    def test_the_lead_api_answers_503(self):
        payload = {"email": "jo@example.com", "company_name": "Acme", "domain": DOMAIN, "dimensions": []}
        status, _, body = call(server.app, "POST", "/api/capture-lead", payload)
        self.assertEqual((status, body), (503, {"detail": DatabaseUnavailable.PUBLIC_MESSAGE}))

    def test_the_error_text_has_no_connection_details(self):
        with self.assertRaises(DatabaseUnavailable) as caught:
            results.newest_entry(DOMAIN)
        self.assertNotIn(self.SECRET, str(caught.exception))
        self.assertNotIn("127.0.0.1", str(caught.exception))
        self.assertIsNone(caught.exception.__cause__)

    def test_the_public_message_follows_the_customer_text_rules(self):
        message = DatabaseUnavailable.PUBLIC_MESSAGE
        self.assertIsNone(re.search(r"[()\[\]{}|/–—-]", message))

    def test_a_missing_or_broken_connection_string_is_the_same_kind_of_error(self):
        for url in ("", "not a url"):
            db_session.set_database_url(url or None)
            with self.assertRaises(DatabaseUnavailable):
                results.newest_entry(DOMAIN)

    def test_the_settings_do_not_print_the_connection_string(self):
        self.assertNotIn(self.SECRET, repr(Settings(perplexity_api_key=None, deepseek_api_key=None, database_url=f"postgresql+psycopg://u:{self.SECRET}@h/db")))


class MigrationTests(unittest.TestCase):
    def test_up_down_up_and_the_models_match_the_migrations(self):
        url = _db.test_database_url()
        config = _db.alembic_config(url)
        _db._migrated_url = None
        try:
            command.downgrade(config, "base")
            command.upgrade(config, "head")
            command.downgrade(config, "base")
            command.upgrade(config, "head")
            command.check(config)  # raises when the models and the migrations differ
        finally:
            command.upgrade(config, "head")
            _db._migrated_url = url


class ConnectionStringHandlingTests(unittest.TestCase):
    def test_the_test_database_name_must_end_with_test(self):
        with patch.dict(os.environ, {"TEST_DATABASE_URL": "postgresql+psycopg://u:p@localhost/geora"}):
            with self.assertRaises(RuntimeError):
                _db.test_database_url()


class ImportScriptTests(_db.DatabaseTestCase):
    def _write(self, root: Path) -> tuple[Path, Path]:
        state, data = root / "state", root / "data"
        (state / "judgments").mkdir(parents=True)
        data.mkdir()
        (state / "company_categories.json").write_text(json.dumps({DOMAIN: {"category_id": "crm", "company_name": "Acme"}}))
        (state / "judgments" / "topic_relevance.json").write_text(json.dumps({
            "k1": {"result": {"a": 1}, "cached_at": "2026-10-01T10:00:00+00:00"},
            "k2": {"result": {"a": 2}, "cached_at": "2026-10-01T10:00:00+00:00"},
        }))
        (data / "result_cache.json").write_text(json.dumps({DOMAIN: {**RESULT, "cached_at": "2026-10-02T10:00:00+00:00"}}))
        (data / "leads.json").write_text(json.dumps([
            {"email": "a@example.com", "company_name": "Acme", "domain": DOMAIN, "dimensions": [], "captured_at": "2026-10-03T10:00:00+00:00"},
            {"email": "A@example.com", "company_name": "Acme", "domain": DOMAIN, "dimensions": []},
            {"email": "broken", "company_name": "Acme", "domain": DOMAIN, "dimensions": []},
        ]))
        return state, data

    def test_import_twice_adds_nothing_the_second_time_and_keeps_the_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, data = self._write(Path(tmp))
            before = {path: path.read_bytes() for path in Path(tmp).rglob("*.json")}

            first = import_local_state.import_local_state(state, data)
            tables_after_first = {name: _count(name) for name in ("company_categories", "judgments", "diagnosis_results", "leads")}
            second = import_local_state.import_local_state(state, data)

            self.assertEqual(tables_after_first, {"company_categories": 1, "judgments": 2, "diagnosis_results": 1, "leads": 1})
            self.assertEqual({name: _count(name) for name in tables_after_first}, tables_after_first)
            self.assertEqual(first["leads"], {"added": 1, "already_there": 1, "skipped": 1})
            self.assertTrue(all(numbers["added"] == 0 for numbers in second.values()), second)
            self.assertEqual({path: path.read_bytes() for path in Path(tmp).rglob("*.json")}, before)

    def test_imported_result_keeps_its_time_and_is_a_previous_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            state, data = self._write(Path(tmp))
            import_local_state.import_local_state(state, data)
        entry = results.newest_entry(DOMAIN)
        self.assertEqual(entry["cached_at"], "2026-10-02T10:00:00+00:00")
        self.assertIsNone(result_cache.get_cached_result(DOMAIN))  # older than 24 hours


class NoFileStateInServiceCodeTests(unittest.TestCase):
    """Service code must not write results, leads, judgments or company categories to files."""

    FORBIDDEN = ("result_cache.json", "leads.json", "company_categories.json", "judgment_cache.json", "_DATA_DIR", "_CACHE_FILE", "_LEADS_FILE")

    def _service_files(self):
        for root in (_SERVICE_DIR, _BACKEND_DIR / "shared"):
            for path in root.rglob("*.py"):
                if "tests" not in path.parts and "venv" not in path.parts:
                    yield path

    def test_no_service_file_names_the_old_storage_files(self):
        offenders = []
        for path in self._service_files():
            code = re.sub(r'(""".*?"""|#[^\n]*)', "", path.read_text(encoding="utf-8"), flags=re.S)
            offenders += [f"{path.name}: {word}" for word in self.FORBIDDEN if word in code]
        self.assertEqual(offenders, [])

    def test_nothing_but_the_import_script_names_the_state_directory(self):
        files = list(self._service_files()) + list((_BACKEND_DIR / "scripts").glob("*.py"))
        offenders = []
        for path in files:
            if path.name == "import_local_state.py":
                continue
            code = re.sub(r'(""".*?"""|#[^\n]*)', "", path.read_text(encoding="utf-8"), flags=re.S)
            if re.search(r'STATE_DIR|/ "state"|"state/|\'state/|_state_store|question_sets\.json', code):
                offenders.append(path.name)
        self.assertEqual(offenders, [])

    def test_no_state_store_module_is_left_to_write_state_files(self):
        self.assertFalse((_SERVICE_DIR / "engines" / "_state_store.py").exists())


if __name__ == "__main__":
    unittest.main()
