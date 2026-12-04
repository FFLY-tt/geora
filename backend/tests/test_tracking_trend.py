"""
The trend of weekly tracking: the rolling rate, the verdict against the baseline, the two states and the two step milestones. The
verdict is also tested on made up data: a real rise must be found, and data that did not change must almost never be called a change.
"""

import random
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from diagnosis import tracking_schedule, tracking_trend as trend
from shared.config import Settings
from tests import test_tracking as tt
from tests.test_weekly_tracking import MONDAY_9, WEEK, WeeklyCase, settings_with

QUESTIONS = 30
ORIGINS = {i: ("category" if i < 15 else "customer") for i in range(QUESTIONS)}


def counts(per_question):
    return [{"question": i, "mentions": m, "answers": a} for i, (m, a) in enumerate(per_question)]


def round_of(seq, per_question):
    return {"seq": seq, "finished_at": f"2026-12-{seq:02d}T00:00:00+00:00", "summary": {"per_question": counts(per_question)}}


def draw(rng, probabilities, samples=3):
    return [(sum(rng.random() < p for _ in range(samples)), samples) for p in probabilities]


class CompareTests(unittest.TestCase):
    def test_a_clear_rise_is_up_a_clear_fall_is_down(self):
        base = [(0, 6)] * 30
        up = [(6, 12)] * 15 + [(0, 12)] * 15
        found = trend.compare(up, base)
        self.assertEqual(found["verdict"], trend.VERDICT_UP)
        self.assertGreater(found["low"], 0)
        down = trend.compare(base, up)
        self.assertEqual(down["verdict"], trend.VERDICT_DOWN)
        self.assertLess(down["high"], 0)

    def test_the_same_counts_are_within_normal_wobble(self):
        base = [(2, 6)] * 15 + [(0, 6)] * 15
        found = trend.compare([(4, 12)] * 15 + [(0, 12)] * 15, base)
        self.assertEqual((found["verdict"], found["difference"]), (trend.VERDICT_WITHIN, 0.0))

    def test_an_end_of_the_interval_on_zero_is_within(self):
        self.assertEqual(trend.verdict_of(0.0, 0.2), trend.VERDICT_WITHIN)
        self.assertEqual(trend.verdict_of(-0.2, 0.0), trend.VERDICT_WITHIN)
        self.assertEqual(trend.verdict_of(0.0001, 0.2), trend.VERDICT_UP)
        self.assertEqual(trend.verdict_of(-0.2, -0.0001), trend.VERDICT_DOWN)

    def test_a_question_that_was_not_asked_is_left_out(self):
        found = trend.compare([(1, 3), (0, 0)], [(1, 3), (2, 3)])
        self.assertEqual((found["rolling_rate"], found["baseline_rate"]), (0.3333, 0.3333))

    def test_no_answers_on_a_side_gives_no_verdict(self):
        self.assertIsNone(trend.compare([(0, 0)], [(1, 3)]))
        self.assertIsNone(trend.compare([], []))

    def test_the_same_counts_always_give_the_same_answer(self):
        a, b = [(2, 12)] * 30, [(1, 6)] * 30
        self.assertEqual(trend.compare(a, b), trend.compare(list(a), list(b)))


class RollingTests(unittest.TestCase):
    def rounds(self, n, hits=0):
        return [round_of(i + 1, [(hits, 3)] * QUESTIONS) for i in range(n)]

    def test_the_window_is_the_last_four_rounds_or_fewer(self):
        rounds = self.rounds(6)
        sizes = [trend.point(rounds, i, None, ORIGINS)["rounds_in_window"] for i in range(6)]
        self.assertEqual(sizes, [1, 2, 3, 4, 4, 4])

    def test_the_rolling_rate_counts_only_the_rounds_of_the_window(self):
        rounds = [round_of(i + 1, [(3 if i < 2 else 0, 3)] * QUESTIONS) for i in range(6)]
        rate = lambda i: trend.point(rounds, i, None, ORIGINS)["groups"]["all"]["rolling"]["rate"]  # noqa: E731
        self.assertEqual(rate(1), 1.0)
        self.assertEqual(rate(3), 0.5)
        self.assertEqual(rate(5), 0.0)

    def test_the_three_groups_are_counted_apart(self):
        rounds = [round_of(1, [(3, 3)] * 15 + [(0, 3)] * 15)]
        groups = trend.point(rounds, 0, {i: (0, 6) for i in range(30)}, ORIGINS)["groups"]
        self.assertEqual([groups[g]["rolling"]["rate"] for g in ("all", "free_check", "customer")], [0.5, 1.0, 0.0])
        self.assertEqual(groups["free_check"]["comparison"]["verdict"], trend.VERDICT_UP)
        self.assertEqual(groups["customer"]["comparison"]["verdict"], trend.VERDICT_WITHIN)

    def test_without_a_baseline_there_is_a_rate_and_no_verdict(self):
        found = trend.point(self.rounds(2, 1), 1, None, ORIGINS)
        self.assertFalse(found["compared"])
        self.assertNotIn("comparison", found["groups"]["all"])


class StateTests(unittest.TestCase):
    def baseline(self, rate):
        return {"summary": {"combined": {"rate": rate}}}

    def test_the_threshold_decides_the_state(self):
        self.assertEqual(trend.state_of(self.baseline(0.0)), trend.STATE_NOT_YET)
        self.assertEqual(trend.state_of(self.baseline(0.0499)), trend.STATE_NOT_YET)
        self.assertEqual(trend.state_of(self.baseline(0.05)), trend.STATE_MENTIONED)
        self.assertEqual(trend.state_of(self.baseline(0.3)), trend.STATE_MENTIONED)
        self.assertIsNone(trend.state_of(None))

    def test_the_threshold_can_be_changed(self):
        with patch.object(trend, "settings", Settings(**{**Settings(perplexity_api_key=None, deepseek_api_key=None).__dict__, "tracking_not_mentioned_below": 0.2})):
            self.assertEqual(trend.state_of(self.baseline(0.1)), trend.STATE_NOT_YET)
            self.assertEqual(trend.state_of(self.baseline(0.2)), trend.STATE_MENTIONED)


class MilestoneTests(unittest.TestCase):
    SET = {"questions": [{"text": f"Question {i}?"} for i in range(QUESTIONS)]}

    def rounds(self, mentions_by_round):
        out = []
        for seq, mentions in enumerate(mentions_by_round, start=1):
            out.append(round_of(seq, [(mentions.get(i, 0), 3) for i in range(QUESTIONS)]))
        return out

    def find(self, rounds, base=None):
        baseline = {"summary": {"per_question": counts(base or [(0, 6)] * QUESTIONS)}}
        return trend.milestones(self.SET, baseline, rounds)

    def test_first_seen_then_seen_again_in_the_next_two_rounds(self):
        rounds = self.rounds([{}, {4: 1}, {}, {4: 2}, {}, {}])
        found = self.find(rounds)
        self.assertEqual([(m["question"], m["status"], m["first_round"], m["again_round"]) for m in found], [(4, trend.MILESTONE_AGAIN, 2, 4)])

    def test_first_seen_is_watching_until_two_rounds_have_passed(self):
        found = self.find(self.rounds([{}, {4: 1}]))
        self.assertEqual(found[0]["status"], trend.MILESTONE_FIRST)
        found = self.find(self.rounds([{}, {4: 1}, {}]))
        self.assertEqual(found[0]["status"], trend.MILESTONE_FIRST)

    def test_two_rounds_with_no_repeat_end_the_watch(self):
        found = self.find(self.rounds([{4: 1}, {}, {}, {4: 1}]))
        self.assertEqual((found[0]["status"], found[0]["again_round"]), (trend.MILESTONE_ONCE, None))

    def test_the_third_round_after_is_too_late_for_seen_again(self):
        found = self.find(self.rounds([{4: 1}, {}, {}, {4: 2}]))
        self.assertEqual(found[0]["status"], trend.MILESTONE_ONCE)

    def test_a_question_the_baseline_already_mentioned_is_not_a_first(self):
        base = [(1, 6) if i == 4 else (0, 6) for i in range(QUESTIONS)]
        self.assertEqual(self.find(self.rounds([{4: 1}]), base), [])

    def test_two_questions_make_two_milestones_in_the_order_they_were_seen(self):
        found = self.find(self.rounds([{7: 1}, {2: 1}, {7: 1}]))
        self.assertEqual([(m["question"], m["status"]) for m in found], [(7, trend.MILESTONE_AGAIN), (2, trend.MILESTONE_FIRST)])


class SimulationTests(unittest.TestCase):
    """
    Made up data: 30 questions with their own chance of a mention, a baseline of 2 rounds (3 answers per question each), then 4 weekly
    rounds. The verdict (a 95 percent interval) is read at the 4 week rolling rate. The seeds are fixed so the numbers are the same every time.
    """

    RUNS = 150

    def verdicts(self, base_p, week_p, seed):
        rng = random.Random(seed)
        found = {trend.VERDICT_UP: 0, trend.VERDICT_DOWN: 0, trend.VERDICT_WITHIN: 0}
        for _ in range(self.RUNS):
            probabilities = [min(0.95, max(0.0, rng.gauss(base_p, 0.12))) if base_p else 0.0 for _ in range(QUESTIONS)]
            base = [tuple(map(sum, zip(a, b))) for a, b in zip(draw(rng, probabilities), draw(rng, probabilities))]
            now_p = week_p(probabilities)
            weeks = [draw(rng, now_p) for _ in range(4)]
            rolling = [tuple(map(sum, zip(*cells))) for cells in zip(*weeks)]
            found[trend.compare(rolling, base)["verdict"]] += 1
        return found

    def test_a_real_rise_is_found(self):
        # Eight questions become much more likely to mention the company.
        lift = lambda p: [min(0.95, x + 0.45) if i < 8 else x for i, x in enumerate(p)]  # noqa: E731
        found = self.verdicts(0.2, lift, seed=11)
        rate = found[trend.VERDICT_UP] / self.RUNS
        print(f"\n[simulation] real rise on 8 questions, found Up in {rate:.0%} of {self.RUNS} runs")
        self.assertGreater(rate, 0.5)  # measured about 0.75 with 600 runs: a rise of this size is found in about three runs out of four
        self.assertEqual(found[trend.VERDICT_DOWN], 0)

    def test_a_real_fall_is_found(self):
        drop = lambda p: [x * 0.2 if i < 10 else x for i, x in enumerate(p)]  # noqa: E731
        found = self.verdicts(0.4, drop, seed=12)
        rate = found[trend.VERDICT_DOWN] / self.RUNS
        print(f"\n[simulation] real fall on 10 questions, found Down in {rate:.0%} of {self.RUNS} runs")
        self.assertGreater(rate, 0.4)  # measured about 0.56 with 600 runs

    def test_data_that_did_not_change_is_almost_never_called_a_change(self):
        for base_p, seed in ((0.2, 21), (0.4, 22), (0.1, 23)):
            found = self.verdicts(base_p, lambda p: p, seed=seed)
            false_rate = (found[trend.VERDICT_UP] + found[trend.VERDICT_DOWN]) / self.RUNS
            print(f"\n[simulation] no change, mention chance about {base_p:.0%}: called a change in {false_rate:.1%} of {self.RUNS} runs")
            self.assertLess(false_rate, 0.15)  # measured between 4% and 8% with 600 runs; the aim is about 5%

    def test_nothing_ever_mentioned_stays_within(self):
        found = self.verdicts(0.0, lambda p: p, seed=24)
        self.assertEqual(found[trend.VERDICT_WITHIN], self.RUNS)


class StoredPointsTests(WeeklyCase):
    """Real rounds made by the scheduler with fake answers: the points are stored once and the page reads them."""

    def week(self, n, hit):
        tracking_schedule.tick(MONDAY_9 + n * WEEK + timedelta(hours=1))
        self.run_queued(tt.FakeAnswers(hit=hit, model="m-1"))

    def test_each_finished_week_gets_one_stored_point_and_a_verdict(self):
        self.start_tracking()
        self.week(0, lambda q: q in tt.C1[:3])
        point = self.weekly()[0]["summary"]["trend"]
        self.assertTrue(point["compared"])
        self.assertEqual(point["rounds_in_window"], 1)
        self.assertEqual(point["groups"]["all"]["comparison"]["verdict"], trend.VERDICT_WITHIN)

    def test_the_view_has_the_series_the_baseline_and_a_verdict_for_each_group(self):
        self.start_tracking()
        for n in range(3):
            self.week(n, lambda q: q in tt.C1[:3])
        found = trend.view(self.workspace_id)
        self.assertEqual(found["state"], trend.STATE_MENTIONED)
        self.assertEqual([p["seq"] for p in found["series"]], [1, 2, 3])
        self.assertEqual(found["series"][0]["baseline_rate"], found["series"][2]["baseline_rate"])
        self.assertEqual(set(found["latest"]["groups"]), {"all", "free_check", "customer"})
        self.assertEqual(found["latest"]["groups"]["all"]["comparison"]["verdict"], trend.VERDICT_WITHIN)
        self.assertEqual(found["milestones"], [])
        self.assertEqual(found["latest"]["rounds_in_window"], 3)

    def test_a_model_change_is_marked_on_its_point(self):
        self.start_tracking()
        self.week(0, lambda q: False)
        tracking_schedule.tick(MONDAY_9 + WEEK + timedelta(hours=1))
        self.run_queued(tt.FakeAnswers(model="m-2"))
        self.assertEqual([p["model_changed"] for p in trend.view(self.workspace_id)["series"]], [False, True])

    def test_a_real_rise_over_the_baseline_is_called_up(self):
        self.start_tracking()
        for n in range(4):
            self.week(n, lambda q: q in tt.C1 or q in tt.C2)
        found = trend.view(self.workspace_id)
        self.assertEqual(found["latest"]["groups"]["customer"]["comparison"]["verdict"], trend.VERDICT_UP)

    def test_the_points_are_made_once(self):
        self.start_tracking()
        self.week(0, lambda q: False)
        first = self.weekly()[0]["summary"]["trend"]
        with patch.object(trend, "point", side_effect=AssertionError("drawn again")):
            trend.view(self.workspace_id)
        self.assertEqual(self.weekly()[0]["summary"]["trend"], first)

    def test_the_page_state_carries_the_trend(self):
        from api import main as api_main
        from tests._asgi import call

        with patch("api.fact_routes.settings", Settings(perplexity_api_key=None, deepseek_api_key=None, admin_token="secret")):
            self.start_tracking()
            self.week(0, lambda q: False)
            status, _, state = call(api_main.app, "GET", f"/api/admin/workspaces/{self.workspace_id}/tracking", None, {"X-Admin-Token": "secret"})
        self.assertEqual(status, 200)
        self.assertEqual(len(state["trend"]["series"]), 1)

    def test_a_set_change_marks_the_line_and_each_set_owns_its_time(self):
        from sqlalchemy import text

        from shared.db.repositories import tracking as repo
        from shared.db.session import session_scope
        from tests.test_tiered_questions import _pass

        self.start_tracking()
        self.week(0, lambda q: q in tt.C1[:3])
        shown = tt.tracking_questions.create_draft(self.workspace_id, "founder", ask=self.asker(), review=_pass)
        tt.tracking_questions.approve(self.workspace_id, shown["revision"], "founder")
        with session_scope() as session:
            session.execute(text("UPDATE tracking_schedules SET parallel_until = :u WHERE workspace_id = :w"), {"u": MONDAY_9 + WEEK, "w": self.workspace_id})
        self.week(1, lambda q: q in tt.C1[:3])
        self.week(2, lambda q: q in tt.C1[:3])
        tracking_schedule.tick(MONDAY_9 + 3 * WEEK + timedelta(hours=1))
        found = trend.view(self.workspace_id)
        self.assertEqual(found["set_version"], 2)
        self.assertEqual([c["set_version"] for c in found["set_changes"]], [2])
        self.assertEqual([p["set_version"] for p in found["series"]], [1, 2, 2])
        self.assertFalse(found["waiting_for_baseline"])
        # Each line of the series uses the baseline of its own set.
        self.assertNotEqual(found["series"][0]["baseline_rate"], None)


if __name__ == "__main__":
    unittest.main()
