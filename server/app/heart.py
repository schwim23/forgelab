"""Daily numbers from Apple Health: saving a person's days, and reading them back as readiness and trends.

Readiness and the coach only ever use HEART. The rest are for looking at."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from datetime import date, timedelta
from statistics import mean

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .config import today
from .db import current_user_id
from .models import HeartDay
from .planner.readiness import HISTORY_DAYS, Readiness, assess

# What a day's average can plausibly be. Anything else is a bad reading: dropped, not an error, so one
# can't hold up the rest of someone's history.
PLAUSIBLE = {"resting_hr": (25, 150), "hrv": (1, 400), "vo2_max": (10, 100), "avg_hr": (25, 220), "max_hr": (25, 250),
             "steps": (0, 200_000), "active_kcal": (0, 20_000), "exercise_min": (0, 1440), "walk_run_mi": (0, 200),
             "respiratory_rate": (4, 60), "weight_lb": (50, 700)}
METRICS = tuple(PLAUSIBLE)
HEART = ("resting_hr", "hrv", "vo2_max")
UNITS = {"resting_hr": "bpm", "hrv": "ms", "vo2_max": "ml/kg/min", "avg_hr": "bpm", "max_hr": "bpm", "steps": "steps",
         "active_kcal": "kcal", "exercise_min": "min", "walk_run_mi": "mi", "respiratory_rate": "breaths/min",
         "weight_lb": "lb"}
HOW = {m: "average" for m in METRICS} | {"max_hr": "highest"} | dict.fromkeys(
    ("steps", "active_kcal", "exercise_min", "walk_run_mi"), "total")
DAILY_UP_TO = 92  # days: a longer trend is given by week


def save_days(db: Session, days: Iterable[tuple[str, date, float | None]]) -> dict[str, int]:
    """Adds or replaces (metric, day, average). None is a day that has no readings any more. Sending the same
    again changes nothing."""
    keep: dict[tuple[str, date], float] = {}
    gone: set[tuple[str, date]] = set()
    skipped = 0
    latest = today() + timedelta(days=1)  # a phone east of here is already on tomorrow
    for metric, day, value in days:
        low, high = PLAUSIBLE[metric]
        if day > latest or (value is not None and not low <= value <= high):
            skipped += 1
        elif value is None:
            gone.add((metric, day))
            keep.pop((metric, day), None)
        else:
            keep[(metric, day)] = value
            gone.discard((metric, day))
    uid = current_user_id(db)
    if keep:
        new = insert(HeartDay).values([{"user_id": uid, "metric": m, "date": d, "value": v} for (m, d), v in keep.items()])
        db.execute(new.on_conflict_do_update(index_elements=["user_id", "metric", "date"],
                                             set_={"value": new.excluded.value}))
    removed = 0
    if gone:
        removed = db.execute(delete(HeartDay).where(tuple_(HeartDay.metric, HeartDay.date).in_(gone))
                             .execution_options(synchronize_session=False)).rowcount
    db.commit()
    return {"saved": len(keep), "removed": removed, "skipped": skipped}


def _series(db: Session, since: date | None, to: date, metrics: Iterable[str] = HEART) -> dict[str, dict[date, float]]:
    """These metrics' days, oldest first."""
    out: dict[str, dict[date, float]] = {m: {} for m in metrics}
    q = (select(HeartDay.metric, HeartDay.date, HeartDay.value)
         .where(HeartDay.date <= to, HeartDay.metric.in_(out)).order_by(HeartDay.date))
    if since:
        q = q.where(HeartDay.date >= since)
    for metric, day, value in db.execute(q):
        out[metric][day] = value
    return out


def load_readiness(db: Session, on: date | None = None) -> Readiness:
    """Readiness on a day; for a day still to come, as it is now."""
    on = min(on or today(), today())
    days = _series(db, on - timedelta(days=HISTORY_DAYS - 1), on)
    first = db.scalar(select(func.min(HeartDay.date)).where(HeartDay.metric.in_(("hrv", "resting_hr"))))
    return assess(days["hrv"], days["resting_hr"], on, first)


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _by_week(days: dict[date, float], of: Callable[[list[float]], float] = mean) -> dict[date, float]:
    weeks: dict[date, list[float]] = defaultdict(list)
    for day, value in days.items():
        weeks[_monday(day)].append(value)
    return {w: of(v) for w, v in sorted(weeks.items())}


def trends(db: Session, days: int | None, to: date | None = None) -> dict:
    """Each metric over the last `days` (None: all there is): a point a day, or a week's average dated its Monday."""
    to = to or today()
    since = to - timedelta(days=days - 1) if days else None
    weekly = days is None or days > DAILY_UP_TO
    metrics = []
    for metric, found in _series(db, since, to).items():
        points = _by_week(found) if weekly else found
        metrics.append({"metric": metric, "unit": UNITS[metric],
                        "points": [{"date": d, "value": round(v, 1)} for d, v in points.items()]})
    return {"since": since, "step": "week" if weekly else "day", "metrics": metrics}


def daily(db: Session, since: date | None, to: date, metrics: Iterable[str] = METRICS, step: str | None = None) -> dict:
    """The same for any of the numbers, between two days. Without a step, a point a day up to DAILY_UP_TO days."""
    step = step or ("week" if since is None or (to - since).days >= DAILY_UP_TO else "day")
    out = []
    for metric, found in _series(db, since, to, dict.fromkeys(metrics)).items():
        how = HOW[metric]
        if step == "week":
            if how == "total":  # today isn't over: it would pull the week's average day down
                found = {d: v for d, v in found.items() if d < today()}
            found = _by_week(found, max if how == "highest" else mean)
        out.append({"metric": metric, "unit": UNITS[metric], "how": how,
                    "points": [{"date": d, "value": round(v, 1)} for d, v in found.items()]})
    return {"since": since, "until": to, "step": step, "metrics": out}


def weeks_until(db: Session, end: date, weeks: int = 8) -> dict:
    """For the reviews: 7-day averages up to and including `end`, oldest first, None for a week with no readings.
    Empty without any."""
    days = _series(db, end - timedelta(days=7 * weeks - 1), end)
    out = {}
    for metric, found in days.items():
        if not found:
            continue
        values = []
        for i in range(weeks - 1, -1, -1):
            last = end - timedelta(days=7 * i)
            week = [v for d, v in found.items() if last - timedelta(days=7) < d <= last]
            values.append(round(mean(week), 1) if week else None)
        out[metric] = values
    return out


def averages(db: Session, start: date, end: date) -> dict[str, float | None]:
    """Each metric's average over some days; None without readings."""
    return {m: round(mean(d.values()), 1) if d else None for m, d in _series(db, start, end).items()}


# Name, unit, decimals, and how much of a change is worth calling one (HRV: a share of where it was).
_WORDS = {"vo2_max": ("VO2 max", "", 1, 0.5), "resting_hr": ("Resting heart rate", " bpm", 0, 2.0),
          "hrv": ("HRV", " ms", 0, 0.1)}


def trend_lines(weeks: dict) -> list[str]:
    """What `weeks_until` found, in a line each: "VO2 max 42.6, up 0.9 in 7 weeks"."""
    lines = []
    for metric, (name, unit, places, enough) in _WORDS.items():
        found = [(i, v) for i, v in enumerate(weeks.get(metric, [])) if v is not None]
        if not found:
            continue
        (first, was), (last, now) = found[0], found[-1]
        line = f"{name} {now:.{places}f}{unit}"
        if span := last - first:
            change = now - was
            worth = abs(change) >= (enough * was if metric == "hrv" else enough)
            line += f", {'up' if change > 0 else 'down'} {abs(change):.{places}f}" if worth else ", steady"
            line += f" {'in' if worth else 'for'} {span} week{'s' if span != 1 else ''}"
        lines.append(line)
    return lines
