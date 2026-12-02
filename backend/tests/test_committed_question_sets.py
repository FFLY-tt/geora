"""
The question sets: state/question_sets.json is the seed, and the database holds what the service uses.
The seed file must be well formed, the database must hold exactly what the seed says after the import, and
every category must have exactly 15 different buying questions, in the same order as in the seed file.
"""

import itertools
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

_SERVICE_DIR = Path(__file__).resolve().parent.parent / "diagnosis"

import diagnosis.engines._question_sets as question_sets  # noqa: E402
import diagnosis.engines.citation_engine as citation_engine  # noqa: E402
from scripts import import_local_state  # noqa: E402
from tests._db import DatabaseTestCase  # noqa: E402

_STATE = _SERVICE_DIR / "state"
_SEED = json.loads((_STATE / "question_sets.json").read_text(encoding="utf-8"))
_ASSIGNMENTS = json.loads((_STATE / "company_categories.json").read_text(encoding="utf-8"))


class SeedFileTests(unittest.TestCase):
    def test_the_seed_file_is_well_formed(self):
        self.assertGreaterEqual(len(_SEED), 5)
        for category_id, record in _SEED.items():
            self.assertTrue(record["category_name"] and record["category_description"], category_id)
            versions = [v["version"] for v in record["versions"]]
            self.assertEqual(versions, sorted(set(versions)), category_id)
            self.assertIn(record["current_version"], versions, category_id)
            for version in record["versions"]:
                self.assertIsInstance(version["questions"], list, category_id)
                self.assertTrue(all(isinstance(q, str) and q for q in version["questions"]), category_id)
                self.assertIn(version["status"], ("frozen", "needs_attention"), category_id)

    def test_every_assignment_points_at_a_category_in_the_seed(self):
        for domain, assignment in _ASSIGNMENTS.items():
            self.assertIn(assignment["category_id"], _SEED, domain)


class ImportedQuestionSetTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        state = Path(self._tmp.name) / "state"
        state.mkdir()
        for name in ("question_sets.json", "company_categories.json"):
            shutil.copy(_STATE / name, state / name)
        (Path(self._tmp.name) / "data").mkdir()
        self.counts = import_local_state.import_local_state(state, Path(self._tmp.name) / "data")

    def _current_sets(self):
        for category in question_sets.list_categories():
            category_id = category["category_id"]
            current = question_sets.get_current_question_set(category_id)
            yield category_id, current, question_sets.get_companies_in_category(category_id)

    def test_the_database_holds_exactly_what_the_seed_says(self):
        self.assertEqual(self.counts["question_sets"]["added"], sum(len(r["versions"]) for r in _SEED.values()))
        self.assertEqual(self.counts["question_sets"]["different"], 0)
        for category_id, record in _SEED.items():
            self.assertEqual(question_sets.get_category(category_id), record, category_id)

    def test_the_diagnosis_gets_the_same_15_questions_in_the_same_order_as_before(self):
        for category_id, record in _SEED.items():
            expected = next(v for v in record["versions"] if v["version"] == record["current_version"])["questions"]
            current = question_sets.get_current_question_set(category_id)
            self.assertEqual(current["version"], record["current_version"], category_id)
            self.assertEqual(current["questions"], expected, category_id)
            self.assertEqual(len(current["questions"]), 15, category_id)

    def test_importing_again_changes_nothing(self):
        state = Path(self._tmp.name) / "state"
        again = import_local_state.import_local_state(state, Path(self._tmp.name) / "data")
        self.assertEqual(again["question_sets"], {"added": 0, "already_there": sum(len(r["versions"]) for r in _SEED.values()), "skipped": 0, "different": 0})

    def test_every_assignment_is_in_the_database(self):
        for domain, assignment in _ASSIGNMENTS.items():
            self.assertEqual(question_sets.get_company_assignment(domain), assignment, domain)

    def test_there_are_categories_to_check(self):
        self.assertGreaterEqual(len(list(self._current_sets())), 5)

    def test_every_category_has_exactly_15_frozen_distinct_questions(self):
        for category_id, current, _brands in self._current_sets():
            questions = current["questions"]
            self.assertEqual(len(questions), citation_engine.REQUIRED_QUERY_COUNT, category_id)
            self.assertEqual(len(set(questions)), len(questions), category_id)
            self.assertEqual(current["status"], "frozen", category_id)
            for a, b in itertools.combinations(questions, 2):
                self.assertIsNone(citation_engine.near_duplicate_of(a, [b]), f"{category_id}: {a!r} / {b!r}")

    def test_every_question_is_a_buying_question(self):
        for category_id, current, _brands in self._current_sets():
            for question in current["questions"]:
                self.assertIsNone(citation_engine.buying_question_issue(question), f"{category_id}: {question!r}")

    def test_no_question_names_a_company_that_uses_the_set(self):
        for category_id, current, brands in self._current_sets():
            for question in current["questions"]:
                blocking, _format = citation_engine._deterministic_question_issues(question, brands)
                self.assertEqual(blocking, [], f"{category_id}: {question!r}")

    def test_no_question_names_any_known_product(self):
        for category_id, current, brands in self._current_sets():
            for question in current["questions"]:
                extra = [b["company_name"] for b in brands]
                self.assertEqual(citation_engine.product_names_in_question(question, extra), [], f"{category_id}: {question!r}")

    def test_the_set_was_made_with_the_current_method(self):
        for category_id, current, _brands in self._current_sets():
            if current.get("tiers"):
                self.assertEqual(current["generation_method_version"], citation_engine.QUESTION_SET_METHOD_VERSION, category_id)
            else:
                self.assertEqual(current["generation_method_version"], citation_engine.LEGACY_QUESTION_SET_METHOD_VERSION, category_id)


if __name__ == "__main__":
    unittest.main()
