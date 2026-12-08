"""
Reports prepared for companies that did not ask for them (T4.18): the page of /admin, the cost the team confirms, the budget that is not the
free budget, the share link, and the count of opens. The models and the web are not called: the diagnosis itself is a stored result or a queued job.
"""

import copy
import json
import re
import unittest
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import func, select

from agent.first_steps import first_steps
from api import abuse
from api import main as api_main
from api import prospect_routes
from shared.db.models import ApiCallLog, DiagnosisJob, ProspectReport, UsageCounter
from shared.db.repositories import categories, jobs, prospects, question_sets, results, usage
from shared.db.session import session_scope
from tests._asgi import call
from tests.test_login import OWNER, LoginCase
from tests.test_planning import _quiet_result

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "feroot_diagnosis.json").read_text())
QUESTIONS = [f"Which tool number {n} should a team of {n} people choose for its zone{n}?" for n in range(1, 16)]
TOKEN = re.compile(r"^[A-Za-z0-9_-]{43}$")


def count(model) -> int:
    with session_scope() as session:
        return session.scalar(select(func.count()).select_from(model))


def a_result(name="Acme Demo", domain="acme.example") -> dict:
    result = copy.deepcopy(FIXTURE)
    result.update({"company_name": name, "domain": domain})
    result["competitor_comparison"] = {"entries": [
        {"name": name, "is_you": True, "mentions": 5, "total": 15},
        {"name": "Rival One", "is_you": False, "mentions": 3, "total": 15},
        {"name": "Rival Two", "is_you": False, "mentions": 0, "total": 15},
    ]}
    return result


class ProspectCase(LoginCase):
    def setUp(self):
        super().setUp()
        for target in ("api.prospect_routes.settings", "api.diagnose_routes.settings"):
            patcher = patch(target, self.settings)
            patcher.start()
            self.addCleanup(patcher.stop)
        self.kind = question_sets.create_category("Script safety", "Tools that watch scripts.", {"questions": QUESTIONS, "status": "frozen"})
        self.ws = self.new_workspace("Acme Demo", "acme.example")
        self.founder = self.sign_in(OWNER)
        self.member = self.sign_in("ana@acme.example", [self.ws])

    def send(self, cookie, method, path, body=None):
        return call(api_main.app, method, path, body, headers={"cookie": cookie} if cookie else None)

    def estimate(self, *lines, kind=None):
        return self.send(self.founder, "POST", "/api/admin/prospects/estimate", {"rows": [{"line": l, "category_id": kind or self.kind} for l in lines]})

    def start_batch(self, *lines, confirmed=10.0, kind=None):
        return self.send(self.founder, "POST", "/api/admin/prospects", {"rows": [{"line": l, "category_id": kind or self.kind} for l in lines], "confirmed_usd": confirmed})

    def report_of(self, domain):
        return next(r for r in prospects.list_reports() if r["domain"] == domain)

    def store_result(self, diagnosis_id, domain="acme.example", name="Acme Demo"):
        results.add_result(domain, a_result(name, domain), timedelta(days=7), diagnosis_id)
        # What the worker does when it finishes: the job is done.
        with session_scope() as session:
            job = session.get(DiagnosisJob, diagnosis_id)
            if job is not None:
                job.status = "done"

    def open_link(self, report, d=None, token=None):
        return call(api_main.app, "GET", f"/api/reports/{token or report['token']}?d={d or report['diagnosis_id']}")[2]


class OnlyOwnersTests(ProspectCase):
    def test_a_member_and_a_signed_out_visitor_cannot_use_any_prospect_route(self):
        for method, path, body in (
            ("GET", "/api/admin/prospects", None), ("GET", "/api/admin/prospects/kinds", None), ("POST", "/api/admin/prospects/estimate", {"rows": []}),
            ("POST", "/api/admin/prospects", {"rows": [{"line": "acme.example", "category_id": self.kind}], "confirmed_usd": 5}), ("POST", "/api/admin/prospects/1/close", None),
        ):
            self.assertEqual(self.send(self.member, method, path, body)[0], 403, path)
            self.assertIn(self.send(None, method, path, body)[0], (401, 503), path)
        self.assertEqual(count(DiagnosisJob), 0)
        self.assertEqual(count(ProspectReport), 0)

    def test_an_owner_reads_the_kinds_with_an_approved_question_set(self):
        status, _, body = self.send(self.founder, "GET", "/api/admin/prospects/kinds")
        self.assertEqual((status, [k["category_id"] for k in body["kinds"]]), (200, [self.kind]))


class CostAndRowsTests(ProspectCase):
    def test_the_list_is_checked_and_priced_without_spending_anything(self):
        with patch.object(prospect_routes, "get_cached_result_with_id", lambda d: ("x", {}) if d == "stored.example" else None):
            status, _, body = self.estimate("acme.example, Acme Demo", "not a website", "https://www.beta.example/pricing", "stored.example", "ACME.example")
        self.assertEqual(status, 200)
        rows = {r["line"]: r for r in body["rows"]}
        self.assertEqual(rows["not a website"]["problem"], "bad_address")
        self.assertEqual(rows["ACME.example"]["problem"], "repeated")
        self.assertEqual(rows["acme.example, Acme Demo"]["company_name"], "Acme Demo")
        self.assertEqual(rows["https://www.beta.example/pricing"]["domain"], "beta.example")
        self.assertEqual(rows["https://www.beta.example/pricing"]["company_name"], "Beta")
        self.assertTrue(rows["stored.example"]["reused"])
        # Two new diagnoses at the default average cost of 0.20 dollars. The stored one is free.
        self.assertEqual((body["new"], body["reused"], body["total_usd"]), (2, 1, 0.4))
        self.assertEqual((count(DiagnosisJob), count(ProspectReport), count(UsageCounter)), (0, 0, 0))

    def test_a_kind_without_an_approved_set_is_not_accepted(self):
        _, _, body = self.estimate("acme.example", kind="not-a-kind")
        self.assertEqual(body["rows"][0]["problem"], "unknown_kind")
        status, _, answer = self.start_batch("acme.example", kind="not-a-kind")
        self.assertEqual(status, 422)
        self.assertEqual(count(DiagnosisJob), 0)

    def test_more_than_fifty_lines_and_an_empty_list_are_refused(self):
        self.assertEqual(self.estimate(*[f"site{n}.example" for n in range(51)])[0], 422)
        self.assertEqual(self.start_batch(*[f"site{n}.example" for n in range(51)])[0], 422)
        self.assertEqual(self.start_batch()[0], 422)
        self.assertEqual(count(DiagnosisJob), 0)

    def test_a_cost_the_person_did_not_see_is_refused_and_nothing_is_queued(self):
        status, _, _ = self.start_batch("acme.example", "beta.example", confirmed=0.1)
        self.assertEqual(status, 409)
        self.assertEqual((count(DiagnosisJob), count(ProspectReport)), (0, 0))

    def test_the_budget_of_the_day_stops_a_list_that_would_pass_it(self):
        with patch("api.prospect_routes.settings", replace(self.settings, prospect_daily_budget_usd=0.3)):
            status, _, _ = self.start_batch("acme.example", "beta.example")
        self.assertEqual(status, 429)
        self.assertEqual(count(DiagnosisJob), 0)


class StartingTests(ProspectCase):
    def test_two_starts_at_the_same_moment_cannot_both_pass_the_budget_of_the_day(self):
        from concurrent.futures import ThreadPoolExecutor
        from api.auth import Person
        from fastapi import HTTPException
        with patch("api.prospect_routes.settings", replace(self.settings, prospect_daily_budget_usd=0.3)):
            def go(domain):
                body = prospect_routes.StartBody(rows=[prospect_routes.Row(line=f"{domain}.example", category_id=self.kind)], confirmed_usd=1.0)
                try:
                    return prospect_routes._start(body, Person("owner", None))
                except HTTPException as error:
                    return error.status_code
            with ThreadPoolExecutor(max_workers=2) as pool:
                outcomes = list(pool.map(go, ["one", "two"]))
        self.assertEqual(sorted(str(o) if not isinstance(o, dict) else "ok" for o in outcomes), ["429", "ok"])
        self.assertEqual(count(DiagnosisJob), 1)

    def test_a_new_site_is_queued_as_a_prospect_job_with_a_link_and_takes_no_free_place(self):
        with patch.object(abuse, "verify_turnstile") as turnstile:
            status, _, body = self.start_batch("acme.example, Acme Demo")
        self.assertEqual(status, 200)
        self.assertEqual(body["rows"][0]["problem"], None)
        turnstile.assert_not_called()
        with session_scope() as session:
            job = session.scalars(select(DiagnosisJob)).one()
        self.assertEqual((job.source, job.status, job.domain, job.company_name), ("prospect", "queued", "acme.example", "Acme Demo"))
        # The free page's places per IP are not used, and the site was sorted into the kind the person picked.
        self.assertEqual(count(UsageCounter), 0)
        self.assertEqual(categories.get_assignment("acme.example")["category_id"], self.kind)
        report = self.report_of("acme.example")
        self.assertEqual(report["diagnosis_id"], job.id)
        self.assertRegex(report["token"], TOKEN)

    def test_pressing_the_button_twice_gives_one_job_and_one_report(self):
        self.start_batch("acme.example")
        self.start_batch("acme.example")
        self.assertEqual((count(DiagnosisJob), count(ProspectReport)), (1, 1))

    def test_a_site_with_a_stored_result_costs_nothing_and_is_not_queued(self):
        diagnosis_id = str(uuid.uuid4())
        self.store_result(diagnosis_id)
        with patch.object(prospect_routes, "get_cached_result_with_id", lambda d: (diagnosis_id, a_result())):
            status, _, body = self.start_batch("acme.example", confirmed=0)
        self.assertEqual((status, body["total_usd"], body["reused"]), (200, 0.0, 1))
        self.assertEqual(count(DiagnosisJob), 0)
        self.assertEqual(self.report_of("acme.example")["diagnosis_id"], diagnosis_id)

    def test_a_site_that_was_sorted_before_keeps_its_kind(self):
        other = question_sets.create_category("Other kind", "Something else.", {"questions": QUESTIONS, "status": "frozen"})
        categories.add_assignment("acme.example", {"category_id": other, "company_name": "Acme Demo"})
        self.start_batch("acme.example")
        self.assertEqual(self.report_of("acme.example")["category_id"], other)

    def test_the_daily_limit_of_an_engine_stops_the_rows_over_it_and_not_the_others(self):
        with patch.object(prospect_routes, "jobs") as queue:
            queue.DailyLimitReached = jobs.DailyLimitReached
            queue.enqueue.side_effect = jobs.DailyLimitReached("vertex_gemini", 10)
            status, _, body = self.start_batch("acme.example")
        self.assertEqual(status, 200)
        self.assertEqual(body["rows"][0]["problem"], "limit_today")
        self.assertEqual(count(ProspectReport), 0)


class BudgetsAreSeparateTests(ProspectCase):
    def add_call(self, job_id, cost):
        with session_scope() as session:
            session.add(ApiCallLog(diagnosis_id=job_id, provider="perplexity", status="ok", cost_usd=Decimal(cost)))

    def test_the_cost_of_a_prospect_job_never_counts_against_the_free_budget(self):
        free, _ = jobs.enqueue("k-free", "Free Co", "free.example", [], "fake", None)
        prospect, _ = jobs.enqueue("k-prospect", "Pros Co", "pros.example", [], "fake", None, source="prospect")
        waiting, _ = jobs.enqueue("k-waiting", "Wait Co", "wait.example", [], "fake", None, source="prospect")
        self.add_call(free.id, "0.50")
        self.add_call(prospect.id, "1.25")
        self.assertEqual(usage.free_spend_today(), Decimal("0.5"))
        self.assertEqual(usage.free_spend_today(source="prospect"), Decimal("1.25"))
        # A queued prospect job is not in the estimate of the free jobs in flight, and the other way round.
        self.assertEqual(usage.in_flight_estimate(), Decimal("0"))
        self.assertGreater(usage.in_flight_estimate("prospect"), 0)
        self.assertIsNotNone(waiting)

    def test_a_visitor_is_not_refused_because_the_team_spent_the_day(self):
        prospect, _ = jobs.enqueue("k-prospect", "Pros Co", "pros.example", [], "fake", None, source="prospect")
        self.add_call(prospect.id, "99")
        with patch.object(abuse, "verify_turnstile"):
            key = abuse.guard_new_diagnosis("token", "203.0.113.9")
        self.assertTrue(key)


class ShareLinkTests(ProspectCase):
    def made(self, domain="acme.example", name="Acme Demo"):
        self.start_batch(f"{domain}, {name}")
        report = self.report_of(domain)
        self.store_result(report["diagnosis_id"], domain, name)
        return report

    def test_links_are_random_and_not_made_from_the_company(self):
        tokens = {self.made(f"site{n}.example", f"Site {n}")["token"] for n in range(5)}
        self.assertEqual(len(tokens), 5)
        for token in tokens:
            self.assertRegex(token, TOKEN)
            self.assertNotIn("site", token.lower())

    def test_an_open_is_counted_with_the_first_and_the_last_time_and_nothing_about_the_person(self):
        report = self.made()
        first = self.open_link(report)
        self.assertEqual((first["status"], first["company_name"], first["result"]["domain"]), ("ready", "Acme Demo", "acme.example"))
        self.open_link(report)
        self.open_link(report)
        row = self.report_of("acme.example")
        self.assertEqual(row["open_count"], 3)
        self.assertLessEqual(row["first_opened_at"], row["last_opened_at"])
        self.assertIsNotNone(row["first_opened_at"])
        columns = {c.name for c in ProspectReport.__table__.columns}
        self.assertFalse({"ip", "ip_hash", "user_agent", "email", "referer"} & columns)

    def test_two_opens_at_the_same_moment_are_both_counted(self):
        report = self.made()
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda _: prospects.record_open(report["token"]), range(16)))
        self.assertEqual(self.report_of("acme.example")["open_count"], 16)

    def test_the_first_time_stays_and_the_last_time_moves(self):
        report = self.made()
        early = datetime.now(timezone.utc) - timedelta(days=2)
        prospects.record_open(report["token"], now=early)
        prospects.record_open(report["token"])
        row = self.report_of("acme.example")
        self.assertEqual(row["first_opened_at"], early)
        self.assertGreater(row["last_opened_at"], early)

    def test_a_closed_link_says_expired_and_is_not_counted(self):
        report = self.made()
        self.open_link(report)
        status, _, row = self.send(self.founder, "POST", f"/api/admin/prospects/{report['id']}/close")
        self.assertEqual((status, row["link_status"]), (200, "closed"))
        answer = self.open_link(report)
        self.assertEqual(answer["status"], "expired")
        self.assertNotIn("result", answer)
        self.assertEqual(self.report_of("acme.example")["open_count"], 1)
        # Closing again changes nothing.
        closed_at = self.report_of("acme.example")["closed_at"]
        self.send(self.founder, "POST", f"/api/admin/prospects/{report['id']}/close")
        self.assertEqual(self.report_of("acme.example")["closed_at"], closed_at)

    def test_a_link_past_its_day_says_expired(self):
        report = self.made()
        with session_scope() as session:
            session.get(ProspectReport, report["id"]).expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
        self.assertEqual(self.open_link(report)["status"], "expired")
        self.assertEqual(self.report_of("acme.example")["open_count"], 0)

    def test_a_link_works_for_the_days_of_the_setting(self):
        report = self.made()
        days = (report["expires_at"] - report["created_at"]).days
        self.assertIn(days, (29, 30))

    def test_a_wrong_or_unknown_link_gets_the_same_answer_as_a_closed_one(self):
        report = self.made()
        self.send(self.founder, "POST", f"/api/admin/prospects/{report['id']}/close")
        closed = self.open_link(report)
        guesses = [
            self.open_link(report, token="a" * 43), self.open_link(report, token="short"), self.open_link(report, token="x" * 500),
            self.open_link(report, d=str(uuid.uuid4())), self.open_link(report, d="1"),
        ]
        for answer in guesses:
            self.assertEqual(answer, closed)

    def test_a_good_token_with_the_wrong_diagnosis_shows_nothing(self):
        report = self.made()
        other = str(uuid.uuid4())
        self.store_result(other, "other.example", "Other Co")
        self.assertEqual(self.open_link(report, d=other)["status"], "expired")
        self.assertEqual(self.report_of("acme.example")["open_count"], 0)

    def test_a_report_that_is_still_being_made_says_so_and_is_not_counted(self):
        self.start_batch("acme.example, Acme Demo")
        report = self.report_of("acme.example")
        answer = self.open_link(report)
        self.assertEqual((answer["status"], answer["company_name"]), ("preparing", "Acme Demo"))
        self.assertNotIn("result", answer)
        self.assertEqual(self.report_of("acme.example")["open_count"], 0)

    def test_the_page_gets_the_same_result_as_the_free_page_plus_the_contact_button_and_the_first_steps(self):
        report = self.made()
        shared = self.open_link(report)["result"]
        _, _, free = call(api_main.app, "GET", f"/api/diagnoses/{report['diagnosis_id']}")
        for key in ("dimensions", "source_bars", "site_readiness", "normal_range", "first_steps", "contact_url"):
            self.assertEqual(shared[key], free["result"][key], key)
        self.assertEqual(shared["contact_url"], f"mailto:{OWNER}")
        self.assertGreater(len(shared["first_steps"]), 0)
        self.assertLessEqual(len(shared["first_steps"]), 3)
        self.assertIsNone(shared["fresh_until"])

    def test_the_list_gives_the_status_the_numbers_the_link_and_the_opens(self):
        report = self.made()
        self.open_link(report)
        status, _, body = self.send(self.founder, "GET", "/api/admin/prospects")
        row = body["rows"][0]
        self.assertEqual(status, 200)
        self.assertEqual((row["status"], row["mentions"], row["total"], row["open_count"], row["link_status"]), ("done", 5, 15, 1, "working"))
        self.assertEqual(row["link"], f"/?d={report['diagnosis_id']}&t={report['token']}")
        self.assertIsNotNone(row["first_opened_at"])
        self.assertIsNotNone(row["last_opened_at"])
        self.assertEqual((row["competitors"], row["competitors_mentioned"]), (2, 1))

    def test_a_list_row_says_queued_while_the_diagnosis_waits(self):
        self.start_batch("acme.example")
        _, _, body = self.send(self.founder, "GET", "/api/admin/prospects")
        self.assertEqual(body["rows"][0]["status"], "queued")


class FailedDiagnosisTests(ProspectCase):
    def test_a_failed_diagnosis_is_not_a_working_link_and_can_be_started_again(self):
        self.start_batch("acme.example, Acme Demo")
        report = self.report_of("acme.example")
        with session_scope() as session:
            session.get(DiagnosisJob, report["diagnosis_id"]).status = "failed"
        _, _, body = self.send(self.founder, "GET", "/api/admin/prospects")
        self.assertEqual((body["rows"][0]["status"], body["rows"][0]["link_status"]), ("failed", "failed"))
        self.assertEqual(self.open_link(report)["status"], "expired")
        # The same site again, through the same cost check, makes a new job and a new link. The old one stays failed.
        status, _, _ = self.start_batch("acme.example, Acme Demo")
        self.assertEqual(status, 200)
        self.assertEqual(count(DiagnosisJob), 2)
        _, _, body = self.send(self.founder, "GET", "/api/admin/prospects")
        self.assertEqual(sorted(r["link_status"] for r in body["rows"]), ["failed", "working"])


class WorkLineTests(unittest.TestCase):
    OPEN_ALL = ("content", "technical", "links")

    def lines(self, result, open_lines=None):
        if open_lines is None:
            return first_steps(result, "d1")
        from shared.config import settings
        with patch("agent.planning.settings", replace(settings, enabled_work_lines=open_lines)):
            return first_steps(result, "d1")

    def links_only(self):
        from tests.test_planning import _layer, _page
        layers = [_layer("own_site", [_page(f"acme.com/p{i}", 2, True) for i in range(5)]), _layer("lists", [_page("list.example/best", 3, False)])]
        return _quiet_result(layers)

    def test_a_diagnosis_with_only_links_tasks_shows_no_block_until_the_line_is_open(self):
        result = self.links_only()
        self.assertEqual(self.lines(result), [])
        self.assertEqual(self.lines(result, ("content", "technical")), [])
        opened = self.lines(result, self.OPEN_ALL)
        self.assertEqual(len(opened), 1)
        self.assertIn("into a list", opened[0])

    def test_a_mixed_diagnosis_shows_only_the_open_lines_and_still_fills_up_to_three(self):
        result = a_result()
        closed = self.lines(result)
        self.assertTrue(closed and all("into a list" not in line and "into a guide" not in line for line in closed), closed)
        self.assertTrue(any("into a list" in line for line in self.lines(result, self.OPEN_ALL)))

    def test_every_task_type_has_a_line_and_the_default_lines_are_content_and_technical(self):
        from agent import planning
        from shared.config import settings
        self.assertEqual(set(planning.LINE_OF), set(planning.BASE_PRIORITY))
        self.assertEqual(settings.enabled_work_lines, ("content", "technical"))
        self.assertTrue(planning.line_is_open("pages-for-ai") and planning.line_is_open("ai-readability-fix"))
        self.assertFalse(planning.line_is_open("list-inclusion"))
        self.assertFalse(planning.line_is_open("a-type-nobody-knows"))

    def test_the_setting_is_read_from_the_environment_and_a_wrong_name_stops_the_start(self):
        import os
        from shared import config
        with patch.dict(os.environ, {"ENABLED_WORK_LINES": "content, links"}):
            self.assertEqual(config._load_work_lines(), ("content", "links"))
        with patch.dict(os.environ, {"ENABLED_WORK_LINES": "content,pr"}):
            with self.assertRaises(ValueError):
                config._load_work_lines()
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("ENABLED_WORK_LINES", None)
            self.assertEqual(config._load_work_lines(), ("content", "technical"))


class AdminTaskLineTests(ProspectCase):
    def test_the_task_list_of_admin_says_when_the_line_of_a_task_is_not_open(self):
        from api import task_routes
        from shared.db.repositories import tasks
        links = tasks.create("list-inclusion", self.ws, "Get into a list", {})
        pages = tasks.create("pages-for-ai", self.ws, "Write pages", {})
        self.assertFalse(task_routes._summary(tasks.get(links.id))["line_open"])
        self.assertTrue(task_routes._summary(tasks.get(pages.id))["line_open"])


class FirstStepsTests(unittest.TestCase):
    def test_at_most_three_lines_one_sentence_each_in_the_order_of_the_plan(self):
        lines = first_steps(a_result(), "d1")
        self.assertTrue(1 <= len(lines) <= 3, lines)
        for line in lines:
            self.assertTrue(line.endswith(".") and not line.endswith(".."), line)
            self.assertNotRegex(line, r"[()\[\]{}|/–—]|\s-\s")

    def test_the_same_result_gives_the_same_lines(self):
        self.assertEqual(first_steps(a_result(), "d1"), first_steps(a_result(), "d2"))

    def test_nothing_to_do_gives_no_lines(self):
        self.assertEqual(first_steps(_quiet_result(), "d1"), [])

    def test_a_task_with_a_bracket_or_a_slash_is_left_out_and_the_next_one_comes_up(self):
        lines = first_steps({**a_result(), "company_name": "Acme (Beta)"}, "d1")
        self.assertTrue(all("(" not in line for line in lines))

    def test_a_result_the_rules_cannot_read_gives_no_lines_and_no_error(self):
        with self.assertLogs("agent.first_steps", level="ERROR"):
            self.assertEqual(first_steps({"source_layers": "broken", "site_readiness": 3}, "d1"), [])


if __name__ == "__main__":
    unittest.main()
