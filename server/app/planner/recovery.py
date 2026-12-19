"""Recovery rules and today's recommendation.

- 48 hours between leg-heavy days; Lower, Full body and a full-body class are leg-heavy.
- No intervals (hard or sprint run work) the day before a full-body class.
- Sprints at most once in any 7 days.
- No more than two hard days in a row; one rest weekday.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta

from .person import Person
from .types import FOCI, DayRecord, History

LEG_HEAVY_FOCI = frozenset({"lower", "full"})
HARD_FOCI = frozenset({"upper", "lower", "full"})
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


def is_leg_heavy(rec: DayRecord) -> bool:
    return rec.kind == "alpha_fit" or (rec.kind == "own" and rec.focus in LEG_HEAVY_FOCI)


def is_hard(rec: DayRecord) -> bool:
    return rec.kind == "alpha_fit" or (rec.kind == "own" and rec.focus in HARD_FOCI)


def last_leg_heavy(history: History, on: date) -> date | None:
    days = [d.day for d in history.before_or_on(on) if is_leg_heavy(d)]
    return max(days) if days else None


def legs_ready(history: History, on: date) -> bool:
    """True when at least 48 hours (two calendar days) have passed since a leg-heavy day."""
    last = last_leg_heavy(history, on)
    return last is None or (on - last).days >= 2


def class_tomorrow(history: History, on: date) -> bool:
    tomorrow = on + timedelta(days=1)
    return any(d.kind == "alpha_fit" and d.day == tomorrow for d in history.days)


def sprint_allowed(history: History, on: date) -> bool:
    return not any("sprint" in d.zones and 0 <= (on - d.day).days < 7 for d in history.days)


def hard_days_in_a_row(history: History, on: date) -> int:
    """How many days immediately before `on` were hard days."""
    hard_days = {d.day for d in history.before_or_on(on) if is_hard(d)}
    n = 0
    while on - timedelta(days=n + 1) in hard_days:
        n += 1
    return n


def last_done(history: History, on: date, focus: str) -> date | None:
    """When this focus was last trained; a full-body class counts as full body, a cardio
    class as conditioning."""

    def counts(d: DayRecord) -> bool:
        if d.kind == "own":
            return d.focus == focus
        if d.kind == "alpha_fit":
            return focus == "full"
        if d.kind == "peloton":
            return focus == "core"
        return False

    days = [d.day for d in history.before_or_on(on) if counts(d)]
    return max(days) if days else None


@dataclass(frozen=True)
class Recommendation:
    focus: str
    minutes: int
    intensity: str
    reason: str
    rest_day: bool
    legs_ready: bool


FOCUS_LABEL = {"upper": "Upper", "lower": "Lower", "full": "Full body", "core": "Core and conditioning"}


def _when(on: date, d: date | None) -> str:
    if d is None:
        return "not trained yet"
    gap = (on - d).days
    if gap == 0:
        return "trained today"
    if gap == 1:
        return "last trained yesterday"
    if gap < 7:
        return f"last trained {WEEKDAYS[d.weekday()]}"
    return f"last trained {gap} days ago"


def recommend(history: History, on: date, person: Person) -> Recommendation:
    minutes = person.weekend_minutes if on.weekday() >= 5 else person.weekday_minutes
    ready = legs_ready(history, on)
    rest_day = person.rest_weekday is not None and on.weekday() == person.rest_weekday

    if hard_days_in_a_row(history, on) >= 2:
        return Recommendation(
            "core", min(30, minutes), "easier",
            "Two hard days in a row, so today is easy conditioning", rest_day, ready,
        )

    candidates = [f for f in FOCI if ready or f not in LEG_HEAVY_FOCI]
    far_past = date.min

    def age(f: str) -> tuple[int, int]:
        d = last_done(history, on, f)
        # Never trained sorts first; then oldest; the order for the person's goals breaks ties.
        return ((on - (d or far_past)).days, -person.style.order.index(f))

    focus = max(candidates, key=age)
    reason = f"{FOCUS_LABEL[focus]} {_when(on, last_done(history, on, focus))}"
    if not ready:
        last = last_leg_heavy(history, on)
        what = person.class_name("alpha_fit") if any(
            d.kind == "alpha_fit" and d.day == last for d in history.days) else "Legs"
        reason += f"; {what} {'yesterday' if last and (on - last).days == 1 else 'today'}, so no legs"
    if rest_day:
        reason = f"Rest day. If you train anyway: {reason[0].lower()}{reason[1:]}"
    return Recommendation(focus, minutes, "standard", reason, rest_day, ready)
