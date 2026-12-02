"""The question set table: versions are only added, a published version cannot change, and one version is active."""

import sys
import threading
import unittest
from pathlib import Path

_SERVICE_DIR = Path(__file__).resolve().parent.parent

import diagnosis.engines._question_sets as question_sets  # noqa: E402
from tests._db import DatabaseTestCase  # noqa: E402
from shared.db import session as db_session  # noqa: E402
from shared.db.repositories import question_sets as repo  # noqa: E402
from sqlalchemy import text  # noqa: E402
from sqlalchemy.exc import DBAPIError, IntegrityError  # noqa: E402

NAME, DESCRIPTION = "Web security", "Tools that watch scripts in browsers."
RECORD = {"questions": [f"Question {i}?" for i in range(15)], "status": "frozen", "generated_on": "2026-10-01", "auto_check": {"attempts": []}}


def _run(sql: str):
    with db_session.get_engine().begin() as connection:
        return connection.execute(text(sql))


class QuestionSetStoreTests(DatabaseTestCase):
    def test_a_new_category_starts_at_version_1_and_is_active(self):
        category_id = question_sets.create_category(NAME, DESCRIPTION, RECORD)

        self.assertEqual(category_id, "web-security")
        record = question_sets.get_category(category_id)
        self.assertEqual(record["current_version"], 1)
        self.assertEqual(record["versions"], [{**RECORD, "version": 1}])
        self.assertEqual(question_sets.get_current_question_set(category_id)["questions"], RECORD["questions"])

    def test_the_same_description_reuses_the_category_and_a_taken_id_gets_a_number(self):
        first = question_sets.create_category(NAME, DESCRIPTION, RECORD)
        self.assertEqual(question_sets.create_category("Other name", DESCRIPTION, RECORD), first)
        self.assertEqual(question_sets.create_category(NAME, "A different description", RECORD), "web-security-2")
        self.assertEqual(len(question_sets.list_categories()), 2)

    def test_a_new_version_becomes_active_and_the_old_one_is_kept(self):
        category_id = question_sets.create_category(NAME, DESCRIPTION, RECORD)
        newer = {**RECORD, "questions": [q + " Now?" for q in RECORD["questions"]]}

        self.assertEqual(question_sets.add_question_set_version(category_id, newer), 2)

        record = question_sets.get_category(category_id)
        self.assertEqual([v["version"] for v in record["versions"]], [1, 2])
        self.assertEqual(record["versions"][0]["questions"], RECORD["questions"])
        self.assertEqual(question_sets.get_current_question_set(category_id)["version"], 2)
        self.assertEqual(_run("SELECT status FROM question_sets ORDER BY version").scalars().all(), ["retired", "active"])

    def test_a_version_for_an_unknown_category_is_refused(self):
        with self.assertRaises(KeyError):
            question_sets.add_question_set_version("nothing", RECORD)

    def test_the_database_refuses_changing_a_published_version(self):
        question_sets.create_category(NAME, DESCRIPTION, RECORD)
        for statement in (
            "UPDATE question_sets SET questions = '[]'::jsonb",
            "UPDATE question_sets SET details = '{}'::jsonb",
            "UPDATE question_sets SET version = 9",
            "UPDATE question_sets SET status = 'draft'",
            "DELETE FROM question_sets",
        ):
            with self.assertRaises(DBAPIError, msg=statement):
                _run(statement)
        self.assertEqual(question_sets.get_category("web-security")["versions"][0]["questions"], RECORD["questions"])

    def test_a_published_version_may_only_be_retired(self):
        question_sets.create_category(NAME, DESCRIPTION, RECORD)
        _run("UPDATE question_sets SET status = 'retired'")
        self.assertEqual(_run("SELECT status FROM question_sets").scalar_one(), "retired")

    def test_the_database_allows_only_one_active_version_per_category(self):
        category_id = question_sets.create_category(NAME, DESCRIPTION, RECORD)
        with self.assertRaises(IntegrityError):
            _run(
                "INSERT INTO question_sets (category_id, version, category_name, category_description, questions, status, source) "
                f"VALUES ('{category_id}', 2, 'n', 'd', '[]'::jsonb, 'active', 'generated')"
            )

    def test_unknown_status_and_source_are_refused(self):
        for status, source in (("published", "seed"), ("draft", "typed")):
            with self.assertRaises(IntegrityError):
                _run(
                    "INSERT INTO question_sets (category_id, version, category_name, category_description, questions, status, source) "
                    f"VALUES ('c', 1, 'n', 'd', '[]'::jsonb, '{status}', '{source}')"
                )

    def test_a_draft_may_still_be_changed(self):
        _run(
            "INSERT INTO question_sets (category_id, version, category_name, category_description, questions, status, source) "
            "VALUES ('c', 1, 'n', 'd', '[]'::jsonb, 'draft', 'generated')"
        )
        _run("UPDATE question_sets SET questions = '[\"x\"]'::jsonb")
        _run("DELETE FROM question_sets")

    def test_the_repository_has_no_function_that_edits_a_published_version(self):
        public = {name for name in dir(repo) if not name.startswith("_") and getattr(getattr(repo, name), "__module__", None) == repo.__name__}
        editing = {name for name in public if name.startswith(("update", "set_", "edit", "delete", "remove"))}
        # Only a draft can be edited, and update_draft finds its row by status draft. A published version has no such function.
        self.assertEqual(editing, {"update_draft"})

    def test_importing_a_version_that_differs_leaves_the_stored_one_alone(self):
        self.assertEqual(repo.import_version("c", NAME, DESCRIPTION, {**RECORD, "version": 1}, active=True), "added")
        self.assertEqual(repo.import_version("c", NAME, DESCRIPTION, {**RECORD, "version": 1}, active=True), "already_there")
        changed = {**RECORD, "version": 1, "questions": ["other?"]}
        self.assertEqual(repo.import_version("c", NAME, DESCRIPTION, changed, active=True), "different")
        self.assertEqual(repo.get_category("c")["versions"][0]["questions"], RECORD["questions"])

    def test_two_new_categories_with_one_description_at_once_make_one(self):
        ids = []

        def make():
            ids.append(question_sets.create_category(NAME, DESCRIPTION, RECORD))

        threads = [threading.Thread(target=make) for _ in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(set(ids), {"web-security"})
        self.assertEqual(_run("SELECT count(*) FROM question_sets").scalar_one(), 1)


if __name__ == "__main__":
    unittest.main()
