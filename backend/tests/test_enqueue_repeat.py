"""
psycopg turns a statement into a prepared statement after a few runs on one connection. A bound parameter in the
index condition of ON CONFLICT then fails ("there is no parameter $1"). Every enqueue must work well past that point.
"""

import unittest

from shared.db.models import Workspace
from shared.db.repositories import agent_jobs, brand_checks, question_draft_jobs
from shared.db.session import session_scope
from tests._db import DatabaseTestCase

TRIES = 12


class EnqueueRepeatTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        with session_scope() as session:
            workspace = Workspace(name="Repeat Co", domain="repeat.example")
            session.add(workspace)
            session.flush()
            self.workspace_id = workspace.id

    def only_one_new(self, make):
        created_flags = [make(n)[1] for n in range(TRIES)]
        self.assertEqual(created_flags.count(True), 1)

    def test_question_draft_jobs_enqueue_again_and_again(self):
        self.only_one_new(lambda n: question_draft_jobs.enqueue("web-security", "make", f"actor{n}"))

    def test_agent_jobs_enqueue_again_and_again(self):
        self.only_one_new(lambda n: agent_jobs.enqueue("plan", self.workspace_id, "plan:1", {"n": n}))

    def test_brand_checks_enqueue_again_and_again(self):
        self.only_one_new(lambda n: brand_checks.enqueue(self.workspace_id, f"actor{n}"))


if __name__ == "__main__":
    unittest.main()
