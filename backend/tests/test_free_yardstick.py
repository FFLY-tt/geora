"""
The free diagnosis as a fixed yardstick (docs/08_value_and_measurement.md, section 3.6): a result is kept for 7 days, and the
result carries a normal range worked out by a bootstrap by question. No paid call is made.
"""

import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from diagnosis import normal_range, result_cache
from diagnosis.provenance import build_provenance
from shared.config import Settings, _load_settings as load_settings
from shared.db.repositories import jobs, results
from tests import _jobs
from tests._db import DatabaseTestCase
from tests.test_job_queue import FakeEngines

DOMAIN = "acme.com"
BODY = {"company_name": "Acme", "domain": DOMAIN}


def _questions(hits: int, count: int = 15, runs: int = 1) -> list[dict]:
    """`count` questions with `runs` answers each; the first `hits` questions are mentioned in every answer."""
    return [{"runs": [{"status": "ok", "is_hit": i < hits} for _ in range(runs)]} for i in range(count)]


def _entry(hits: int = 5) -> dict:
    questions = _questions(hits)
    details = {"status": "ok", "mentions": hits, "total": 15, "ci_low": 0.1, "ci_high": 0.6, "per_query_results": questions}
    return {"company_name": "Acme", "domain": DOMAIN, "dimensions": [{"dimension": "citation_visibility", "score": 30, "details": details}]}


OLD_RUN = "6f1c2b7e-1a2b-4c3d-8e4f-5a6b7c8d9e0f"  # a diagnosis id is a random uuid4


class NormalRangeTests(unittest.TestCase):
    def test_the_same_answers_always_give_the_same_range(self):
        first = normal_range.compute(_questions(5))
        for _ in range(3):
            self.assertEqual(normal_range.compute(_questions(5)), first)
        self.assertEqual(first, {"low": 3, "high": 8, "total": 15})

    def test_nothing_mentioned_and_everything_mentioned_still_have_a_range(self):
        # The old method gave "0 to 0" here, which says "sure". The Wilson interval does not.
        self.assertEqual(normal_range.compute(_questions(0)), {"low": 0, "high": 2, "total": 15})
        self.assertEqual(normal_range.compute(_questions(15)), {"low": 13, "high": 15, "total": 15})

    def test_the_range_is_whole_counts_around_the_count(self):
        for hits in range(16):
            found = normal_range.compute(_questions(hits))
            self.assertIsInstance(found["low"], int)
            self.assertIsInstance(found["high"], int)
            self.assertTrue(0 <= found["low"] <= hits <= found["high"] <= found["total"], (hits, found))

    def test_it_is_the_wilson_interval_at_90_percent(self):
        from diagnosis.engines._stats import wilson_interval

        low, high = wilson_interval(5, 15, 1.645)
        self.assertEqual(normal_range.compute(_questions(5)), {"low": round(low * 15), "high": round(high * 15), "total": 15})

    def test_every_answer_counts_the_same(self):
        # 3 answers for each of 15 questions: only the number of answers and the mentions matter.
        self.assertEqual(normal_range.compute(_questions(5, runs=3))["total"], 45)
        self.assertEqual(normal_range.compute(_questions(5, runs=3)), normal_range.compute(_questions(5, runs=3)))

    def test_a_failed_answer_is_not_counted(self):
        questions = _questions(5)
        questions[0]["runs"][0]["status"] = "error"
        questions[1]["runs"] = []
        self.assertEqual(normal_range.compute(questions)["total"], 13)

    def test_no_answers_give_no_range(self):
        self.assertIsNone(normal_range.compute([]))
        self.assertIsNone(normal_range.compute(None))
        self.assertIsNone(normal_range.compute([{"runs": [{"status": "error"}]}]))

    def test_a_check_without_data_gives_no_range(self):
        self.assertIsNone(normal_range.for_citation({"dimension": "citation_visibility", "score": -1, "details": {"status": "insufficient_data"}}))
        self.assertIsNone(normal_range.for_citation(None))

    def test_the_method_is_written_into_the_provenance(self):
        provenance = build_provenance([])
        self.assertEqual(provenance["normal_range_method"], normal_range.METHOD)
        self.assertEqual(normal_range.METHOD["name"], "wilson_interval")
        self.assertEqual(normal_range.METHOD["interval_percent"], 90)
        self.assertEqual(normal_range.METHOD["z"], 1.645)
        self.assertIn("calibrat", normal_range.METHOD["calibration"].lower())


class SettingTests(unittest.TestCase):
    def test_the_free_result_is_kept_for_seven_days_by_default(self):
        self.assertEqual(Settings(perplexity_api_key=None, deepseek_api_key=None).free_result_ttl_days, 7)
        self.assertEqual(result_cache.cache_ttl(), timedelta(days=7))

    def test_the_time_comes_from_the_environment(self):
        with patch.dict(os.environ, {"FREE_RESULT_TTL_DAYS": "3"}):
            self.assertEqual(load_settings().free_result_ttl_days, 3)
        with patch.dict(os.environ, {"FREE_RESULT_TTL_DAYS": "x"}), self.assertRaises(ValueError):
            load_settings()

    def test_a_time_of_zero_still_keeps_a_result_for_one_day(self):
        with patch.object(result_cache, "settings", Settings(perplexity_api_key=None, deepseek_api_key=None, free_result_ttl_days=0)):
            self.assertEqual(result_cache.cache_ttl(), timedelta(days=1))


class SevenDayTests(DatabaseTestCase):
    def store(self, age: timedelta, diagnosis_id: str = OLD_RUN, entry: dict | None = None):
        created = datetime.now(timezone.utc) - age
        return results.add_result(DOMAIN, entry or _entry(), result_cache.cache_ttl(), diagnosis_id, created_at=created)

    def test_a_new_result_is_kept_for_seven_days_and_says_when_a_fresh_check_runs(self):
        with FakeEngines():
            done = _jobs.diagnose(BODY)
        result = done["result"]
        cached = datetime.fromisoformat(result["cached_at"])
        self.assertEqual(datetime.fromisoformat(result["fresh_until"]) - cached, timedelta(days=7))

    def test_asking_again_inside_seven_days_returns_the_same_result_and_the_same_date(self):
        stored = self.store(timedelta(days=6, hours=20))
        status, again = _jobs.start(BODY)
        self.assertEqual((status, again["status"], again["id"]), (200, "done", OLD_RUN))
        self.assertEqual(again["result"]["cached_at"], stored["cached_at"])
        self.assertEqual(again["result"]["fresh_until"], stored["fresh_until"])
        # The same answers a second time: the same result and the same range.
        status, third = _jobs.start(BODY)
        self.assertEqual(third["result"], again["result"])

    def test_a_result_of_two_days_ago_is_still_returned_which_a_day_would_not_do(self):
        self.store(timedelta(days=2))
        with FakeEngines() as fake:
            status, again = _jobs.start(BODY)
        self.assertEqual((status, again["id"]), (200, OLD_RUN))
        self.assertEqual(fake.calls, {})

    def test_after_seven_days_a_new_diagnosis_runs(self):
        self.store(timedelta(days=7, minutes=1))
        status, started = _jobs.start(BODY)
        self.assertEqual(status, 202)
        self.assertNotEqual(started["id"], OLD_RUN)
        with FakeEngines() as fake:
            body = _jobs.work_until_finished(started["id"])
        self.assertEqual(body["status"], "done")
        self.assertEqual(fake.calls["answers"], 1)
        # What it scored last time is still there for the comparison.
        self.assertIsNotNone(body["result"]["previous_scores"])

    def test_the_same_diagnosis_asked_after_it_expired_can_still_be_opened_by_its_id(self):
        self.store(timedelta(days=30))
        status, body = _jobs.read(OLD_RUN)
        self.assertEqual((status, body["status"]), (200, "done"))

    def test_a_result_of_another_engine_is_not_returned(self):
        self.store(timedelta(days=1), entry={**_entry(), "answer_engine": "vertex_gemini", "answer_engine_method": "v2"})
        self.assertIsNone(result_cache.get_cached_result(DOMAIN))

    def test_the_result_has_a_normal_range_and_the_method(self):
        self.store(timedelta(hours=1))
        _, body = _jobs.read(OLD_RUN)
        self.assertEqual(body["result"]["normal_range"], {"low": 3, "high": 8, "total": 15})

    def test_a_range_stored_by_an_older_method_is_made_again_on_reading(self):
        self.store(timedelta(hours=1), entry={**_entry(0), "normal_range": {"low": 0, "high": 0, "total": 15}})
        _, body = _jobs.read(OLD_RUN)
        self.assertEqual(body["result"]["normal_range"], {"low": 0, "high": 2, "total": 15})

    def test_a_result_with_no_answers_has_no_range(self):
        dimension = {"dimension": "citation_visibility", "score": -1, "details": {"status": "insufficient_data"}}
        self.store(timedelta(hours=1), entry={"company_name": "Acme", "domain": DOMAIN, "dimensions": [dimension]})
        _, body = _jobs.read(OLD_RUN)
        self.assertIsNone(body["result"]["normal_range"])

    def test_two_requests_at_once_inside_seven_days_make_no_job(self):
        self.store(timedelta(days=3))
        first, second = _jobs.start(BODY), _jobs.start(BODY)
        self.assertEqual((first[0], second[0]), (200, 200))
        self.assertEqual(jobs.queue_stats()["queued"], 0)


class QuestionSetVersionTests(DatabaseTestCase):
    """A stored result is returned only for the question set version it was made with."""

    QUESTIONS = [f"Which tool number {i} helps teams in zone{i}?" for i in range(15)]

    def setUp(self):
        super().setUp()
        from shared.db.repositories import categories
        from shared.db.repositories import question_sets as sets

        self.sets = sets
        self.category = sets.create_category("Scripts", "Tools for scripts.", {"questions": self.QUESTIONS, "status": "frozen"})
        categories.add_assignment(DOMAIN, {"category_id": self.category, "company_name": "Acme"})

    def store(self, version: int | None = 1, category: str | None = None):
        entry = _entry()
        if version is not None:
            entry["provenance"] = {"question_set": {"category_id": category or self.category, "version": version}}
        return results.add_result(DOMAIN, entry, result_cache.cache_ttl(), OLD_RUN, created_at=datetime.now(timezone.utc))

    def test_a_result_of_the_current_set_is_returned(self):
        self.store(1)
        self.assertEqual(_jobs.start(BODY)[1]["id"], OLD_RUN)

    def test_a_result_of_an_older_set_is_not_returned_and_a_new_diagnosis_runs(self):
        self.store(1)
        self.sets.add_version(self.category, {"questions": [q + " Now?" for q in self.QUESTIONS], "status": "frozen"})
        self.assertIsNone(result_cache.get_cached_result(DOMAIN))
        status, started = _jobs.start(BODY)
        self.assertEqual(status, 202)
        self.assertNotEqual(started["id"], OLD_RUN)

    def test_the_old_result_can_still_be_opened_by_its_id(self):
        self.store(1)
        self.sets.add_version(self.category, {"questions": [q + " Now?" for q in self.QUESTIONS], "status": "frozen"})
        self.assertEqual(_jobs.read(OLD_RUN)[0], 200)

    def test_a_result_of_another_category_is_not_returned(self):
        self.store(1, category="some-other-category")
        self.assertIsNone(result_cache.get_cached_result(DOMAIN))

    def test_a_result_with_no_recorded_set_is_returned_as_before(self):
        self.store(None)
        self.assertIsNotNone(result_cache.get_cached_result(DOMAIN))


if __name__ == "__main__":
    unittest.main()
