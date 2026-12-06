"""
The draft of a question set, made one question at a time: a question that fails is asked for again alone, the questions that passed
are kept, time runs out without losing them, the work runs in the background with progress, and a person can paste 15 questions.
Every model call is replaced. Nothing leaves the machine.
"""

import unittest
from datetime import timedelta
from unittest.mock import patch

from api import main as api_main
from diagnosis import question_review as review_module
from diagnosis.engines import tiered_questions as tq
from shared import providers
from shared.config import Settings
from shared.db.repositories import competitor_lists
from shared.db.repositories import question_draft_jobs as jobs
from shared.db.repositories import question_sets as repo
from tests._asgi import call
from tests.test_question_review import CATEGORY_ID, ReviewCase
from tests.test_tiered_questions import BRANDS, CATEGORY, COMPETITORS, TIER1, TIER2, TIER3, _asker, _one, _pass, hooks
from worker import question_runner

GROUPS = {name: [] for name in COMPETITORS}

PRODUCT_MANAGEMENT = """
What is the best product management software right now for modern tech teams?
What is the most affordable product management tool for early-stage startups that offers a free tier?
Which product management tool is the easiest to learn and set up?
Which product management software do experienced product managers recommend most?
How can we manage product roadmaps and track progress without drowning in spreadsheets?
We're a 5-person startup. What tool should we use to track customer feedback and tasks?
What task tracking software works best for a remote product team spread across several time zones?
Which tool fits a design agency with many client projects that needs shared reporting?
How do I collect customer feedback and tie it directly to my product roadmap?
What is the best way to prioritize features for a software team that ships weekly?
What is a good alternative to Jira for a small team that needs roadmaps and feedback in one tool?
Which product planning tool works better than Canny for startups that want a public roadmap?
Productboard is too expensive and complex for us. What are the best alternatives for a startup product manager?
I'm using ClickUp but it's too bloated. What's a better alternative for a team that ships weekly?
What tool is easier to set up than Aha! for a fast-paced product team?
"""
PM_GROUPS = {"Jira": [], "Canny": [], "Productboard": [], "ClickUp": [], "Aha!": ["Aha"]}


def make(**kwargs):
    base = {"ask": _asker({1: [TIER1], 2: [TIER2]}), "ask_one_question": _one(), "review": _pass}
    base.update(kwargs)
    return tq.generate_draft(CATEGORY, BRANDS, GROUPS, list(GROUPS), [], **base)


class OneByOneTests(unittest.TestCase):
    def test_a_good_set_has_fifteen_questions_and_five_different_competitors(self):
        made = make()
        self.assertEqual(made["questions"], TIER1 + TIER2 + TIER3)
        self.assertEqual(made["missing"], [])
        self.assertFalse(made["timed_out"])
        named = [tq.named_competitors(q, GROUPS) for q in made["questions"][10:]]
        self.assertEqual(sorted(sum(named, [])), sorted(COMPETITORS))

    def test_a_question_that_fails_is_asked_again_alone_and_the_others_are_kept(self):
        bad = TIER1[:4] + ["What is the best Jscrambler setup for a shop?"]
        ask_one = _one()
        made = make(ask=_asker({1: [bad], 2: [TIER2]}), ask_one_question=ask_one)
        self.assertEqual(made["questions"][:4], TIER1[:4])
        self.assertEqual(made["questions"][4], TIER1[4])
        # The batch of tier 1 was asked once. Only the one place was asked for again, and the kept questions were shown to the model.
        self.assertEqual([call_ for call_ in ask_one.calls if call_[0] == 1], [(1, None)])

    def test_the_questions_that_passed_are_given_to_the_model_so_the_new_one_is_different(self):
        seen = []

        def one(tier, category, allowed, others, refused, competitor=None):
            seen.append((tier, list(others)))
            return TIER1[4]

        make(ask=_asker({1: [TIER1[:4] + ["Which tool is best, according to example.com?"]], 2: [TIER2]}), ask_one_question=_with_tiers(one))
        first = next(others for tier, others in seen if tier == 1)
        self.assertEqual(first[:4], TIER1[:4])

    def test_a_question_that_repeats_one_that_was_kept_is_refused_and_asked_again(self):
        answers = iter([TIER1[0], TIER1[4]])
        made = make(ask=_asker({1: [TIER1[:4] + [TIER1[0]]], 2: [TIER2]}), ask_one_question=_with_tiers(lambda tier, c, a, o, r, competitor=None: next(answers)))
        self.assertEqual(made["questions"][4], TIER1[4])

    def test_a_failed_call_is_counted_and_the_place_is_filled_by_a_single_question(self):
        calls = {"n": 0}

        def flaky(tier, category, allowed, feedback=()):
            calls["n"] += 1
            if tier == 1:
                raise ValueError("DeepSeek response missing expected fields")
            return TIER2

        made = make(ask=flaky)
        self.assertEqual(made["questions"], TIER1 + TIER2 + TIER3)
        self.assertEqual(made["failed_calls"], 1)

    def test_a_refused_key_stops_the_work_at_once(self):
        def refused(tier, category, allowed, feedback=()):
            raise providers.ProviderAuthError("deepseek", 401)

        with self.assertRaises(providers.ProviderAuthError):
            make(ask=refused)

    def test_when_time_runs_out_the_questions_that_passed_are_returned_and_the_rest_is_empty(self):
        now = {"t": 0.0}

        def clock():
            return now["t"]

        def ask(tier, category, allowed, feedback=()):
            now["t"] += 100  # one slow call
            return TIER1 if tier == 1 else TIER2

        made = make(ask=ask, clock=clock, seconds=150)
        self.assertTrue(made["timed_out"])
        self.assertEqual(made["questions"][:5], TIER1)
        self.assertEqual(made["questions"][5:], [""] * 10)
        self.assertEqual(made["missing"], list(range(5, 15)))

    def test_a_service_that_is_down_is_not_called_a_refusal_and_tier_3_questions_with_one_pattern_are_not_repeats(self):
        def down(*args, **kwargs):
            raise ConnectionError("down")

        with self.assertRaises(tq.ServiceDown):
            make(ask=down, ask_one_question=down)
        a = "What is a good alternative to Jscrambler for a small team?"
        b = "What is a good alternative to Reflectiz for a small team?"
        self.assertIsNone(tq.repeat_of(3, b, [a]))

    def test_nothing_made_is_an_error_and_not_an_empty_draft(self):
        never = lambda description, questions, existing_questions=(), system_prompt=None: [{"passes": False, "reason": "No."} for _ in questions]  # noqa: E731
        with self.assertRaises(tq.NothingMade):
            make(review=never)

    def test_the_name_of_the_company_never_gets_into_a_question(self):
        bad = ["What is a good alternative to Acme?"] + TIER3[1:]
        made = make(ask_one_question=_one({1: TIER1, 2: TIER2, 3: [bad[0].replace("Acme", "Jscrambler")] + TIER3[1:]}))
        self.assertFalse(any("acme" in q.lower() for q in made["questions"]))
        # A tier 3 question that names a company that uses the set is not refused: it is left out for that company only, and a
        # reminder is shown. The company a set is made for may never be named in any tier.
        question = "What is a good alternative to Acme?"
        self.assertFalse(any("company that uses the set" in i for i in tq.question_issues(3, question, [], BRANDS, GROUPS, [])))
        self.assertEqual(tq.company_notes(3, question, BRANDS), ["Acme"])
        self.assertTrue(any("company that uses the set" in i for i in tq.question_issues(3, question, [], BRANDS, GROUPS, [], own=BRANDS)))
        self.assertTrue(any("company that uses the set" in i for i in tq.question_issues(1, "What is better than Acme?", [], BRANDS, GROUPS, [])))

    def test_tier_3_gives_up_a_competitor_it_cannot_write_for_and_goes_on_with_the_next(self):
        def one(tier, category, allowed, others, refused, competitor=None):
            if competitor == "Reflectiz":
                raise ValueError("no")
            return _one()(tier, category, allowed, others, refused, competitor)

        made = make(ask_one_question=one)
        self.assertEqual(len(made["missing"]), 1)
        self.assertEqual(len([q for q in made["questions"][10:] if q]), 4)


def _with_tiers(function):
    """An `ask_one` that answers with `function` for the tiers 1 and 2, and with the prepared question for tier 3."""
    fallback = _one()

    def ask_one(tier, category, allowed, others, refused, competitor=None):
        return fallback(tier, category, allowed, others, refused, competitor) if tier == 3 else function(tier, category, allowed, others, refused, competitor)

    return ask_one


class PasteTests(ReviewCase):
    def approve(self, groups=None):
        self.find()
        competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Reflectiz", "Source Defense", "Cside", "Harmonic"], ["Cside", "Harmonic"], [], "founder")

    def test_fifteen_lines_become_a_draft_and_the_checks_run(self):
        self.approve()
        text = "\n".join(TIER1 + TIER2 + TIER3)
        shown = review_module.paste_draft(CATEGORY_ID, text, None, "founder")
        self.assertEqual((shown["ready"], shown["counts"]), (True, {"1": 5, "2": 5, "3": 5}))
        self.assertEqual([q["question"] for q in shown["questions"]], TIER1 + TIER2 + TIER3)
        self.assertEqual(question_current_version(), 1)  # nothing is approved here

    def test_numbers_bullets_and_blank_lines_are_dropped(self):
        self.approve()
        lines = [f"{i}. {q}" if i % 2 else f"- {q}" for i, q in enumerate(TIER1 + TIER2 + TIER3, start=1)]
        shown = review_module.paste_draft(CATEGORY_ID, "\n\n".join(lines) + "\n\n", None, "founder")
        self.assertEqual([q["question"] for q in shown["questions"]], TIER1 + TIER2 + TIER3)

    def test_the_wrong_number_of_lines_is_refused_with_the_count(self):
        self.approve()
        with self.assertRaises(review_module.BadQuestion) as caught:
            review_module.paste_draft(CATEGORY_ID, "\n".join(TIER1), None, "founder")
        self.assertEqual(str(caught.exception), "We need 15 questions, one on each line. You wrote 5.")
        self.assertIsNone(repo.get_draft(CATEGORY_ID))

    def test_a_question_that_breaks_a_rule_is_marked_with_the_reason_and_the_set_is_not_ready(self):
        self.approve()
        questions = TIER1 + TIER2 + TIER3
        questions[0] = "What is the best tool for monitoring scripts in 2026?"
        questions[11] = TIER3[0]  # the same competitor twice
        shown = review_module.paste_draft(CATEGORY_ID, "\n".join(questions), None, "founder")
        self.assertFalse(shown["ready"])
        self.assertEqual(shown["questions"][0]["issues"], ["contains a year"])
        self.assertTrue(any(i.startswith("uses a competitor that another question already uses") for i in shown["questions"][11]["issues"]))
        with self.assertRaises(review_module.ChecksFailed):
            review_module.approve(CATEGORY_ID, shown["revision"], "founder")

    def test_a_draft_that_exists_is_replaced_only_with_the_revision_of_the_page(self):
        self.approve()
        text = "\n".join(TIER1 + TIER2 + TIER3)
        first = review_module.paste_draft(CATEGORY_ID, text, None, "founder")
        with self.assertRaises(repo.DraftExists):
            review_module.paste_draft(CATEGORY_ID, text, None, "founder")
        with self.assertRaises(repo.StaleDraft):
            review_module.paste_draft(CATEGORY_ID, text, first["revision"] + 3, "founder")
        second = review_module.paste_draft(CATEGORY_ID, text, first["revision"], "founder")
        self.assertEqual((second["version"], second["revision"]), (first["version"], first["revision"] + 1))

    def test_the_questions_of_the_product_management_set_pass_every_rule(self):
        lines = [line for line in PRODUCT_MANAGEMENT.splitlines() if line.strip()]
        checks = review_module.check_set(lines, [1] * 5 + [2] * 5 + [3] * 5, [], list(PM_GROUPS) + ["Aha"], [], PM_GROUPS)
        self.assertEqual(checks["problems"], [])

    def test_a_name_inside_a_longer_name_is_the_longer_one_and_brackets_are_left_out_of_a_name(self):
        groups = {"Jira": [], "Jira Product Discovery (JPD)": [], "Bigin (by Zoho)": []}
        self.assertEqual(tq.plain_name("Jira Product Discovery (JPD)"), "Jira Product Discovery")
        self.assertEqual(tq.plain_name("Monday.com"), "Monday")
        self.assertEqual(tq.named_competitors("What is a good alternative to Jira Product Discovery for a team?", groups), ["Jira Product Discovery (JPD)"])
        self.assertEqual(tq.named_competitors("What is a good alternative to Jira for a team?", groups), ["Jira"])
        self.assertEqual(tq.named_competitors("Is there an alternative to Bigin that is cheaper?", groups), ["Bigin (by Zoho)"])

    def test_a_name_of_the_saved_list_with_a_domain_ending_is_not_blocked(self):
        lines = [line for line in PRODUCT_MANAGEMENT.splitlines() if line.strip()]
        groups = {**PM_GROUPS}
        groups.pop("Jira")
        groups["Monday.com"] = []
        lines[10] = "What is a good alternative to Monday.com for a small team that needs roadmaps and feedback in one tool?"
        checks = review_module.check_set(lines, [1] * 5 + [2] * 5 + [3] * 5, [], [n for g, a in groups.items() for n in (g, *a)], [], groups)
        self.assertEqual(checks["problems"], [])


def question_current_version() -> int:
    return repo.get_category(CATEGORY_ID)["current_version"]


class JobTests(ReviewCase):
    def approve(self):
        self.find()
        competitor_lists.review(CATEGORY_ID, ["Jscrambler", "Reflectiz", "Source Defense", "Cside", "Harmonic"], ["Cside", "Harmonic"], [], "founder")

    def run_worker(self, **replace):
        with patch.object(tq, "_ask", side_effect=replace.get("ask", _asker({1: [TIER1], 2: [TIER2]}))), \
             patch.object(tq, "ask_one", side_effect=replace.get("ask_one", _one())), \
             patch("shared.providers.deepseek_chat", side_effect=AssertionError("a real call")), \
             patch.object(tq.engine, "_call_deepseek_for_question_review", side_effect=replace.get("review", _pass)):
            return question_runner.run_once("worker-1")

    def test_a_job_makes_the_draft_and_the_page_can_see_the_progress(self):
        self.approve()
        job, created = jobs.enqueue(CATEGORY_ID, "make", "founder")
        self.assertTrue(created)
        seen = []
        original = jobs.set_progress
        with patch.object(jobs, "set_progress", side_effect=lambda *a: (seen.append(a[2]), original(*a))):
            self.assertEqual(self.run_worker(), "done")
        self.assertEqual(seen, list(range(1, 16)))
        done = jobs.latest(CATEGORY_ID)
        self.assertEqual((done.status, done.done, done.result), ("done", 15, {"made": 15, "missing": 0, "timed_out": False}))
        self.assertEqual(repo.get_draft(CATEGORY_ID)["questions"], TIER1 + TIER2 + TIER3)

    def test_a_double_click_shares_one_job_and_a_worker_that_runs_twice_makes_one_draft(self):
        self.approve()
        first, created = jobs.enqueue(CATEGORY_ID, "make", "founder")
        second, again = jobs.enqueue(CATEGORY_ID, "make", "founder")
        self.assertEqual((first.id, created, again), (second.id, True, False))
        self.assertEqual(self.run_worker(), "done")
        self.assertIsNone(self.run_worker())  # nothing waits any more
        self.assertEqual(len([r for r in repo.list_reviews(CATEGORY_ID) if r["action"] == "draft_created"]), 1)
        # A new job is allowed once the old one ended.
        self.assertTrue(jobs.enqueue(CATEGORY_ID, "make", "founder")[1])

    def test_a_job_that_cannot_succeed_fails_at_once_with_a_plain_sentence(self):
        self.find()  # the list is not saved
        jobs.enqueue(CATEGORY_ID, "make", "founder")
        self.assertEqual(self.run_worker(), "failed")
        self.assertEqual(jobs.latest(CATEGORY_ID).error_reason, "The list of competitors has not been reviewed yet. Please review it first.")

    def test_a_job_with_an_old_page_fails_and_the_draft_stays(self):
        self.approve()
        review_module.paste_draft(CATEGORY_ID, "\n".join(TIER1 + TIER2 + TIER3), None, "founder")
        jobs.enqueue(CATEGORY_ID, "remake", "founder", 9)
        self.assertEqual(self.run_worker(), "failed")
        self.assertEqual(jobs.latest(CATEGORY_ID).error_reason, "Someone changed this draft. Please reload the page and look again.")
        self.assertEqual(repo.get_draft(CATEGORY_ID)["revision"], 0)

    def test_a_service_that_fails_is_tried_once_more_and_then_the_job_fails(self):
        self.approve()
        jobs.enqueue(CATEGORY_ID, "make", "founder")
        with patch.object(review_module, "make_draft", side_effect=OSError("boom")), patch.object(question_runner, "RETRY_DELAY", timedelta(seconds=0)):
            self.assertEqual(question_runner.run_once("w"), "retry")
            self.assertEqual(question_runner.run_once("w"), "failed")
        self.assertEqual(jobs.latest(CATEGORY_ID).error_reason, question_runner.REASON_TOO_MANY_TRIES)

    def test_a_refused_key_fails_the_job_at_once(self):
        self.approve()
        jobs.enqueue(CATEGORY_ID, "make", "founder")

        def refused(*args, **kwargs):
            raise providers.ProviderAuthError("deepseek", 401)

        self.assertEqual(self.run_worker(ask=refused), "failed")
        self.assertEqual(jobs.latest(CATEGORY_ID).error_reason, question_runner.REASON_PROVIDER)

    def test_a_job_whose_worker_is_lost_goes_back_in_the_queue(self):
        self.approve()
        job, _ = jobs.enqueue(CATEGORY_ID, "make", "founder")
        self.assertEqual(jobs.claim_next("lost-worker").id, job.id)
        later = jobs.latest(CATEGORY_ID)
        self.assertEqual(later.status, "running")
        stale = jobs.requeue_stale(timedelta(seconds=-1), 2, "gone")
        self.assertEqual(stale, [job.id])
        self.assertEqual(jobs.latest(CATEGORY_ID).status, "queued")
        with self.assertRaises(jobs.LostJob):
            jobs.finish(job.id, "lost-worker", {})


class RouteTests(ReviewCase):
    def setUp(self):
        super().setUp()
        patcher = patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def api(self, method, path, body=None, token="secret"):
        return call(api_main.app, method, f"/api/admin/question-sets{path}", body, {"X-Admin-Token": token} if token is not None else None)

    def test_the_paste_route_makes_the_draft_and_says_what_is_wrong_in_chinese(self):
        self.approve_names()
        base = f"/categories/{CATEGORY_ID}/draft/paste"
        self.assertEqual(self.api("POST", base, {"text": "x"}, token=None)[0], 401)
        status, _, body = self.api("POST", base, {"text": "\n".join(TIER1), "actor": "founder"})
        self.assertEqual((status, body["detail"]), (422, "需要 15 道题，一行一道。你写了 5 道。"))
        status, _, made = self.api("POST", base, {"text": "\n".join(TIER1 + TIER2 + TIER3), "actor": "founder"})
        self.assertEqual((status, made["draft"]["ready"]), (201, True))
        status, _, body = self.api("POST", base, {"text": "\n".join(TIER1 + TIER2 + TIER3), "actor": "founder"})
        self.assertEqual((status, body["detail"]), (409, "这个行业已经有一份草稿。请先批准它，或者不要它。"))

    def test_the_job_failure_is_shown_in_chinese_in_the_draft_answer(self):
        self.find()
        status, _, body = self.api("POST", f"/categories/{CATEGORY_ID}/draft", {"actor": "founder"})
        self.assertEqual((status, body["detail"]), (409, "竞品名单还没保存过。请先保存。"))
        self.approve_names()
        self.api("POST", f"/categories/{CATEGORY_ID}/draft", {"actor": "founder"})
        review_module  # the job fails when a draft appears first
        review_module.paste_draft(CATEGORY_ID, "\n".join(TIER1 + TIER2 + TIER3), None, "founder")
        self.assertEqual(question_runner.run_once("w"), "failed")
        shown = self.api("GET", f"/categories/{CATEGORY_ID}/draft")[2]
        self.assertEqual((shown["job"]["status"], shown["job"]["error"]), ("failed", "这个行业已经有一份草稿。请先批准它，或者不要它。"))


if __name__ == "__main__":
    unittest.main()
