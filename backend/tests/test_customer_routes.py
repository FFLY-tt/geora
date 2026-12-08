"""
The customer's own pages (T4.12): the home of a workspace, the decision on a draft, the delivery list and the workspace walls.
Two customers of two workspaces use the real routes with real sign in cookies. Only the model that checks facts is replaced.
"""

import unittest
from unittest.mock import patch

from sqlalchemy import func, select

from agent import draft_writer
from api import main as api_main
from shared import task_states
from shared.db.models import AgentJob, ApiCallLog, Approval, ChangeRequest
from shared.db.repositories import change_requests, facts, tasks
from shared.db.session import session_scope
from tests._asgi import call
from tests.test_login import OWNER, LoginCase
from worker import agent_runner

CLEAN = {"title": "How Acme Demo works", "description": "A short page.", "body": "Acme Demo helps teams plan work.", "unsupported_claims": [], "claims_checked": 3}


def _count(model) -> int:
    with session_scope() as session:
        return session.scalar(select(func.count()).select_from(model))


class CustomerCase(LoginCase):
    def setUp(self):
        super().setUp()
        self.one = self.new_workspace("Acme Demo", "acme.example")
        self.two = self.new_workspace("Other Demo", "other.example")
        self.ana = self.sign_in("ana@acme.example", [self.one])
        self.ben = self.sign_in("ben@other.example", [self.two])
        self.founder = self.sign_in(OWNER)

    def send(self, cookie, method, path, body=None):
        return call(api_main.app, method, path, body, headers={"cookie": cookie} if cookie else None)

    def waiting(self, workspace_id: int, draft: dict | None = None) -> str:
        task = tasks.create("pages-for-ai", workspace_id, "Task", {"draft": dict(draft or CLEAN)})
        tasks.move(task.id, task_states.DRAFTED)
        tasks.move(task.id, task_states.AWAITING_APPROVAL)
        return task.id

    def publish(self, workspace_id: int, link="https://acme.example/page", status="publish", approve=True) -> str:
        task_id = self.waiting(workspace_id)
        if approve:
            tasks.decide(task_id, "ana@acme.example", "approved", None, 1, None)
            tasks.move(task_id, task_states.EXECUTED)
        else:
            tasks.move(task_id, task_states.APPROVED)
            tasks.move(task_id, task_states.EXECUTED)
        tasks.update_content(task_id, {**tasks.get(task_id).content, "published": {"link": link, "status": status, "post_id": 7}})
        tasks.log(task_id, "published", link)
        return task_id


class LandingTests(CustomerCase):
    def test_a_customer_lands_on_their_pages_and_the_team_on_the_approval_page(self):
        self.assertEqual(self.finish("ana@acme.example", "sub-ana@acme.example")[0], "/workspace")
        self.assertEqual(self.finish(OWNER, f"sub-{OWNER}")[0], "/admin")


class HomeTests(CustomerCase):
    def test_the_home_lists_the_three_blocks(self):
        task_id = self.waiting(self.one)
        status, _, body = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/home")
        self.assertEqual(status, 200)
        self.assertEqual(body["company"]["name"], "Acme Demo")
        self.assertEqual([w["id"] for w in body["waiting"]], [task_id])
        self.assertEqual(body["delivered"], {"count": 0, "months": [], "fixes": {"count": 0, "items": []}})
        self.assertIsNone(body["this_week"])

    def test_this_week_says_a_state_and_a_direction(self):
        fake = {
            "state": "mentioned", "milestones": [],
            "latest": {"finished_at": "2026-12-01T09:00:00+00:00", "groups": {"all": {
                "rolling": {"rate": 0.31, "low": 0.07, "high": 0.45},
                "comparison": {"baseline_rate": 0.2, "verdict": "Within normal wobble"}}}},
        }
        with patch("api.customer_routes.tracking_trend.view", return_value=fake):
            _, _, body = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/home")
        week = body["this_week"]
        self.assertEqual((week["mentioned"], week["percent"], week["range_low"], week["range_high"], week["direction"]), (True, 31, 7, 45, "within"))
        self.assertEqual(week["start_percent"], 20)

    def test_a_workspace_with_no_mention_yet(self):
        fake = {"state": "not_yet_mentioned", "milestones": [{"status": "First seen, watching"}],
                "latest": {"finished_at": "2026-12-01T09:00:00+00:00", "groups": {"all": {"rolling": {"rate": 0.0, "low": 0.0, "high": 0.05}}}}}
        with patch("api.customer_routes.tracking_trend.view", return_value=fake):
            _, _, body = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/home")
        self.assertFalse(body["this_week"]["mentioned"])
        self.assertIsNone(body["this_week"]["direction"])


class WallTests(CustomerCase):
    def test_a_customer_gets_404_for_everything_of_another_workspace(self):
        theirs = self.waiting(self.two)
        for method, path, body in (
            ("GET", f"/api/workspaces/{self.two}/home", None),
            ("GET", f"/api/workspaces/{self.two}/drafts/{theirs}", None),
            ("POST", f"/api/workspaces/{self.two}/drafts/{theirs}/approve", {"version": 1}),
            ("POST", f"/api/workspaces/{self.two}/drafts/{theirs}/reject", {"version": 1, "reason": "no"}),
            ("POST", f"/api/workspaces/{self.two}/drafts/{theirs}/changes", {"version": 1, "reason": "no"}),
        ):
            self.assertEqual(self.send(self.ana, method, path, body)[0], 404, f"{method} {path}")
        self.assertEqual(tasks.get(theirs).status, task_states.AWAITING_APPROVAL)
        self.assertEqual(_count(Approval), 0)

    def test_my_own_workspace_with_the_task_of_another_is_404(self):
        theirs = self.waiting(self.two)
        for method, path, body in (
            ("GET", f"/api/workspaces/{self.one}/drafts/{theirs}", None),
            ("POST", f"/api/workspaces/{self.one}/drafts/{theirs}/approve", {"version": 1}),
            ("POST", f"/api/workspaces/{self.one}/drafts/{theirs}/changes", {"version": 1, "reason": "x"}),
        ):
            self.assertEqual(self.send(self.ana, method, path, body)[0], 404, f"{method} {path}")
        self.assertEqual(tasks.get(theirs).status, task_states.AWAITING_APPROVAL)

    def test_the_delivery_list_shows_only_my_rows(self):
        mine, theirs = self.publish(self.one), self.publish(self.two, "https://other.example/x")
        _, _, body = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/home")
        ids = [i["id"] for m in body["delivered"]["months"] for i in m["items"]]
        self.assertEqual(ids, [mine])
        self.assertNotIn(theirs, ids)

    def test_nobody_signed_out_sees_anything(self):
        self.assertEqual(self.send(None, "GET", f"/api/workspaces/{self.one}/home")[0], 401)
        self.assertEqual(self.send(None, "GET", "/api/me")[0], 401)

    def test_me_lists_only_my_workspaces(self):
        _, _, body = self.send(self.ana, "GET", "/api/me")
        self.assertEqual([w["id"] for w in body["workspaces"]], [self.one])
        self.assertFalse(body["is_owner"])


class DecisionTests(CustomerCase):
    def decide(self, task_id, action, body, cookie=None, workspace=None):
        return self.send(cookie or self.ana, "POST", f"/api/workspaces/{workspace or self.one}/drafts/{task_id}/{action}", body)

    def test_approve_records_the_signed_in_person_whatever_the_request_says(self):
        task_id = self.waiting(self.one)
        status, _, body = self.decide(task_id, "approve", {"version": 1, "approver": "someone else"})
        self.assertEqual(status, 200)
        self.assertEqual(body["decision"]["decision"], "approved")
        self.assertEqual(tasks.get_approval(task_id).approver, "A Person")
        self.assertEqual(tasks.get(task_id).status, task_states.APPROVED)

    def test_approving_twice_is_safe(self):
        task_id = self.waiting(self.one)
        self.assertEqual(self.decide(task_id, "approve", {"version": 1})[0], 200)
        self.assertEqual(self.decide(task_id, "approve", {"version": 1})[0], 200)
        self.assertEqual(_count(Approval), 1)

    def test_a_draft_with_an_open_fact_cannot_be_approved(self):
        task_id = self.waiting(self.one, {**CLEAN, "body": "We have [FACT NEEDED: customer count] customers."})
        status, _, body = self.decide(task_id, "approve", {"version": 1})
        self.assertEqual(status, 422)
        self.assertIn("missing facts", body["detail"])
        self.assertEqual(tasks.get(task_id).status, task_states.AWAITING_APPROVAL)
        detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]
        self.assertFalse(detail["can_decide"])
        self.assertEqual(len(detail["facts_needed"]), 1)

    def test_a_draft_with_a_claim_that_has_no_fact_cannot_be_approved(self):
        task_id = self.waiting(self.one, {**CLEAN, "unsupported_claims": [{"claim": "40 customers", "quote": "We have 40 customers.", "verdict": "unsupported", "reason": "No fact says so."}]})
        self.assertEqual(self.decide(task_id, "approve", {"version": 1})[0], 422)
        self.assertEqual(_count(Approval), 0)

    def test_a_draft_that_was_edited_and_not_checked_cannot_be_approved(self):
        task_id = self.waiting(self.one)
        tasks.edit_draft(task_id, "founder@geora.test", {"body": "New words."}, 1)
        self.assertEqual(self.decide(task_id, "approve", {"version": 2})[0], 422)

    def test_a_stale_version_is_refused(self):
        task_id = self.waiting(self.one)
        tasks.edit_draft(task_id, "founder@geora.test", {"body": "New words."}, 1)
        tasks.save_check(task_id, 2, {"claims": 1, "unsupported": [], "check_method": "m"})
        self.assertEqual(self.decide(task_id, "approve", {"version": 1})[0], 409)

    def test_reject_needs_a_reason(self):
        task_id = self.waiting(self.one)
        self.assertEqual(self.decide(task_id, "reject", {"version": 1, "reason": "  "})[0], 422)
        self.assertEqual(self.decide(task_id, "reject", {"version": 1, "reason": "Not our topic."})[0], 200)
        self.assertEqual(tasks.get(task_id).status, task_states.REJECTED)
        self.assertEqual(tasks.get_approval(task_id).reason, "Not our topic.")

    def test_a_customer_decision_costs_nothing(self):
        task_id = self.waiting(self.one)
        self.decide(task_id, "approve", {"version": 1})
        self.assertEqual(_count(ApiCallLog), 0)
        self.assertEqual(_count(AgentJob), 0)


class ChangeRequestTests(CustomerCase):
    def ask(self, task_id, reason="Please add our pricing page.", version=1, cookie=None):
        return self.send(cookie or self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/changes", {"version": version, "reason": reason})

    def test_asking_for_changes_needs_a_reason(self):
        task_id = self.waiting(self.one)
        self.assertEqual(self.ask(task_id, "   ")[0], 422)
        self.assertEqual(_count(ChangeRequest), 0)

    def test_the_draft_leaves_the_waiting_list_and_the_team_sees_the_reason(self):
        task_id = self.waiting(self.one)
        status, _, body = self.ask(task_id)
        self.assertEqual(status, 200)
        self.assertEqual(body["asked_for_changes"]["reason"], "Please add our pricing page.")
        self.assertFalse(body["can_decide"])
        _, _, home = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/home")
        self.assertEqual(home["waiting"], [])
        self.assertEqual([w["id"] for w in home["with_us"]], [task_id])
        self.assertEqual(tasks.get(task_id).status, task_states.AWAITING_APPROVAL)
        _, _, admin = self.send(self.founder, "GET", f"/api/admin/tasks/{task_id}")
        self.assertEqual(admin["change_requests"][0]["reason"], "Please add our pricing page.")
        self.assertEqual(admin["change_requests"][0]["requested_by"], "A Person")

    def test_a_double_click_makes_one_request(self):
        task_id = self.waiting(self.one)
        self.ask(task_id)
        self.assertEqual(self.ask(task_id, "A second reason.")[0], 200)
        self.assertEqual(_count(ChangeRequest), 1)
        self.assertEqual(change_requests.open_for(task_id).reason, "Please add our pricing page.")

    def test_a_draft_with_an_open_request_cannot_be_approved_or_rejected(self):
        task_id = self.waiting(self.one)
        self.ask(task_id)
        self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/approve", {"version": 1})[0], 422)
        self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/reject", {"version": 1, "reason": "x"})[0], 409)
        self.assertEqual(_count(Approval), 0)

    def test_the_team_changes_the_draft_and_checks_it_again_and_it_comes_back(self):
        task_id = self.waiting(self.one)
        self.ask(task_id)
        # The team edits (owners only) and asks for a new fact check. A member may not.
        self.assertEqual(self.send(self.ana, "POST", f"/api/admin/tasks/{task_id}/recheck", {})[0], 403)
        self.assertEqual(self.send(self.founder, "PUT", f"/api/admin/tasks/{task_id}/draft", {"base_version": 1, "body": "Acme Demo also has pricing."})[0], 200)
        self.assertFalse(self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]["can_decide"])
        status, _, admin = self.send(self.founder, "POST", f"/api/admin/tasks/{task_id}/recheck", {})
        self.assertEqual(status, 202)
        self.assertEqual(self.send(self.founder, "POST", f"/api/admin/tasks/{task_id}/recheck", {})[0], 202)
        self.assertEqual(_count_jobs("recheck_draft"), 1)
        result = {"method_version": "m1", "facts_used": 5, "claims": [{"claim": "c"}], "flagged": []}
        with patch("agent.draft_writer.fact_check.check_claims", return_value=result):
            self.assertEqual(agent_runner.run_once("worker-test", heartbeat_seconds=60), "done")
        _, _, home = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/home")
        self.assertEqual([w["id"] for w in home["waiting"]], [task_id])
        detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]
        self.assertTrue(detail["can_decide"])
        self.assertEqual(detail["version"], 2)
        self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/approve", {"version": 2})[0], 200)

    def test_a_recheck_that_still_finds_a_claim_without_a_fact_keeps_the_block(self):
        task_id = self.waiting(self.one)
        self.ask(task_id)
        self.send(self.founder, "PUT", f"/api/admin/tasks/{task_id}/draft", {"base_version": 1, "body": "We have 40 customers."})
        self.send(self.founder, "POST", f"/api/admin/tasks/{task_id}/recheck", {})
        flagged = {"claim": "40 customers", "quote": "We have 40 customers.", "verdict": "unsupported", "reason": "No fact says so."}
        with patch("agent.draft_writer.fact_check.check_claims", return_value={"method_version": "m1", "facts_used": 5, "claims": [flagged], "flagged": [flagged]}):
            agent_runner.run_once("worker-test", heartbeat_seconds=60)
        detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]
        self.assertFalse(detail["can_decide"])
        self.assertEqual(len(detail["unsupported_claims"]), 1)

    def test_a_check_for_a_draft_that_moved_on_stores_nothing(self):
        task_id = self.waiting(self.one)
        tasks.edit_draft(task_id, "founder@geora.test", {"body": "One."}, 1)
        result = {"method_version": "m1", "facts_used": 5, "claims": [], "flagged": []}
        with patch("agent.draft_writer.fact_check.check_claims", return_value=result):
            self.assertFalse(draft_writer.recheck_draft(task_id, 1)["stored"])
        self.assertTrue(tasks.get(task_id).content["draft"]["check_stale"])


def _count_jobs(kind: str) -> int:
    with session_scope() as session:
        return session.scalar(select(func.count()).select_from(AgentJob).where(AgentJob.kind == kind))


class DeliveredTests(CustomerCase):
    def rows(self):
        _, _, body = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/home")
        return body["delivered"]

    def test_a_published_page_is_listed_with_its_proof(self):
        task_id = self.publish(self.one)
        delivered = self.rows()
        item = delivered["months"][0]["items"][0]
        self.assertEqual((item["id"], item["link"], item["approved_by"]), (task_id, "https://acme.example/page", "ana@acme.example"))
        self.assertTrue(item["published_at"])
        self.assertEqual(item["title"], "How Acme Demo works")

    def test_the_count_on_top_is_the_number_of_rows(self):
        for n in range(3):
            self.publish(self.one, f"https://acme.example/p{n}")
        delivered = self.rows()
        self.assertEqual(delivered["count"], sum(len(m["items"]) for m in delivered["months"]))
        self.assertEqual(delivered["count"], 3)

    def test_a_page_without_proof_is_not_listed(self):
        self.publish(self.one, link="")  # no link
        self.publish(self.one, status="draft")  # saved on the site as a draft, not live
        self.publish(self.one, approve=False)  # nobody approved it
        approved_only = self.waiting(self.one)
        tasks.decide(approved_only, "ana@acme.example", "approved", None, 1, None)  # approved, not published
        self.assertEqual(self.rows(), {"count": 0, "months": [], "fixes": {"count": 0, "items": []}})

    def test_rows_are_grouped_by_month_newest_first(self):
        old, new = self.publish(self.one, "https://acme.example/old"), self.publish(self.one, "https://acme.example/new")
        from datetime import datetime, timezone
        from shared.db.models import TaskLog

        with session_scope() as session:
            row = session.scalars(select(TaskLog).where(TaskLog.task_id == old, TaskLog.event == "published")).one()
            row.created_at = datetime(2026, 10, 3, tzinfo=timezone.utc)
        months = self.rows()["months"]
        self.assertEqual([m["month"] for m in months][-1], "2026-10")
        self.assertEqual(months[-1]["label"], "October 2026")
        self.assertEqual(months[-1]["items"][0]["id"], old)
        self.assertEqual(months[0]["items"][0]["id"], new)


class AddFactTests(CustomerCase):
    NEED = "number of customers"

    def needing(self, workspace=None):
        return self.waiting(workspace or self.one, {**CLEAN, "body": "We have [FACT NEEDED: number of customers] customers. And [FACT NEEDED: SOC 2 status]."})

    def add(self, task_id, value="About 40.", need=None, version=1, cookie=None, workspace=None):
        return self.send(cookie or self.ana, "POST", f"/api/workspaces/{workspace or self.one}/drafts/{task_id}/facts", {"version": version, "need": need or self.NEED, "value": value})

    def test_the_fact_goes_into_the_library_with_who_and_when_and_becomes_a_change_request(self):
        task_id = self.needing()
        status, _, body = self.add(task_id)
        self.assertEqual(status, 200)
        fact = facts.get_fact(self.one, f"needed: {self.NEED}")
        self.assertEqual((fact.value, fact.source, fact.added_by), ("About 40.", "customer", "A Person"))
        self.assertIsNotNone(fact.checked_at)
        self.assertEqual(body["facts_given"], {self.NEED: "About 40."})
        self.assertIn("About 40.", body["asked_for_changes"]["reason"])
        _, _, home = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/home")
        self.assertEqual([w["id"] for w in home["with_us"]], [task_id])
        self.assertEqual(tasks.get(task_id).status, task_states.AWAITING_APPROVAL)

    def test_a_second_fact_is_added_to_the_same_request_and_the_same_one_twice_changes_nothing(self):
        task_id = self.needing()
        self.add(task_id)
        self.assertEqual(self.add(task_id)[0], 200)
        self.assertEqual(self.add(task_id, "Type 2 is done.", "SOC 2 status")[0], 200)
        self.assertEqual(_count(ChangeRequest), 1)
        reason = change_requests.open_for(task_id).reason
        self.assertEqual(reason.count("About 40."), 1)
        self.assertIn("Type 2 is done.", reason)
        self.assertEqual(len(facts.list_facts(self.one)), 2)
        self.assertTrue(self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]["can_add_facts"])

    def test_a_fact_of_the_team_is_never_replaced_and_long_needs_do_not_share_a_name(self):
        facts.put_fact(self.one, "pricing", "From 10 dollars.", "https://acme.example/pricing", "founder")
        long_a, long_b = "x " * 100 + "first", "x " * 100 + "second"
        task_id = self.waiting(self.one, {**CLEAN, "body": f"[FACT NEEDED: pricing] [FACT NEEDED: {long_a}] [FACT NEEDED: {long_b}]"})
        for need, value in (("pricing", "Free."), (long_a, "A."), (long_b, "B.")):
            self.assertEqual(self.add(task_id, value, need)[0], 200)
        self.assertEqual(facts.get_fact(self.one, "pricing").value, "From 10 dollars.")
        self.assertEqual(len(facts.list_facts(self.one)), 4)

    def test_only_a_fact_the_draft_asks_for_is_saved(self):
        task_id = self.needing()
        self.assertEqual(self.add(task_id, need="the secret sauce")[0], 422)
        self.assertEqual(self.add(task_id, "   ")[0], 422)
        self.assertEqual(facts.list_facts(self.one), [])
        self.assertEqual(_count(ChangeRequest), 0)

    def test_an_old_version_or_a_decided_draft_saves_nothing(self):
        task_id = self.needing()
        self.assertEqual(self.add(task_id, version=5)[0], 409)
        tasks.decide(task_id, "ana@acme.example", "rejected", "No.", 1, None)
        self.assertEqual(self.add(task_id)[0], 409)
        self.assertEqual(facts.list_facts(self.one), [])

    def test_the_wall_between_two_customers_holds(self):
        task_id = self.needing(self.two)
        self.assertEqual(self.add(task_id, cookie=self.ana, workspace=self.two)[0], 404)
        self.assertEqual(self.add(task_id, workspace=self.one)[0], 404)
        self.assertEqual(self.send(None, "POST", f"/api/workspaces/{self.two}/drafts/{task_id}/facts", {"version": 1, "need": self.NEED, "value": "x"})[0], 401)
        self.assertEqual(facts.list_facts(self.two), [])

    def test_the_team_uses_the_fact_and_the_recheck_brings_the_draft_back(self):
        task_id = self.needing()
        self.add(task_id)
        self.send(self.founder, "PUT", f"/api/admin/tasks/{task_id}/draft", {"base_version": 1, "body": "We have about 40 customers. And SOC 2 is done."})
        self.send(self.founder, "POST", f"/api/admin/tasks/{task_id}/recheck", {})
        result = {"method_version": "m1", "facts_used": 5, "claims": [{"claim": "c"}], "flagged": []}
        with patch("agent.draft_writer.fact_check.check_claims", return_value=result):
            agent_runner.run_once("worker-test", heartbeat_seconds=60)
        detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]
        self.assertEqual((detail["facts_needed"], detail["can_decide"]), ([], True))

    def test_a_promise_in_a_draft_blocks_the_customer_like_a_claim_without_a_fact(self):
        claim = {"claim": "Promise: guarantee", "quote": "We guarantee it.", "verdict": "promise", "reason": "This is a promise we cannot keep."}
        task_id = self.waiting(self.one, {**CLEAN, "unsupported_claims": [claim]})
        self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/approve", {"version": 1})[0], 422)
        self.assertEqual(self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")[2]["unsupported_claims"][0]["quote"], "We guarantee it.")


class ReviewFixTests(CustomerCase):
    """The admin routes are for owners only, and they hold the same line as the customer routes."""

    def old_approve(self, cookie, task_id, version=1, confirmed=False):
        return self.send(cookie, "POST", f"/api/admin/tasks/{task_id}/approve", {"version": version, "confirmed_unsupported_claims": confirmed})

    def test_a_member_cannot_approve_through_the_admin_route_and_an_edited_draft_needs_a_new_check(self):
        task_id = self.waiting(self.one)
        tasks.edit_draft(task_id, "founder@geora.test", {"body": "New words."}, 1)
        self.assertEqual(self.old_approve(self.ana, task_id, 2)[0], 403)
        self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/approve", {"version": 2})[0], 422)
        self.assertEqual(self.old_approve(self.founder, task_id, 2)[0], 422)
        self.assertEqual(_count(Approval), 0)

    def test_a_member_cannot_confirm_claims_but_the_team_can(self):
        claim = {"claim": "40 customers", "quote": "We have 40 customers.", "verdict": "unsupported", "reason": "No fact says so."}
        task_id = self.waiting(self.one, {**CLEAN, "unsupported_claims": [claim]})
        self.assertEqual(self.old_approve(self.ana, task_id, 1, True)[0], 403)
        self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/approve", {"version": 1, "confirmed_unsupported_claims": True})[0], 422)
        self.assertEqual(self.old_approve(self.founder, task_id, 1, True)[0], 200)

    def test_nobody_decides_a_draft_with_an_open_change_request(self):
        task_id = self.waiting(self.one)
        self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/changes", {"version": 1, "reason": "Add pricing."})
        self.assertEqual(self.old_approve(self.ana, task_id)[0], 403)
        self.assertEqual(self.old_approve(self.founder, task_id)[0], 409)
        self.assertEqual(self.send(self.founder, "POST", f"/api/admin/tasks/{task_id}/reject", {"version": 1, "reason": "x"})[0], 409)
        self.assertEqual(_count(Approval), 0)

    def test_a_draft_with_no_sign_of_a_check_cannot_be_approved_by_a_customer(self):
        task_id = self.waiting(self.one, {"title": "T", "description": "D", "body": "Words."})
        self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/approve", {"version": 1})[0], 422)

    def test_a_check_of_an_unedited_draft_does_not_answer_the_request(self):
        task_id = self.waiting(self.one)
        self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/changes", {"version": 1, "reason": "Add pricing."})
        self.assertEqual(self.send(self.founder, "POST", f"/api/admin/tasks/{task_id}/recheck", {})[0], 409)
        self.assertFalse(change_requests.resolve(task_id, 1))
        self.assertIsNotNone(change_requests.open_for(task_id))

    def test_asking_after_a_decision_is_refused(self):
        task_id = self.waiting(self.one)
        self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/approve", {"version": 1})
        self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/changes", {"version": 1, "reason": "Late."})[0], 409)
        self.assertEqual(_count(ChangeRequest), 0)

    def test_a_draft_the_team_has_not_handed_over_is_not_shown(self):
        task = tasks.create("pages-for-ai", self.one, "Task", {"draft": dict(CLEAN)})
        tasks.move(task.id, task_states.DRAFTED)
        self.assertEqual(self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task.id}")[0], 404)


if __name__ == "__main__":
    unittest.main()
