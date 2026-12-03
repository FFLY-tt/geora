"""
Weekly tracking: the slot of the week, the rounds the scheduler makes, the stops and restarts of the worker, the monthly limit,
pause and resume, a changed model, and the old question set that runs next to a new one. The clock and every model call are fakes.
Needs the test database.
"""

import threading
import unittest
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from unittest.mock import patch

from sqlalchemy import text

from api import main as api_main
from diagnosis import tracking_questions, tracking_rounds, tracking_schedule
from shared.config import Settings
from shared.db.models import Workspace
from shared.db.repositories import tracking as repo
from shared.db.session import session_scope
from tests import test_tracking as tt
from tests._asgi import call
from tests.test_tiered_questions import _pass
from worker import tracking_runner

UTC = timezone.utc
# Monday 9:00 in Toronto (winter, UTC minus 5) is 14:00 UTC.
MONDAY_9 = datetime(2026, 12, 7, 14, 0, tzinfo=UTC)
WEEK = timedelta(days=7)
TORONTO = {"weekday": 0, "hour": 9, "timezone": "America/Toronto"}


def settings_with(**over) -> Settings:
    return Settings(**{**Settings(perplexity_api_key=None, deepseek_api_key=None).__dict__, "answer_engine": "vertex_gemini", "tracking_baseline_gap_days": 0, **over})


class SlotTests(unittest.TestCase):
    def test_the_week_changes_at_the_slot_and_not_before(self):
        before = tracking_schedule.latest_slot(TORONTO, MONDAY_9 - timedelta(minutes=1))
        at = tracking_schedule.latest_slot(TORONTO, MONDAY_9)
        self.assertEqual((before[0], at[0]), ("2026-W49", "2026-W50"))
        self.assertEqual(at[1], MONDAY_9)
        self.assertEqual(tracking_schedule.latest_slot(TORONTO, MONDAY_9 + timedelta(days=6, hours=23))[0], "2026-W50")

    def test_the_slot_follows_the_clock_of_the_time_zone_through_the_change_to_summer_time(self):
        # In 2027 Toronto moves its clocks on March 14. A Monday 9:00 slot is 14:00 UTC before it and 13:00 UTC after it.
        winter = tracking_schedule.latest_slot(TORONTO, datetime(2027, 3, 9, 12, tzinfo=UTC))
        summer = tracking_schedule.latest_slot(TORONTO, datetime(2027, 3, 16, 12, tzinfo=UTC))
        self.assertEqual((winter[1].hour, summer[1].hour), (14, 13))

    def test_another_day_and_hour(self):
        friday = {"weekday": 4, "hour": 17, "timezone": "UTC"}
        key, slot = tracking_schedule.latest_slot(friday, datetime(2026, 12, 9, 8, tzinfo=UTC))
        self.assertEqual((key, slot), ("2026-W49", datetime(2026, 12, 4, 17, tzinfo=UTC)))

    def test_the_next_slot_is_a_week_after_the_newest_one(self):
        self.assertEqual(tracking_schedule.next_slot(TORONTO, MONDAY_9 + timedelta(days=2)), MONDAY_9 + WEEK)

    def test_a_bad_day_hour_or_time_zone_is_refused(self):
        for args in ((7, 9, "UTC"), (0, 24, "UTC"), (-1, 9, "UTC"), (0, 9, "Mars/Olympus")):
            with self.assertRaises(tracking_schedule.BadSchedule):
                tracking_schedule.check(*args)
        tracking_schedule.check(0, 9, "America/Toronto")


class WeeklyCase(tt.TrackingCase):
    """A workspace with a locked baseline, on the engine vertex_gemini."""

    def setUp(self):
        super().setUp()
        self.stop = threading.Event()
        self.use_settings(settings_with())
        self.set = self.approved()
        self.lock_baseline()

    def use_settings(self, new: Settings):
        for module in (tracking_rounds, tracking_schedule):
            patcher = patch.object(module, "settings", new)
            patcher.start()
            self.addCleanup(patcher.stop)

    def lock_baseline(self, fake=None):
        for _ in range(2):
            tracking_rounds.start_next_baseline_round(self.workspace_id)
            row = repo.claim_next("w1")
            tracking_runner.process(row, "w1", self.stop, 60, ask=fake or tt.FakeAnswers(hit=lambda q: q in tt.C1[:3], model="m-1"))
        self.assertIsNotNone(repo.get_baseline(self.set["id"]))

    def start_tracking(self, started=MONDAY_9 - timedelta(days=4)):
        repo.ensure_schedule(self.workspace_id, now=started)
        with session_scope() as session:
            session.execute(text("UPDATE tracking_schedules SET started_at = :s WHERE workspace_id = :w"), {"s": started, "w": self.workspace_id})
        return repo.get_schedule(self.workspace_id)

    def weekly(self, set_id=None):
        return [r for r in repo.list_rounds(set_id or self.set["id"]) if r["kind"] == "weekly"]

    def run_queued(self, fake=None):
        outcomes = []
        while (row := repo.claim_next("w1")) is not None:
            outcomes.append(tracking_runner.process(row, "w1", self.stop, 60, ask=fake or tt.FakeAnswers(hit=lambda q: q in tt.C1[:3], model="m-1")))
        return outcomes


class StartTests(WeeklyCase):
    def test_a_locked_baseline_starts_the_weekly_tracking_once(self):
        # lock_baseline ran the worker, which started the tracking.
        schedule = repo.get_schedule(self.workspace_id)
        self.assertEqual((schedule["state"], schedule["weekday"], schedule["hour"], schedule["timezone"]), ("active", 0, 9, "America/Toronto"))
        again, created = repo.ensure_schedule(self.workspace_id)
        self.assertFalse(created)
        self.assertEqual(again["started_at"], schedule["started_at"])

    def test_a_workspace_without_a_baseline_is_not_tracked(self):
        with session_scope() as session:
            other = Workspace(name="Other", domain="other.example")
            session.add(other)
            session.flush()
            other_id = other.id
        self.assertIsNone(repo.get_schedule(other_id))
        self.assertEqual([s["workspace_id"] for s in repo.list_schedules()], [self.workspace_id])


class SchedulerTests(WeeklyCase):
    def test_one_round_for_the_week_however_often_the_scheduler_looks(self):
        self.start_tracking()
        first = tracking_schedule.tick(MONDAY_9)
        self.assertEqual([(r["kind"], r["period_key"], r["status"], r["engine"]) for r in first], [("weekly", "2026-W50", "queued", "vertex_gemini")])
        for minutes in (0, 1, 60, 3000):
            self.assertEqual(tracking_schedule.tick(MONDAY_9 + timedelta(minutes=minutes)), [])
        self.assertEqual(len(self.weekly()), 1)

    def test_nothing_is_made_before_the_slot(self):
        # The newest slot is the one of last week. It is before the start of this tracking, so it is not made.
        self.start_tracking()
        self.assertEqual(tracking_schedule.tick(MONDAY_9 - timedelta(minutes=1)), [])

    def test_two_workers_at_the_same_moment_make_one_round(self):
        self.start_tracking()
        made = []

        def look():
            made.extend(tracking_schedule.tick(MONDAY_9))

        threads = [threading.Thread(target=look) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join()
        self.assertEqual(len(made), 1)
        self.assertEqual(len(self.weekly()), 1)

    def test_the_database_refuses_a_second_round_for_the_same_week(self):
        self.start_tracking()
        tracking_schedule.tick(MONDAY_9)
        with self.assertRaises(Exception):
            with session_scope() as session:
                session.execute(text(
                    "INSERT INTO tracking_rounds (id, workspace_id, set_id, kind, seq, engine, period_key) "
                    "VALUES ('x', :w, :s, 'weekly', 99, 'vertex_gemini', '2026-W50')"
                ), {"w": self.workspace_id, "s": self.set["id"]})

    def test_after_a_stop_only_the_newest_missed_week_is_made_up(self):
        self.start_tracking(MONDAY_9 - timedelta(days=4))
        # The worker was off for three slots: W50, W51 and W52. Only W52 is made.
        later = MONDAY_9 + 2 * WEEK + timedelta(hours=5)
        made = tracking_schedule.tick(later)
        self.assertEqual([r["period_key"] for r in made], ["2026-W52"])
        self.assertEqual(tracking_schedule.tick(later + timedelta(hours=1)), [])
        self.assertEqual([r["period_key"] for r in self.weekly()], ["2026-W52"])

    def test_a_week_that_ran_before_the_stop_is_not_made_twice(self):
        self.start_tracking()
        tracking_schedule.tick(MONDAY_9)
        self.run_queued()
        self.assertEqual(tracking_schedule.tick(MONDAY_9 + timedelta(hours=3)), [])
        self.assertEqual(tracking_schedule.tick(MONDAY_9 + WEEK)[0]["period_key"], "2026-W51")
        self.assertEqual([r["seq"] for r in self.weekly()], [1, 2])

    def test_the_slot_before_the_start_of_the_tracking_is_not_made_up(self):
        # The tracking starts on Wednesday: the Monday slot of that week has passed and is not made up.
        self.start_tracking(MONDAY_9 + timedelta(days=2))
        self.assertEqual(tracking_schedule.tick(MONDAY_9 + timedelta(days=3)), [])
        self.assertEqual(tracking_schedule.tick(MONDAY_9 + WEEK)[0]["period_key"], "2026-W51")

    def test_a_round_that_is_made_is_run_by_the_worker_like_any_round(self):
        self.start_tracking()
        tracking_schedule.tick(MONDAY_9)
        self.assertEqual(self.run_queued(), ["done"])
        done = self.weekly()[0]
        self.assertEqual((done["status"], done["summary"]["answers"], done["summary"].get("model_changed")), ("done", 87, None))

    def test_the_worker_loop_looks_at_the_schedules_about_once_a_minute(self):
        with patch.object(tracking_runner, "_last_schedule_look", float("-inf")):
            self.assertTrue(tracking_runner.schedule_due(1000.0))
            self.assertFalse(tracking_runner.schedule_due(1030.0))
            self.assertTrue(tracking_runner.schedule_due(1061.0))

    def test_a_problem_in_the_scheduler_does_not_stop_the_worker(self):
        with patch.object(tracking_schedule, "tick", side_effect=RuntimeError("boom")):
            self.assertEqual(tracking_runner.look_at_schedules(MONDAY_9), 0)


class LimitTests(WeeklyCase):
    def set_cap(self, cap):
        with session_scope() as session:
            session.get(Workspace, self.workspace_id).monthly_cost_cap_usd = cap

    def test_a_week_over_the_monthly_limit_is_not_run_and_says_why(self):
        self.start_tracking()
        self.set_cap(Decimal("0"))
        made = tracking_schedule.tick(MONDAY_9)
        self.assertEqual([(r["status"], r["error_reason"]) for r in made], [("skipped", tracking_schedule.REASON_CAP)])
        self.assertIsNone(repo.claim_next("w1"))

    def test_a_skipped_week_is_not_tried_again_but_the_next_week_is(self):
        self.start_tracking()
        self.set_cap(Decimal("0"))
        tracking_schedule.tick(MONDAY_9)
        self.set_cap(Decimal("100"))
        self.assertEqual(tracking_schedule.tick(MONDAY_9 + timedelta(hours=1)), [])
        self.assertEqual([r["status"] for r in self.weekly()], ["skipped"])
        made = tracking_schedule.tick(MONDAY_9 + WEEK)
        self.assertEqual([(r["period_key"], r["status"]) for r in made], [("2026-W51", "queued")])

    def test_no_limit_means_the_round_runs(self):
        self.start_tracking()
        self.set_cap(None)
        self.assertEqual(tracking_schedule.tick(MONDAY_9)[0]["status"], "queued")

    def test_the_last_round_cost_counts_before_the_next_one_starts(self):
        # With 0.50 left and a last round that cost 1.07 the next round would pass the limit, so it is not started.
        self.start_tracking()
        tracking_schedule.tick(MONDAY_9)
        row = repo.claim_next("w1")
        tracking_runner.process(row, "w1", self.stop, 60, ask=tt.FakeAnswers(model="m-1"))
        with session_scope() as session:
            session.execute(text("UPDATE tracking_rounds SET summary = summary || '{\"cost_usd\": \"1.07\"}'::jsonb WHERE id = :id"), {"id": row["id"]})
        self.set_cap(Decimal("1.00"))
        made = tracking_schedule.tick(MONDAY_9 + WEEK)
        self.assertEqual([r["status"] for r in made], ["skipped"])

    def test_another_engine_than_the_baseline_is_not_run(self):
        self.start_tracking()
        self.use_settings(settings_with(answer_engine="perplexity"))
        made = tracking_schedule.tick(MONDAY_9)
        self.assertEqual([(r["status"], r["error_reason"]) for r in made], [("skipped", tracking_schedule.REASON_ENGINE)])


class PauseTests(WeeklyCase):
    def test_a_paused_tracking_makes_no_round(self):
        self.start_tracking()
        repo.change_schedule(self.workspace_id, state="paused")
        self.assertEqual(tracking_schedule.tick(MONDAY_9), [])
        self.assertEqual(tracking_schedule.tick(MONDAY_9 + 3 * WEEK), [])
        self.assertEqual(self.weekly(), [])

    def test_resuming_does_not_make_up_the_weeks_of_the_pause(self):
        self.start_tracking()
        repo.change_schedule(self.workspace_id, state="paused")
        resumed = MONDAY_9 + 3 * WEEK + timedelta(days=2)
        with patch.object(repo, "_utcnow", return_value=resumed):
            repo.change_schedule(self.workspace_id, state="active")
        self.assertEqual(tracking_schedule.tick(resumed + timedelta(hours=1)), [])
        self.assertEqual(tracking_schedule.tick(MONDAY_9 + 4 * WEEK)[0]["period_key"], "2027-W01")


class ModelChangeTests(WeeklyCase):
    def test_a_round_with_another_model_still_runs_and_is_marked(self):
        self.start_tracking()
        tracking_schedule.tick(MONDAY_9)
        self.assertEqual(self.run_queued(tt.FakeAnswers(model="m-2")), ["done"])
        done = self.weekly()[0]
        self.assertEqual(done["status"], "done")
        self.assertTrue(done["summary"]["model_changed"])
        self.assertEqual(done["summary"]["baseline_model_versions"], ["m-1"])
        self.assertEqual(done["summary"]["model_versions"], ["m-2"])

    def test_the_same_model_is_not_marked(self):
        self.start_tracking()
        tracking_schedule.tick(MONDAY_9)
        self.run_queued(tt.FakeAnswers(model="m-1"))
        self.assertNotIn("model_changed", self.weekly()[0]["summary"])

    def test_an_answer_with_no_model_name_is_not_marked(self):
        self.start_tracking()
        tracking_schedule.tick(MONDAY_9)
        self.run_queued(tt.FakeAnswers(model=""))
        self.assertNotIn("model_changed", self.weekly()[0]["summary"])


class NewQuestionSetTests(WeeklyCase):
    def approve_new_set(self):
        shown = tracking_questions.create_draft(self.workspace_id, "founder", ask=self.asker(), review=_pass)
        return tracking_questions.approve(self.workspace_id, shown["revision"], "founder")

    def test_the_old_set_runs_on_next_to_the_new_one_for_four_weeks(self):
        self.start_tracking()
        new = self.approve_new_set()
        self.assertEqual(repo.get_active(self.workspace_id)["id"], new["id"])
        self.assertEqual(repo.get_previous(self.workspace_id)["id"], self.set["id"])
        schedule = repo.get_schedule(self.workspace_id)
        self.assertEqual(schedule["parallel_set_id"], self.set["id"])
        until = datetime.fromisoformat(schedule["parallel_until"])
        self.assertAlmostEqual((until - datetime.now(UTC)).total_seconds(), 28 * 86400, delta=60)

    def test_every_week_makes_a_round_for_each_set_and_the_cost_is_doubled(self):
        self.start_tracking()
        new = self.approve_new_set()
        made = tracking_schedule.tick(MONDAY_9)
        self.assertEqual(sorted(r["set_id"] for r in made), sorted([self.set["id"], new["id"]]))
        self.assertEqual({r["engine"] for r in made}, {"vertex_gemini"})
        self.assertEqual(self.run_queued(), ["done", "done"])
        # Asked again in the same week, nothing more is made.
        self.assertEqual(tracking_schedule.tick(MONDAY_9 + timedelta(hours=2)), [])

    def test_after_four_weeks_the_old_set_retires_and_the_new_set_gets_a_baseline_from_its_two_earliest_rounds(self):
        self.start_tracking()
        new = self.approve_new_set()
        # Weekly slots from the start; the clock of the parallel run is moved to the past so that four weeks have passed.
        with session_scope() as session:
            session.execute(text("UPDATE tracking_schedules SET parallel_until = :u WHERE workspace_id = :w"), {"u": MONDAY_9 + 4 * WEEK, "w": self.workspace_id})
        hits = [lambda q: q in tt.C1[:3], lambda q: q in tt.C1[:1], lambda q: q in tt.C1[:5], lambda q: q in tt.C1[:2]]
        for week in range(4):
            tracking_schedule.tick(MONDAY_9 + week * WEEK + timedelta(hours=1))
            self.run_queued(tt.FakeAnswers(hit=hits[week], model="m-1"))
        self.assertIsNone(repo.get_baseline(new["id"]))
        self.assertEqual(repo.get_previous(self.workspace_id)["id"], self.set["id"])
        # Four weeks are over.
        tracking_schedule.tick(MONDAY_9 + 4 * WEEK + timedelta(hours=1))
        baseline = repo.get_baseline(new["id"])
        self.assertIsNotNone(baseline)
        earliest = [r["id"] for r in sorted(self.weekly(new["id"]), key=lambda r: r["seq"]) if r["status"] == "done"][:2]
        self.assertEqual(baseline["round_ids"], earliest)
        self.assertIsNone(repo.get_previous(self.workspace_id))
        self.assertEqual(repo.get_schedule(self.workspace_id)["parallel_set_id"], None)
        statuses = {s: repo.get_set(i)["status"] for s, i in (("old", self.set["id"]), ("new", new["id"]))}
        self.assertEqual(statuses, {"old": "retired", "new": "active"})
        # From now on only the new set runs.
        made = tracking_schedule.tick(MONDAY_9 + 5 * WEEK + timedelta(hours=1))
        self.assertEqual([r["set_id"] for r in made], [new["id"]])

    def test_the_old_set_stays_when_the_new_set_has_too_few_finished_rounds(self):
        self.start_tracking()
        new = self.approve_new_set()
        with session_scope() as session:
            session.execute(text("UPDATE tracking_schedules SET parallel_until = :u WHERE workspace_id = :w"), {"u": MONDAY_9, "w": self.workspace_id})
        tracking_schedule.tick(MONDAY_9 + timedelta(hours=1))
        self.run_queued()
        self.assertIsNone(repo.get_baseline(new["id"]))
        self.assertEqual(repo.get_previous(self.workspace_id)["id"], self.set["id"])

    def test_closing_the_parallel_run_twice_changes_nothing(self):
        self.start_tracking()
        new = self.approve_new_set()
        with session_scope() as session:
            session.execute(text("UPDATE tracking_schedules SET parallel_until = :u WHERE workspace_id = :w"), {"u": MONDAY_9 + 4 * WEEK, "w": self.workspace_id})
        for week in range(2):
            tracking_schedule.tick(MONDAY_9 + week * WEEK + timedelta(hours=1))
            self.run_queued()
        self.assertTrue(tracking_schedule.finish_parallel(self.workspace_id, MONDAY_9 + 4 * WEEK))
        first = repo.get_baseline(new["id"])
        self.assertFalse(tracking_schedule.finish_parallel(self.workspace_id, MONDAY_9 + 5 * WEEK))
        self.assertEqual(repo.get_baseline(new["id"])["id"], first["id"])

    def test_a_workspace_that_is_not_tracked_retires_the_old_set_at_once(self):
        with session_scope() as session:
            session.execute(text("DELETE FROM tracking_schedules"))
        self.approve_new_set()
        self.assertIsNone(repo.get_previous(self.workspace_id))
        self.assertEqual(repo.get_set(self.set["id"])["status"], "retired")


class RouteTests(WeeklyCase):
    def setUp(self):
        super().setUp()
        patcher = patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret"))
        patcher.start()
        self.addCleanup(patcher.stop)

    def api(self, method, path, body=None, token="secret"):
        return call(api_main.app, method, f"/api/admin/workspaces/{self.workspace_id}/tracking{path}", body, {"X-Admin-Token": token} if token is not None else None)

    def test_every_route_is_closed_without_the_token(self):
        for method, path in (("POST", "/weekly/start"), ("PUT", "/weekly/schedule"), ("POST", "/weekly/pause"), ("POST", "/weekly/resume"), ("POST", "/weekly/run")):
            self.assertEqual(self.api(method, path, {}, token=None)[0], 401, path)

    def test_the_state_shows_the_schedule_and_the_next_round(self):
        status, _, state = self.api("GET", "")
        schedule = state["schedule"]
        self.assertEqual((status, schedule["started"], schedule["state"], schedule["timezone"]), (200, True, "active", "America/Toronto"))
        self.assertTrue(schedule["next_run"])
        self.assertIsNone(state["previous"])

    def test_pause_and_resume(self):
        status, _, paused = self.api("POST", "/weekly/pause")
        self.assertEqual((status, paused["schedule"]["state"], paused["schedule"]["next_run"]), (200, "paused", None))
        self.assertEqual(self.api("POST", "/weekly/pause")[0], 200)
        status, _, resumed = self.api("POST", "/weekly/resume")
        self.assertEqual((status, resumed["schedule"]["state"]), (200, "active"))

    def test_the_day_hour_and_time_zone_can_change_and_a_bad_one_is_refused(self):
        status, _, saved = self.api("PUT", "/weekly/schedule", {"weekday": 3, "hour": 15, "timezone": "UTC"})
        self.assertEqual((status, saved["schedule"]["weekday"], saved["schedule"]["hour"], saved["schedule"]["timezone"]), (200, 3, 15, "UTC"))
        status, _, refused = self.api("PUT", "/weekly/schedule", {"weekday": 3, "hour": 15, "timezone": "Mars/Olympus"})
        self.assertEqual((status, refused["detail"]), (422, "We do not know this time zone."))
        self.assertEqual(self.api("PUT", "/weekly/schedule", {"weekday": 9, "hour": 15})[0], 422)
        self.assertEqual(repo.get_schedule(self.workspace_id)["weekday"], 3)

    def test_a_workspace_with_no_schedule_cannot_be_paused_and_a_start_needs_the_baseline(self):
        with session_scope() as session:
            session.execute(text("DELETE FROM tracking_schedules"))
        status, _, refused = self.api("POST", "/weekly/pause")
        self.assertEqual((status, refused["detail"]), (409, "Start the weekly tracking first."))
        status, _, state = self.api("GET", "")
        self.assertEqual((state["schedule"]["started"], state["schedule"]["can_start"]), (False, True))
        status, _, started = self.api("POST", "/weekly/start", {"weekday": 1, "hour": 8, "timezone": "UTC"})
        self.assertEqual((status, started["schedule"]["weekday"]), (200, 1))
        self.assertEqual(self.api("POST", "/weekly/start")[0], 200)
        self.assertEqual(repo.get_schedule(self.workspace_id)["weekday"], 1)

    def test_run_now_makes_the_round_of_this_week_once(self):
        status, _, first = self.api("POST", "/weekly/run")
        self.assertEqual((status, [x["created"] for x in first["rounds"]]), (202, [True]))
        status, _, again = self.api("POST", "/weekly/run")
        self.assertEqual([x["created"] for x in again["rounds"]], [False])
        self.assertEqual(len(self.weekly()), 1)

    def test_an_unknown_customer_is_not_found(self):
        status, _, _ = call(api_main.app, "POST", "/api/admin/workspaces/999999/tracking/weekly/start", {"weekday": 0, "hour": 9, "timezone": "UTC"}, {"X-Admin-Token": "secret"})
        self.assertEqual(status, 404)


if __name__ == "__main__":
    unittest.main()
