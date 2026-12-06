"""
Who may do what, before the customer pages open (T4.1). A member of a workspace reads it, decides on drafts and publishes an approved one.
Everything that spends money or changes how a workspace is tracked is for owners, and a refused request writes nothing and calls nothing.
The name of the person who decides comes from the session. The tools that were open (technical package, answer capsules) need a sign in.
"""

import unittest
import uuid
from datetime import timedelta
from unittest.mock import patch

from sqlalchemy import func, select

from api import agent_routes
from api import main as api_main
from shared import task_states
from shared.db.models import AgentJob, Approval, ApiCallLog, UsageCounter, User
from shared.db.repositories import facts, results, tasks, users
from shared.db.session import session_scope
from tests._asgi import call
from tests.test_login import OWNER, LoginCase


def _count(model) -> int:
    with session_scope() as session:
        return session.scalar(select(func.count()).select_from(model))


class PermissionCase(LoginCase):
    def setUp(self):
        super().setUp()
        self.one = self.new_workspace("Acme Demo", "acme.example")
        self.two = self.new_workspace("Other Demo", "other.example")
        self.ana = self.sign_in("ana@acme.example", [self.one])
        self.ben = self.sign_in("ben@other.example", [self.two])
        self.founder = self.sign_in(OWNER)

    def send(self, cookie, method, path, body=None):
        return call(api_main.app, method, path, body, headers={"cookie": cookie} if cookie else None)

    def waiting_task(self, workspace_id: int) -> str:
        draft = {"title": "A good title", "description": "About it.", "body": "A body with no open fact.", "unsupported_claims": []}
        task = tasks.create("blog_post", workspace_id, "Task", {"draft": draft})
        tasks.move(task.id, task_states.DRAFTED)
        tasks.move(task.id, task_states.AWAITING_APPROVAL)
        return task.id


class SpendingIsForOwnersTests(PermissionCase):
    def paid_routes(self, workspace_id: int, task_id: str):
        base = f"/api/admin/workspaces/{workspace_id}"
        tracking = f"{base}/tracking"
        return (
            ("POST", f"{tracking}/brand-check", {"actor": "x"}), ("POST", f"{tracking}/baseline/next", None), ("POST", f"{tracking}/weekly/run", None),
            ("POST", f"{tracking}/weekly/start", None), ("POST", f"{tracking}/weekly/pause", None), ("PUT", f"{tracking}/weekly/schedule", {"weekday": 1, "hour": 9}),
            ("POST", f"{tracking}/competitors/start", None), ("PUT", f"{tracking}/competitors", {"selected": [], "added": [], "removed": []}),
            ("POST", f"{tracking}/draft", {"actor": "x"}), ("POST", f"{tracking}/draft/approve", {"actor": "x", "revision": 0}), ("DELETE", f"{tracking}/draft", None),
            ("POST", f"{tracking}/draft/questions/0/regenerate", {"actor": "x", "revision": 0}), ("POST", f"{tracking}/rounds/r1/retry", None),
            ("PUT", f"{base}/facts/pricing", {"value": "x", "source": "https://acme.example", "added_by": "x"}), ("DELETE", f"{base}/facts/pricing", None),
            ("PUT", f"{base}/brand-voice", {"tone": "plain"}), ("POST", f"{base}/fact-check", {"text": "We have 40 customers."}),
            ("POST", f"{base}/plan", {"diagnosis_id": "x"}),
            ("POST", f"/api/admin/tasks/{task_id}/write", None), ("POST", f"/api/admin/tasks/{task_id}/retry", None),
            ("PUT", f"/api/admin/tasks/{task_id}/draft", {"base_version": 1, "body": "New"}),
            ("PUT", "/api/admin/question-sets/categories/x/competitors", {"selected": [], "added": [], "removed": []}),
            ("POST", "/api/admin/question-sets/categories/x/draft", {"actor": "x"}),
        )

    def test_a_member_is_refused_with_403_and_nothing_is_written_or_called(self):
        task_id = self.waiting_task(self.one)
        before = (_count(ApiCallLog), _count(AgentJob), _count(UsageCounter))
        with patch("shared.providers.core._record") as record:
            for method, path, body in self.paid_routes(self.one, task_id):
                self.assertEqual(self.send(self.ana, method, path, body)[0], 403, f"{method} {path}")
            record.assert_not_called()
        self.assertEqual((_count(ApiCallLog), _count(AgentJob), _count(UsageCounter)), before)
        self.assertEqual(tasks.get(task_id).status, task_states.AWAITING_APPROVAL)

    def test_the_owner_is_not_refused_by_the_permission_check(self):
        task_id = self.waiting_task(self.one)
        for method, path, body in self.paid_routes(self.one, task_id):
            self.assertNotEqual(self.send(self.founder, method, path, body)[0], 403, f"{method} {path}")

    def test_a_member_of_another_workspace_still_gets_404_and_not_a_hint(self):
        task_id = self.waiting_task(self.two)
        self.assertEqual(self.send(self.ana, "POST", f"/api/admin/workspaces/{self.two}/tracking/brand-check", {"actor": "x"})[0], 404)
        self.assertEqual(self.send(self.ana, "POST", f"/api/admin/tasks/{task_id}/write")[0], 404)

    def test_a_member_still_reads_their_own_workspace(self):
        task_id = self.waiting_task(self.one)
        for path in (f"/api/admin/workspaces/{self.one}/tasks", f"/api/admin/tasks/{task_id}", f"/api/admin/workspaces/{self.one}/tracking",
                     f"/api/admin/workspaces/{self.one}/tracking/brand-checks", f"/api/admin/workspaces/{self.one}/facts"):
            self.assertEqual(self.send(self.ana, "GET", path)[0], 200, path)


class DecisionTests(PermissionCase):
    def test_a_member_approves_and_the_name_is_the_signed_in_one_whatever_the_request_says(self):
        task_id = self.waiting_task(self.one)
        status, _, _ = self.send(self.ana, "POST", f"/api/admin/tasks/{task_id}/approve", {"version": 1, "approver": "The Founder"})
        self.assertEqual(status, 200)
        approval = tasks.get_approval(task_id)
        self.assertEqual((approval.approver, approval.decision), ("ana@acme.example", "approved"))
        with session_scope() as session:
            ana = session.scalar(select(User).where(User.email == "ana@acme.example"))
            self.assertEqual(session.scalar(select(Approval.user_id).where(Approval.task_id == task_id)), ana.id)

    def test_a_member_rejects_with_a_reason_under_their_own_name(self):
        task_id = self.waiting_task(self.one)
        status, _, _ = self.send(self.ana, "POST", f"/api/admin/tasks/{task_id}/reject", {"version": 1, "approver": "Someone Else", "reason": "Too long."})
        self.assertEqual(status, 200)
        approval = tasks.get_approval(task_id)
        self.assertEqual((approval.approver, approval.reason, approval.decision), ("ana@acme.example", "Too long.", "rejected"))

    def test_the_name_of_an_owner_is_the_signed_in_owner_too(self):
        task_id = self.waiting_task(self.one)
        self.send(self.founder, "POST", f"/api/admin/tasks/{task_id}/approve", {"version": 1, "approver": "Ana"})
        self.assertEqual(tasks.get_approval(task_id).approver, OWNER)

    def test_the_admin_token_decides_as_admin_with_no_user(self):
        task_id = self.waiting_task(self.one)
        status, _, _ = call(api_main.app, "POST", f"/api/admin/tasks/{task_id}/approve", {"version": 1, "approver": "Ana"}, headers={"X-Admin-Token": "secret"})
        self.assertEqual(status, 200)
        approval = tasks.get_approval(task_id)
        self.assertEqual((approval.approver, approval.user_id), ("admin", None))

    def test_the_editor_of_a_draft_is_the_signed_in_owner(self):
        task_id = self.waiting_task(self.one)
        status, _, body = self.send(self.founder, "PUT", f"/api/admin/tasks/{task_id}/draft", {"base_version": 1, "editor": "Ana", "body": "New words."})
        self.assertEqual(status, 200)
        self.assertEqual([v["created_by"] for v in body["versions"]][-1], OWNER)

    def test_a_member_cannot_decide_on_the_task_of_another_workspace(self):
        task_id = self.waiting_task(self.two)
        self.assertEqual(self.send(self.ana, "POST", f"/api/admin/tasks/{task_id}/approve", {"version": 1})[0], 404)
        self.assertEqual(tasks.get(task_id).status, task_states.AWAITING_APPROVAL)

    def test_a_member_may_publish_but_only_an_approved_draft(self):
        task_id = self.waiting_task(self.one)
        status, _, _ = self.send(self.ana, "POST", f"/api/admin/tasks/{task_id}/publish")
        self.assertEqual(status, 409)  # not a 403: the permission is there, the draft is not approved yet


class OpenToolsTests(PermissionCase):
    BODY = {"domain": "acme.example", "company_name": "Acme Demo"}

    def setUp(self):
        super().setUp()
        self.limits = patch.object(agent_routes, "settings", self._settings_with(2, 3))
        self.limits.start()
        self.addCleanup(self.limits.stop)

    def _settings_with(self, per_workspace: int, total: int):
        from dataclasses import replace
        return replace(self.settings, agent_tool_per_workspace_per_day=per_workspace, agent_tool_total_per_day=total)

    def package(self, cookie, workspace_id=None):
        suffix = f"?workspace_id={workspace_id}" if workspace_id is not None else ""
        return self.send(cookie, "POST", f"/api/technical-package{suffix}", self.BODY)

    def test_no_sign_in_is_401_and_nothing_runs(self):
        with patch.object(agent_routes, "generate_technical_package") as run, patch.object(agent_routes, "generate_answer_capsules") as capsules:
            self.assertEqual(self.package(None, self.one)[0], 401)
            self.assertEqual(self.send(None, "POST", f"/api/answer-capsules?workspace_id={self.one}", self.BODY)[0], 401)
            run.assert_not_called()
            capsules.assert_not_called()

    def test_a_member_is_refused_because_the_run_costs_money(self):
        with patch.object(agent_routes, "generate_technical_package") as run:
            self.assertEqual(self.package(self.ana, self.one)[0], 403)
            run.assert_not_called()

    def test_the_workspace_is_needed_and_must_exist(self):
        self.assertEqual(self.package(self.founder)[0], 422)
        self.assertEqual(self.package(self.founder, 99999)[0], 404)

    def test_the_owner_runs_it_and_the_calls_belong_to_the_workspace(self):
        seen = []

        def fake(domain, name):
            from shared.providers import core
            seen.append(core._workspace_id.get())
            return {"json_ld": {}, "llms_txt": {}, "robots_txt": {}}

        with patch.object(agent_routes, "generate_technical_package", fake):
            self.assertEqual(self.package(self.founder, self.one)[0], 200)
        self.assertEqual(seen, [self.one])

    def test_the_places_of_the_day_are_counted_and_a_stored_answer_takes_none(self):
        def fake(domain, name):
            return {"json_ld": {}, "llms_txt": {}, "robots_txt": {}}

        with patch.object(agent_routes, "generate_technical_package", fake) as run:
            self.assertEqual(self.package(self.founder, self.one)[0], 200)
            self.assertEqual(self.package(self.founder, self.one)[0], 200)  # stored: no new run
        with session_scope() as session:
            self.assertEqual(session.scalar(select(UsageCounter.count).where(UsageCounter.scope == agent_routes.SCOPE_WORKSPACE)), 1)

    def test_the_limit_of_a_workspace_and_the_total_refuse_with_429(self):
        def fake(domain, name):
            return {"json_ld": {}, "llms_txt": {}, "robots_txt": {}}

        calls = {"n": 0}

        def other_site(cookie, workspace_id):
            calls["n"] += 1
            body = {"domain": f"site{calls['n']}.example", "company_name": "Acme Demo"}
            return self.send(cookie, "POST", f"/api/technical-package?workspace_id={workspace_id}", body)

        with patch.object(agent_routes, "generate_technical_package", fake):
            self.assertEqual(other_site(self.founder, self.one)[0], 200)
            self.assertEqual(other_site(self.founder, self.one)[0], 200)
            self.assertEqual(other_site(self.founder, self.one)[0], 429)  # the workspace used its 2
            self.assertEqual(other_site(self.founder, self.two)[0], 200)  # the third of the total
            self.assertEqual(other_site(self.founder, self.two)[0], 429)  # the total of 3 is used up
        with session_scope() as session:  # a refused request keeps no place
            self.assertEqual(session.scalar(select(UsageCounter.count).where(UsageCounter.scope == agent_routes.SCOPE_WORKSPACE, UsageCounter.key == str(self.two))), 1)

    def test_a_run_that_fails_keeps_its_places_because_paid_calls_may_have_been_made(self):
        with patch.object(agent_routes, "generate_technical_package", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                self.package(self.founder, self.one)
        with session_scope() as session:
            self.assertEqual(session.scalar(select(func.coalesce(func.sum(UsageCounter.count), 0)).where(UsageCounter.scope.like("agent_tool%"))), 2)

    def test_a_stored_answer_is_not_served_for_a_workspace_that_does_not_exist(self):
        with patch.object(agent_routes, "generate_technical_package", lambda d, n: {"json_ld": {}, "llms_txt": {}, "robots_txt": {}}):
            self.assertEqual(self.package(self.founder, self.one)[0], 200)
        self.assertEqual(self.package(self.founder, 99999)[0], 404)


class EveryChangeIsForOwnersTests(PermissionCase):
    """Every route of these routers that changes something is closed to a member, found from the app itself so a new route is covered."""

    ALLOWED_FOR_MEMBERS = {
        ("POST", "/api/admin/tasks/{task_id}/approve"), ("POST", "/api/admin/tasks/{task_id}/reject"), ("POST", "/api/admin/tasks/{task_id}/publish"),
        ("PUT", "/api/admin/workspaces/{workspace_id}/wordpress"), ("DELETE", "/api/admin/workspaces/{workspace_id}/wordpress"),
    }
    PREFIXES = ("/api/admin/workspaces/{workspace_id}/tracking", "/api/admin/workspaces/{workspace_id}/facts", "/api/admin/workspaces/{workspace_id}/brand-voice",
                "/api/admin/workspaces/{workspace_id}/fact-check", "/api/admin/workspaces/{workspace_id}/plan", "/api/admin/tasks", "/api/admin/question-sets")

    def test_a_member_gets_403_on_every_other_changing_route(self):
        import re
        task_id = self.waiting_task(self.one)
        checked = 0
        for route in api_main.app.routes:
            path = getattr(route, "path", "")
            if not path.startswith(self.PREFIXES):
                continue
            for method in getattr(route, "methods", set()) - {"GET", "HEAD", "OPTIONS"}:
                if (method, path) in self.ALLOWED_FOR_MEMBERS:
                    continue
                url = re.sub(r"\{workspace_id\}", str(self.one), path)
                url = re.sub(r"\{task_id\}", task_id, url)
                url = re.sub(r"\{[a-z_]+\}", "1", url)
                self.assertEqual(self.send(self.ana, method, url, {})[0], 403, f"{method} {path}")
                checked += 1
        self.assertGreater(checked, 30)


class DiagnosisLinkTests(PermissionCase):
    def test_a_guessed_id_is_not_found_and_a_random_one_works(self):
        for guess in ("1", "2", "100", "old-run", "../x", "a" * 36):
            self.assertEqual(self.send(None, "GET", f"/api/diagnoses/{guess}")[0], 404, guess)
        real = str(uuid.uuid4())
        results.add_result("acme.example", {"company_name": "Acme Demo", "domain": "acme.example", "dimensions": []}, timedelta(days=7), real)
        self.assertEqual(self.send(None, "GET", f"/api/diagnoses/{real}")[0], 200)

    def test_an_id_is_never_a_counter(self):
        from shared.db.repositories import jobs
        job, _ = jobs.enqueue("key-1", "Acme Demo", "acme.example", [], "fake", None)
        self.assertEqual(str(uuid.UUID(job.id, version=4)), job.id)


if __name__ == "__main__":
    unittest.main()
