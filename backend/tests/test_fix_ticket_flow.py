"""
The fix tickets from the database to the customer: making them in the worker, the unique key, the permission walls, the customer's
decision, "I made this change", the live check, and the delivery list with its proof. The website is a fake (tests/test_fix_tickets.py)
and the model is replaced. Two requests at once are tried with real threads.
"""

import json
import threading
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from sqlalchemy import func, select, update

from agent import fix_tickets
from agent.fix_tickets import META, ORGANIZATION, make_tickets
from api import main as api_main
from api import task_routes
from shared import task_states
from shared.config import Settings
from shared.db.models import AgentJob, Task, UsageCounter
from shared.db.repositories import agent_jobs, tasks
from shared.db.session import session_scope
from tests._asgi import call
from tests.test_customer_routes import CustomerCase
from tests.test_fix_tickets import FakeSite, Reply, fake_model, page
from worker import agent_runner


def count(model) -> int:
    with session_scope() as session:
        return session.scalar(select(func.count()).select_from(model))


def jsonld_page(ticket_code: str) -> str:
    """A home page that has the code of a ticket in its head, as the customer's developer would put it."""
    return f"<!doctype html><html><head><title>Acme</title>{ticket_code}</head><body><h1>Acme</h1></body></html>"


class FlowCase(CustomerCase):
    def setUp(self):
        super().setUp()
        patcher = patch("api.auth.settings", self.settings)
        patcher.start()
        self.addCleanup(patcher.stop)
        with FakeSite(), fake_model():
            self.made = make_tickets("acme.example", "Acme Demo", self.one, use_model=True)
        self.org = next(t for t in self.made["tickets"] if t["type"] == ORGANIZATION)
        self.meta = next(t for t in self.made["tickets"] if t["type"] == META)

    def add(self, item=None, workspace_id=None) -> str:
        item = item or self.org
        task = tasks.create_ticket(workspace_id or self.one, fix_tickets.TICKET_KIND, item["title"], item["content"], item["source_key"])
        return task.id

    def home(self, cookie=None, workspace_id=None):
        return self.send(cookie or self.ana, "GET", f"/api/workspaces/{workspace_id or self.one}/home")[2]

    def approve(self, task_id: str, cookie=None):
        return self.send(cookie or self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/approve", {"version": 1})

    def done(self, task_id: str, cookie=None, workspace_id=None):
        return self.send(cookie or self.ana, "POST", f"/api/workspaces/{workspace_id or self.one}/tickets/{task_id}/done")

    def work(self) -> str | None:
        return agent_runner.run_once("worker-test", heartbeat_seconds=60)

    def site_with_the_change(self, item=None) -> FakeSite:
        code = (item or self.org)["content"]["ticket"]["code"]
        return FakeSite({"https://acme.example/": Reply(jsonld_page(code))})


class CreateTests(FlowCase):
    def test_a_ticket_is_ready_for_the_customer_at_once_and_its_log_reads_like_a_written_task(self):
        task_id = self.add()
        task = tasks.get(task_id)
        self.assertEqual((task.status, task.kind), (task_states.AWAITING_APPROVAL, "ai-readability-fix"))
        with session_scope() as session:
            self.assertEqual(session.get(Task, task_id).source_key, self.org["source_key"])
        moves = [line["details"]["to"] for line in tasks.log_lines(task_id) if line["event"] == "moved"]
        self.assertEqual(moves, ["drafted", "awaiting_approval"])

    def test_the_same_ticket_is_made_once(self):
        first = self.add()
        self.assertIsNone(tasks.create_ticket(self.one, fix_tickets.TICKET_KIND, self.org["title"], self.org["content"], self.org["source_key"]))
        self.assertEqual(count(Task), 1)
        self.assertEqual(tasks.get(first).status, task_states.AWAITING_APPROVAL)

    def test_two_runs_at_once_make_one_ticket(self):
        results, barrier = [], threading.Barrier(6)

        def run():
            barrier.wait()
            results.append(tasks.create_ticket(self.one, fix_tickets.TICKET_KIND, self.org["title"], self.org["content"], self.org["source_key"]))

        threads = [threading.Thread(target=run) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len([r for r in results if r is not None]), 1)
        self.assertEqual(count(Task), 1)

    def test_the_same_page_in_another_workspace_is_another_ticket(self):
        self.add()
        self.add(workspace_id=self.two)
        self.assertEqual(count(Task), 2)


class WorkerMakesTicketsTests(FlowCase):
    def queue(self) -> agent_jobs.AgentJobView:
        job, _ = agent_jobs.enqueue("make_fix_tickets", self.one, f"make_fix_tickets:{self.one}", {})
        return job

    def test_the_job_stores_the_tickets_and_a_second_job_stores_nothing_more_and_opens_no_page_again(self):
        self.queue()
        with patch("agent.fix_tickets.make_tickets", return_value=self.made) as run:
            self.assertEqual(self.work(), "done")
            self.queue()
            self.assertEqual(self.work(), "done")
        self.assertEqual(run.call_count, 1, "the second run reads the tickets of the day, so the model is not asked again")
        self.assertEqual(count(Task), len(self.made["tickets"]))
        with session_scope() as session:
            results = [j.result for j in session.scalars(select(AgentJob).order_by(AgentJob.created_at))]
        self.assertEqual(results[0]["added"], len(self.made["tickets"]))
        self.assertEqual((results[1]["added"], results[1]["existing"]), (0, len(self.made["tickets"])))

    def test_a_run_without_a_model_says_what_it_left_out_and_is_not_kept_for_the_day(self):
        without = {**self.made, "skipped": [{"type": META, "page_url": "https://acme.example/", "why": "no_model"}]}
        with patch("agent.fix_tickets.make_tickets", return_value=without) as run:
            self.queue()
            self.assertEqual(self.work(), "done")
            self.queue()
            self.assertEqual(self.work(), "done")
        self.assertEqual(run.call_count, 2, "the team can ask again once the model works")
        self.assertEqual(count(Task), len(self.made["tickets"]), "and the tickets still exist once")
        with session_scope() as session:
            result = session.scalars(select(AgentJob.result).order_by(AgentJob.created_at)).first()
        self.assertEqual(result["skipped"], without["skipped"])

    def test_a_site_that_does_not_open_fails_the_job_with_one_plain_sentence_and_makes_nothing(self):
        self.queue()
        with patch("agent.fix_tickets.make_tickets", side_effect=fix_tickets.SiteUnreachable("We could not open your website. Please check the address and try again.")):
            self.assertEqual(self.work(), "failed")
        self.assertEqual(count(Task), 0)
        with session_scope() as session:
            self.assertIn("could not open your website", session.scalars(select(AgentJob.error_reason)).one())

    def test_a_workspace_without_a_website_fails_at_once(self):
        empty = self.new_workspace("No Site", "")
        agent_jobs.enqueue("make_fix_tickets", empty, f"make_fix_tickets:{empty}", {})
        self.assertEqual(self.work(), "failed")

    def test_the_run_is_inside_the_workspace_so_its_model_calls_count_for_it(self):
        self.queue()
        seen = []
        from shared.providers import core

        def fake(domain, name, workspace_id, use_model=True):
            seen.append(core._workspace_id.get())
            return self.made

        with patch("agent.fix_tickets.make_tickets", fake):
            self.work()
        self.assertEqual(seen, [self.one])


class OwnerStartsItTests(FlowCase):
    def start_run(self, cookie=None, workspace_id=None):
        return self.send(cookie or self.founder, "POST", f"/api/admin/workspaces/{workspace_id or self.one}/fix-tickets")

    def test_a_member_is_refused_and_nothing_is_queued_or_counted(self):
        self.assertEqual(self.start_run(self.ana)[0], 403)
        self.assertEqual((count(AgentJob), count(UsageCounter)), (0, 0))

    def test_no_sign_in_is_refused(self):
        self.assertEqual(self.send(None, "POST", f"/api/admin/workspaces/{self.one}/fix-tickets")[0], 401)
        self.assertEqual(count(AgentJob), 0)

    def test_the_owner_queues_one_job_and_a_second_click_shares_it_and_takes_no_second_place(self):
        status, _, first = self.start_run()
        self.assertEqual((status, first["created"]), (202, True))
        status, _, second = self.start_run()
        self.assertEqual((status, second["created"], second["job"]["id"]), (202, False, first["job"]["id"]))
        self.assertEqual(count(AgentJob), 1)
        with session_scope() as session:
            self.assertEqual(sorted(session.scalars(select(UsageCounter.count)).all()), [1, 1], "one place of the workspace and one of the total")

    def test_two_clicks_at_once_make_one_job_and_one_place(self):
        barrier, answers = threading.Barrier(2), []

        def click():
            barrier.wait()
            answers.append(self.start_run()[0])

        threads = [threading.Thread(target=click) for _ in range(2)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(answers, [202, 202])
        self.assertEqual(count(AgentJob), 1)
        with session_scope() as session:
            self.assertEqual(sorted(session.scalars(select(UsageCounter.count)).all()), [1, 1])

    def test_the_daily_limit_of_the_workspace_stops_the_run_and_queues_nothing(self):
        limited = Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token=None, agent_tool_per_workspace_per_day=1)
        with patch("api.agent_routes.settings", limited):
            self.assertEqual(self.start_run()[0], 202)
            with session_scope() as session:
                session.query(AgentJob).delete()  # the first run ended, so a new one may start, but the day is used up
            self.assertEqual(self.start_run()[0], 429)
        self.assertEqual(count(AgentJob), 0)

    def test_an_unknown_workspace_is_404(self):
        self.assertEqual(self.start_run(workspace_id=999999)[0], 404)

    def test_a_ticket_cannot_be_edited_by_hand_because_the_check_reads_what_we_made(self):
        task_id = self.add()
        status, _, body = self.send(self.founder, "PUT", f"/api/admin/tasks/{task_id}/draft", {"base_version": 1, "body": "<script>x</script>"})
        self.assertEqual(status, 409)
        self.assertEqual(tasks.get(task_id).content["draft"]["body"], self.org["content"]["ticket"]["code"])


class CustomerSeesTicketsTests(FlowCase):
    def test_the_list_shows_page_what_changes_why_and_before_and_no_code(self):
        task_id = self.add()
        waiting = self.home()["waiting"]
        self.assertEqual([w["id"] for w in waiting], [task_id])
        ticket = waiting[0]["ticket"]
        self.assertEqual(ticket["stage"], "decide")
        self.assertEqual(ticket["page"], "https://acme.example/")
        for key in ("what_changes", "why"):
            self.assertTrue(ticket[key], key)
        self.assertTrue(ticket["before"]["summary"] and ticket["before"]["checked_at"])
        self.assertNotIn("code", json.dumps(waiting), "the code is not in the list")

    def test_the_detail_has_the_code_and_the_three_ways_to_answer_without_a_request_for_changes(self):
        task_id = self.add()
        _, _, detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")
        self.assertTrue(detail["can_decide"] and detail["can_reject"])
        self.assertFalse(detail["can_ask_for_changes"])
        self.assertIn("application/ld+json", detail["ticket"]["code"])
        self.assertFalse(detail["ticket"]["can_mark_done"], "not before the customer approved")

    def test_a_customer_of_another_workspace_gets_404_for_everything_of_a_ticket(self):
        task_id = self.add()
        for method, path, body in (
            ("GET", f"/api/workspaces/{self.one}/drafts/{task_id}", None), ("POST", f"/api/workspaces/{self.one}/tickets/{task_id}/done", None),
            ("POST", f"/api/workspaces/{self.one}/drafts/{task_id}/approve", {"version": 1}),
        ):
            self.assertEqual(self.send(self.ben, method, path, body)[0], 404, f"{method} {path}: not a member of this workspace")
        self.assertEqual(self.send(self.ben, "POST", f"/api/workspaces/{self.two}/tickets/{task_id}/done")[0], 404, "the ticket is not found through another workspace")
        self.assertEqual(tasks.get(task_id).status, task_states.AWAITING_APPROVAL)

    def test_the_change_cannot_be_marked_before_the_approval(self):
        task_id = self.add()
        status, _, body = self.done(task_id)
        self.assertEqual(status, 409)
        self.assertEqual(tasks.get(task_id).status, task_states.AWAITING_APPROVAL)
        self.assertEqual(count(AgentJob), 0)

    def test_an_approved_ticket_waits_for_the_customer_to_make_the_change(self):
        task_id = self.add()
        self.assertEqual(self.approve(task_id)[0], 200)
        waiting = self.home()["waiting"]
        self.assertEqual((waiting[0]["id"], waiting[0]["ticket"]["stage"]), (task_id, "apply"))
        _, _, detail = self.send(self.ana, "GET", f"/api/workspaces/{self.one}/drafts/{task_id}")
        self.assertTrue(detail["ticket"]["can_mark_done"])

    def test_a_customer_cannot_strand_a_ticket_with_a_request_for_changes_or_a_fact(self):
        task_id = self.add()
        for path, body in (("changes", {"version": 1, "reason": "Change it"}), ("facts", {"version": 1, "need": "x", "value": "y"})):
            self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/{path}", body)[0], 409, path)
        self.assertEqual([w["id"] for w in self.home()["waiting"]], [task_id])

    def test_a_ticket_with_a_gap_in_the_facts_cannot_be_approved(self):
        item = json.loads(json.dumps(self.meta))
        item["content"]["draft"]["body"] += " [FACT NEEDED: the price]"
        task_id = self.add(item)
        status, _, body = self.approve(task_id)
        self.assertEqual(status, 422)
        self.assertEqual(tasks.get(task_id).status, task_states.AWAITING_APPROVAL)

    def test_tickets_of_a_line_that_is_not_open_are_not_shown(self):
        self.add()
        with patch("agent.planning.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, enabled_work_lines=("content",))):
            self.assertEqual(self.home()["waiting"], [])


class MarkAndCheckTests(FlowCase):
    def approved(self, item=None) -> str:
        task_id = self.add(item)
        self.assertEqual(self.approve(task_id)[0], 200)
        return task_id

    def test_a_check_that_breaks_is_counted_and_does_not_stick(self):
        task_id = self.approved()
        self.done(task_id)
        with patch("agent.fix_tickets.verify", side_effect=KeyError("expected")):
            self.assertEqual(self.work(), "done")
        self.assertEqual(tasks.get(task_id).content["ticket"]["verification"]["checks"], 1)
        self.assertEqual(tasks.get(task_id).status, task_states.EXECUTED)

    def test_saying_the_change_is_made_moves_the_ticket_and_queues_one_check(self):
        task_id = self.approved()
        status, _, detail = self.done(task_id)
        self.assertEqual(status, 200)
        self.assertEqual(tasks.get(task_id).status, task_states.EXECUTED)
        self.assertEqual(detail["ticket"]["stage"], "checking")
        with session_scope() as session:
            jobs = session.scalars(select(AgentJob).where(AgentJob.kind == "verify_ticket")).all()
        self.assertEqual(len(jobs), 1)
        self.assertEqual(self.home()["with_us"][0]["ticket"]["stage"], "checking")

    def test_a_double_click_and_two_clicks_at_once_share_one_check(self):
        task_id = self.approved()
        barrier = threading.Barrier(4)

        def click():
            barrier.wait()
            self.done(task_id)

        threads = [threading.Thread(target=click) for _ in range(4)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.done(task_id)
        self.assertEqual(count(AgentJob), 1)
        executed = [line for line in tasks.log_lines(task_id) if line["event"] == "executed"]
        self.assertEqual(len(executed), 1)

    def test_a_change_that_is_on_the_page_is_verified_and_delivered_with_its_proof(self):
        task_id = self.approved()
        self.done(task_id)
        with self.site_with_the_change():
            self.assertEqual(self.work(), "done")
        task = tasks.get(task_id)
        self.assertEqual(task.status, task_states.VERIFIED)
        self.assertTrue(task.content["ticket"]["verification"]["passed"])
        home = self.home()
        self.assertEqual((home["waiting"], home["with_us"]), ([], []))
        fixes = home["delivered"]["fixes"]
        self.assertEqual(fixes["count"], 1)
        row = fixes["items"][0]
        self.assertEqual(row["page"], "https://acme.example/")
        self.assertTrue(row["before"] and row["after"] and row["verified_at"] and row["before_at"])
        self.assertEqual(row["approved_by"], "A Person")
        self.assertEqual(home["delivered"]["count"], 0, "a fix is not a published page")

    def test_a_change_that_is_not_on_the_page_stays_with_us_with_the_reason_and_can_be_checked_again(self):
        task_id = self.approved()
        self.done(task_id)
        with FakeSite():
            self.assertEqual(self.work(), "done")
        self.assertEqual(tasks.get(task_id).status, task_states.EXECUTED)
        with_us = self.home()["with_us"]
        self.assertEqual(with_us[0]["id"], task_id)
        self.assertIn("could not find the data", with_us[0]["reason"])
        self.assertEqual(self.home()["delivered"]["fixes"]["count"], 0)
        self.done(task_id)  # check again: a new job, because the first one ended
        with self.site_with_the_change():
            self.assertEqual(self.work(), "done")
        self.assertEqual(tasks.get(task_id).status, task_states.VERIFIED)
        self.assertEqual(tasks.get(task_id).content["ticket"]["verification"]["checks"], 2)

    def test_a_ticket_is_checked_at_most_five_times(self):
        task_id = self.approved()
        for _ in range(fix_tickets.VERIFY_MAX_CHECKS):
            self.assertEqual(self.done(task_id)[0], 200)
            with FakeSite():
                self.assertEqual(self.work(), "done")
        status, _, body = self.done(task_id)
        self.assertEqual(status, 409)
        self.assertIn("several times", body["detail"])
        self.assertIsNone(self.work())

    def test_the_check_of_a_ticket_that_is_not_marked_fails_the_job_and_changes_nothing(self):
        task_id = self.add()
        agent_jobs.enqueue("verify_ticket", self.one, f"verify_ticket:{task_id}:0", {"task_id": task_id})
        with FakeSite() as site:
            self.assertEqual(self.work(), "failed")
        self.assertEqual(site.opened, [], "no page was opened for a ticket that is not marked")
        self.assertEqual(tasks.get(task_id).status, task_states.AWAITING_APPROVAL)

    def test_a_check_that_runs_twice_for_a_verified_ticket_does_nothing_more(self):
        task_id = self.approved()
        self.done(task_id)
        with self.site_with_the_change() as site:
            self.work()
            opened = len(site.opened)
            agent_jobs.enqueue("verify_ticket", self.one, f"verify_ticket:{task_id}:9", {"task_id": task_id})
            self.assertEqual(self.work(), "done")
            self.assertEqual(len(site.opened), opened)
        self.assertEqual(tasks.get(task_id).content["ticket"]["verification"]["checks"], 1)

    def test_a_site_that_is_down_is_a_failed_check_with_a_reason_and_not_a_stuck_job(self):
        import requests

        task_id = self.approved()
        self.done(task_id)
        with FakeSite({"https://acme.example/": requests.ConnectionError("down")}):
            self.assertEqual(self.work(), "done")
        self.assertIn("could not open the page", self.home()["with_us"][0]["reason"])

    def test_the_description_ticket_is_verified_by_its_new_description(self):
        task_id = self.approved(self.meta)
        self.done(task_id)
        proposal = self.meta["content"]["ticket"]["expected"]["description"]
        with FakeSite({"https://acme.example/": Reply(page(f'<meta name="description" content="{proposal}">', "<h1>Acme</h1>"))}) as site:
            self.work()
        self.assertEqual(tasks.get(task_id).status, task_states.VERIFIED)

    def test_the_delivery_list_of_one_workspace_never_shows_the_fixes_of_another(self):
        task_id = self.approved()
        self.done(task_id)
        with self.site_with_the_change():
            self.work()
        self.assertEqual(self.home(self.ben, self.two)["delivered"]["fixes"], {"count": 0, "items": []})

    def test_a_verified_ticket_can_still_become_measured_later_but_not_go_back(self):
        task_id = self.approved()
        self.done(task_id)
        with self.site_with_the_change():
            self.work()
        tasks.move(task_id, task_states.MEASURED)
        self.assertEqual(self.home()["delivered"]["fixes"]["count"], 1)
        with self.assertRaises(task_states.InvalidMove):
            tasks.move(task_id, task_states.EXECUTED)


class MadeAgainTests(FlowCase):
    """When a ticket of a page has ended, a later reading may or may not make a new one."""

    def later(self, item=None, evidence: str | None = None) -> dict:
        """The same ticket as a later reading of the site would make it."""
        item = json.loads(json.dumps(item or self.org))
        before = item["content"]["ticket"]["before"]
        before["checked_at"] = (datetime.now(timezone.utc) + timedelta(minutes=1)).isoformat()
        if evidence:
            before["evidence"] = evidence
        return item

    def make(self, item):
        return tasks.create_ticket(self.one, fix_tickets.TICKET_KIND, item["title"], item["content"], item["source_key"])

    def verified(self) -> str:
        task_id = self.add()
        self.approve(task_id)
        self.done(task_id)
        with self.site_with_the_change():
            self.work()
        self.assertEqual(tasks.get(task_id).status, task_states.VERIFIED)
        return task_id

    def rejected(self) -> str:
        task_id = self.add()
        self.assertEqual(self.send(self.ana, "POST", f"/api/workspaces/{self.one}/drafts/{task_id}/reject", {"version": 1, "reason": "We block them on purpose."})[0], 200)
        return task_id

    def test_a_problem_that_comes_back_after_it_was_verified_gets_a_new_ticket_that_says_so(self):
        old = self.verified()
        new = self.make(self.later())
        self.assertEqual(new.title, "Came back: " + self.org["title"])
        home = self.home()
        self.assertEqual([(w["id"], w["title"]) for w in home["waiting"]], [(new.id, new.title)])
        self.assertEqual([f["id"] for f in home["delivered"]["fixes"]["items"]], [old], "what was delivered stays delivered")

    def test_a_measured_ticket_counts_as_verified_and_the_words_are_not_said_twice(self):
        tasks.move(self.verified(), task_states.MEASURED)
        first = self.make(self.later())
        self.approve(first.id)
        self.done(first.id)
        with self.site_with_the_change():
            self.work()
        self.assertEqual(self.make(self.later()).title, "Came back: " + self.org["title"])

    def test_the_kept_reading_of_the_day_does_not_bring_back_a_verified_ticket(self):
        self.verified()  # self.org was read before the check passed
        self.assertIsNone(self.make(self.org))
        self.assertEqual(count(Task), 1)

    def test_a_rejected_ticket_is_not_made_again_while_what_we_found_is_the_same(self):
        self.rejected()
        self.assertIsNone(self.make(self.later()))
        self.assertEqual(self.home()["waiting"], [])

    def test_a_rejected_ticket_is_made_again_when_what_we_found_changed(self):
        self.rejected()
        new = self.make(self.later(evidence="something else"))
        self.assertEqual(new.title, self.org["title"], "it did not come back, it is different")
        self.assertIsNone(self.make(self.later(evidence="a third finding")), "one open ticket at a time")

    def test_a_rejected_ticket_from_before_the_fingerprint_stays_rejected(self):
        item = json.loads(json.dumps(self.org))
        del item["content"]["ticket"]["before"]["evidence"]
        task_id = self.add(item)
        tasks.decide(task_id, "ana@acme.example", "rejected", reason="No.")
        self.assertIsNone(self.make(self.later()))

    def test_an_open_ticket_is_not_made_twice_even_when_what_we_found_changed(self):
        self.add()
        self.assertIsNone(self.make(self.later(evidence="something else")))

    def test_a_failed_ticket_is_made_again(self):
        tasks.fail(self.add(), "It broke.")
        self.assertIsNotNone(self.make(self.later()))

    def test_two_runs_at_once_after_a_verified_ticket_make_one(self):
        self.verified()
        item, results, barrier = self.later(), [], threading.Barrier(6)

        def run():
            barrier.wait()
            results.append(self.make(item))

        threads = [threading.Thread(target=run) for _ in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual(len([r for r in results if r is not None]), 1)
        self.assertEqual(count(Task), 2)

    def test_a_planned_task_that_ended_keeps_its_key(self):
        planned = [{"kind": "comparison", "title": "A page", "content": {}, "source_key": "d:comparison:x"}]
        added, _ = tasks.create_planned(self.one, planned)
        tasks.fail(added[0].id, "No.")
        self.assertEqual(tasks.create_planned(self.one, planned), ([], 1))


class ManyDraftsTests(FlowCase):
    def test_many_other_tasks_never_push_a_fix_ticket_off_the_page(self):
        task_id = self.add()
        self.approve(task_id)
        for number in range(205):
            tasks.create_ticket(self.one, "comparison", f"Page {number}", {"draft": {"title": f"Page {number}"}}, f"d:{number}")
        with session_scope() as session:
            session.execute(update(Task).where(Task.kind == "comparison").values(status=task_states.APPROVED, updated_at=datetime.now(timezone.utc) + timedelta(days=1)))
        self.assertIn(task_id, [w["id"] for w in self.home()["waiting"]])


class AdminWordsTests(unittest.TestCase):
    def test_the_messages_the_team_can_see_are_turned_into_chinese(self):
        import re

        from api.admin_text import zh

        for line in (task_routes.TICKET_NOT_EDITABLE, "We could not open your website. Please check the address and try again.", "This company has no website address yet.",
                     "This task is not a fix ticket.", "This change is not marked as made yet.", "We have checked this change several times. Please ask our team to look at it."):
            self.assertRegex(zh(line), re.compile(r"[一-鿿]"), line)


if __name__ == "__main__":
    unittest.main()
