"""The export and import of the setup data (scripts/config_data.py): only locked questions and approved lists go, twice is safe."""

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import config_data  # noqa: E402
from sqlalchemy import text  # noqa: E402
from shared.db.models import CategoryCompetitors  # noqa: E402
from shared.db.repositories import question_sets  # noqa: E402
from shared.db.session import session_scope  # noqa: E402
from tests._db import DatabaseTestCase  # noqa: E402
from tests._question_fixtures import QUESTIONS_15  # noqa: E402


def _record(version, status="frozen"):
    return {"version": version, "status": status, "questions": QUESTIONS_15, "created_at": "2026-01-01"}


def _list(category_id, status="approved", selected=("Acme",)):
    return CategoryCompetitors(category_id=category_id, candidates=[{"name": "Acme"}], selected=list(selected), aliases={"Acme": ["Acme Inc"]},
                               category_terms=["CRM"], status=status, method_version="m1", reviewed_by="admin")


class ConfigDataTests(DatabaseTestCase):
    def _fill(self):
        question_sets.import_version("crm", "CRM", "desc", _record(1), active=False)
        question_sets.import_version("crm", "CRM", "desc", _record(2), active=True)
        question_sets.import_version("notready", "Not ready", "desc", _record(1, status="needs_attention"), active=True)
        with session_scope() as session:
            session.add_all([_list("crm"), _list("notready"), _list("workspace:3")])

    def test_only_locked_active_questions_and_approved_lists_of_those_categories_go(self):
        self._fill()
        data = config_data.export_data()
        self.assertEqual([c["category_id"] for c in data["categories"]], ["crm"])
        self.assertEqual(data["categories"][0]["version_record"]["version"], 2)
        self.assertEqual([c["category_id"] for c in data["competitors"]], ["crm"])

    def test_import_into_an_empty_database_then_again_changes_nothing(self):
        self._fill()
        data = config_data.export_data()
        with session_scope() as session:
            session.execute(text("TRUNCATE question_sets, category_competitors"))  # a locked version cannot be deleted by row
        first = config_data.import_data(copy.deepcopy(data))
        self.assertEqual((first["questions_added"], first["competitors_added"]), (1, 1))
        second = config_data.import_data(copy.deepcopy(data))
        self.assertEqual((second["questions_added"], second["questions_same"], second["competitors_added"], second["competitors_same"]), (0, 1, 0, 1))
        self.assertEqual(config_data.export_data(), data)

    def test_a_different_list_is_reported_and_not_overwritten(self):
        self._fill()
        data = config_data.export_data()
        data["competitors"][0]["selected"] = ["Other"]
        result = config_data.import_data(data)
        self.assertEqual(result["competitors_different"], ["crm"])
        with session_scope() as session:
            self.assertEqual(session.get(CategoryCompetitors, "crm").selected, ["Acme"])

    def test_a_file_in_another_format_is_refused(self):
        with self.assertRaises(config_data.FileError):
            config_data.import_data({"format": 99})


if __name__ == "__main__":
    unittest.main()
