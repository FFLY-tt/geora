"""
The agent runtime with fake tools and fake providers: the path of a task, the refusal of outside actions before
approval, steps that run once, three failures, the log, the spending cap, the approval record and the skills.
"""

import hashlib
import logging
import shutil
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from agent.runtime import (
    EXTERNAL_ACTION, READ_ONLY, AgentRuntime, SkillError, SkillLibrary, StepBusy, StepFailed, Tool, ToolRefused, ToolRegistry,
)
from agent.runtime import skills as skills_module
from shared import providers, task_states
from shared.db.repositories import tasks
from tests.test_providers import FakeProviders, _chat, _reply

PATH = [
    task_states.DRAFTED, task_states.AWAITING_APPROVAL, task_states.APPROVED, task_states.EXECUTED, task_states.MEASURED,
]


class Effects:
    """Fake tools that count what they did, so a test can see that an effect happened once."""

    def __init__(self):
        self.published: list[tuple[str, str]] = []
        self.looked: list[str] = []
        self.registry = ToolRegistry()
        self.registry.register(Tool("look", READ_ONLY, lambda idempotency_key, **kw: self.looked.append(idempotency_key) or "seen"))
        self.registry.register(Tool("publish", EXTERNAL_ACTION, lambda idempotency_key, **kw: self.published.append((idempotency_key, kw.get("text", ""))) or "published"))


class RuntimeCase(FakeProviders):
    def setUp(self):
        super().setUp()
        self.fx = Effects()
        self.runtime = AgentRuntime(self.fx.registry)

    def new_task(self, **kw):
        workspace_id = kw.pop("workspace_id", None) or self.make_workspace(None)
        return tasks.create("article", workspace_id, "A test task", **kw)

    def approve(self, task):
        for state in (task_states.DRAFTED, task_states.AWAITING_APPROVAL):
            tasks.move(task.id, state)
        tasks.decide(task.id, "founder@example.com", "approved")


class StatePathTests(RuntimeCase):
    def test_a_task_walks_the_whole_path_in_order(self):
        task = self.new_task()
        self.assertEqual(task.status, task_states.PROPOSED)
        for state in PATH:
            self.assertEqual(tasks.move(task.id, state).status, state)
        self.assertEqual(tasks.get(task.id).status, task_states.MEASURED)
        moves = [line["message"] for line in tasks.log_lines(task.id) if line["event"] == "moved"]
        self.assertEqual(moves, ["proposed -> drafted", "drafted -> awaiting_approval", "awaiting_approval -> approved", "approved -> executed", "executed -> measured"])

    def test_every_move_that_is_not_allowed_is_refused_and_changes_nothing(self):
        for current in task_states.ALL_STATES:
            for wanted in task_states.ALL_STATES:
                if task_states.can_move(current, wanted):
                    continue
                with self.subTest(current=current, wanted=wanted):
                    task = self.new_task()
                    self._put_in(task.id, current)
                    with self.assertRaises(task_states.InvalidMove):
                        tasks.move(task.id, wanted)
                    self.assertEqual(tasks.get(task.id).status, current)

    def _put_in(self, task_id, state):
        from sqlalchemy import update

        from shared.db.models import Task
        from shared.db.session import session_scope

        with session_scope() as session:
            session.execute(update(Task).where(Task.id == task_id).values(status=state))

    def test_the_allowed_moves_are_exactly_the_ones_in_the_plan(self):
        self.assertEqual(task_states.ALLOWED_MOVES[task_states.AWAITING_APPROVAL], {task_states.APPROVED, task_states.REJECTED, task_states.FAILED})
        self.assertEqual(task_states.FINAL_STATES, {task_states.MEASURED, task_states.REJECTED, task_states.FAILED})
        for state in task_states.ALL_STATES:
            self.assertEqual(task_states.can_move(state, task_states.FAILED), state not in task_states.FINAL_STATES)

    def test_a_status_outside_the_list_is_refused_by_the_database(self):
        from sqlalchemy.exc import IntegrityError

        task = self.new_task()
        with self.assertRaises(IntegrityError):
            self._put_in(task.id, "flying")


class WorkspaceTests(RuntimeCase):
    def test_a_task_without_a_workspace_is_refused(self):
        for bad in (None, "3", True):
            with self.assertRaises(ValueError):
                tasks.create("article", bad)

    def test_the_database_refuses_a_task_without_a_workspace_and_a_workspace_with_tasks_stays(self):
        from sqlalchemy import text
        from sqlalchemy.exc import IntegrityError

        from shared.db.session import session_scope

        with self.assertRaises(IntegrityError), session_scope() as session:
            session.execute(text("INSERT INTO tasks (id, kind) VALUES ('x', 'article')"))
        task = self.new_task()
        with self.assertRaises(IntegrityError), session_scope() as session:
            session.execute(text("DELETE FROM workspaces WHERE id = :id"), {"id": task.workspace_id})


class ToolTests(RuntimeCase):
    def test_an_outside_action_is_refused_until_the_task_is_approved(self):
        task = self.new_task()
        for state in (task_states.DRAFTED, task_states.AWAITING_APPROVAL):
            with self.assertRaises(ToolRefused):
                self.runtime.run_step(task.id, f"publish-{state}", lambda ctx: {"r": ctx.tool("publish", text="hello")})
            tasks.move(task.id, state)
        with self.assertRaises(ToolRefused):
            self.runtime.run_step(task.id, "publish-before", lambda ctx: {"r": ctx.tool("publish", text="hello")})
        self.assertEqual(self.fx.published, [])
        self.assertIn("tool_refused", [line["event"] for line in tasks.log_lines(task.id)])

        tasks.decide(task.id, "founder@example.com", "approved")
        out = self.runtime.run_step(task.id, "publish", lambda ctx: {"r": ctx.tool("publish", text="hello")})
        self.assertEqual(out, {"r": "published"})
        self.assertEqual(self.fx.published, [(f"{task.id}:publish", "hello")])

    def test_a_refused_task_that_was_rejected_never_publishes(self):
        task = self.new_task()
        for state in (task_states.DRAFTED, task_states.AWAITING_APPROVAL):
            tasks.move(task.id, state)
        tasks.decide(task.id, "founder@example.com", "rejected", "Not what we want.")
        with self.assertRaises(task_states.InvalidMove):
            self.runtime.run_step(task.id, "publish", lambda ctx: ctx.tool("publish"))
        self.assertEqual(self.fx.published, [])

    def test_a_read_only_tool_runs_without_approval(self):
        task = self.new_task()
        self.assertEqual(self.runtime.run_step(task.id, "look", lambda ctx: {"r": ctx.tool("look")}), {"r": "seen"})

    def test_a_refusal_does_not_use_up_a_try(self):
        task = self.new_task()
        for _ in range(5):
            with self.assertRaises(ToolRefused):
                self.runtime.run_step(task.id, "publish", lambda ctx: ctx.tool("publish"))
        self.assertEqual(tasks.get_step(task.id, "publish").attempts, 0)
        self.assertEqual(tasks.get(task.id).status, task_states.PROPOSED)

    def test_an_unknown_kind_cannot_be_registered(self):
        with self.assertRaises(ValueError):
            Tool("x", "sometimes", lambda **kw: None)


class StepTests(RuntimeCase):
    def test_the_same_step_twice_has_one_effect(self):
        task = self.new_task()
        self.approve(task)
        calls = []

        def handler(ctx):
            calls.append(1)
            return {"r": ctx.tool("publish", text="once")}

        first = self.runtime.run_step(task.id, "publish", handler)
        second = self.runtime.run_step(task.id, "publish", handler)
        self.assertEqual(first, second)
        self.assertEqual(len(calls), 1)
        self.assertEqual(len(self.fx.published), 1)
        self.assertIn("step_skipped", [line["event"] for line in tasks.log_lines(task.id)])

    def test_two_workers_at_once_run_the_step_once(self):
        task = self.new_task()
        inside, release = threading.Event(), threading.Event()
        runs, results = [], []

        def slow(ctx):
            runs.append(1)
            inside.set()
            release.wait(5)
            return {"ok": True}

        first = threading.Thread(target=lambda: results.append(self.runtime.run_step(task.id, "s", slow)))
        first.start()
        self.assertTrue(inside.wait(5))
        with self.assertRaises(StepBusy):
            self.runtime.run_step(task.id, "s", slow)
        release.set()
        first.join(5)
        self.assertEqual((runs, results), ([1], [{"ok": True}]))

    def test_a_step_left_by_a_dead_worker_is_taken_over_after_its_lease(self):
        from datetime import datetime, timedelta, timezone

        task = self.new_task()
        long_ago = datetime.now(timezone.utc) - tasks.STEP_LEASE - timedelta(minutes=1)
        tasks.claim_step(task.id, "s", now=long_ago)  # the worker started it and died
        self.assertEqual(self.runtime.run_step(task.id, "s", lambda ctx: {"ok": 1}), {"ok": 1})

    def test_three_failures_end_the_task_with_a_plain_reason(self):
        task = self.new_task()
        runs = []

        def broken(ctx):
            runs.append(1)
            raise ValueError("the draft was empty")

        for attempt in (1, 2):
            with self.assertRaises(StepFailed) as caught:
                self.runtime.run_step(task.id, "draft", broken)
            self.assertFalse(caught.exception.final)
            self.assertEqual(tasks.get(task.id).status, task_states.PROPOSED)
        with self.assertRaises(StepFailed) as caught:
            self.runtime.run_step(task.id, "draft", broken)
        self.assertTrue(caught.exception.final)
        done = tasks.get(task.id)
        self.assertEqual((done.status, len(runs)), (task_states.FAILED, 3))
        self.assertIn("did not work after 3 tries", done.failure_reason)
        self.assertIn("the draft was empty", done.failure_reason)
        with self.assertRaises(task_states.InvalidMove):  # a failed task runs nothing more
            self.runtime.run_step(task.id, "draft", broken)
        self.assertEqual(len(runs), 3)

    def test_a_step_that_works_on_the_second_try_is_done(self):
        task = self.new_task()
        tries = []

        def flaky(ctx):
            tries.append(1)
            if len(tries) == 1:
                raise RuntimeError("first time")
            return {"ok": True}

        with self.assertRaises(StepFailed):
            self.runtime.run_step(task.id, "s", flaky)
        self.assertEqual(self.runtime.run_step(task.id, "s", flaky), {"ok": True})
        self.assertEqual(tasks.get(task.id).status, task_states.PROPOSED)

    def test_a_service_that_refuses_our_key_ends_the_task_at_once(self):
        task = self.new_task()
        self.replies = [_reply({}, 401)]
        with self.assertRaises(StepFailed) as caught:
            self.runtime.run_step(task.id, "s", lambda ctx: providers.deepseek_chat({"model": "deepseek-chat"}, purpose="draft"))
        self.assertTrue(caught.exception.final)
        self.assertEqual(tasks.get(task.id).status, task_states.FAILED)
        self.assertEqual(len(self.sent), 1)

    def test_every_log_line_has_the_task_id_and_so_do_the_outside_calls(self):
        task = self.new_task()
        self.replies = [_reply(_chat(10, 10))]
        with self.assertLogs("shared.db.repositories.tasks", level=logging.INFO) as logs:
            self.runtime.run_step(task.id, "s", lambda ctx: providers.deepseek_chat({"model": "deepseek-chat"}, purpose="draft") and {"ok": 1})
            tasks.move(task.id, task_states.DRAFTED)
        self.assertTrue(logs.output and all(f"Task {task.id}:" in line for line in logs.output))
        self.assertEqual([r.diagnosis_id for r in self.rows()], [task.id])
        self.assertGreaterEqual(len(tasks.log_lines(task.id)), 3)


class CapTests(RuntimeCase):
    def test_a_workspace_over_its_cap_stops_the_task_and_says_why(self):
        task = self.new_task(workspace_id=self.make_workspace("0"))
        with self.assertRaises(StepFailed) as caught:
            self.runtime.run_step(task.id, "draft", lambda ctx: providers.deepseek_chat({"model": "deepseek-chat"}, purpose="draft"))
        self.assertTrue(caught.exception.final)
        self.assertEqual(self.sent, [])  # the call never left
        self.assertEqual([r.status for r in self.rows()], ["refused_cap"])
        done = tasks.get(task.id)
        self.assertEqual(done.status, task_states.FAILED)
        self.assertIn("monthly spending limit", done.failure_reason)
        self.assertIn("cap_stop", [line["event"] for line in tasks.log_lines(task.id)])
        self.assertEqual(tasks.get_step(task.id, "draft").attempts, 0)  # not a failure of the step

    def test_a_workspace_under_its_cap_works(self):
        task = self.new_task(workspace_id=self.make_workspace("5"))
        self.replies = [_reply(_chat(10, 10))]
        self.runtime.run_step(task.id, "draft", lambda ctx: providers.deepseek_chat({"model": "deepseek-chat"}, purpose="draft") and {"ok": 1})
        self.assertEqual([r.workspace_id for r in self.rows()], [task.workspace_id])


class ApprovalTests(RuntimeCase):
    def _awaiting(self, content):
        task = self.new_task(content=content)
        for state in (task_states.DRAFTED, task_states.AWAITING_APPROVAL):
            tasks.move(task.id, state)
        return task

    def test_the_approval_keeps_who_when_what_and_a_copy_of_the_content(self):
        task = self._awaiting({"text": "version one"})
        approval, created = tasks.decide(task.id, "founder@example.com", "approved")
        self.assertTrue(created)
        self.assertEqual((approval.approver, approval.decision, approval.content_seen), ("founder@example.com", "approved", {"text": "version one"}))
        self.assertIsNotNone(approval.decided_at)
        self.assertEqual(tasks.get(task.id).status, task_states.APPROVED)

        tasks.update_content(task.id, {"text": "version two"})  # edited afterwards
        self.assertEqual(tasks.get(task.id).content, {"text": "version two"})
        self.assertEqual(tasks.get_approval(task.id).content_seen, {"text": "version one"})

    def test_a_double_click_makes_one_record_and_the_other_decision_is_refused(self):
        task = self._awaiting({"text": "x"})
        first, _ = tasks.decide(task.id, "a@example.com", "approved")
        again, created = tasks.decide(task.id, "b@example.com", "approved")
        self.assertEqual((created, again.approver), (False, "a@example.com"))
        with self.assertRaises(tasks.AlreadyDecided):
            tasks.decide(task.id, "b@example.com", "rejected", "Not what we want.")
        self.assertEqual(tasks.get_approval(task.id).decision, "approved")

    def test_a_task_that_is_not_waiting_cannot_be_decided(self):
        task = self.new_task()
        with self.assertRaises(task_states.InvalidMove):
            tasks.decide(task.id, "a@example.com", "approved")
        self.assertIsNone(tasks.get_approval(task.id))

    def test_a_rejection_ends_the_task(self):
        task = self._awaiting({"text": "x"})
        tasks.decide(task.id, "a@example.com", "rejected", "Not what we want.")
        self.assertEqual(tasks.get(task.id).status, task_states.REJECTED)
        with self.assertRaises(task_states.InvalidMove):
            tasks.move(task.id, task_states.APPROVED)

    def test_two_people_deciding_at_once_make_one_record(self):
        task = self._awaiting({"text": "x"})
        outcomes = []

        def decide(who):
            try:
                outcomes.append(tasks.decide(task.id, who, "approved")[1])
            except Exception as error:  # pragma: no cover - none is expected
                outcomes.append(error)

        threads = [threading.Thread(target=decide, args=(f"p{i}@example.com",)) for i in range(5)]
        [t.start() for t in threads]
        [t.join(10) for t in threads]
        self.assertEqual(sorted(outcomes, key=str), [False] * 4 + [True])


class SkillTests(RuntimeCase):
    def test_the_catalog_reads_only_headers_and_a_load_reads_the_text(self):
        library = SkillLibrary()
        real = skills_module._read_full
        with patch.object(skills_module, "_read_full", side_effect=real) as read_full:
            catalog = library.catalog()
            read_full.assert_not_called()
            self.assertIn("example-skill", [s.name for s in catalog])
            self.assertTrue(all(s.description for s in catalog))
            skill = library.load("example-skill")
            self.assertEqual(read_full.call_count, 2)  # SKILL.md and its one template
        self.assertIn("Use this skill when a test needs a skill to load.", skill.body)
        self.assertNotIn("---", skill.body.splitlines()[0])
        self.assertEqual(list(skill.templates), ["template.md"])

    def test_a_step_records_the_name_and_the_hash_of_the_skill_it_used(self):
        task = self.new_task()
        with patch.object(skills_module, "_read_full", side_effect=skills_module._read_full) as read_full:
            self.runtime.run_step(task.id, "write", lambda ctx: {"len": len(ctx.skill("example-skill").body)})
            self.assertEqual(read_full.call_count, 2)  # read once, because the step asked for it
        step = tasks.get_step(task.id, "write")
        skill = SkillLibrary().load("example-skill")
        self.assertEqual(step.skills, [{"name": "example-skill", "hash": skill.content_hash}])
        folder = skills_module.SKILL_ROOT / "example-skill"
        expected = hashlib.sha256((folder / "SKILL.md").read_bytes())
        expected.update(b"\0template.md\0" + (folder / "template.md").read_bytes())
        self.assertEqual(skill.content_hash, expected.hexdigest())

    def test_a_step_that_uses_no_skill_reads_none(self):
        task = self.new_task()
        with patch.object(skills_module, "_read_full") as read_full:
            self.runtime.run_step(task.id, "plain", lambda ctx: {"names": [s.name for s in ctx.skill_catalog()]})
        read_full.assert_not_called()
        self.assertEqual(tasks.get_step(task.id, "plain").skills, [])

    def test_an_edited_skill_has_another_hash_and_the_old_record_stays(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        shutil.copytree(skills_module.SKILL_ROOT / "example-skill", root / "example-skill")
        runtime = AgentRuntime(self.fx.registry, SkillLibrary(root))
        task = self.new_task()
        runtime.run_step(task.id, "one", lambda ctx: ctx.skill("example-skill") and {})
        (root / "example-skill" / "SKILL.md").write_text((root / "example-skill" / "SKILL.md").read_text() + "\n4. A new line.\n")
        runtime.run_step(task.id, "two", lambda ctx: ctx.skill("example-skill") and {})
        one, two = (tasks.get_step(task.id, name).skills[0]["hash"] for name in ("one", "two"))
        self.assertNotEqual(one, two)

    def test_bad_skills_are_refused_with_a_clear_error(self):
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root)
        (root / "no-header").mkdir()
        (root / "no-header" / "SKILL.md").write_text("Just text.\n")
        (root / "wrong-name").mkdir()
        (root / "wrong-name" / "SKILL.md").write_text("---\nname: other\ndescription: d\n---\nBody\n")
        (root / "leaky").mkdir()
        (root / "leaky" / "SKILL.md").write_text("---\nname: leaky\ndescription: d\ntemplates: ../no-header/SKILL.md\n---\nBody\n")
        library = SkillLibrary(root)
        with self.assertRaises(SkillError):
            library.catalog()
        for name in ("no-header", "wrong-name", "leaky", "missing", "../x"):
            with self.subTest(name=name), self.assertRaises(SkillError):
                library.load(name)


if __name__ == "__main__":
    unittest.main()
