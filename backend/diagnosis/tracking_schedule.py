"""
Weekly tracking (docs/08_value_and_measurement.md, sections 3.3 and 3.4).

Once the baseline of a workspace is locked the workspace is tracked: every week the worker makes one round for each question set
that runs, at the weekday and hour the workspace chose (Monday 09:00 America/Toronto by default). The scheduler only makes the round
row; the rounds are then taken and run like the rounds of the baseline (diagnosis/tracking_rounds.py).

What keeps it safe:
- One round per set and week. The week is the key of the slot (ISO year and week of the slot), and a unique index in the database
  refuses a second one, so two workers that look at the same time, a restart, or a double click make one round.
- After a stop the worker makes up the newest missed slot and no older one: it looks at the latest slot that has passed, never at
  the ones before it.
- A slot before the tracking started (or before it was resumed) is never made up.
- Before a round is made the monthly cost limit is looked at. When the limit is used up the week is recorded as skipped with the
  reason, and the tracking page shows it. A week is never tried again after it was skipped.
- A round runs on the engine of its baseline. When the worker has another engine, the week is skipped with that reason.
- When the provider returns another model version than the baseline had, the round still runs and is marked "model changed".

When a new question set is approved, the old set runs on for four weeks next to it (cost doubles). After that the old set is
retired and the new set gets its own baseline from its two earliest rounds.
"""

import logging
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from diagnosis import tracking_rounds
from shared.config import settings
from shared.db.repositories import api_calls
from shared.db.repositories import tracking as repo

logger = logging.getLogger(__name__)

DEFAULT_TIMEZONE = "America/Toronto"
REASON_CAP = "This customer is at the monthly limit for calls, so this week was not run."
REASON_ENGINE = "The AI tool is not the one the baseline used, so this week was not run."
REASON_NO_BASELINE = "There is no baseline for these questions yet."


class BadSchedule(ValueError):
    """The weekday, the hour or the time zone is not valid. The message is one plain sentence that is safe to show."""


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError, OSError):
        raise BadSchedule("We do not know this time zone.") from None


def check(weekday: int, hour: int, timezone_name: str) -> None:
    if not 0 <= weekday <= 6:
        raise BadSchedule("Pick a day of the week.")
    if not 0 <= hour <= 23:
        raise BadSchedule("Pick an hour between 0 and 23.")
    zone(timezone_name)


def latest_slot(schedule: dict, now: datetime) -> tuple[str, datetime]:
    """
    The newest slot that has passed: (week key, its time in UTC). The week key is the ISO year and week of the slot in the time
    zone of the schedule, like 2026-W49.
    """
    tz = zone(schedule["timezone"])
    local = now.astimezone(tz)
    monday = (local - timedelta(days=local.weekday())).date()
    slot_date = monday + timedelta(days=schedule["weekday"])
    slot = datetime(slot_date.year, slot_date.month, slot_date.day, schedule["hour"], tzinfo=tz)
    if slot > local:
        slot_date -= timedelta(days=7)
        slot = datetime(slot_date.year, slot_date.month, slot_date.day, schedule["hour"], tzinfo=tz)
    year, week, _ = slot_date.isocalendar()
    return f"{year}-W{week:02d}", slot.astimezone(timezone.utc)


def next_slot(schedule: dict, now: datetime) -> datetime:
    """The time of the next slot, in UTC."""
    _, newest = latest_slot(schedule, now)
    tz = zone(schedule["timezone"])
    following = newest.astimezone(tz).date() + timedelta(days=7)
    slot = datetime(following.year, following.month, following.day, schedule["hour"], tzinfo=tz).astimezone(timezone.utc)
    return slot


def _last_cost(set_id: int) -> Decimal:
    """What the last finished round of this set cost, as the guess for the next one."""
    for row in reversed(repo.list_rounds(set_id)):
        if row["status"] == "done":
            try:
                return Decimal(str(row["summary"].get("cost_usd") or "0"))
            except InvalidOperation:
                return Decimal(0)
    return Decimal(0)


def _reference_baseline(tracking_set: dict, schedule: dict) -> dict | None:
    """The baseline a round of this set is held against: its own, or the one of the old set while the new set has none yet."""
    own = repo.get_baseline(tracking_set["id"])
    if own is not None or not schedule.get("parallel_set_id"):
        return own
    return repo.get_baseline(schedule["parallel_set_id"])


def _sets_to_run(workspace_id: int, schedule: dict) -> list[dict]:
    sets = []
    active = repo.get_active(workspace_id)
    if active is not None:
        sets.append(active)
    previous = repo.get_previous(workspace_id)
    if previous is not None and previous["id"] == schedule.get("parallel_set_id"):
        sets.append(previous)
    return sets


def make_rounds(workspace_id: int, period_key: str, now: datetime, schedule: dict | None = None) -> list[tuple[dict, bool]]:
    """
    Make the round of this week for every set that runs in the workspace. Returns [(round, created)]. A set that already has its
    round for the week gets nothing new. A week that cannot run is recorded as skipped with the reason.
    """
    schedule = schedule or repo.get_schedule(workspace_id)
    if schedule is None:
        return []
    cap, spent = api_calls.cap_status(workspace_id, now)
    planned = Decimal(0)
    made = []
    for tracking_set in _sets_to_run(workspace_id, schedule):
        baseline = _reference_baseline(tracking_set, schedule)
        if baseline is None:
            continue
        reason = None
        engine = baseline["meta"]["engine"]
        expected = _last_cost(tracking_set["id"])
        if engine != settings.answer_engine:
            reason = REASON_ENGINE
        elif cap is not None and spent + planned + expected >= cap:
            reason = REASON_CAP
        round_row, created = repo.start_weekly_round(workspace_id, tracking_set["id"], period_key, engine, skipped_reason=reason)
        if created:
            planned += Decimal(0) if reason else expected
            logger.info(
                "Workspace %s: weekly round %s for set version %s, week %s, %s", workspace_id, round_row["id"], tracking_set["version"], period_key,
                "skipped (%s)" % reason if reason else "queued",
            )
        made.append((round_row, created))
    return made


def run_now(workspace_id: int, now: datetime | None = None) -> list[tuple[dict, bool]]:
    """
    A person asks for this week's round at once. It is the round of the current slot's week, so the scheduler does not make a
    second one later. Raises tracking_rounds.NotYet when the workspace has no locked baseline.
    """
    now = now or datetime.now(timezone.utc)
    schedule = repo.get_schedule(workspace_id)
    if schedule is None:
        raise tracking_rounds.NotYet("Start the weekly tracking first.")
    # The current week, even when its slot is still to come: the week of now in the time zone of the schedule.
    year, week, _ = now.astimezone(zone(schedule["timezone"])).isocalendar()
    return make_rounds(workspace_id, f"{year}-W{week:02d}", now, schedule)


def tick(now: datetime | None = None) -> list[dict]:
    """
    Look at every tracked workspace once. For each one whose newest slot is after the start of its tracking, make the round of that
    week (once). Then close a parallel run that is over. Returns the rounds that were made.
    """
    now = now or datetime.now(timezone.utc)
    created = []
    for schedule in repo.list_schedules("active"):
        workspace_id = schedule["workspace_id"]
        try:
            period_key, slot = latest_slot(schedule, now)
            if slot > datetime.fromisoformat(schedule["started_at"]):
                created += [r for r, made in make_rounds(workspace_id, period_key, now, schedule) if made]
            finish_parallel(workspace_id, now)
        except Exception:
            logger.exception("Workspace %s: the weekly step failed", workspace_id)
    return created


def finish_parallel(workspace_id: int, now: datetime | None = None) -> bool:
    """
    When the old set has run for four weeks next to the new one: lock the baseline of the new set from its two earliest done rounds
    and retire the old set. When the new set has fewer than two done rounds the old set runs on and this is tried again later.
    Returns True when the old set was retired.
    """
    now = now or datetime.now(timezone.utc)
    schedule = repo.get_schedule(workspace_id)
    if not schedule or not schedule["parallel_set_id"] or datetime.fromisoformat(schedule["parallel_until"]) > now:
        return False
    baseline = tracking_rounds.lock_baseline_from_earliest(workspace_id)
    if baseline is None:
        logger.warning("Workspace %s: the old question set stays, the new one has fewer than two finished rounds", workspace_id)
        return False
    repo.retire_set(schedule["parallel_set_id"])
    repo.clear_parallel(workspace_id)
    logger.info("Workspace %s: the old question set is retired, the new baseline is locked", workspace_id)
    return True
