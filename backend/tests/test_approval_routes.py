"""
The approval page of the backend, with fake providers only: the admin guard, planning and writing as queued jobs, the
versions of a draft, and the decision with the copy of what was seen. A retry of a queued writing job must never make a
second draft or pay twice. Nothing leaves the machine.
"""

import json
import threading
import unittest
from datetime import timedelta
from pathlib import Path
from unittest.mock import patch

import requests

from agent import draft_writer
from agent.runtime import tools as runtime_tools
from api.admin_text import zh
from api import main as api_main
from api import task_routes
from shared import task_states
from shared.config import Settings
from shared.db.models import Task
from shared.db.repositories import agent_jobs, facts, results, tasks
from shared.db.session import session_scope
from tests._asgi import call
from tests.test_draft_writer import CLAIMS, DRAFT_TEXT, VERDICTS, DraftCase, _gemini
from tests.test_fact_library import _deepseek
from worker import agent_runner

FEROOT = json.loads((Path(__file__).parent / "fixtures" / "feroot_diagnosis.json").read_text())


class ApprovalCase(DraftCase):
    def setUp(self):
        super().setUp()
        patcher = patch("api.auth.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def api(self, method, path, body=None, token="secret"):
        return call(api_main.app, method, f"/api/admin{path}", body, {"X-Admin-Token": token} if token is not None else None)

    def work(self):
        """Run the next agent job once, as the worker does. Returns what happened."""
        return agent_runner.run_once("worker-test", heartbeat_seconds=60)

    def make_draft(self):
        """Ask for the draft through the api and let the worker write it. Returns the id of the task."""
        status, _, _ = self.api("POST", f"/tasks/{self.task.id}/write")
        self.assertEqual(status, 202)
        self.replies = [_gemini(DRAFT_TEXT), _deepseek(CLAIMS), _deepseek(VERDICTS)]
        self.assertEqual(self.work(), "done")
        return self.task.id

    def make_approvable(self):
        """Write the draft, then take the [FACT NEEDED] marker out of it in the database, as a person who filled it in would. It stays version 1."""
        self.make_draft()
        with session_scope() as session:
            row = session.get(Task, self.task.id)
            content = dict(row.content)
            content["draft"] = {**content["draft"], "body": content["draft"]["body"].replace("[FACT NEEDED: the number of customers]", "It has 40 customers.")}
            row.content = content

    def detail(self, task_id=None):
        return self.api("GET", f"/tasks/{task_id or self.task.id}")[2]


class GuardTests(ApprovalCase):
    ROUTES = (
        ("GET", "/workspaces"), ("GET", "/diagnoses"), ("POST", "/workspaces/1/plan"), ("GET", "/workspaces/1/tasks"),
        ("GET", "/tasks/x"), ("POST", "/tasks/x/write"), ("PUT", "/tasks/x/draft"), ("POST", "/tasks/x/retry"), ("POST", "/tasks/x/approve"), ("POST", "/tasks/x/reject"),
    )

    def test_every_route_is_closed_without_the_token_and_with_a_wrong_one(self):
        for method, path in self.ROUTES:
            self.assertEqual(self.api(method, path, {}, token=None)[0], 401, path)
            self.assertEqual(self.api(method, path, {}, token="wrong")[0], 401, path)

    def test_every_route_is_off_when_no_admin_token_is_set(self):
        with patch("api.auth.settings", Settings(perplexity_api_key=None, deepseek_api_key=None)):
            for method, path in self.ROUTES:
                self.assertEqual(self.api(method, path, {})[0], 503, path)

    def test_the_tools_of_the_writer_cannot_act_outside_geora(self):
        registry = draft_writer.default_registry()
        self.assertTrue(registry._tools)
        self.assertTrue(all(tool.kind == runtime_tools.READ_ONLY for tool in registry._tools.values()))


class PlanningTests(ApprovalCase):
    def save_diagnosis(self, diagnosis_id="d-feroot"):
        results.add_result("feroot.com", FEROOT, timedelta(hours=1), diagnosis_id)
        return diagnosis_id

    def test_a_saved_diagnosis_is_planned_by_the_worker_and_planning_again_adds_nothing(self):
        diagnosis_id = self.save_diagnosis()
        status, _, first = self.api("POST", f"/workspaces/{self.workspace}/plan", {"diagnosis_id": diagnosis_id})
        self.assertEqual((status, first["created"], first["job"]["status"]), (202, True, "queued"))
        again = self.api("POST", f"/workspaces/{self.workspace}/plan", {"diagnosis_id": diagnosis_id})[2]
        self.assertEqual((again["created"], again["job"]["id"]), (False, first["job"]["id"]))  # a double click shares the job
        self.assertEqual(self.work(), "done")
        listed = self.api("GET", f"/workspaces/{self.workspace}/tasks")[2]
        planned = [t for t in listed["tasks"] if t["id"] != self.task.id]
        self.assertGreater(len(planned), 3)
        self.assertEqual(listed["jobs"][0]["status"], "done")
        self.api("POST", f"/workspaces/{self.workspace}/plan", {"diagnosis_id": diagnosis_id})
        self.assertEqual(self.work(), "done")
        after = self.api("GET", f"/workspaces/{self.workspace}/tasks")[2]
        self.assertEqual(len(after["tasks"]), len(listed["tasks"]))
        self.assertEqual(self.sent, [])  # planning makes no model call

    def test_an_unknown_diagnosis_or_workspace_is_refused(self):
        self.assertEqual(self.api("POST", f"/workspaces/{self.workspace}/plan", {"diagnosis_id": "nope"})[0], 404)
        diagnosis_id = self.save_diagnosis()
        self.assertEqual(self.api("POST", "/workspaces/999999/plan", {"diagnosis_id": diagnosis_id})[0], 404)
        self.assertEqual(self.api("POST", f"/workspaces/{self.workspace}/plan", {})[0], 422)

    def test_a_job_for_a_diagnosis_that_is_gone_ends_as_failed_with_a_plain_sentence(self):
        job, _ = agent_jobs.enqueue("plan", self.workspace, "plan:x", {"diagnosis_id": "gone"})
        self.assertEqual(self.work(), "failed")
        self.assertEqual(agent_jobs.get(job.id).error_reason, agent_runner.REASON_NO_DIAGNOSIS)

    def test_the_list_can_be_cut_by_state_and_a_wrong_state_is_refused(self):
        self.save_diagnosis()
        base = f"/workspaces/{self.workspace}/tasks"
        self.assertEqual([t["id"] for t in self.api("GET", f"{base}?status=proposed")[2]["tasks"]], [self.task.id])
        self.assertEqual(self.api("GET", f"{base}?status=approved")[2]["tasks"], [])
        self.assertEqual(self.api("GET", f"{base}?status=bogus")[0], 422)

    def test_the_diagnoses_and_workspaces_to_pick_from_are_listed(self):
        self.save_diagnosis()
        found = self.api("GET", "/diagnoses")[2]["diagnoses"]
        self.assertEqual((found[0]["diagnosis_id"], found[0]["domain"]), ("d-feroot", "feroot.com"))
        self.assertNotIn("result", found[0])
        self.assertIn(self.workspace, [w["id"] for w in self.api("GET", "/workspaces")[2]["workspaces"]])


class WritingTests(ApprovalCase):
    def test_a_draft_is_asked_for_written_by_the_worker_and_waits_for_a_decision(self):
        status, _, asked = self.api("POST", f"/tasks/{self.task.id}/write")
        self.assertEqual((status, asked["created"]), (202, True))
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/write")[2]["job"]["id"], asked["job"]["id"])
        self.assertEqual(self.sent, [])  # the request itself pays for nothing
        self.replies = [_gemini(DRAFT_TEXT), _deepseek(CLAIMS), _deepseek(VERDICTS)]
        self.assertEqual(self.work(), "done")
        detail = self.detail()
        self.assertEqual(detail["task"]["status"], task_states.AWAITING_APPROVAL)
        self.assertEqual(detail["version"], 1)
        self.assertEqual(detail["draft"]["facts_needed"], ["the number of customers", "SOC 2 status"])
        self.assertEqual([c["claim"] for c in detail["draft"]["unsupported_claims"]], ["It costs 99 dollars a month"])
        self.assertNotIn("raw", detail["draft"])
        self.assertGreater(float(detail["cost"]["spent_usd"]), 0)
        self.assertEqual(detail["cost"]["model_calls"], 3)
        self.assertEqual(detail["job"]["status"], "done")
        self.assertIn("moved", [line["event"] for line in detail["log"]])

    def test_a_task_that_has_its_draft_or_cannot_be_written_is_refused(self):
        other = tasks.create("list-inclusion", self.workspace, "Get into a list", {})
        self.assertEqual(self.api("POST", f"/tasks/{other.id}/write")[0], 422)
        self.assertEqual(self.api("POST", "/tasks/missing/write")[0], 404)
        self.make_draft()
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/write")[0], 409)

    def test_a_retry_after_a_failure_makes_one_draft_and_pays_for_the_writer_once(self):
        self.api("POST", f"/tasks/{self.task.id}/write")
        self.replies = [_gemini(DRAFT_TEXT), _deepseek(CLAIMS), _deepseek(VERDICTS)]
        real_save = draft_writer._save_step
        calls = []

        def broken_once(*args, **kwargs):
            calls.append(1)
            if len(calls) == 1:
                raise RuntimeError("the database blinked")
            return real_save(*args, **kwargs)

        with patch.object(draft_writer, "_save_step", side_effect=broken_once):
            self.assertEqual(self.work(), "retry")
            self.assertEqual(tasks.get(self.task.id).status, task_states.PROPOSED)
            job = agent_jobs.latest_for_key(f"write_draft:{self.task.id}")
            self.assertEqual((job.status, job.attempts), ("queued", 1))
            self.assertIsNone(self.work())  # not due yet: the retry waits
            self.make_due(job.id)
            self.assertEqual(self.work(), "done")
        self.assertEqual(len(self.vertex_calls()), 1)  # one paid write, one draft
        self.assertEqual(len([s for s in self.sent if s["provider"] == "deepseek"]), 2)
        self.assertEqual(tasks.get(self.task.id).status, task_states.AWAITING_APPROVAL)
        self.assertEqual(self.detail()["version"], 1)

    def test_a_job_that_loses_its_worker_goes_back_and_finishes_without_a_second_draft(self):
        self.api("POST", f"/tasks/{self.task.id}/write")
        self.replies = [_gemini(DRAFT_TEXT), _deepseek(CLAIMS), _deepseek(VERDICTS)]
        job = agent_jobs.claim_next("worker-dead")  # a worker took it and died after the paid step
        draft_writer.write_draft(self.task.id)
        self.assertEqual(agent_jobs.requeue_stale(timedelta(seconds=0), 3, "x", now=job.created_at + timedelta(days=1)), [job.id])
        self.make_due(job.id)
        self.assertEqual(self.work(), "done")
        self.assertEqual(len(self.vertex_calls()), 1)
        self.assertEqual(tasks.get(self.task.id).status, task_states.AWAITING_APPROVAL)

    def test_a_job_that_cannot_succeed_ends_at_once_and_one_that_keeps_failing_ends_after_three_tries(self):
        self.api("POST", f"/tasks/{self.task.id}/write")
        with patch.object(draft_writer, "write_draft", side_effect=RuntimeError("still down")):
            for attempt in range(agent_runner.MAX_ATTEMPTS):
                job = agent_jobs.latest_for_key(f"write_draft:{self.task.id}")
                self.make_due(job.id)
                self.assertEqual(self.work(), "failed" if attempt == agent_runner.MAX_ATTEMPTS - 1 else "retry")
        job = agent_jobs.latest_for_key(f"write_draft:{self.task.id}")
        self.assertEqual((job.status, job.error_reason), ("failed", agent_runner.REASON_TOO_MANY_TRIES))
        # a cap that is used up fails the task at once and is not retried
        other = tasks.create("pages-for-ai", self.workspace, "Another page", {})
        agent_jobs.enqueue("write_draft", self.workspace, f"write_draft:{other.id}", {"task_id": other.id})
        with patch.object(draft_writer, "write_draft", side_effect=draft_writer.DraftNotSupported("There is no skill.")):
            self.assertEqual(self.work(), "failed")

    def test_two_workers_never_take_the_same_job(self):
        for index in range(6):
            agent_jobs.enqueue("plan", self.workspace, f"plan:{index}", {"diagnosis_id": str(index)})
        taken, lock = [], threading.Lock()

        def take(name):
            while (job := agent_jobs.claim_next(name)) is not None:
                with lock:
                    taken.append(job.id)

        threads = [threading.Thread(target=take, args=(f"w{i}",)) for i in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len(taken), 6)
        self.assertEqual(len(set(taken)), 6)

    def make_due(self, job_id):
        from shared.db.models import AgentJob
        from shared.db.session import session_scope
        from shared.db.repositories.agent_jobs import _utcnow

        with session_scope() as session:
            session.get(AgentJob, job_id).run_after = _utcnow() - timedelta(seconds=1)


class DecisionTests(ApprovalCase):
    def edit(self, version, **changes):
        return self.api("PUT", f"/tasks/{self.task.id}/draft", {"base_version": version, "editor": "founder", **changes})

    def test_an_edit_is_a_new_version_and_the_old_one_stays(self):
        self.make_draft()
        original = self.detail()["draft"]["body"]
        status, _, edited = self.edit(1, body="A better first line.\n\nSecond paragraph.")
        self.assertEqual(status, 200)
        self.assertEqual((edited["version"], edited["draft"]["body"], edited["draft"]["edited"]), (2, "A better first line.\n\nSecond paragraph.", True))
        self.assertEqual([(v["version"], v["created_by"]) for v in edited["versions"]], [(1, "writer"), (2, "admin")])  # the name comes from the session, not from the request
        self.assertEqual(tasks.get_version(self.task.id, 1)["body"], original)
        self.assertEqual(edited["draft"]["title"], self.detail()["draft"]["title"])  # what was not sent stays
        self.assertEqual(self.edit(2, title="New title")[2]["version"], 3)

    def test_a_person_who_looked_at_an_older_version_cannot_overwrite_a_newer_one(self):
        self.make_draft()
        self.edit(1, body="First person.")
        status, _, body = self.edit(1, body="Second person, who saw version 1.")
        self.assertEqual(status, 409)
        self.assertIn("更新的一份", body["detail"])
        self.assertEqual(self.detail()["draft"]["body"], "First person.")

    def test_two_edits_at_the_same_moment_make_one_new_version(self):
        self.make_draft()
        outcomes = []

        def go(text):
            outcomes.append(self.edit(1, body=text)[0])

        threads = [threading.Thread(target=go, args=(f"Text {i}",)) for i in range(2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(outcomes), [200, 409])
        self.assertEqual(self.detail()["version"], 2)

    def test_an_edit_needs_a_draft_a_change_and_an_open_task(self):
        self.assertEqual(self.edit(1, body="x")[0], 409)  # no draft yet
        self.make_approvable()
        self.assertEqual(self.api("PUT", f"/tasks/{self.task.id}/draft", {"base_version": 1})[0], 422)
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 1, "confirmed_unsupported_claims": True})[0], 200)
        self.assertEqual(self.edit(1, body="too late")[0], 409)
        self.assertEqual(self.api("PUT", "/tasks/missing/draft", {"base_version": 1, "body": "x"})[0], 404)

    def test_approving_keeps_a_copy_of_the_version_that_was_seen_and_deciding_twice_changes_nothing(self):
        self.make_draft()
        self.edit(1, body="The words that were approved.")
        tasks.save_check(self.task.id, 2, {"claims": 1, "unsupported": [], "check_method": "m"})
        stale = self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 1, "approver": "founder", "confirmed_unsupported_claims": True})
        self.assertEqual(stale[0], 409)  # decided on a version that is not the newest
        self.assertEqual(self.detail()["task"]["status"], task_states.AWAITING_APPROVAL)
        status, _, approved = self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 2, "approver": "founder", "confirmed_unsupported_claims": True})
        self.assertEqual(status, 200)
        self.assertEqual(approved["task"]["status"], task_states.APPROVED)
        self.assertEqual(approved["approval"]["decision"], "approved")
        self.assertEqual(approved["approval"]["content_seen"]["draft"]["body"], "The words that were approved.")
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 2, "confirmed_unsupported_claims": True})[0], 200)
        self.assertEqual(len([l for l in self.detail()["log"] if l["event"] == "decided"]), 1)
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/reject", {"version": 2, "reason": "Changed my mind."})[0], 409)

    def test_a_draft_with_claims_that_have_no_fact_needs_the_check_to_be_confirmed(self):
        self.make_approvable()
        self.assertTrue(self.detail()["draft"]["unsupported_claims"])
        for body in ({"version": 1}, {"version": 1, "confirmed_unsupported_claims": False}):
            status, _, answer = self.api("POST", f"/tasks/{self.task.id}/approve", body)
            self.assertEqual((status, answer["detail"]), (422, zh(task_routes.NEED_CHECK)))
        self.assertEqual(self.detail()["task"]["status"], task_states.AWAITING_APPROVAL)
        self.assertIsNone(tasks.get_approval(self.task.id))
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 1, "confirmed_unsupported_claims": True})[0], 200)

    def test_a_draft_with_every_claim_backed_is_approved_without_the_confirmation(self):
        self.make_approvable()
        with session_scope() as session:
            row = session.get(Task, self.task.id)
            content = dict(row.content)
            content["draft"] = {**content["draft"], "unsupported_claims": []}
            row.content = content
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 1})[0], 200)

    def test_a_draft_with_a_missing_fact_marker_can_never_be_approved(self):
        self.make_draft()
        self.assertTrue(draft_writer.open_fact_markers(tasks.get(self.task.id).content["draft"]))
        for body in ({"version": 1}, {"version": 1, "confirmed_unsupported_claims": True}):
            status, _, answer = self.api("POST", f"/tasks/{self.task.id}/approve", body)
            self.assertEqual((status, answer["detail"]), (422, "批准以前，请把缺的事实补上，或者把标记删掉。"))
        self.assertEqual(self.detail()["task"]["status"], task_states.AWAITING_APPROVAL)
        self.assertIsNone(tasks.get_approval(self.task.id))
        self.assertEqual(self.edit(1, body="Now it says 40 customers.")[0], 200)  # removing the marker opens the way
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 2, "confirmed_unsupported_claims": True})[0], 422)  # but the new words need a check first
        tasks.save_check(self.task.id, 2, {"claims": 1, "unsupported": [], "check_method": "m"})
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 2, "confirmed_unsupported_claims": True})[0], 200)

    def test_a_marker_in_the_title_the_description_or_the_schema_blocks_too(self):
        for key in ("title", "description", "schema"):
            with self.subTest(key):
                self.assertEqual(draft_writer.open_fact_markers({key: "x [fact needed: price] y"}), ["price"])
        self.assertEqual(draft_writer.open_fact_markers({"body": "All facts are here."}), [])

    def test_rejecting_never_needs_the_confirmation(self):
        self.make_draft()
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/reject", {"version": 1, "reason": "No."})[0], 200)

    def test_a_rejection_needs_a_reason_and_keeps_it(self):
        self.make_draft()
        for reason in ("", "   "):
            status, _, body = self.api("POST", f"/tasks/{self.task.id}/reject", {"version": 1, "reason": reason})
            self.assertEqual((status, body["detail"]), (422, "请说一下为什么退回这份稿子。"))
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/reject", {"version": 1})[0], 422)
        self.assertEqual(self.detail()["task"]["status"], task_states.AWAITING_APPROVAL)
        status, _, rejected = self.api("POST", f"/tasks/{self.task.id}/reject", {"version": 1, "reason": " Too  generic. ", "approver": "founder"})
        self.assertEqual(status, 200)
        self.assertEqual((rejected["task"]["status"], rejected["approval"]["reason"]), (task_states.REJECTED, "Too generic."))
        self.assertEqual(self.edit(1, body="x")[0], 409)

    def test_only_a_task_that_waits_for_a_decision_can_be_decided(self):
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 1})[0], 409)  # still proposed
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/reject", {"version": 1, "reason": "no"})[0], 409)
        self.assertEqual(self.api("POST", "/tasks/missing/approve", {"version": 1})[0], 404)

    def test_two_people_deciding_at_the_same_moment_make_one_decision(self):
        self.make_approvable()
        outcomes = []

        def go(path, body):
            outcomes.append(self.api("POST", f"/tasks/{self.task.id}/{path}", body)[0])

        threads = [
            threading.Thread(target=go, args=("approve", {"version": 1, "approver": "a", "confirmed_unsupported_claims": True})),
            threading.Thread(target=go, args=("reject", {"version": 1, "approver": "b", "reason": "No."})),
        ]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(sorted(outcomes), [200, 409])
        detail = self.detail()
        self.assertEqual({"approved": task_states.APPROVED, "rejected": task_states.REJECTED}[detail["approval"]["decision"]], detail["task"]["status"])

    def test_nothing_is_sent_outside_geora_when_a_task_is_approved(self):
        self.make_approvable()
        before = len(self.sent)
        self.api("POST", f"/tasks/{self.task.id}/approve", {"version": 1, "confirmed_unsupported_claims": True})
        self.assertEqual(len(self.sent), before)
        self.assertEqual(tasks.get(self.task.id).status, task_states.APPROVED)  # it waits for the publish step, which is not built


class RetryTests(ApprovalCase):
    def fail_the_check_three_times(self):
        """The writer works, the fact check fails three times: the task ends as failed with its draft written and paid."""
        self.api("POST", f"/tasks/{self.task.id}/write")
        self.replies = [_gemini(DRAFT_TEXT), _deepseek({}, 500), _deepseek({}, 500), _deepseek({}, 500)]
        results_seen = []
        for _ in range(3):
            job = agent_jobs.latest_for_key(f"write_draft:{self.task.id}")
            self.make_due(job.id)
            results_seen.append(self.work())
        self.assertEqual(tasks.get(self.task.id).status, task_states.FAILED)

    def make_due(self, job_id):
        WritingTests.make_due(self, job_id)

    def test_a_failed_task_starts_again_from_the_failed_step_without_paying_the_writer_again(self):
        self.fail_the_check_three_times()
        writer_calls = len(self.vertex_calls())
        self.assertEqual(writer_calls, 1)
        listed = self.api("GET", f"/workspaces/{self.workspace}/tasks")[2]["tasks"]
        self.assertTrue(next(t for t in listed if t["id"] == self.task.id)["can_retry"])
        status, _, body = self.api("POST", f"/tasks/{self.task.id}/retry")
        self.assertEqual((status, body["task"]["status"]), (202, task_states.PROPOSED))
        self.assertEqual(body["job"]["status"], "queued")
        self.replies = [_deepseek(CLAIMS), _deepseek(VERDICTS)]
        self.assertEqual(self.work(), "done")
        self.assertEqual(len(self.vertex_calls()), writer_calls)  # the finished step was not done or paid again
        detail = self.detail()
        self.assertEqual(detail["task"]["status"], task_states.AWAITING_APPROVAL)
        events = [line["event"] for line in detail["log"]]
        self.assertIn("retried", events)  # the history stays
        self.assertEqual(events.count("step_failed"), 3)
        self.assertEqual(len(tasks.list_for_workspace(self.workspace)), 1)

    def test_a_double_click_makes_one_job_and_a_task_that_did_not_fail_is_refused(self):
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/retry")[0], 409)
        self.fail_the_check_three_times()
        self.api("POST", f"/tasks/{self.task.id}/retry")
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/retry")[0], 202)
        self.assertEqual(len([j for j in agent_jobs.list_for_workspace(self.workspace) if j.status == "queued"]), 1)
        self.assertEqual(self.api("POST", "/tasks/missing/retry")[0], 404)

    def test_a_task_that_failed_after_its_draft_cannot_be_tried_again(self):
        self.make_draft()
        tasks.fail(self.task.id, "Something later went wrong.")
        self.assertFalse(tasks.can_retry(self.task.id))
        self.assertEqual(self.api("POST", f"/tasks/{self.task.id}/retry")[0], 409)
        with self.assertRaises(task_states.InvalidMove):
            tasks.reopen(self.task.id)

    def test_a_retry_with_too_few_facts_says_so(self):
        self.fail_the_check_three_times()
        for index in range(4):
            facts.delete_fact(self.workspace, f"extra_{index}")
        status, _, body = self.api("POST", f"/tasks/{self.task.id}/retry")
        self.assertEqual((status, body["detail"]), (422, "写稿以前，请先添加至少 5 条产品事实。"))


class FactCountTests(ApprovalCase):
    def test_a_task_cannot_be_written_with_fewer_than_five_facts_and_the_page_says_why(self):
        facts.delete_fact(self.workspace, "extra_0")
        listed = self.api("GET", f"/workspaces/{self.workspace}/tasks")[2]["tasks"][0]
        self.assertEqual((listed["can_write"], listed["write_blocked"]), (False, "写稿以前，请先添加至少 5 条产品事实。"))
        self.assertEqual(self.detail()["task"]["write_blocked"], listed["write_blocked"])
        status, _, body = self.api("POST", f"/tasks/{self.task.id}/write")
        self.assertEqual((status, body["detail"]), (422, listed["write_blocked"]))
        self.assertEqual(agent_jobs.list_for_workspace(self.workspace), [])
        self.assertEqual(self.sent, [])

    def test_a_job_made_before_the_facts_were_removed_ends_with_the_same_sentence(self):
        self.api("POST", f"/tasks/{self.task.id}/write")
        facts.delete_fact(self.workspace, "extra_0")
        self.assertEqual(self.work(), "failed")
        job = agent_jobs.latest_for_key(f"write_draft:{self.task.id}")
        self.assertEqual(job.error_reason, "Add at least 5 facts about the product before writing a draft.")
        self.assertEqual(self.sent, [])


class RepositoryTests(ApprovalCase):
    def test_a_rejection_without_a_reason_is_refused_by_the_code_and_by_the_database(self):
        self.make_draft()
        with self.assertRaises(tasks.RejectionNeedsReason):
            tasks.decide(self.task.id, "founder", "rejected", "  ")
        from sqlalchemy.exc import IntegrityError
        from shared.db.models import Approval
        from shared.db.session import session_scope

        with self.assertRaises(IntegrityError), session_scope() as session:
            session.add(Approval(task_id=self.task.id, approver="x", decision="rejected", content_seen={}))
            session.flush()

    def test_the_worker_looks_at_the_agent_queue_when_no_diagnosis_waits(self):
        from worker import runner
        import threading as _threading

        self.assertIsNone(runner.run_once("worker-test", _threading.Event()))
        self.api("POST", f"/tasks/{self.task.id}/write")
        self.replies = [_gemini(DRAFT_TEXT), _deepseek(CLAIMS), _deepseek(VERDICTS)]
        self.assertEqual(runner.run_once("worker-test", _threading.Event()), "done")
        self.assertEqual(tasks.get(self.task.id).status, task_states.AWAITING_APPROVAL)


if __name__ == "__main__":
    unittest.main()
