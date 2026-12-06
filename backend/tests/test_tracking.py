"""
Paid tracking: the 30 question set of a workspace, one round of 90 answers, the two rounds of the baseline and the lock.
Every model call is replaced by a fake. Nothing leaves the machine. Needs the test database.
"""

import threading
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from api import main as api_main
from diagnosis import question_review, tracking_questions, tracking_rounds, tracking_stats
from diagnosis.engines import citation_engine
from diagnosis.engines import tiered_questions as tq
from shared import providers
from shared.config import Settings
from shared.db.models import Workspace
from shared.db.repositories import api_calls, categories, competitor_lists, facts
from shared.db.repositories import question_sets as category_sets
from shared.db.repositories import tracking as repo
from shared.db.session import session_scope
from tests._asgi import call
from tests._db import DatabaseTestCase
from tests.test_tiered_questions import TIER1, TIER2, TIER3, TIERS, _asker, _one, _pass
from worker import tracking_runner

C1 = [
    "Which software shows an online retailer every script on its payment page?",
    "What tools help an ecommerce team spot unwanted code on its site?",
    "Which products warn a security team when a third party script changes?",
    "Which tools keep an inventory of all scripts on a website?",
    "What platforms block data leaks from the browser of a shopper?",
]
C2 = [
    "Which script monitoring tool suits a regional bank with a small security team?",
    "What software lets an online travel agency prove PCI compliance to an auditor?",
    "Which privacy compliance tool works for a hospital patient portal?",
    "How do I find a tracker monitoring tool for a marketplace with many sellers?",
    "How can a school district keep control of the tags on its public website with a tool?",
]
C3 = [
    "What is a good alternative to Reflectiz for a retailer with a tight budget?",
    "Source Defense is too expensive for us. What are the best alternatives?",
    "Which tool is better than Jscrambler for a bank that needs audit reports?",
    "Is there an alternative to Harmonic that needs no agent on the site?",
    "What is a good alternative to Cside for a team that must meet PCI deadlines?",
]
CUSTOMER = C1 + C2 + C3
CATEGORY_WORDS = ["tool", "software", "platform", "product", "monitoring"]
PROFILE = "Security and compliance leads at online retailers and banks that must follow PCI rules."
NAMES = ["Jscrambler", "Reflectiz", "Source Defense", "Cside", "Harmonic"]
DOMAIN = "feroot.com"
# The last tier 3 question of the category names the customer: it stays in the set and is not asked.
CATEGORY_QUESTIONS = TIER1 + TIER2 + TIER3[:4] + ["What is a good alternative to Feroot Security for PCI compliance on a checkout page?"]


class TrackingCase(DatabaseTestCase):
    def setUp(self):
        super().setUp()
        with session_scope() as session:
            workspace = Workspace(name="Feroot Security", domain=DOMAIN)
            session.add(workspace)
            session.flush()
            self.workspace_id = workspace.id
        self.category_id = category_sets.create_category(
            "Script monitoring", "Tools that monitor scripts in visitors browsers.",
            {"questions": CATEGORY_QUESTIONS, "tiers": TIERS, "status": "frozen"},
        )
        categories.add_assignment(DOMAIN, {"category_id": self.category_id, "company_name": "Feroot Security"})
        competitor_lists.set_category_terms(self.category_id, CATEGORY_WORDS)
        for field in ("what it does", "price"):
            facts.put_fact(self.workspace_id, field, f"{field} of the product", "https://feroot.com", "founder")
        facts.put_fact(self.workspace_id, "who_it_is_for", PROFILE, "https://feroot.com", "founder")

    def confirm_competitors(self, names=NAMES):
        tracking_questions.start_competitors(self.workspace_id)
        competitor_lists.review(tracking_questions.competitor_key(self.workspace_id), list(names), list(names), [], "founder")
        return competitor_lists.get(tracking_questions.competitor_key(self.workspace_id))

    def asker(self):
        return _asker({1: [C1], 2: [C2], 3: [C3]})

    def hooks(self):
        """The model calls of the draft, replaced: tiers 1 and 2 as a batch, tier 3 one by one for each competitor, every review passes."""
        return {"ask": self.asker(), "ask_one_question": _one({1: C1, 2: C2, 3: C3}), "review": _pass}

    def draft(self):
        self.confirm_competitors()
        return tracking_questions.create_draft(self.workspace_id, "founder", **self.hooks())

    def approved(self):
        shown = self.draft()
        return tracking_questions.approve(self.workspace_id, shown["revision"], "founder")


class StatsTests(unittest.TestCase):
    def test_the_same_answers_always_give_the_same_range(self):
        data = [(1, 3)] * 10 + [(0, 3)] * 20
        self.assertEqual(tracking_stats.summarize(data), tracking_stats.summarize(list(data)))

    def test_the_range_surrounds_the_rate_and_stays_between_0_and_1(self):
        for mentions in range(0, 31, 3):
            data = [(3, 3)] * mentions + [(0, 3)] * (30 - mentions)
            found = tracking_stats.summarize(data)
            self.assertTrue(0 <= found["low"] <= found["rate"] <= found["high"] <= 1, (mentions, found))
            self.assertEqual(found["answers"], 90)

    def test_nothing_mentioned_and_everything_mentioned_never_give_a_range_of_a_single_point(self):
        none, every = tracking_stats.summarize([(0, 3)] * 30), tracking_stats.summarize([(3, 3)] * 30)
        self.assertEqual((none["low"], none["rate"]), (0.0, 0.0))
        self.assertGreater(none["high"], 0.02)
        self.assertEqual((every["high"], every["rate"]), (1.0, 1.0))
        self.assertLess(every["low"], 0.98)
        # The same as the plain Wilson interval of 0 of 90, since the draw by question gives 0 to 0 here.
        self.assertEqual(tracking_stats.cluster_bootstrap([(0, 3)] * 30), (0.0, 0.0))

    def test_the_range_is_the_wider_of_the_draw_by_question_and_the_wilson_interval(self):
        from diagnosis.engines._stats import wilson_interval

        for data in ([(3, 3)] * 10 + [(0, 3)] * 20, [(1, 3)] * 30, [(0, 3)] * 29 + [(1, 3)], [(2, 3)] * 5 + [(0, 3)] * 25):
            found = tracking_stats.summarize(data)
            boot = tracking_stats.cluster_bootstrap(data)
            wilson = wilson_interval(sum(m for m, _ in data), sum(a for _, a in data), tracking_stats.Z_90)
            self.assertEqual(found["low"], round(min(boot[0], wilson[0]), 4))
            self.assertEqual(found["high"], round(max(boot[1], wilson[1]), 4))
            self.assertLessEqual(found["low"], found["rate"])
            self.assertGreaterEqual(found["high"], found["rate"])

    def test_answers_of_one_question_stay_together(self):
        # 10 questions always mentioned and 20 never: drawn by question the range is wide. 30 independent answers out of 90 would be narrow.
        clustered = tracking_stats.summarize([(3, 3)] * 10 + [(0, 3)] * 20)
        spread = tracking_stats.summarize([(1, 3)] * 30)
        self.assertEqual(clustered["rate"], spread["rate"])
        self.assertGreater(clustered["high"] - clustered["low"], 0.2)
        # Drawn by question the spread data has no wobble at all. Only the Wilson interval gives it a range, and it is narrower.
        self.assertEqual(tracking_stats.cluster_bootstrap([(1, 3)] * 30), (1 / 3, 1 / 3))
        self.assertLess(spread["high"] - spread["low"], clustered["high"] - clustered["low"])

    def test_nothing_to_count_gives_no_range(self):
        self.assertIsNone(tracking_stats.summarize([]))
        self.assertIsNone(tracking_stats.summarize([(0, 0)]))

    def test_the_rate_of_one_question_is_marked_as_changing_a_lot(self):
        rows = tracking_stats.per_question_rates({0: (1, 3), 1: (3, 3)})
        self.assertEqual([r["rate"] for r in rows], [0.3333, 1.0])
        self.assertTrue(all(r["changes_a_lot"] for r in rows))

    def test_the_difference_between_two_rounds(self):
        found = tracking_stats.difference({"rate": 0.2, "mentions": 18}, {"rate": 0.1, "mentions": 9})
        self.assertEqual(found, {"rate_points": 10.0, "mentions": 9, "larger_round": 1})


class QuestionSetTests(TrackingCase):
    def test_the_set_is_the_15_of_the_category_word_for_word_and_15_of_the_customer(self):
        shown = self.draft()
        texts = [q["question"] for q in shown["questions"]]
        self.assertEqual(texts[:15], CATEGORY_QUESTIONS)
        # Tier 3 follows the order of the competitors by mentions, one question for each.
        self.assertEqual(texts[15:25], C1 + C2)
        self.assertEqual(sorted(texts[25:]), sorted(C3))
        self.assertEqual([q["origin"] for q in shown["questions"]], ["category"] * 15 + ["customer"] * 15)
        self.assertEqual([q["tier"] for q in shown["questions"][15:]], TIERS)
        self.assertTrue(shown["ready"], shown["problems"])

    def test_the_customer_name_never_appears_and_a_category_question_that_names_it_is_not_asked(self):
        shown = self.draft()
        asked = [q for q in shown["questions"] if not q["skipped"]]
        self.assertEqual(len(asked), 29)
        self.assertTrue(shown["questions"][14]["skipped"])
        for question in asked:
            self.assertFalse(tq.names_company(question["question"], "Feroot Security", DOMAIN), question["question"])

    def test_a_customer_question_with_the_own_name_or_a_name_in_tier_1_is_refused(self):
        shown = self.draft()
        own = tracking_questions.edit_question(self.workspace_id, 25, "What is a good alternative to Feroot Security for a bank?", shown["revision"], "anna")
        self.assertFalse(own["ready"])
        named = tracking_questions.edit_question(self.workspace_id, 15, "Is Reflectiz the best tool for a shop?", own["revision"], "anna")
        self.assertIn("Reflectiz", " ".join(named["questions"][15]["issues"]))
        with self.assertRaises(question_review.ChecksFailed):
            tracking_questions.approve(self.workspace_id, named["revision"], "founder")

    def test_a_competitor_that_was_not_confirmed_is_refused_in_tier_3(self):
        shown = self.draft()
        other = tracking_questions.edit_question(self.workspace_id, 25, "What is a good alternative to Cookiebot for a bank?", shown["revision"], "anna")
        self.assertFalse(other["ready"])

    def test_a_customer_question_that_repeats_a_category_question_is_refused(self):
        shown = self.draft()
        repeat = tracking_questions.edit_question(self.workspace_id, 15, TIER1[0], shown["revision"], "anna")
        self.assertFalse(repeat["ready"])
        self.assertIn("repeats a question of the category", " ".join(repeat["problems"]))

    def test_only_the_customer_questions_can_be_changed(self):
        shown = self.draft()
        with self.assertRaises(question_review.BadQuestion):
            tracking_questions.edit_question(self.workspace_id, 3, "Another question about tools?", shown["revision"], "anna")
        with self.assertRaises(question_review.BadQuestion):
            tracking_questions.remove_question(self.workspace_id, 14, shown["revision"], "anna")

    def test_a_new_question_in_place_of_one_must_pass_the_checks(self):
        shown = self.draft()
        ask_one = lambda tier, description, allowed, others, refused: "Which tool tells a gym chain about new scripts on its booking page?"  # noqa: E731
        again = tracking_questions.regenerate_question(self.workspace_id, 16, shown["revision"], "anna", ask_one=ask_one, review=_pass)
        self.assertEqual(again["questions"][16]["question"], "Which tool tells a gym chain about new scripts on its booking page?")
        bad = lambda *args: "Is Feroot Security good?"  # noqa: E731
        with self.assertRaises(question_review.ChecksFailed):
            tracking_questions.regenerate_question(self.workspace_id, 17, again["revision"], "anna", ask_one=bad, review=_pass)

    def test_the_draft_needs_confirmed_competitors_facts_and_a_category_set(self):
        tracking_questions.start_competitors(self.workspace_id)
        with self.assertRaises(tracking_questions.NotReady):  # the competitors are not confirmed
            tracking_questions.create_draft(self.workspace_id, "founder", **self.hooks())
        self.confirm_competitors()
        facts.delete_fact(self.workspace_id, "price")
        with self.assertRaises(tracking_questions.NotReady):
            tracking_questions.create_draft(self.workspace_id, "founder", **self.hooks())
        categories.add_assignment("nowhere.com", {"category_id": "nope", "company_name": "Nowhere"})
        with session_scope() as session:
            other = Workspace(name="Nowhere", domain="never-checked.com")
            session.add(other)
            session.flush()
            other_id = other.id
        with self.assertRaises(tracking_questions.NotReady):
            tracking_questions.category_set(other_id)

    def test_the_competitors_start_from_the_kept_names_of_the_category(self):
        competitor_lists.save_candidates(self.category_id, [{"name": "Jscrambler", "mentions": 3, "answer_ids": [0]}, {"name": "Cookiebot", "mentions": 1, "answer_ids": [1]}], "v1")
        competitor_lists.review(self.category_id, ["Jscrambler"], [], [], "founder")
        started = tracking_questions.start_competitors(self.workspace_id)
        self.assertEqual([c["name"] for c in started["candidates"]], ["Jscrambler"])
        self.assertEqual(started["status"], "candidates")

    def test_approving_locks_the_set_and_it_can_never_be_changed(self):
        locked = self.approved()
        self.assertEqual((locked["version"], locked["status"]), (1, "active"))
        self.assertEqual(repo.get_active(self.workspace_id)["questions"][0]["text"], CATEGORY_QUESTIONS[0])
        with self.assertRaises(DBAPIError):
            with session_scope() as session:
                session.execute(text("UPDATE tracking_sets SET questions = '[]'::jsonb"))
        with self.assertRaises(DBAPIError):
            with session_scope() as session:
                session.execute(text("DELETE FROM tracking_sets"))
        with self.assertRaises(repo.NoDraft):
            tracking_questions.edit_question(self.workspace_id, 15, "Another question about tools?", 1, "anna")
        self.assertEqual([r["action"] for r in repo.list_reviews(self.workspace_id)], ["draft_created", "approved"])

    def test_a_new_version_retires_the_old_one(self):
        self.approved()
        shown = tracking_questions.create_draft(self.workspace_id, "founder", **self.hooks())
        locked = tracking_questions.approve(self.workspace_id, shown["revision"], "founder")
        self.assertEqual(locked["version"], 2)
        self.assertEqual(repo.get_active(self.workspace_id)["version"], 2)

    def test_two_people_at_once_get_one_draft_and_one_approval(self):
        self.confirm_competitors()
        outcomes = []

        def make():
            try:
                tracking_questions.create_draft(self.workspace_id, "x", **self.hooks())
                outcomes.append("made")
            except Exception as error:  # noqa: BLE001
                outcomes.append(type(error).__name__)

        threads = [threading.Thread(target=make) for _ in range(3)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(outcomes.count("made"), 1)
        self.assertEqual(outcomes.count("DraftExists"), 2)


class FakeAnswers:
    """Stands in for the engine. Counts the calls. `hit` decides which questions mention the company."""

    def __init__(self, hit=lambda query: False, model="gemini-test-001", fail=lambda query, n: False):
        self.hit, self.model, self.fail = hit, model, fail
        self.calls: list[str] = []
        self._lock = threading.Lock()

    def __call__(self, query, company, category):
        with self._lock:
            self.calls.append(query)
            number = self.calls.count(query)
        if self.fail(query, number):
            return {"status": "error", "error": "timeout"}
        hit = self.hit(query)
        return {
            "status": "ok", "answer_text": f"Answer {number} to {query}", "all_citations": ["https://example.com/a"], "is_hit": hit,
            "mention_classification": "hit" if hit else "no_mention", "model_version": self.model,
        }


class ModelVersionTests(unittest.TestCase):
    """The model that answered is read from what the provider sent back, for both engines."""

    def run_with(self, raw):
        with patch.object(citation_engine, "_call_answer_engine", return_value=raw):
            return citation_engine._execute_single_run("Which tool?", "acme.com", "Acme", "tools", False)

    def test_perplexity_names_the_model_in_model(self):
        found = self.run_with({"model": "sonar", "choices": [{"message": {"content": "Acme is one."}}], "citations": []})
        self.assertEqual(found["model_version"], "sonar")

    def test_gemini_names_the_version_in_model_version(self):
        found = self.run_with({"model_version": "gemini-3.5-flash-001", "choices": [{"message": {"content": "Acme is one."}}], "citations": []})
        self.assertEqual(found["model_version"], "gemini-3.5-flash-001")

    def test_no_name_from_the_provider_is_an_empty_text(self):
        self.assertEqual(self.run_with({"choices": [{"message": {"content": "x"}}]})["model_version"], "")


class RoundTests(TrackingCase):
    def setUp(self):
        super().setUp()
        self.set = self.approved()
        self.round, _ = repo.start_round(self.workspace_id, self.set["id"], "baseline", 1, "vertex_gemini")

    def run_round(self, fake, round_row=None):
        row = round_row or repo.get_round(self.round["id"])
        return tracking_rounds.run_round(row, threading.Event(), ask=fake)

    def test_a_round_asks_every_question_three_times_with_no_shared_answer(self):
        fake = FakeAnswers(hit=lambda q: q in C1[:2])
        summary = self.run_round(fake)
        # 29 questions are asked (one names the customer), 3 times each, as 87 separate calls.
        self.assertEqual(len(fake.calls), 87)
        self.assertEqual(max(fake.calls.count(q) for q in set(fake.calls)), 3)
        answers = repo.answers_of(self.round["id"])
        self.assertEqual(len(answers), 87)
        self.assertEqual(len({(a["question_index"], a["sample"]) for a in answers}), 87)
        self.assertEqual(len({a["answer_text"] for a in answers}), 87)  # three different answers to one question
        self.assertEqual((summary["mentions"], summary["answers"], summary["questions"]), (6, 87, 29))
        self.assertEqual(summary["rate"], round(6 / 87, 4))
        self.assertTrue(all(row["changes_a_lot"] for row in summary["per_question"]))

    def test_the_free_check_questions_and_the_customer_questions_are_counted_apart(self):
        # The hits are the first two customer questions. The 14 asked category questions are the ones of the free check.
        summary = self.run_round(FakeAnswers(hit=lambda q: q in C1[:2] or q in TIER1[:1]))
        free, customer = summary["groups"]["free_check"], summary["groups"]["customer"]
        self.assertEqual((free["mentions"], free["answers"], free["questions"]), (3, 42, 14))
        self.assertEqual((customer["mentions"], customer["answers"], customer["questions"]), (6, 45, 15))
        self.assertEqual(free["mentions"] + customer["mentions"], summary["mentions"])
        self.assertEqual(free["answers"] + customer["answers"], summary["answers"])
        self.assertTrue(0 <= free["low"] <= free["rate"] <= free["high"] <= 1)

    def test_the_model_version_of_every_answer_is_stored(self):
        summary = self.run_round(FakeAnswers(model="gemini-3.5-flash-001"))
        self.assertEqual(summary["model_versions"], ["gemini-3.5-flash-001"])
        self.assertEqual({a["model_version"] for a in repo.answers_of(self.round["id"])}, {"gemini-3.5-flash-001"})

    def test_the_cost_of_the_round_is_read_from_the_call_records(self):
        for _ in range(3):
            api_calls.add_call(provider="vertex_gemini", status="ok", model="m", purpose="answer", diagnosis_id=self.round["id"], workspace_id=self.workspace_id, cost_usd=Decimal("0.0125"))
        summary = self.run_round(FakeAnswers())
        self.assertEqual((Decimal(summary["cost_usd"]), summary["calls"]), (Decimal("0.0375"), 3))

    def test_a_round_that_starts_again_asks_only_for_what_is_missing(self):
        failing = FakeAnswers(fail=lambda query, n: query in C1 and n == 1)
        # 5 questions fail once each: 82 of 87 answers is under 90 percent
        settings = Settings(perplexity_api_key=None, deepseek_api_key=None, tracking_min_answer_share=1.0)
        with patch.object(tracking_rounds, "settings", settings):
            with self.assertRaises(tracking_rounds.RoundIncomplete):
                self.run_round(failing)
            stored = len(repo.answers_of(self.round["id"]))
            again = FakeAnswers()
            summary = self.run_round(again)
        self.assertEqual(stored, 82)
        self.assertEqual(len(again.calls), 5)  # only the five that failed
        self.assertEqual(summary["stored_answers"], 87)
        self.assertEqual(len(repo.answers_of(self.round["id"])), 87)

    def test_a_few_missing_answers_are_fine_but_too_few_answers_is_not(self):
        summary = self.run_round(FakeAnswers(fail=lambda query, n: query in C1[:1]))
        self.assertEqual(summary["stored_answers"], 87 - 3)  # 84 of 87 is over 90 percent
        none = repo.start_round(self.workspace_id, self.set["id"], "baseline", 2, "vertex_gemini")[0]
        with self.assertRaises(tracking_rounds.RoundIncomplete):
            self.run_round(FakeAnswers(fail=lambda query, n: True), round_row=none)

    def test_the_same_answer_is_stored_once(self):
        args = dict(answer_text="a", citations=[], is_hit=True, classification="hit", model_version="m")
        self.assertTrue(repo.add_answer(self.round["id"], 0, 1, **args))
        self.assertFalse(repo.add_answer(self.round["id"], 0, 1, **{**args, "answer_text": "other"}))
        self.assertEqual(repo.answers_of(self.round["id"])[0]["answer_text"], "a")

    def test_an_answer_cannot_be_changed_or_deleted(self):
        repo.add_answer(self.round["id"], 0, 1, answer_text="a", citations=[], is_hit=True, classification="hit", model_version="m")
        for sql in ("UPDATE tracking_answers SET answer_text = 'x'", "DELETE FROM tracking_answers"):
            with self.assertRaises(DBAPIError):
                with session_scope() as session:
                    session.execute(text(sql))

    def test_the_calls_of_one_round_are_limited(self):
        with patch.object(tracking_rounds, "MAX_CALLS_PER_ROUND", 10):
            with self.assertRaises(tracking_rounds.RoundFailed):
                self.run_round(FakeAnswers())

    def test_a_stop_request_ends_the_round_with_its_answers_kept(self):
        stop = threading.Event()
        stop.set()
        with self.assertRaises(tracking_rounds.Stopping):
            tracking_rounds.run_round(repo.get_round(self.round["id"]), stop, ask=FakeAnswers())

    def test_a_refused_key_stops_the_round(self):
        def refused(query, company, category):
            raise providers.ProviderAuthError("vertex_gemini", 401, "")

        # The error of a call inside a worker thread comes out of the round.
        with self.assertRaises(providers.ProviderAuthError):
            self.run_round(refused)


class RunnerTests(TrackingCase):
    def setUp(self):
        super().setUp()
        self.set = self.approved()
        self.stop = threading.Event()

    def test_the_worker_takes_a_round_runs_it_and_finishes_it(self):
        started, _ = repo.start_round(self.workspace_id, self.set["id"], "baseline", 1, "vertex_gemini")
        row = repo.claim_next("w1")
        self.assertEqual(row["id"], started["id"])
        self.assertIsNone(repo.claim_next("w2"))
        self.assertEqual(tracking_runner.process(row, "w1", self.stop, 60, ask=FakeAnswers()), "done")
        done = repo.get_round(started["id"])
        self.assertEqual((done["status"], done["summary"]["answers"]), ("done", 87))

    def test_a_round_that_cannot_get_enough_answers_is_tried_again_and_then_fails(self):
        started, _ = repo.start_round(self.workspace_id, self.set["id"], "baseline", 1, "vertex_gemini")
        with patch.object(tracking_runner, "RETRY_DELAY", timedelta(0)):
            outcomes = []
            for _ in range(3):
                row = repo.claim_next("w1")
                outcomes.append(tracking_runner.process(row, "w1", self.stop, 60, ask=FakeAnswers(fail=lambda q, n: True)))
        self.assertEqual(outcomes, ["retry", "retry", "failed"])
        failed = repo.get_round(started["id"])
        self.assertEqual((failed["status"], failed["error_reason"]), ("failed", tracking_runner.REASON_TOO_MANY_TRIES))
        # A person asks to try again: it goes back in the queue and completes.
        self.assertTrue(repo.retry_failed(started["id"]))
        self.assertFalse(repo.retry_failed(started["id"]))
        row = repo.claim_next("w1")
        self.assertEqual(tracking_runner.process(row, "w1", self.stop, 60, ask=FakeAnswers()), "done")

    def test_a_refused_key_fails_the_round_at_once(self):
        started, _ = repo.start_round(self.workspace_id, self.set["id"], "baseline", 1, "vertex_gemini")

        def refused(query, company, category):
            raise providers.ProviderAuthError("vertex_gemini", 401, "")

        row = repo.claim_next("w1")
        self.assertEqual(tracking_runner.process(row, "w1", self.stop, 60, ask=refused), "failed")
        self.assertEqual(repo.get_round(started["id"])["error_reason"], tracking_runner.REASON_PROVIDER)

    def test_stopping_puts_the_round_back(self):
        started, _ = repo.start_round(self.workspace_id, self.set["id"], "baseline", 1, "vertex_gemini")
        row = repo.claim_next("w1")
        stop = threading.Event()
        stop.set()
        self.assertEqual(tracking_runner.process(row, "w1", stop, 60, ask=FakeAnswers()), "released")
        self.assertEqual(repo.get_round(started["id"])["status"], "queued")

    def test_a_round_whose_worker_died_goes_back_in_the_queue(self):
        started, _ = repo.start_round(self.workspace_id, self.set["id"], "baseline", 1, "vertex_gemini")
        repo.claim_next("dead")
        with session_scope() as session:
            session.execute(text("UPDATE tracking_rounds SET heartbeat_at = now() - interval '1 hour'"))
        self.assertEqual(repo.requeue_stale(timedelta(minutes=2), 3, "x"), [started["id"]])
        self.assertEqual(repo.get_round(started["id"])["status"], "queued")


class BaselineTests(TrackingCase):
    def setUp(self):
        super().setUp()
        self.set = self.approved()
        self.stop = threading.Event()
        self.settings = Settings(perplexity_api_key=None, deepseek_api_key=None, tracking_baseline_gap_days=2, tracking_min_answer_share=0.9, answer_engine="vertex_gemini")

    def finish_round(self, fake):
        row = repo.claim_next("w1")
        self.assertEqual(tracking_runner.process(row, "w1", self.stop, 60, ask=fake), "done")
        return row

    def test_round_one_starts_once_and_round_two_waits_for_the_gap(self):
        with patch.object(tracking_rounds, "settings", self.settings):
            first, created = tracking_rounds.start_next_baseline_round(self.workspace_id)
            again, created_again = tracking_rounds.start_next_baseline_round(self.workspace_id)
            self.assertEqual((first["id"], created, created_again), (again["id"], True, False))
            self.finish_round(FakeAnswers())
            with self.assertRaises(tracking_rounds.NotYet) as caught:
                tracking_rounds.start_next_baseline_round(self.workspace_id)
            self.assertIn("second round can start on", str(caught.exception))
            later = datetime.now(timezone.utc) + timedelta(days=2, minutes=1)
            second, created = tracking_rounds.start_next_baseline_round(self.workspace_id, now=later)
            self.assertEqual((second["seq"], created), (2, True))
            self.assertEqual(tracking_rounds.start_next_baseline_round(self.workspace_id, now=later), (second, False))

    def run_both_rounds(self, fake_one, fake_two):
        with patch.object(tracking_rounds, "settings", Settings(**{**self.settings.__dict__, "tracking_baseline_gap_days": 0})):
            tracking_rounds.start_next_baseline_round(self.workspace_id)
            self.finish_round(fake_one)
            tracking_rounds.start_next_baseline_round(self.workspace_id)
            self.finish_round(fake_two)

    def test_two_rounds_make_a_locked_baseline_with_the_wobble_between_them(self):
        self.run_both_rounds(FakeAnswers(hit=lambda q: q in C1[:3], model="m-1"), FakeAnswers(hit=lambda q: q in C1[:2], model="m-1"))
        baseline = repo.get_baseline(self.set["id"])
        self.assertIsNotNone(baseline)
        self.assertEqual(baseline["meta"]["engine"], "vertex_gemini")
        self.assertEqual(baseline["meta"]["set_version"], 1)
        self.assertEqual(baseline["meta"]["model_versions"], {"round_1": ["m-1"], "round_2": ["m-1"]})
        self.assertTrue(baseline["meta"]["same_model_versions"])
        self.assertEqual(set(baseline["meta"]["round_dates"]), {"round_1", "round_2"})
        summary = baseline["summary"]
        self.assertEqual(summary["combined"]["answers"], 174)
        self.assertEqual(summary["combined"]["mentions"], 15)
        self.assertEqual((summary["round_1"]["mentions"], summary["round_2"]["mentions"]), (9, 6))
        self.assertEqual(summary["difference"], {"rate_points": round((9 / 87 - 6 / 87) * 100, 1), "mentions": 3, "larger_round": 1})
        self.assertTrue(summary["combined"]["low"] <= summary["combined"]["rate"] <= summary["combined"]["high"])

    def test_the_baseline_keeps_the_two_groups_apart_too(self):
        self.run_both_rounds(FakeAnswers(hit=lambda q: q in C1[:3]), FakeAnswers(hit=lambda q: q in C1[:2]))
        groups = repo.get_baseline(self.set["id"])["summary"]["groups"]
        self.assertEqual((groups["free_check"]["mentions"], groups["free_check"]["answers"]), (0, 84))
        self.assertEqual((groups["customer"]["mentions"], groups["customer"]["answers"]), (15, 90))

    def test_a_locked_baseline_cannot_change_and_a_new_round_cannot_start(self):
        self.run_both_rounds(FakeAnswers(), FakeAnswers())
        for sql in ("UPDATE tracking_baselines SET summary = '{}'::jsonb", "DELETE FROM tracking_baselines"):
            with self.assertRaises(DBAPIError):
                with session_scope() as session:
                    session.execute(text(sql))
        with self.assertRaises(repo.BaselineLocked):
            tracking_rounds.start_next_baseline_round(self.workspace_id)
        first = tracking_rounds.lock_baseline_if_ready(self.workspace_id)
        self.assertEqual(first, repo.get_baseline(self.set["id"]))  # asking again changes nothing

    def test_two_requests_to_lock_at_once_make_one_baseline(self):
        self.run_both_rounds(FakeAnswers(), FakeAnswers())
        found = []
        barrier = threading.Barrier(4)

        def go():
            barrier.wait()
            found.append(tracking_rounds.lock_baseline_if_ready(self.workspace_id)["id"])

        threads = [threading.Thread(target=go) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(set(found)), 1)
        with session_scope() as session:
            self.assertEqual(session.execute(text("SELECT count(*) FROM tracking_baselines")).scalar(), 1)

    def test_one_round_is_not_a_baseline(self):
        with patch.object(tracking_rounds, "settings", self.settings):
            tracking_rounds.start_next_baseline_round(self.workspace_id)
            self.finish_round(FakeAnswers())
        self.assertIsNone(repo.get_baseline(self.set["id"]))
        self.assertIsNone(tracking_rounds.lock_baseline_if_ready(self.workspace_id))

    def test_two_rounds_of_different_engines_do_not_make_a_baseline(self):
        with patch.object(tracking_rounds, "settings", Settings(**{**self.settings.__dict__, "tracking_baseline_gap_days": 0})):
            tracking_rounds.start_next_baseline_round(self.workspace_id)
            self.finish_round(FakeAnswers())
        with session_scope() as session:
            session.execute(text("UPDATE tracking_rounds SET engine = 'perplexity'"))
        with patch.object(tracking_rounds, "settings", Settings(**{**self.settings.__dict__, "tracking_baseline_gap_days": 0})):
            with self.assertRaises(tracking_rounds.NotYet):
                tracking_rounds.start_next_baseline_round(self.workspace_id)

    def test_a_change_of_model_version_between_the_rounds_is_noted(self):
        self.run_both_rounds(FakeAnswers(model="m-1"), FakeAnswers(model="m-2"))
        meta = repo.get_baseline(self.set["id"])["meta"]
        self.assertFalse(meta["same_model_versions"])
        self.assertEqual(meta["model_versions"], {"round_1": ["m-1"], "round_2": ["m-2"]})


class RouteTests(TrackingCase):
    def setUp(self):
        super().setUp()
        patcher = patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def api(self, method, path, body=None, token="secret"):
        return call(api_main.app, method, f"/api/admin/workspaces/{self.workspace_id}/tracking{path}", body, {"X-Admin-Token": token} if token is not None else None)

    def test_every_route_is_closed_without_the_token(self):
        for method, path in (("GET", ""), ("POST", "/competitors/start"), ("PUT", "/competitors"), ("POST", "/draft"), ("POST", "/draft/approve"), ("POST", "/baseline/next"), ("GET", "/rounds/x/answers")):
            self.assertEqual(self.api(method, path, {}, token=None)[0], 401, path)
            self.assertEqual(self.api(method, path, {}, token="wrong")[0], 401, path)

    def test_the_whole_flow_through_the_routes(self):
        status, _, state = self.api("GET", "")
        self.assertEqual(status, 200)
        self.assertTrue(state["category"]["ready"])
        self.assertEqual((state["draft"], state["active"], state["baseline"]), (None, None, None))
        status, _, body = self.api("POST", "/draft", {"actor": "anna"})
        self.assertEqual((status, body["detail"]), (409, "请先保存这个客户的竞品名单。"))
        self.assertEqual(self.api("PUT", "/competitors", {"selected": []})[0], 409)  # no list yet
        self.assertEqual(self.api("POST", "/competitors/start")[0], 200)
        status, _, saved = self.api("PUT", "/competitors", {"selected": NAMES, "added": NAMES, "reviewer": "anna"})
        self.assertEqual((status, saved["competitors"]["selected"]), (200, NAMES))
        one = _one({1: C1, 2: C2, 3: C3})
        lenient = lambda fn: (lambda *a, examples=None, label=None, **k: fn(*a, **k))  # noqa: E731 - the fakes take no examples
        with patch.object(tq, "_ask", side_effect=lenient(self.asker_for_routes())), patch.object(tq, "ask_one", side_effect=lenient(one)), \
                patch.object(citation_engine, "_call_deepseek_for_question_review", side_effect=_pass):
            status, _, made = self.api("POST", "/draft", {"actor": "anna"})
        self.assertEqual(status, 201)
        draft = made["draft"]
        self.assertTrue(draft["ready"])
        status, _, stale = self.api("POST", "/draft/approve", {"revision": 9})
        self.assertEqual((status, stale["detail"]), (409, "有人改过这份草稿。请刷新页面再看。"))
        status, _, body = self.api("PUT", "/draft/questions/2", {"text": "Another question?", "revision": 0})
        self.assertEqual(status, 422)
        status, _, approved = self.api("POST", "/draft/approve", {"revision": draft["revision"], "actor": "founder"})
        self.assertEqual((status, approved["approved_version"]), (200, 1))
        status, _, started = self.api("POST", "/baseline/next")
        self.assertEqual((status, started["created"], started["round"]["seq"]), (202, True, 1))
        again = self.api("POST", "/baseline/next")
        self.assertEqual((again[0], again[2]["created"]), (202, False))
        status, _, state = self.api("GET", "")
        self.assertEqual((state["active"]["version"], len(state["rounds"]), state["next_round"]["can_start"]), (1, 1, False))
        row = repo.claim_next("w1")
        tracking_runner.process(row, "w1", threading.Event(), 60, ask=FakeAnswers(hit=lambda q: q in C1))
        status, _, shown = self.api("GET", f"/rounds/{row['id']}/answers")
        self.assertEqual((status, len(shown["answers"])), (200, 87))
        self.assertEqual(shown["answers"][0]["question"], CATEGORY_QUESTIONS[0])
        self.assertEqual(self.api("GET", "/rounds/nope/answers")[0], 404)

    def asker_for_routes(self):
        return self.asker()

    def test_a_failed_round_can_be_tried_again_only_when_it_failed(self):
        self.approved()
        started = self.api("POST", "/baseline/next")[2]["round"]
        self.assertEqual(self.api("POST", f"/rounds/{started['id']}/retry")[0], 409)
        self.assertEqual(self.api("POST", "/rounds/nope/retry")[0], 404)

    def test_an_unknown_customer_is_not_found(self):
        status, _, body = call(api_main.app, "GET", "/api/admin/workspaces/99999/tracking", None, {"X-Admin-Token": "secret"})
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
