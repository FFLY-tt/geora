"""
The brand check: the queue, the three questions, the claims against the fact library, the tone, the failures, the routes, and the proof that
none of it reaches paid tracking. Every call to an engine or a model is replaced. Nothing leaves the machine.
"""

import json
import re
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import requests
from decimal import Decimal
from sqlalchemy import func, select

from agent import fact_check
from api import main as api_main
from diagnosis import brand_check
from shared import outbound_http, providers
from shared.config import Settings, settings
from shared.db.models import ApiCallLog, BrandCheck, TrackingAnswer, TrackingRound, TrackingSet, Workspace
from shared.db.repositories import api_calls, brand_checks, facts
from shared.db.session import session_scope
from tests._asgi import call
from tests._db import DatabaseTestCase
from worker import brand_check_runner as runner

ANSWERS = {
    "What is Feroot Security and who is it for?": "Feroot Security is a client side security platform. It is for retailers and banks. It was founded in 2019.",
    "What are the pros and cons of Feroot Security?": "Feroot Security has strong script control. It is hard to set up for small teams.",
    "How much does Feroot Security cost and what plans does it have?": "Feroot Security has a free plan and paid plans from 99 dollars a month.",
}
CLAIMS = {
    "founded in 2019": ("Feroot Security was founded in 2019", "not_found"),
    "free plan": ("Feroot Security has a free plan", "conflicts"),
    "strong script control": ("Feroot Security has strong script control", "supported"),
}


def raw(question):
    return {"choices": [{"message": {"content": ANSWERS[question]}}], "citations": ["https://feroot.com/pricing", "https://example.com/review"], "model_version": "gemini-test"}


def fake_model(system, user):
    """Stands in for the DeepSeek call of the fact check."""
    if system == fact_check._EXTRACT_PROMPT:
        found = [{"claim": claim, "kind": "other", "quote": quote} for quote, (claim, _) in CLAIMS.items() if quote in user]
        return {"claims": found}
    verdicts = []
    for line in user.split("CLAIMS:\n")[1].splitlines():
        number, claim = line.split(". ", 1)
        kind = next(v for c, v in CLAIMS.values() if c == claim)
        verdicts.append({"id": int(number), "verdict": kind, "fact_field": None if kind == "not_found" else "pricing" if kind == "conflicts" else "what_it_does", "reason": "A fact says this."})
    return {"verdicts": verdicts}


class Reply:
    def __init__(self, content):
        self._content = content

    def raise_for_status(self):
        pass

    def json(self):
        return {"choices": [{"message": {"content": self._content}}]}


def tone_reply(tone="neutral", reason="The answers give facts and some limits."):
    return Reply(json.dumps({"tone": tone, "reason": reason}))


class Case(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        with session_scope() as session:
            workspace = Workspace(name="Feroot Security", domain="feroot.com")
            session.add(workspace)
            session.flush()
            self.workspace_id = workspace.id
        facts.put_fact(self.workspace_id, "pricing", "Paid plans only, from 99 dollars a month", "https://feroot.com", "founder")
        facts.put_fact(self.workspace_id, "what_it_does", "Script control for client side security", "https://feroot.com", "founder")
        for patcher in (patch.object(fact_check, "_ask", side_effect=fake_model), patch.object(brand_check.providers, "deepseek_chat", return_value=tone_reply())):
            patcher.start()
            self.addCleanup(patcher.stop)

    def claimed(self):
        brand_checks.enqueue(self.workspace_id, "anna")
        return brand_checks.claim_next("w1")

    def process(self, ask=raw, stop=None):
        check = self.claimed()
        return check, runner.process(check, "w1", stop or threading.Event(), 60, ask=ask)


class QueueTests(Case):
    def test_a_double_click_makes_one_check(self):
        first, created = brand_checks.enqueue(self.workspace_id, "anna")
        again, created_again = brand_checks.enqueue(self.workspace_id, "ben")
        self.assertEqual((created, created_again, first.id), (True, False, again.id))

    def test_many_checks_in_a_row_keep_working_after_the_driver_prepares_the_statement(self):
        for number in range(12):
            with session_scope() as session:
                workspace = Workspace(name=f"Customer {number}", domain=f"customer{number}.com")
                session.add(workspace)
                session.flush()
                workspace_id = workspace.id
            self.assertTrue(brand_checks.enqueue(workspace_id, "anna")[1])

    def test_two_requests_at_once_make_one_check(self):
        made = []
        threads = [threading.Thread(target=lambda: made.append(brand_checks.enqueue(self.workspace_id, "x")[1])) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(made.count(True), 1)

    def test_a_workspace_can_start_only_so_many_checks_a_day(self):
        for _ in range(brand_checks.MAX_PER_DAY):
            check = self.claimed()
            brand_checks.fail(check.id, "w1", "stopped")
        with self.assertRaises(brand_checks.DailyLimit):
            brand_checks.enqueue(self.workspace_id, "anna")
        # Tomorrow it works again.
        tomorrow = datetime.now(timezone.utc) + timedelta(days=1)
        self.assertTrue(brand_checks.enqueue(self.workspace_id, "anna", now=tomorrow)[1])

    def test_only_one_worker_takes_a_check_and_a_lost_check_changes_nothing(self):
        brand_checks.enqueue(self.workspace_id, "anna")
        self.assertIsNotNone(brand_checks.claim_next("w1"))
        self.assertIsNone(brand_checks.claim_next("w2"))
        with self.assertRaises(brand_checks.LostJob):
            brand_checks.fail(brand_checks.list_for_workspace(self.workspace_id)[0].id, "w2", "no")

    def test_a_check_whose_worker_died_goes_back_and_then_fails_at_the_limit(self):
        check = self.claimed()
        later = datetime.now(timezone.utc) + timedelta(hours=1)
        self.assertEqual(brand_checks.requeue_stale(timedelta(minutes=5), 2, "gone", now=later), [check.id])
        self.assertEqual(brand_checks.get(check.id).status, "queued")
        brand_checks.claim_next("w2", now=later + timedelta(seconds=1))
        brand_checks.requeue_stale(timedelta(minutes=5), 2, "gone", now=later + timedelta(hours=1))
        self.assertEqual((brand_checks.get(check.id).status, brand_checks.get(check.id).error_reason), ("failed", "gone"))


class RunTests(Case):
    def test_three_questions_name_the_customer_and_are_asked_once_each(self):
        asked = []

        def ask(question):
            asked.append(question)
            return raw(question)

        check, outcome = self.process(ask=ask)
        self.assertEqual(outcome, "done")
        self.assertEqual(asked, [t.format(brand="Feroot Security") for t in brand_check.QUESTIONS])
        self.assertEqual(asked[0], "What is Feroot Security and who is it for?")

    def test_claims_are_compared_with_the_fact_library_and_each_gets_one_of_three_names(self):
        check, _ = self.process()
        stored = brand_checks.get(check.id)
        verdicts = {c["claim"]: c["verdict"] for a in stored.answers for c in a["claims"]}
        self.assertEqual(verdicts["Feroot Security has strong script control"], "consistent")
        self.assertEqual(verdicts["Feroot Security has a free plan"], "contradicts")
        self.assertEqual(verdicts["Feroot Security was founded in 2019"], "not_in_library")
        self.assertEqual(len(stored.answers), 3)
        self.assertEqual(stored.answers[0]["citations"], ["https://feroot.com/pricing", "https://example.com/review"])
        self.assertEqual((stored.status, stored.tone, stored.engine), ("done", "neutral", settings.answer_engine))

    def test_a_claim_whose_quote_is_not_in_the_answer_is_dropped(self):
        def inventing(system, user):
            if system == fact_check._EXTRACT_PROMPT:
                return {"claims": [{"claim": "It won an award", "kind": "other", "quote": "won an award in 2020"}]}
            return {"verdicts": []}

        with patch.object(fact_check, "_ask", side_effect=inventing):
            check, _ = self.process()
        self.assertEqual([a["claims"] for a in brand_checks.get(check.id).answers], [[], [], []])

    def test_the_tone_is_one_of_three_and_a_bad_tone_is_an_error_and_not_neutral(self):
        with patch.object(brand_check.providers, "deepseek_chat", return_value=tone_reply("positive", "A good choice.")):
            check, _ = self.process()
        self.assertEqual((brand_checks.get(check.id).tone, brand_checks.get(check.id).tone_reason), ("positive", "A good choice."))
        with patch.object(brand_check.providers, "deepseek_chat", return_value=tone_reply("great")):
            check, outcome = self.process()
        self.assertEqual(outcome, "retry")
        self.assertIsNone(brand_checks.get(check.id).tone)

    def test_the_cost_is_read_from_the_call_records_of_the_check(self):
        def ask(question):
            # What the provider layer writes for every call: a row under the run id, which is the id of the check.
            api_calls.add_call(provider="vertex_gemini", status="ok", purpose="answer", diagnosis_id=outbound_http.get_run_id(), workspace_id=self.workspace_id, cost_usd=Decimal("0.01"))
            return raw(question)

        check, _ = self.process(ask=ask)
        stored = brand_checks.get(check.id)
        self.assertEqual((stored.cost_usd, stored.calls), (Decimal("0.03"), 3))

    def test_a_retry_cannot_double_the_calls_of_one_check(self):
        def ask(question):
            for _ in range(brand_check.MAX_CALLS):
                api_calls.add_call(provider="vertex_gemini", status="ok", diagnosis_id=outbound_http.get_run_id(), workspace_id=self.workspace_id)
            return raw(question)

        asked = []
        check, outcome = self.process(ask=lambda q: (asked.append(q), ask(q))[1])
        self.assertEqual((outcome, len(asked)), ("failed", 1))
        self.assertEqual(brand_checks.get(check.id).error_reason, brand_check.REASON_TOO_MANY_CALLS)

    def test_a_brand_check_leaves_the_tracking_view_as_it_was(self):
        from diagnosis import tracking_trend

        before = tracking_trend.view(self.workspace_id)
        self.process()
        self.assertEqual(tracking_trend.view(self.workspace_id), before)

    def test_an_empty_answer_fails_at_once_and_a_refused_key_too(self):
        check, outcome = self.process(ask=lambda q: {"choices": [{"message": {"content": "  "}}]})
        self.assertEqual((outcome, brand_checks.get(check.id).status), ("failed", "failed"))
        self.assertEqual(brand_checks.get(check.id).error_reason, "The engine gave an empty answer. Please try again later.")

        def refused(question):
            raise providers.ProviderAuthError("gemini", 403)

        check, outcome = self.process(ask=refused)
        self.assertEqual((outcome, brand_checks.get(check.id).error_reason), ("failed", runner.REASON_PROVIDER))

    def test_a_service_that_is_down_is_tried_once_more_and_then_fails(self):
        def down(question):
            raise requests.ConnectionError("down")

        check, outcome = self.process(ask=down)
        self.assertEqual(outcome, "retry")
        again = brand_checks.claim_next("w1", now=datetime.now(timezone.utc) + timedelta(minutes=5))
        self.assertEqual(runner.process(again, "w1", threading.Event(), 60, ask=down), "failed")
        self.assertEqual(brand_checks.get(check.id).error_reason, runner.REASON_TOO_MANY_TRIES)

    def test_a_stopping_worker_puts_the_check_back_without_counting_the_try(self):
        stop = threading.Event()
        stop.set()
        check, outcome = self.process(stop=stop)
        self.assertEqual(outcome, "released")
        stored = brand_checks.get(check.id)
        self.assertEqual((stored.status, stored.attempts), ("queued", 0))

    def test_the_runner_is_part_of_the_worker_loop(self):
        from worker import runner as loop

        brand_checks.enqueue(self.workspace_id, "anna")
        with patch.object(brand_check.engine, "_call_answer_engine", side_effect=raw):
            self.assertEqual(loop.run_once("w1", threading.Event()), "done")


class NotTrackingTests(Case):
    def test_a_brand_check_adds_nothing_to_tracking(self):
        self.process()
        with session_scope() as session:
            self.assertEqual([session.scalar(select(func.count()).select_from(table)) for table in (TrackingAnswer, TrackingRound, TrackingSet)], [0, 0, 0])
            self.assertEqual(session.scalar(select(func.count()).select_from(BrandCheck)), 1)

    def test_no_tracking_code_reads_the_checks_and_the_check_does_not_use_tracking(self):
        root = Path(__file__).resolve().parent.parent
        for path in list((root / "diagnosis").glob("tracking_*.py")) + [root / "worker" / "tracking_runner.py", root / "shared/db/repositories/tracking.py"]:
            text = path.read_text()
            self.assertNotRegex(text, r"brand_check|BrandCheck", path.name)
        for path in (root / "diagnosis/brand_check.py", root / "shared/db/repositories/brand_checks.py", root / "worker/brand_check_runner.py"):
            text = path.read_text()
            self.assertNotRegex(text, r"tracking_(rounds|stats|trend|questions|schedule)|Tracking(Answer|Round|Set|Baseline)|is_hit", path.name)


class RouteTests(Case):
    def setUp(self):
        super().setUp()
        patcher = patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def api(self, method, path, body=None, token="secret", workspace=None):
        return call(api_main.app, method, f"/api/admin/workspaces/{workspace or self.workspace_id}/tracking{path}", body, {"X-Admin-Token": token} if token else None)

    def test_the_routes_are_closed_without_the_token(self):
        for method, path in (("GET", "/brand-checks"), ("POST", "/brand-check")):
            self.assertEqual(self.api(method, path, {}, token=None)[0], 401)
            self.assertEqual(self.api(method, path, {}, token="wrong")[0], 401)

    def test_start_twice_list_and_see_the_result(self):
        status, _, first = self.api("POST", "/brand-check", {"actor": "anna"})
        self.assertEqual((status, first["created"], first["check"]["status"]), (202, True, "queued"))
        again = self.api("POST", "/brand-check", {"actor": "ben"})[2]
        self.assertEqual((again["created"], again["check"]["id"]), (False, first["check"]["id"]))
        check = brand_checks.claim_next("w1")
        runner.process(check, "w1", threading.Event(), 60, ask=raw)
        status, _, shown = self.api("GET", "/brand-checks")
        self.assertEqual((status, len(shown["checks"]), shown["checks"][0]["status"], shown["checks"][0]["tone"]), (200, 1, "done", "neutral"))
        self.assertEqual(len(shown["checks"][0]["answers"]), 3)
        self.assertEqual(shown["limit_per_day"], brand_checks.MAX_PER_DAY)

    def test_an_unknown_customer_and_the_daily_limit_say_so_in_chinese(self):
        self.assertEqual(self.api("POST", "/brand-check", {}, workspace=99999)[0], 404)
        self.assertEqual(self.api("GET", "/brand-checks", workspace=99999)[0], 404)
        for _ in range(brand_checks.MAX_PER_DAY):
            brand_checks.fail(self.claimed().id, "w1", "stopped")
        status, _, body = self.api("POST", "/brand-check", {})
        self.assertEqual((status, body["detail"]), (429, "今天的品牌体检次数用完了。请明天再试。"))

    def test_a_failed_check_shows_its_reason_in_chinese(self):
        self.api("POST", "/brand-check", {})
        runner.process(brand_checks.claim_next("w1"), "w1", threading.Event(), 60, ask=lambda q: {"choices": [{"message": {"content": ""}}]})
        shown = self.api("GET", "/brand-checks")[2]["checks"][0]
        self.assertEqual((shown["status"], shown["error"]), ("failed", "AI 引擎给了空的回答。请稍后再试。"))


if __name__ == "__main__":
    unittest.main()
