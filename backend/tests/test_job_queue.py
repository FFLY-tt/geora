"""
The job queue, the worker and the polling API, with fake engines and fake providers. No paid call is made.
Needs the test database (see CLAUDE.md, Mac setup).
"""

import logging
import threading
import unittest
from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import patch

import requests
from sqlalchemy import select

from api import main as api_main
from diagnosis import pipeline, progress
from diagnosis.engines import citation_engine
from diagnosis.models import DimensionScore
from shared import providers
from shared._text_format import _INTERNAL_WORD_PATTERN, find_banned_formatting
from shared.config import Settings
from shared.db.models import DiagnosisJob, DiagnosisJobStep, DiagnosisResult
from shared.db.repositories import jobs
from shared.db.session import session_scope
from tests import _jobs
from tests._asgi import call
from tests._db import DatabaseTestCase
from worker import runner

DOMAIN = "acme.com"
BODY = {"company_name": "Acme", "domain": DOMAIN}


class SimulatedCrash(BaseException):
    """A worker that dies in the middle of a step. It is not an Exception, so nothing in the worker handles it."""


def _score(name: str, answered: int | None = None) -> DimensionScore:
    details = {"per_query_results": [{"successful_runs": answered}]} if answered is not None else {}
    return DimensionScore(dimension=name, score=50, details=details)


class FakeEngines:
    """Replaces every engine of the pipeline and counts the calls. `hooks` may change what one engine does."""

    def __init__(self, answered: int | None = 15):
        self.answered = answered
        self.calls: dict[str, int] = {}
        self.hooks: dict[str, callable] = {}
        self._patches = []

    def _count(self, name: str) -> None:
        self.calls[name] = self.calls.get(name, 0) + 1
        if name in self.hooks:
            self.hooks[name]()

    def _engine(self, name: str, dimension: str):
        def run(*args, **kwargs):
            self._count(name)
            return _score(dimension, self.answered if name == "answers" else None)
        return run

    def _layers(self, *args, **kwargs):
        self._count("cited_pages")
        return None

    def __enter__(self):
        self._patches = [
            patch.object(pipeline, "check_citation_visibility", self._engine("answers", "citation_visibility")),
            patch.object(pipeline, "build_source_layers", self._layers),
            patch.object(pipeline, "check_topic_relevance", self._engine("relevance", "topic_relevance")),
            patch.dict(pipeline.OWN_SITE_CHECKS, {
                "evidence": self._engine("evidence", "evidence_density"),
                "recency": self._engine("recency", "content_recency"),
                "technical": self._engine("technical", "technical_readability"),
            }),
            patch.object(runner, "RETRY_DELAY", timedelta(0)),
        ]
        for item in self._patches:
            item.start()
        return self

    def __exit__(self, *exc_info):
        for item in reversed(self._patches):
            item.stop()


def _job(job_id: str) -> DiagnosisJob:
    with session_scope() as session:
        return session.get(DiagnosisJob, job_id)


class TwoRequestsAtOnceTests(DatabaseTestCase):
    def test_eight_identical_requests_at_the_same_time_make_one_job(self):
        barrier = threading.Barrier(8)
        found = []

        def ask():
            barrier.wait()
            found.append(jobs.enqueue("same-key", "Acme", DOMAIN, []))

        threads = [threading.Thread(target=ask) for _ in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len({job.id for job, _ in found}), 1)
        self.assertEqual(sum(1 for _, created in found if created), 1)
        with session_scope() as session:
            self.assertEqual(len(session.scalars(select(DiagnosisJob)).all()), 1)

    def test_two_identical_requests_make_one_set_of_calls(self):
        with FakeEngines() as fake:
            first_status, first = _jobs.start(BODY)
            second_status, second = _jobs.start({**BODY, "company_name": "  acme "})
            self.assertEqual((first_status, second_status), (202, 202))
            self.assertEqual(first["id"], second["id"])
            _jobs.work_until_finished(first["id"])
            self.assertEqual(fake.calls, {"answers": 1, "cited_pages": 1, "evidence": 1, "recency": 1, "technical": 1, "relevance": 1})

    def test_a_different_company_gets_its_own_job(self):
        _, first = _jobs.start(BODY)
        _, other = _jobs.start({"company_name": "Other", "domain": "other.com"})
        self.assertNotEqual(first["id"], other["id"])

    def test_a_new_request_after_the_job_is_done_is_answered_from_the_stored_result(self):
        with FakeEngines() as fake:
            done = _jobs.diagnose(BODY)
            status, again = _jobs.start(BODY)
        self.assertEqual((status, again["status"], again["progress_percent"]), (200, "done", 100))
        self.assertEqual(again["id"], done["id"])
        self.assertEqual(fake.calls["answers"], 1)
        self.assertIsNone(again["result"]["previous_scores"])


class RestartTests(DatabaseTestCase):
    def test_a_worker_killed_in_the_middle_is_replaced_and_finished_steps_are_not_repeated(self):
        with FakeEngines() as fake:
            def die():
                raise SimulatedCrash()

            fake.hooks["recency"] = die
            _, started = _jobs.start(BODY)
            with self.assertRaises(SimulatedCrash):
                runner.run_once("worker-a", _jobs.NO_STOP, heartbeat_seconds=60)
            self.assertEqual(_job(started["id"]).status, "running")

            del fake.hooks["recency"]
            _jobs.force_stale(started["id"])
            body = _jobs.work_until_finished(started["id"], worker_id="worker-b")

        self.assertEqual(body["status"], "done")
        self.assertEqual(fake.calls["answers"], 1)
        self.assertEqual(fake.calls["cited_pages"], 1)
        self.assertEqual(fake.calls["recency"], 2)
        self.assertEqual(_job(started["id"]).attempts, 1)

    def test_a_stored_step_is_kept_when_the_same_step_is_saved_twice(self):
        jobs.enqueue("k", "Acme", DOMAIN, [])
        job = jobs.claim_next("w")
        jobs.save_step(job.id, "answers", {"first": True})
        jobs.save_step(job.id, "answers", {"second": True})
        self.assertEqual(jobs.load_steps(job.id), {"answers": {"first": True}})

    def test_stopping_the_worker_finishes_the_step_and_puts_the_job_back(self):
        stop = threading.Event()
        with FakeEngines() as fake:
            fake.hooks["answers"] = stop.set  # SIGTERM arrives while the first step runs
            _, started = _jobs.start(BODY)
            outcome = runner.run_once("worker-a", stop, heartbeat_seconds=60)
            self.assertEqual(outcome, "released")
            job = _job(started["id"])
            self.assertEqual((job.status, job.attempts, job.locked_by), ("queued", 0, None))
            self.assertIn("answers", jobs.load_steps(started["id"]))

            del fake.hooks["answers"]
            body = _jobs.work_until_finished(started["id"])
        self.assertEqual(body["status"], "done")
        self.assertEqual(fake.calls["answers"], 1)

    def test_an_old_worker_cannot_change_a_job_it_lost(self):
        _jobs.start(BODY)
        job = jobs.claim_next("worker-a")
        _jobs.force_stale(job.id)
        jobs.requeue_stale(runner.STALE_AFTER, runner.MAX_ATTEMPTS, "x")
        with self.assertRaises(jobs.LostJob):
            jobs.set_progress(job.id, "worker-a", "answers", "x", 10)
        with self.assertRaises(jobs.LostJob):
            jobs.finish(job.id, "worker-a")

    def test_a_job_with_no_heartbeat_three_times_ends_failed(self):
        _, started = _jobs.start(BODY)
        for _ in range(3):
            self.assertIsNotNone(jobs.claim_next("w"))
            _jobs.force_stale(started["id"])
            jobs.requeue_stale(runner.STALE_AFTER, runner.MAX_ATTEMPTS, pipeline.REASON_TOO_MANY_TRIES)
        job = _job(started["id"])
        self.assertEqual((job.status, job.attempts, job.error_reason), ("failed", 3, pipeline.REASON_TOO_MANY_TRIES))

    def test_two_workers_never_take_the_same_job(self):
        for index in range(6):
            jobs.enqueue(f"key-{index}", f"Co{index}", f"co{index}.com", [])
        taken, lock = [], threading.Lock()

        def take(name):
            while (job := jobs.claim_next(name)) is not None:
                with lock:
                    taken.append(job.id)

        threads = [threading.Thread(target=take, args=(f"w{i}",)) for i in range(4)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(taken), 6)
        self.assertEqual(len(set(taken)), 6)


class FailureTests(DatabaseTestCase):
    def test_a_job_that_fails_three_times_ends_failed_with_a_plain_reason(self):
        with FakeEngines() as fake:
            def boom():
                raise RuntimeError("the network is down")

            fake.hooks["technical"] = boom
            _, started = _jobs.start(BODY)
            outcomes = [runner.run_once("w", _jobs.NO_STOP, heartbeat_seconds=60) for _ in range(3)]
        self.assertEqual(outcomes, ["retry", "retry", "failed"])
        _, body = _jobs.read(started["id"])
        self.assertEqual(body["status"], "failed")
        self.assertEqual(body["error"], pipeline.REASON_TOO_MANY_TRIES)
        self.assertNotIn("network", body["error"])
        self.assertEqual(_job(started["id"]).attempts, 3)
        # The paid answers were made once. The two retries used the stored output.
        self.assertEqual(fake.calls["answers"], 1)

    def test_a_retry_that_works_finishes_the_job(self):
        with FakeEngines() as fake:
            state = {"left": 1}

            def flaky():
                if state["left"]:
                    state["left"] -= 1
                    raise RuntimeError("once")

            fake.hooks["relevance"] = flaky
            _, started = _jobs.start(BODY)
            body = _jobs.work_until_finished(started["id"])
        self.assertEqual(body["status"], "done")
        self.assertEqual(fake.calls["answers"], 1)

    def test_too_few_answers_fails_the_job_and_stops_the_spending(self):
        with FakeEngines(answered=9) as fake:
            _, started = _jobs.start(BODY)
            outcome = runner.run_once("w", _jobs.NO_STOP, heartbeat_seconds=60)
        self.assertEqual(outcome, "failed")
        _, body = _jobs.read(started["id"])
        self.assertEqual((body["status"], body["error"], body["result"]), ("failed", pipeline.REASON_NOT_ENOUGH_ANSWERS, None))
        self.assertEqual(fake.calls, {"answers": 1})  # no page reading, no website checks, no judgments
        self.assertEqual(_job(started["id"]).attempts, 0)  # not retried
        with session_scope() as session:
            self.assertEqual(session.scalars(select(DiagnosisResult)).all(), [])  # nothing cached or shown
            self.assertEqual(session.scalars(select(DiagnosisJobStep)).all(), [])
        # A new request is not answered from a stored result: it starts a new job.
        status, again = _jobs.start(BODY)
        self.assertEqual((status, again["status"]), (202, "queued"))

    def test_the_lowest_number_of_answers_is_a_setting(self):
        for minimum, answered, expected in ((10, 10, "done"), (10, 9, "failed"), (3, 3, "done"), (0, 0, "done")):
            with self.subTest(minimum=minimum, answered=answered), \
                 patch.object(pipeline, "settings", SimpleNamespace(min_successful_answers=minimum, answer_engine="perplexity")), \
                 FakeEngines(answered=answered):
                name = f"c{minimum}-{answered}"
                _, started = _jobs.start({"company_name": name, "domain": f"{name}.com"})
                runner.run_once("w", _jobs.NO_STOP, heartbeat_seconds=60)
                self.assertEqual(_job(started["id"]).status if expected == "failed" else _jobs.work_until_finished(started["id"])["status"], expected)

    def test_no_questions_at_all_fails_the_job(self):
        with FakeEngines(answered=None):
            _, started = _jobs.start(BODY)
            runner.run_once("w", _jobs.NO_STOP, heartbeat_seconds=60)
        _, body = _jobs.read(started["id"])
        self.assertEqual((body["status"], body["error"]), ("failed", pipeline.REASON_NO_QUESTIONS))


class AuthFailureTests(DatabaseTestCase):
    def _refuse(self, status: int):
        response = requests.Response()
        response.status_code = status
        response._content = b'{"error": "no"}'
        return response

    def test_a_refused_key_raises_at_once_names_the_provider_and_hides_the_key(self):
        with patch.object(providers.core, "settings", Settings(perplexity_api_key="sk-secret-key", deepseek_api_key="sk-other")), \
             patch.object(providers.core.outbound_http, "post", return_value=self._refuse(401)) as post, \
             self.assertLogs("shared.providers.core", level=logging.ERROR) as logs:
            providers.core.outbound_http.set_run_id("run-1")
            with self.assertRaises(providers.ProviderAuthError) as caught:
                providers.perplexity_chat({"model": "sonar"}, purpose="answer")
        self.assertEqual((caught.exception.provider, caught.exception.status_code), ("perplexity", 401))
        self.assertEqual(post.call_count, 1)  # not tried again
        text = "\n".join(logs.output) + str(caught.exception)
        self.assertIn("perplexity", text)
        self.assertNotIn("sk-secret-key", text)

    def test_403_counts_the_same_way(self):
        with patch.object(providers.core, "settings", Settings(perplexity_api_key="k", deepseek_api_key="d")), \
             patch.object(providers.core.outbound_http, "post", return_value=self._refuse(403)):
            with self.assertRaises(providers.ProviderAuthError):
                providers.deepseek_chat({"model": "m"}, purpose="judgment")

    def test_other_errors_are_still_returned_as_a_response(self):
        with patch.object(providers.core, "settings", Settings(perplexity_api_key="k", deepseek_api_key="d")), \
             patch.object(providers.core.outbound_http, "post", return_value=self._refuse(500)):
            self.assertEqual(providers.deepseek_chat({"model": "m"}, purpose="judgment").status_code, 500)

    def test_a_refused_key_in_the_answers_step_fails_at_once_with_no_retry(self):
        with FakeEngines() as fake:
            def refused():
                raise providers.ProviderAuthError("perplexity", 401)

            fake.hooks["answers"] = refused
            _, started = _jobs.start(BODY)
            outcome = runner.run_once("w", _jobs.NO_STOP, heartbeat_seconds=60)
        self.assertEqual(outcome, "failed")
        job = _job(started["id"])
        self.assertEqual((job.status, job.attempts, job.error_reason), ("failed", 0, pipeline.REASON_SERVICE_REFUSED))
        self.assertEqual(fake.calls, {"answers": 1})
        self.assertNotIn("perplexity", job.error_reason.lower())

    def test_a_refusal_that_an_engine_swallowed_still_stops_the_job_after_the_step(self):
        with FakeEngines() as fake:
            def swallowed():
                try:
                    with patch.object(providers.core, "settings", Settings(perplexity_api_key="k", deepseek_api_key="d")), \
                         patch.object(providers.core.outbound_http, "post", return_value=self._refuse(401)):
                        providers.deepseek_chat({"model": "m"}, purpose="judgment")
                except Exception:
                    pass  # an engine that hides every error

            fake.hooks["cited_pages"] = swallowed
            _, started = _jobs.start(BODY)
            runner.run_once("w", _jobs.NO_STOP, heartbeat_seconds=60)
        job = _job(started["id"])
        self.assertEqual((job.status, job.attempts), ("failed", 0))
        self.assertNotIn("evidence", fake.calls)


class PollingApiTests(DatabaseTestCase):
    def test_a_started_job_can_be_read_by_its_id_before_and_after_a_reload(self):
        with FakeEngines():
            status, started = _jobs.start(BODY)
            self.assertEqual(status, 202)
            _, waiting = _jobs.read(started["id"])
            self.assertEqual((waiting["status"], waiting["progress_percent"], waiting["result"]), ("queued", 0, None))
            body = _jobs.work_until_finished(started["id"])
            _, reloaded = _jobs.read(started["id"])  # a page reload asks again with the id from its address
        self.assertEqual(body["status"], "done")
        self.assertEqual(reloaded, body)
        self.assertEqual(reloaded["progress_percent"], 100)
        self.assertEqual(reloaded["result"]["domain"], DOMAIN)
        self.assertEqual(len(reloaded["result"]["dimensions"]), 5)

    def test_an_unknown_id_gets_a_plain_404(self):
        status, body = _jobs.read("no-such-id")
        self.assertEqual(status, 404)
        self.assertEqual(body["detail"], "We could not find this check. Please start a new one.")
        self.assertEqual(_jobs.read("x" * 200)[0], 404)

    def test_bad_input_is_a_422_and_adds_no_job(self):
        status, _ = _jobs.start({"company_name": "Acme", "domain": "localhost"})
        self.assertEqual(status, 422)
        with session_scope() as session:
            self.assertEqual(session.scalars(select(DiagnosisJob)).all(), [])

    def test_the_old_synchronous_route_is_gone(self):
        status, _, _ = call(api_main.app, "POST", "/api/diagnose", BODY)
        self.assertIn(status, (404, 405))

    def test_every_progress_text_the_customer_can_see_follows_the_text_rules(self):
        texts = [*progress.STEP_TEXT.values(), "Waiting for a free spot", "Your results are ready",
                 pipeline.REASON_NOT_ENOUGH_ANSWERS, pipeline.REASON_NO_QUESTIONS, pipeline.REASON_SERVICE_REFUSED,
                 pipeline.REASON_TOO_MANY_TRIES]
        for text in texts:
            with self.subTest(text=text):
                self.assertEqual(find_banned_formatting(text), [])
                self.assertIsNone(_INTERNAL_WORD_PATTERN.search(text))
                self.assertNotRegex(text, r"[()\[\]{}|/]|\s-\s")


class QueueHealthTests(DatabaseTestCase):
    def test_it_reports_the_queue_and_how_long_the_oldest_job_waited(self):
        status, _, body = call(api_main.app, "GET", "/api/health/queue")
        self.assertEqual((status, body), (200, {"status": "ok", "queued": 0, "running": 0, "oldest_queued_seconds": None}))
        jobs.enqueue("a", "A", "a.com", [])
        jobs.enqueue("b", "B", "b.com", [])
        jobs.claim_next("w")
        _, _, body = call(api_main.app, "GET", "/api/health/queue")
        self.assertEqual((body["queued"], body["running"]), (1, 1))
        self.assertGreaterEqual(body["oldest_queued_seconds"], 0)

    def test_the_database_being_down_is_a_plain_503(self):
        from shared.db import session as db_session

        db_session.set_database_url("postgresql+psycopg://u:p@127.0.0.1:1/geora_test")
        status, _, body = call(api_main.app, "GET", "/api/health/queue")
        self.assertEqual(status, 503)
        self.assertIn("detail", body)


class ProgressTests(DatabaseTestCase):
    def test_the_percent_follows_the_weights_at_every_step_boundary(self):
        self.assertEqual(progress.percent("answers", 0, 15), 0)
        self.assertEqual(progress.percent("answers", 15, 15), 78)
        self.assertEqual(progress.percent("cited_pages", 0, 20), 78)
        self.assertEqual(progress.percent("cited_pages", 20, 20), 86)
        self.assertEqual(progress.percent("own_site", 0, 4), 86)
        self.assertEqual(progress.percent("own_site", 4, 4), 99)
        self.assertLess(progress.percent("answers", 5, 15), progress.percent("answers", 6, 15))

    def test_the_percent_stays_inside_its_step_for_odd_input(self):
        self.assertEqual(progress.percent("answers", 99, 15), 78)
        self.assertEqual(progress.percent("answers", -3, 15), 0)
        self.assertEqual(progress.percent("cited_pages", 0, 0), 78)  # nothing to read: the step stays at its own start

    def test_a_running_job_never_shows_100_and_the_number_never_goes_down(self):
        jobs.enqueue("k", "Acme", DOMAIN, [])
        job = jobs.claim_next("w")
        jobs.set_progress(job.id, "w", "answers", "x", 10)
        jobs.set_progress(job.id, "w", "answers", "x", 40)
        jobs.set_progress(job.id, "w", "answers", "x", 30)
        self.assertEqual(_job(job.id).progress_percent, 40)
        jobs.set_progress(job.id, "w", "answers", "x", 150)
        self.assertEqual(_job(job.id).progress_percent, 99)
        jobs.set_progress(job.id, "w", "answers", "x", 20)
        self.assertEqual(_job(job.id).progress_percent, 99)
        jobs.finish(job.id, "w")
        self.assertEqual(_job(job.id).progress_percent, 100)

    def test_the_whole_run_only_goes_up_and_ends_at_100(self):
        seen = []
        real = jobs.set_progress

        def record(job_id, worker_id, step, text, percent):
            real(job_id, worker_id, step, text, percent)
            seen.append(_job(job_id).progress_percent)

        with FakeEngines(), patch.object(jobs, "set_progress", record):
            body = _jobs.diagnose(BODY)
        self.assertEqual(seen, sorted(seen))
        self.assertLess(max(seen), 100)
        self.assertEqual(body["progress_percent"], 100)

    def test_the_answers_step_reports_each_answer_as_it_comes_back(self):
        def one(query, domain, company, category, common):
            return {"status": "ok"}

        seen = []
        queries = [f"q{i}" for i in range(15)]  # 15 questions, one answer each
        with patch.object(citation_engine, "_execute_single_run", one), progress.reporting(lambda d, t: seen.append((d, t))):
            citation_engine._run_queries_multiple_times(queries, DOMAIN, "Acme", "cat", False)
        self.assertEqual(seen, [(i, 15) for i in range(1, 16)])

    def test_a_result_from_storage_is_at_100_at_once(self):
        with FakeEngines():
            _jobs.diagnose(BODY)
            _, started = _jobs.start(BODY)
        self.assertEqual(started["progress_percent"], progress.CACHE_HIT_PERCENT)


if __name__ == "__main__":
    unittest.main()
