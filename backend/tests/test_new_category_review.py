"""
The first diagnosis of a new kind of product: its questions become a draft, the diagnosis waits for a person to approve them,
and it runs by itself after the approval. No paid call is made: every outside call is replaced.
"""

import threading
import unittest
from contextlib import ExitStack
from unittest.mock import patch

from api import main as api_main
from diagnosis import pipeline
from diagnosis.engines import citation_engine
from shared.config import Settings
from shared.db.models import Lead
from shared.db.repositories import jobs
from shared.db.repositories import question_sets as repo
from shared.db.session import session_scope
from sqlalchemy import select
from tests import _jobs
from tests._asgi import call
from tests._db import DatabaseTestCase
from tests.test_job_queue import FakeEngines, _job
from tests.test_reproducible_state import CATEGORY, QUESTIONS, _citation_patches
from worker import runner

DOMAIN = "feroot.com"
BODY = {"company_name": "Feroot Security", "domain": DOMAIN}


def _first_run(company="Feroot Security", domain=DOMAIN, **kwargs):
    """The diagnosis of a company of a new kind. Returns (the category id it waits for, the mocks)."""
    with ExitStack() as stack:
        mocks = _citation_patches(stack, **kwargs)
        perplexity = stack.enter_context(patch.object(citation_engine, "_call_perplexity", side_effect=AssertionError("paid call")))
        try:
            citation_engine.check_citation_visibility(company, domain)
        except citation_engine.NewCategoryWaiting as waiting:
            mocks.perplexity = perplexity
            return waiting.category_id, mocks
    raise AssertionError("the diagnosis did not wait")


class DraftForANewCategoryTests(DatabaseTestCase):
    def test_a_new_kind_of_product_makes_a_draft_and_nothing_is_active(self):
        category_id, mocks = _first_run()
        active, draft = repo.has_active_or_draft(category_id)
        self.assertEqual((active, draft), (False, True))
        self.assertIsNone(repo.get_category(category_id)["current_version"])
        self.assertEqual(repo.get_draft(category_id)["questions"], QUESTIONS)
        mocks.perplexity.assert_not_called()
        # The log says who made the draft.
        self.assertEqual([(r["actor"], r["action"]) for r in repo.list_reviews(category_id)], [("system", "draft_created")])

    def test_the_same_company_again_waits_and_makes_no_second_draft(self):
        category_id, _ = _first_run()
        again, mocks = _first_run()
        self.assertEqual(again, category_id)
        mocks.queries.assert_not_called()
        mocks.category.assert_not_called()
        self.assertEqual(len(repo.list_reviews(category_id)), 1)

    def test_a_second_company_of_the_same_kind_waits_for_the_same_draft(self):
        category_id, _ = _first_run()
        other, mocks = _first_run("OtherCo", "otherco.com", match={"matched_category_id": category_id, "reason": "Same kind."})
        self.assertEqual(other, category_id)
        mocks.queries.assert_not_called()
        self.assertEqual(len(repo.list_reviews(category_id)), 1)

    def test_after_approval_the_questions_are_used(self):
        category_id, _ = _first_run()
        repo.approve_draft(category_id, repo.get_draft(category_id)["revision"], "founder")
        with ExitStack() as stack:
            mocks = _citation_patches(stack)
            result = citation_engine.check_citation_visibility("Feroot Security", DOMAIN)
        mocks.queries.assert_not_called()
        self.assertEqual(result.details["question_set"]["version"], 1)
        self.assertEqual([e["query"] for e in result.details["per_query_results"]], QUESTIONS)

    def test_two_requests_at_once_make_one_category_and_one_draft(self):
        record = {"questions": QUESTIONS, "status": "draft", "tiers": [1] * 5 + [2] * 5 + [3] * 5}
        barrier, ids = threading.Barrier(6), []

        def make():
            barrier.wait()
            ids.append(repo.create_category_draft(CATEGORY["name"], CATEGORY["description"], dict(record)))

        threads = [threading.Thread(target=make) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(set(ids)), 1)
        self.assertEqual(len(repo.list_categories()), 1)
        self.assertEqual(len(repo.list_reviews(ids[0])), 1)

    def test_the_removed_parameters_are_gone(self):
        with self.assertRaises(TypeError):
            citation_engine.generate_checked_question_set("x", [], existing_questions=["a"])
        with self.assertRaises(TypeError):
            citation_engine.generate_checked_question_set("x", [], carry_passing=True)


class WaitingJobTests(DatabaseTestCase):
    def wait(self, body=BODY):
        """Start a job and let a worker run it until the questions make it wait. Returns the job id and the category id."""
        _, started = _jobs.start(body)
        with patch.object(pipeline, "check_citation_visibility", side_effect=citation_engine.NewCategoryWaiting("new-kind")):
            outcome = runner.run_once("w1", _jobs.NO_STOP, heartbeat_seconds=60)
        self.assertEqual(outcome, "waiting")
        return started["id"]

    def test_the_job_waits_and_says_so(self):
        job_id = self.wait()
        row = _job(job_id)
        self.assertEqual((row.status, row.category_id, row.locked_by), ("waiting_review", "new-kind", None))
        status, body = _jobs.read(job_id)
        self.assertEqual(status, 200)
        self.assertEqual(body["status"], "waiting_review")
        self.assertEqual(
            body["progress_text"],
            "We are preparing questions for your kind of product. Leave your email and we will send your result within 2 working days.",
        )
        self.assertIsNone(body["result"])

    def test_a_waiting_job_is_not_taken_by_a_worker(self):
        self.wait()
        self.assertIsNone(jobs.claim_next("w2"))

    def test_asking_again_joins_the_waiting_job(self):
        job_id = self.wait()
        status, again = _jobs.start(BODY)
        self.assertEqual((status, again["id"], again["status"]), (202, job_id, "waiting_review"))

    def test_approving_puts_only_the_jobs_of_that_category_back_in_the_queue(self):
        job_id = self.wait()
        other_id = self.wait({"company_name": "Other", "domain": "other.com"})
        with session_scope() as session:  # the second job waits for a different category
            row = session.get(type(_job(other_id)), other_id)
            row.category_id = "another-kind"
        category_id = repo.create_category_draft(
            "New kind", "A new kind of product.", {"questions": QUESTIONS, "status": "draft", "tiers": [1] * 5 + [2] * 5 + [3] * 5}
        )
        with session_scope() as session:
            session.get(type(_job(job_id)), job_id).category_id = category_id
        repo.approve_draft(category_id, 0, "founder")
        self.assertEqual(_job(job_id).status, "queued")
        self.assertEqual(_job(other_id).status, "waiting_review")
        self.assertIn("diagnoses_released", [r["action"] for r in repo.list_reviews(category_id)])

    def test_the_diagnosis_runs_by_itself_after_the_approval(self):
        job_id = self.wait()
        category_id = repo.create_category_draft(
            "New kind", "A new kind of product.", {"questions": QUESTIONS, "status": "draft", "tiers": [1] * 5 + [2] * 5 + [3] * 5}
        )
        with session_scope() as session:
            session.get(type(_job(job_id)), job_id).category_id = category_id
        repo.approve_draft(category_id, 0, "founder")
        with FakeEngines() as fake:
            body = _jobs.work_until_finished(job_id)
        self.assertEqual(body["status"], "done")
        self.assertEqual(fake.calls["answers"], 1)

    def test_throwing_the_only_draft_away_ends_the_waiting_jobs_with_a_plain_sentence(self):
        job_id = self.wait()
        category_id = repo.create_category_draft(
            "New kind", "A new kind of product.", {"questions": QUESTIONS, "status": "draft", "tiers": [1] * 5 + [2] * 5 + [3] * 5}
        )
        with session_scope() as session:
            session.get(type(_job(job_id)), job_id).category_id = category_id
        repo.discard_draft(category_id, "founder")
        row = _job(job_id)
        self.assertEqual(row.status, "failed")
        self.assertEqual(row.error_reason, repo.NO_QUESTIONS_REASON)
        self.assertIsNone(repo.get_category(category_id))

    def test_throwing_away_a_draft_of_a_category_in_use_leaves_waiting_jobs_alone(self):
        job_id = self.wait()
        category_id = repo.create_category("In use", "Already in use.", {"questions": QUESTIONS, "status": "frozen"})
        repo.add_draft(category_id, {"questions": QUESTIONS, "status": "draft"}, "founder")
        with session_scope() as session:
            session.get(type(_job(job_id)), job_id).category_id = category_id
        repo.discard_draft(category_id, "founder")
        self.assertEqual(_job(job_id).status, "waiting_review")

    def test_the_number_of_new_categories_that_wait(self):
        self.assertEqual(jobs.count_waiting_categories(), 0)
        self.wait()
        self.wait({"company_name": "Other", "domain": "other.com"})  # the same category: counted once
        self.assertEqual(jobs.count_waiting_categories(), 1)


class ManyJobsTests(DatabaseTestCase):
    def test_adding_many_jobs_one_after_the_other_keeps_working(self):
        # After a few uses of one connection the database keeps a plan for the statement. It must still match the index.
        ids = [jobs.enqueue(f"key-{n}", "Acme", f"acme{n}.com", [])[0].id for n in range(12)]
        self.assertEqual(len(set(ids)), 12)
        self.assertFalse(jobs.enqueue("key-3", "Acme", "acme3.com", [])[1])


class LeaveAnEmailTests(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        _, started = _jobs.start(BODY)
        self.job_id = started["id"]

    def notify(self, job_id=None, email="ada@example.com"):
        return call(api_main.app, "POST", f"/api/diagnoses/{job_id or self.job_id}/notify", {"email": email})

    def test_the_email_is_kept_on_the_job_and_as_a_lead(self):
        self.assertEqual(self.notify()[0], 200)
        self.assertEqual(_job(self.job_id).notify_email, "ada@example.com")
        with session_scope() as session:
            self.assertEqual([(l.email, l.domain) for l in session.scalars(select(Lead))], [("ada@example.com", DOMAIN)])

    def test_saying_it_twice_changes_nothing(self):
        self.notify()
        self.notify()
        with session_scope() as session:
            self.assertEqual(len(session.scalars(select(Lead)).all()), 1)
        self.assertEqual(_job(self.job_id).notify_email, "ada@example.com")

    def test_a_bad_email_and_an_unknown_job_are_refused(self):
        self.assertEqual(self.notify(email="not an email")[0], 422)
        self.assertEqual(self.notify(job_id="no-such-job")[0], 404)
        self.assertEqual(self.notify(job_id="x" * 80)[0], 404)

    def test_the_list_to_send_from_has_the_finished_jobs_with_an_email(self):
        self.notify()
        self.assertEqual(jobs.pending_notifications(), [])  # not finished yet
        with FakeEngines():
            _jobs.work_until_finished(self.job_id)
        self.assertEqual([n["email"] for n in jobs.pending_notifications()], ["ada@example.com"])


class AdminCountTests(DatabaseTestCase):
    def test_the_question_set_list_has_the_number_of_new_categories_that_wait(self):
        with patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret")):
            _, _, body = call(api_main.app, "GET", "/api/admin/question-sets/categories", None, {"X-Admin-Token": "secret"})
        self.assertEqual(body["waiting_new_categories"], 0)


if __name__ == "__main__":
    unittest.main()
