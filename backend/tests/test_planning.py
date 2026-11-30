"""
Task planning from a saved diagnosis: the rules, a stable result, the gaps that no task type covers, and writing the tasks
once. The fixture is a saved real diagnosis of feroot.com (the answers and page fingerprints are cut out, nothing personal
is in it).
"""

import copy
import json
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import planning
from shared import outbound_http, task_states
from shared.db.repositories import tasks
from tests._db import DatabaseTestCase
from tests.test_providers import FakeProviders

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "feroot_diagnosis.json").read_text())


def _result(**changes) -> dict:
    result = copy.deepcopy(FIXTURE)
    result.update(changes)
    return result


def _layer(name, pages, **extra):
    return {"layer": name, "pages": pages, "citations": sum(p.get("citations", 0) for p in pages), "domains": [], "pages_not_checked": 0, "unknown_pages": [], **extra}


def _page(url, citations=1, mentions=False, status="checked"):
    return {"url": url, "citations": citations, "mentions_you": mentions, "status": status, "title": f"Title of {url}"}


def _quiet_result(layers=None, readiness=80) -> dict:
    """A diagnosis with nothing to fix: the website is used and ready, every opened page mentions the company."""
    layers = layers if layers is not None else [
        _layer("own_site", [_page(f"acme.com/p{i}", 2, True) for i in range(5)]),
        _layer("lists", [_page("list.example/best", 3, True)]),
    ]
    return {
        "company_name": "Acme", "domain": "acme.com", "competitor_comparison": None,
        "source_layers": {"layers": layers, "total_answers": 15},
        "site_readiness": {"items": [{"key": k, "name": k, "score": readiness} for k in ("topic_relevance", "evidence_density", "content_recency", "technical_readability")]},
    }


class PlanOfARealDiagnosisTests(unittest.TestCase):
    def setUp(self):
        self.plan = planning.plan_tasks(FIXTURE, "diag-1")

    def test_the_list_is_what_the_rules_give_for_feroot(self):
        counts = {}
        for task in self.plan.tasks:
            counts[task.kind] = counts.get(task.kind, 0) + 1
        self.assertEqual(counts, {"list-inclusion": 5, "pages-for-ai": 1, "comparison-page": 3, "article-inclusion": 3})
        self.assertEqual([(t.kind, t.priority) for t in self.plan.tasks][:6], [
            ("list-inclusion", 72), ("list-inclusion", 63), ("list-inclusion", 63), ("list-inclusion", 63), ("pages-for-ai", 61), ("list-inclusion", 54),
        ])
        first = self.plan.tasks[0]
        self.assertEqual(first.title, "Get Feroot into a list on kant.dev")
        self.assertIn("kant.dev/en/blog/best-free-cookie-scanners 3 times in 15 answers", first.reason)
        self.assertIn("does not mention Feroot", first.reason)

    def test_the_own_site_task_names_the_checks_that_are_low_and_no_readability_task_is_made_at_70(self):
        site = next(t for t in self.plan.tasks if t.kind == "pages-for-ai")
        self.assertIn("Up to date 40", site.reason)
        self.assertIn("Has real numbers and proof 45", site.reason)
        self.assertIn("Answers customer questions 60", site.reason)
        self.assertNotIn("Easy for AI to read", site.reason)  # 70 is not below 70
        self.assertFalse([t for t in self.plan.tasks if t.kind == "ai-readability-fix"])

    def test_competitors_come_from_the_product_pages_AI_cited_most(self):
        names = [t.evidence["competitor"] for t in self.plan.tasks if t.kind == "comparison-page"]
        self.assertEqual(names, ["scriptmonitoring.com", "captaincompliance.com", "cookiebot.com"])

    def test_every_task_has_a_reason_an_effect_a_cost_estimate_a_priority_and_a_key(self):
        for task in self.plan.tasks:
            self.assertTrue(task.reason and task.expected_effect and task.title)
            self.assertEqual(task.cost_estimate_usd, planning.COST_ESTIMATE_USD[task.kind])
            self.assertTrue(task.key.startswith(f"diag-1:{task.kind}:"))
            content = task.content()
            self.assertTrue(content["cost_is_estimate"])
            self.assertEqual(content["priority_formula"], planning.PRIORITY_FORMULA)
        self.assertEqual(len({t.key for t in self.plan.tasks}), len(self.plan.tasks))

    def test_the_priority_follows_the_formula_and_the_order_is_by_priority(self):
        for task in self.plan.tasks:
            self.assertEqual(task.priority, round(planning.BASE_PRIORITY[task.kind] * (0.5 + 0.5 * task.strength)))
            self.assertGreaterEqual(task.priority, planning.BASE_PRIORITY[task.kind] / 2)
        keys = [(-t.priority, t.kind, t.title) for t in self.plan.tasks]
        self.assertEqual(keys, sorted(keys))
        # a page cited 3 times: strength 3/5, base 90
        self.assertEqual(self.plan.tasks[0].priority, round(90 * (0.5 + 0.5 * 0.6)))

    def test_gaps_without_a_task_type_are_listed_with_the_reason(self):
        gaps = {u["gap"]: u for u in self.plan.unhandled}
        self.assertIn("There is no task type for this", gaps["Other companies' product pages"]["reason"])
        self.assertIn("Reference sites", gaps)
        self.assertIn("Best tools lists: pages we could not check", gaps)
        self.assertIn("We do not know if these pages mention you", gaps["Guides and articles: pages we could not check"]["reason"])
        self.assertIn("17", gaps["Best tools lists: pages we could not check"]["detail"])

    def test_the_same_input_gives_the_identical_plan_and_the_input_is_not_changed(self):
        before = copy.deepcopy(FIXTURE)
        again = planning.plan_tasks(FIXTURE, "diag-1")
        self.assertEqual(again, self.plan)
        self.assertEqual(json.dumps([t.content() for t in again.tasks]), json.dumps([t.content() for t in self.plan.tasks]))
        self.assertEqual(FIXTURE, before)
        self.assertEqual(planning.plan_tasks(copy.deepcopy(FIXTURE), "diag-1"), self.plan)

    def test_planning_makes_no_outside_call(self):
        with patch.object(outbound_http, "post", side_effect=AssertionError("a call was made")), \
             patch.object(outbound_http, "get", side_effect=AssertionError("a call was made")):
            planning.plan_tasks(FIXTURE, "diag-2")


class RuleTests(unittest.TestCase):
    def test_no_gap_means_no_task_and_nothing_unhandled(self):
        plan = planning.plan_tasks(_quiet_result(), "d")
        self.assertEqual((plan.tasks, plan.unhandled), ([], []))

    def test_each_kind_of_page_has_its_own_limit_and_ignores_pages_that_mention_the_company(self):
        def pages(prefix, n):
            return [_page(f"{prefix}{i}.example/page", citations=10 - i) for i in range(n)] + [_page(f"{prefix}-yes.example/page", 99, True)]

        layers = [
            _layer("own_site", [_page(f"acme.com/p{i}", 1, True) for i in range(3)]),
            _layer("lists", pages("l", 8)), _layer("guides", pages("g", 8)),
            _layer("review_media", pages("r", 8)), _layer("community", pages("c", 8)),
        ]
        plan = planning.plan_tasks(_quiet_result(layers), "d")
        counts = {}
        for t in plan.tasks:
            counts[t.kind] = counts.get(t.kind, 0) + 1
        self.assertEqual(counts, {"list-inclusion": 5, "article-inclusion": 3, "review-site-profile": 3, "community-answer-draft": 3})
        self.assertFalse([t for t in plan.tasks if "-yes." in t.reason])  # a page that mentions the company is no gap
        lists = [t.evidence["url"] for t in plan.tasks if t.kind == "list-inclusion"]
        self.assertEqual(lists, [f"l{i}.example/page" for i in range(5)])  # most cited first

    def test_pages_we_could_not_open_make_no_task(self):
        layers = [_layer("own_site", [_page(f"acme.com/p{i}", 1, True) for i in range(3)]),
                  _layer("lists", [_page("x.example/a", 5, None, "unknown"), _page("y.example/b", 5, None, "not_checked")], pages_not_checked=1, unknown_pages=[{"url": "x.example/a"}])]
        plan = planning.plan_tasks(_quiet_result(layers), "d")
        self.assertEqual(plan.tasks, [])
        self.assertEqual([u["gap"] for u in plan.unhandled], ["Best tools lists: pages we could not check"])

    def test_the_same_page_in_two_forms_is_one_task_with_the_uses_added(self):
        layers = [_layer("own_site", [_page(f"acme.com/p{i}", 1, True) for i in range(3)]),
                  _layer("lists", [_page("https://www.x.example/best/", 2), _page("x.example/best", 1)])]
        plan = planning.plan_tasks(_quiet_result(layers), "d")
        self.assertEqual(len(plan.tasks), 1)
        self.assertEqual(plan.tasks[0].evidence["citations"], 3)

    def test_few_own_pages_or_a_low_check_ask_for_pages_for_ai(self):
        few = _quiet_result([_layer("own_site", [_page("acme.com/a", 1, True)])])
        task = planning.plan_tasks(few, "d").tasks[0]
        self.assertEqual((task.kind, task.priority), ("pages-for-ai", round(85 * (0.5 + 0.5 * (2 / 3)))))
        self.assertIn("AI used 1 page of your website in 15 answers", task.reason)
        none = _quiet_result([_layer("own_site", [])])
        self.assertEqual(planning.plan_tasks(none, "d").tasks[0].priority, 85)  # AI never used the website: full strength
        low = _quiet_result()
        low["site_readiness"]["items"][1]["score"] = 69
        self.assertEqual(planning.plan_tasks(low, "d").tasks[0].kind, "pages-for-ai")
        edge = _quiet_result(readiness=70)
        self.assertEqual(planning.plan_tasks(edge, "d").tasks, [])  # 70 is fine

    def test_a_check_with_no_score_is_not_a_gap(self):
        result = _quiet_result()
        result["site_readiness"]["items"][0]["score"] = None
        self.assertEqual(planning.plan_tasks(result, "d").tasks, [])

    def test_a_low_readability_score_makes_a_readability_task(self):
        result = _quiet_result()
        result["site_readiness"]["items"][3]["score"] = 35
        kinds = [t.kind for t in planning.plan_tasks(result, "d").tasks]
        self.assertEqual(sorted(kinds), ["ai-readability-fix", "pages-for-ai"])
        fix = next(t for t in planning.plan_tasks(result, "d").tasks if t.kind == "ai-readability-fix")
        self.assertEqual(fix.priority, round(80 * (0.5 + 0.5 * 0.5)))

    def test_the_competitors_the_person_named_come_first(self):
        result = _quiet_result([_layer("own_site", [_page("acme.com/a", 1, True)]), _layer("product_pages", [], domains=[
            {"domain": "big.example", "citations": 9}, {"domain": "small.example", "citations": 1}, {"domain": "acme.com", "citations": 4}])])
        result["competitor_comparison"] = {"entries": [
            {"name": "Acme", "domain": "acme.com", "is_you": True, "mentions": 5},
            {"name": "HubSpot", "domain": "", "is_you": False, "mentions": 7},
            {"name": "Silent", "domain": "", "is_you": False, "mentions": 0},
        ]}
        names = [t.evidence["competitor"] for t in planning.plan_tasks(result, "d").tasks if t.kind == "comparison-page"]
        self.assertEqual(names, ["HubSpot", "big.example", "small.example"])  # not the customer, not one that was never named

    def test_no_comparison_page_is_asked_for_when_the_own_site_is_fine(self):
        result = _quiet_result()
        result["source_layers"]["layers"].append(_layer("product_pages", [], domains=[{"domain": "big.example", "citations": 9}]))
        self.assertEqual([t for t in planning.plan_tasks(result, "d").tasks if t.kind == "comparison-page"], [])

    def test_a_result_with_no_layers_at_all_does_not_break_planning(self):
        plan = planning.plan_tasks({"company_name": "A", "domain": "a.com"}, "d")
        self.assertEqual([t.kind for t in plan.tasks], ["pages-for-ai"])  # nothing of the website was seen


def _answers(*entries):
    """The citation dimension of a result: each entry is (question, mention_rate, cited addresses of one answer)."""
    details = {"per_query_results": [
        {"query": q, "mention_rate": rate, "runs": [{"status": "ok", "all_citations": urls}]} for q, rate, urls in entries]}
    return [{"dimension": "citation_visibility", "score": 10, "details": details}]


class WritingInputTests(unittest.TestCase):
    """What planning puts in the task so that the writer has a real question and real pages. Plain rules, no model."""

    QUESTIONS = ["Which tool fits a bank?", "What is cheapest?", "Which tool is easiest to set up?"]

    def _result(self, **changes):
        dimensions = _answers(
            (self.QUESTIONS[0], 0.0, ["https://lists.example/best-tools", "https://rival.com/pricing", "https://rival.com/pricing/", "https://acme.com/blog"]),
            (self.QUESTIONS[1], 0.5, ["https://lists.example/best-tools", "https://lists.example/other", "https://rival.com/vs"]),
            (self.QUESTIONS[2], 0.0, ["https://lists.example/best-tools", "https://rival.com/setup", "https://rival.com/pricing"]),
        )
        layers = [_layer("lists", [_page("lists.example/best-tools", 3), _page("lists.example/other", 1)]), _layer("own_site", [_page("acme.com/a", 1, True)])]
        result = {**_quiet_result(layers=layers), "company_name": "Acme", "domain": "acme.com", "dimensions": dimensions,
                  "competitor_comparison": {"entries": [{"name": "Rival", "domain": "rival.com", "mentions": 3, "is_you": False}]}}
        result.update(changes)
        return result

    def _tasks(self, result=None):
        return {t.kind: t for t in planning.plan_tasks(result or self._result(), "d1").tasks}

    def test_a_task_about_a_cited_page_gets_the_question_that_cited_it_most_and_the_page(self):
        content = next(t.content() for t in planning.plan_tasks(self._result(), "d1").tasks if t.evidence.get("url") == "lists.example/best-tools")
        self.assertEqual(content["main_question"], self.QUESTIONS[1])  # cited once in each answer: the tie goes to the question text order
        self.assertEqual(content["pages"], ["https://lists.example/best-tools"])
        self.assertEqual(content["page_titles"], {"https://lists.example/best-tools": "Title of lists.example/best-tools"})

    def test_the_own_site_task_gets_the_question_with_no_mention_that_cited_the_most_other_pages_and_all_questions(self):
        content = self._tasks()["pages-for-ai"].content()
        self.assertEqual(content["main_question"], self.QUESTIONS[0])
        self.assertEqual(content["pages"], ["https://rival.com/pricing", "https://lists.example/best-tools"])
        self.assertEqual(content["buyer_questions"], self.QUESTIONS)

    def test_a_comparison_task_gets_the_pages_of_the_competitor_that_AI_cited_and_the_question_that_cited_them_most(self):
        content = self._tasks()["comparison-page"].content()
        self.assertEqual(content["evidence"]["competitor_pages"], ["https://rival.com/pricing", "https://rival.com/setup", "https://rival.com/vs"])
        self.assertEqual(content["main_question"], self.QUESTIONS[0])
        self.assertEqual(content["buyer_questions"], self.QUESTIONS)
        self.assertNotIn("pages", content)

    def test_a_result_without_saved_answers_still_plans_and_the_new_parts_are_left_out(self):
        content = self._tasks(self._result(dimensions=[]))["pages-for-ai"].content()
        for key in ("main_question", "pages", "buyer_questions"):
            self.assertNotIn(key, content)

    def test_the_same_result_gives_the_same_input(self):
        first = [t.content() for t in planning.plan_tasks(self._result(), "d1").tasks]
        second = [t.content() for t in planning.plan_tasks(copy.deepcopy(self._result()), "d1").tasks]
        self.assertEqual(first, second)


class WritingThePlanTests(FakeProviders):
    def setUp(self):
        super().setUp()
        self.workspace = self.make_workspace(None)
        self.plan = planning.plan_tasks(FIXTURE, "diag-1")

    def _count(self, workspace):
        from sqlalchemy import text

        from shared.db.session import session_scope

        with session_scope() as session:
            return session.execute(text("SELECT count(*) FROM tasks WHERE workspace_id = :w"), {"w": workspace}).scalar_one()

    def test_the_tasks_are_written_as_proposed_for_the_workspace(self):
        added, existed = planning.save_plan(self.workspace, self.plan)
        self.assertEqual((len(added), existed), (len(self.plan.tasks), 0))
        self.assertTrue(all(t.status == task_states.PROPOSED and t.workspace_id == self.workspace for t in added))
        first = tasks.get(added[0].id)
        self.assertEqual((first.kind, first.title), (self.plan.tasks[0].kind, self.plan.tasks[0].title))
        self.assertEqual(first.content["priority"], self.plan.tasks[0].priority)
        self.assertEqual(first.content["cost_estimate_usd"], 0.40)
        self.assertTrue(first.content["cost_is_estimate"])
        self.assertIn("created", [line["event"] for line in tasks.log_lines(first.id)])

    def test_planning_the_same_diagnosis_again_adds_nothing(self):
        planning.save_plan(self.workspace, self.plan)
        added, existed = planning.save_plan(self.workspace, planning.plan_tasks(FIXTURE, "diag-1"))
        self.assertEqual((added, existed), ([], len(self.plan.tasks)))
        self.assertEqual(self._count(self.workspace), len(self.plan.tasks))

    def test_two_plans_at_the_same_moment_make_one_set(self):
        results = []
        threads = [threading.Thread(target=lambda: results.append(planning.save_plan(self.workspace, self.plan))) for _ in range(5)]
        [t.start() for t in threads]
        [t.join(20) for t in threads]
        self.assertEqual(self._count(self.workspace), len(self.plan.tasks))
        self.assertEqual(sum(len(added) for added, _ in results), len(self.plan.tasks))

    def test_another_diagnosis_and_another_workspace_get_their_own_tasks(self):
        planning.save_plan(self.workspace, self.plan)
        planning.save_plan(self.workspace, planning.plan_tasks(FIXTURE, "diag-2"))
        self.assertEqual(self._count(self.workspace), 2 * len(self.plan.tasks))
        other = self.make_workspace(None)
        planning.save_plan(other, self.plan)
        self.assertEqual(self._count(other), len(self.plan.tasks))

    def test_a_task_without_a_workspace_is_refused_and_an_empty_plan_writes_nothing(self):
        with self.assertRaises(ValueError):
            planning.save_plan(None, self.plan)
        self.assertEqual(planning.save_plan(self.workspace, planning.Plan([], [])), ([], 0))
        self.assertEqual(self._count(self.workspace), 0)


if __name__ == "__main__":
    unittest.main()
