"""What each tool returns, read with the same queries as the app. Nothing here writes."""

from __future__ import annotations

from collections import defaultdict
from datetime import date as Date
from datetime import timedelta

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..coach.review import LOOKBACK_DAYS, gather
from .. import activities, heart
from ..config import local_date, today
from ..db import current_user_id
from ..models import BodyWeight, CoachReview, EquipmentProfile, Exercise, OutsideSession, SessionRow, SetLog, User
from ..planner.person import GOAL_NAMES, GOALS, Person
from ..profiles import HOME
from ..routes.heart import readiness_out
from ..schemas import ActivityOut, BodyWeightOut, DailyStats, HeartMetric, HeartTrends, HistorySession, ProfileItems, ReadinessOut
from ..services import counted_sessions, get_settings_row, load_library, load_person, session_summaries, start_of

STREAK_DAYS = 371  # a year of whole weeks
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


# ------------------------------------------------------------------ get_profile


class Equipment(BaseModel):
    name: str
    items: ProfileItems | None = Field(description="null if nobody has filled it in")


class Profile(BaseModel):
    name: str
    today: Date
    goals: list[str] = Field(description="Empty if not picked yet")
    program: dict | None = Field(description="The training program in their own words: name, starts, ends, notes")
    weekday_minutes: int
    weekend_minutes: int
    rest_day: str | None
    equipment: Equipment = Field(description="The gym they start from")
    body_weight: list[BodyWeightOut] = Field(description="Pounds, newest first; the last ten they logged")


def profile(db: Session) -> Profile:
    row, person = get_settings_row(db), load_person(db)
    gym = db.get(EquipmentProfile, row.equipment_profile) or db.get(EquipmentProfile, HOME)
    weights = db.scalars(select(BodyWeight).order_by(BodyWeight.date.desc(), BodyWeight.id.desc()).limit(10))
    return Profile(
        name=db.scalar(select(User.name).where(User.id == current_user_id(db))), today=today(),
        goals=_goals(person), program=person.program,
        weekday_minutes=person.weekday_minutes, weekend_minutes=person.weekend_minutes,
        rest_day=None if person.rest_weekday is None else DAYS[person.rest_weekday],
        equipment=Equipment(name=gym.name if gym else "Home", items=gym.items if gym else None),
        body_weight=[BodyWeightOut(date=w.date, lb=w.lb) for w in weights],
    )


def _goals(person: Person) -> list[str]:
    return [GOAL_NAMES[g] for g in GOALS if g in person.goals]


# ------------------------------------------------------------------ list_workouts


class OneSet(BaseModel):
    reps: int = Field(description="Counted in the exercise's `measure`")
    weight_lb: float | None = Field(description="null for a bodyweight move")
    reps_left: int | None = Field(description="Reps they felt they had left, if they said")


class WorkoutExercise(BaseModel):
    name: str
    measure: str = Field(description="reps, seconds or steps")
    sets: list[OneSet]


class Felt(BaseModel):
    effort: int | None = Field(description="1 to 10, 10 is hardest")
    energy: int | None = Field(description="1 to 5, 5 is best")
    sore: list[str]
    notes: list[str] = Field(description="What they said during the workout")


class Workout(BaseModel):
    date: Date
    focus: str
    status: str = Field(description="finished, or active if never ended")
    minutes: int = Field(description="Actual length, or the planned length if it was never ended")
    total_weight_lb: float = Field(description="Reps times weight, added up")
    run_mi: float
    avg_hr: int | None
    calories: float | None
    exercises: list[WorkoutExercise]
    felt: Felt


class OutsideClass(BaseModel):
    date: Date
    name: str
    minutes: int | None
    notes: str | None


class Workouts(BaseModel):
    since: Date
    workouts: list[Workout] = Field(description="Newest first")
    more: int = Field(description="Older workouts since `since` that were left out by `limit`")
    classes: list[OutsideClass] = Field(description="Classes and workouts done elsewhere, newest first")


def workouts(db: Session, days: int, limit: int) -> Workouts:
    since = today() - timedelta(days=days)
    found = session_summaries(db, since)[::-1]
    shown = found[:limit]
    ids = [s.id for s in shown]
    rows = {s.id: s for s in db.scalars(select(SessionRow).where(SessionRow.id.in_(ids)))}
    moves: dict = defaultdict(dict)  # session -> exercise -> sets, in the order they were first done
    for log, ex in db.execute(select(SetLog, Exercise).join(Exercise, SetLog.exercise_id == Exercise.id)
                              .where(SetLog.session_id.in_(ids)).order_by(SetLog.logged_at, SetLog.id)):
        move = moves[log.session_id].setdefault(ex.id, WorkoutExercise(name=ex.name, measure=ex.measure, sets=[]))
        move.sets.append(OneSet(reps=log.reps, weight_lb=log.weight_lb, reps_left=log.rir))
    return Workouts(since=since, more=len(found) - len(shown), classes=_classes(db, since, today())[::-1], workouts=[
        Workout(date=s.date, focus=s.focus, status=s.status, minutes=_minutes(s), total_weight_lb=s.total_weight_lb,
                run_mi=s.run_mi, avg_hr=s.avg_hr, calories=s.kcal_active, exercises=list(moves[s.id].values()),
                felt=Felt(effort=s.effort_rpe, energy=s.energy, sore=rows[s.id].sore or [],
                          notes=[n["text"] for n in rows[s.id].notes or [] if n.get("type") == "note"]))
        for s in shown])


def _minutes(s: HistorySession) -> int:
    return s.plan_minutes if s.minutes is None else s.minutes


def _classes(db: Session, start: Date, end: Date) -> list[OutsideClass]:
    person = load_person(db)
    return [OutsideClass(date=o.date, name=person.class_name(o.kind), minutes=o.minutes, notes=o.notes)
            for o in db.scalars(select(OutsideSession).where(OutsideSession.date >= start, OutsideSession.date <= end)
                                .order_by(OutsideSession.date, OutsideSession.id))]


# ------------------------------------------------------------------ get_week_summary


class Load(BaseModel):
    workouts: int
    classes: int
    minutes: int = Field(description="Workouts and classes together; a class logged without a length counts as 0")
    sets: int
    total_weight_lb: float
    run_mi: float
    calories: float
    average_effort: float | None = Field(description="1 to 10, over the workouts where they said")
    training_load: int = Field(description="Minutes times effort, added up over the workouts where they said")


class HeartWeek(BaseModel):
    metric: HeartMetric
    unit: str
    this_week: float | None = Field(description="Average; null without readings")
    previous_week: float | None


class Streak(BaseModel):
    weeks: int = Field(description="Weeks in a row, up to the week asked about, with at least one workout or class. "
                                   "A current week with none yet doesn't break it. Counts back a year at most")
    active_days_this_week: int


class Lift(BaseModel):
    exercise: str
    status: str = Field(description="up, steady, or stalled (three sessions at one weight without topping out)")
    first_lb: float
    last_lb: float


class Progress(BaseModel):
    lifts: list[Lift] = Field(description=f"Home lifts over the {LOOKBACK_DAYS} days up to the end of the week")
    body_weight: list[BodyWeightOut] = Field(description="Pounds over the same days, oldest first")


class WeekSummary(BaseModel):
    week_start: Date
    week_end: Date
    complete: bool = Field(description="False while the week is still going: don't compare it with a whole week")
    goals: list[str]
    this_week: Load
    previous_week: Load
    streak: Streak
    progress: Progress
    heart: list[HeartWeek] = Field(description="From Apple Health; empty if they haven't connected it")


def week_summary(db: Session, week_of: Date | None) -> WeekSummary:
    on = min(week_of or today(), today())
    start = on - timedelta(days=on.weekday())
    end = start + timedelta(days=6)
    read_to = min(end, today())
    before = start - timedelta(days=7)
    sessions = [s for s in session_summaries(db, before) if s.date <= read_to]
    classes = _classes(db, before, read_to)
    facts = gather(db, start, read_to, load_library(db))
    days = _active_days(db, start - timedelta(days=STREAK_DAYS), read_to)
    return WeekSummary(
        week_start=start, week_end=end, complete=end < today(), goals=_goals(load_person(db)),
        this_week=_load([s for s in sessions if s.date >= start], [c for c in classes if c.date >= start]),
        previous_week=_load([s for s in sessions if s.date < start], [c for c in classes if c.date < start]),
        streak=Streak(weeks=_streak(days, start, going=end >= today()), active_days_this_week=sum(d >= start for d in days)),
        progress=Progress(
            lifts=[Lift(exercise=l["name"], status=l["status"], first_lb=l["first_lb"], last_lb=l["last_lb"])
                   for l in facts["lifts"]],
            body_weight=[BodyWeightOut(**w) for w in facts["body_weight"]]),
        heart=_heart(db, start, read_to),
    )


def _heart(db: Session, start: Date, read_to: Date) -> list[HeartWeek]:
    now = heart.averages(db, start, read_to)
    then = heart.averages(db, start - timedelta(days=7), start - timedelta(days=1))
    return [HeartWeek(metric=m, unit=heart.UNITS[m], this_week=now[m], previous_week=then[m])
            for m in heart.HEART if now[m] is not None or then[m] is not None]


def _load(sessions: list[HistorySession], classes: list[OutsideClass]) -> Load:
    rated = [s for s in sessions if s.effort_rpe]
    return Load(
        workouts=len(sessions), classes=len(classes),
        minutes=sum(map(_minutes, sessions)) + sum(c.minutes or 0 for c in classes),
        sets=sum(s.sets for s in sessions), total_weight_lb=round(sum(s.total_weight_lb for s in sessions), 1),
        run_mi=round(sum(s.run_mi for s in sessions), 2), calories=round(sum(s.kcal_active or 0 for s in sessions)),
        average_effort=round(sum(s.effort_rpe for s in rated) / len(rated), 1) if rated else None,
        training_load=sum(_minutes(s) * s.effort_rpe for s in rated),
    )


def _active_days(db: Session, since: Date, to: Date) -> set[Date]:
    days = {local_date(s.started_at) for s, _ in counted_sessions(db, since)} | {c.date for c in _classes(db, since, to)}
    return {d for d in days if d <= to}


def _streak(days: set[Date], week: Date, going: bool) -> int:
    """`week` is a Monday."""
    weeks = {d - timedelta(days=d.weekday()) for d in days}
    if going and week not in weeks:
        week -= timedelta(days=7)
    count = 0
    while week in weeks:
        count, week = count + 1, week - timedelta(days=7)
    return count


# ------------------------------------------------------------------ get_readiness


class HeartReport(BaseModel):
    today: Date
    readiness: ReadinessOut
    trends: HeartTrends


def readiness(db: Session, days: int) -> HeartReport:
    return HeartReport(today=today(), readiness=readiness_out(heart.load_readiness(db)),
                       trends=HeartTrends(**heart.trends(db, days)))


# ------------------------------------------------------------------ list_activities, get_health_stats


class KindTotal(BaseModel):
    type: str
    count: int
    minutes: int
    distance_mi: float


class Activities(BaseModel):
    start: Date
    end: Date
    totals: list[KindTotal] = Field(description="Everything in these dates by type, also what isn't listed below")
    activities: list[ActivityOut] = Field(description="Newest first")
    more: int = Field(description="How many older ones in these dates aren't listed")


def _dates(start: Date | None, end: Date | None, days: int) -> tuple[Date, Date]:
    end = min(end or today(), today())
    start = start or end - timedelta(days=days - 1)
    if start > end:
        raise ToolError("start is after end, or in the future.")
    return start, end


def list_activities(db: Session, start: Date | None, end: Date | None, type: str | None, limit: int) -> Activities:
    start, end = _dates(start, end, 30)
    found = activities.listing(db, since=start_of(start), before=start_of(end + timedelta(days=1)), type=type)
    kinds: dict[str, KindTotal] = {}
    for a in found:
        t = kinds.setdefault(a.type, KindTotal(type=a.type, count=0, minutes=0, distance_mi=0))
        t.count, t.minutes, t.distance_mi = t.count + 1, t.minutes + a.minutes, round(t.distance_mi + (a.distance_mi or 0), 2)
    return Activities(start=start, end=end, totals=sorted(kinds.values(), key=lambda t: -t.count),
                      activities=found[:limit], more=max(0, len(found) - limit))


def health_stats(db: Session, metrics: list[str] | None, start: Date | None, end: Date | None, step: str | None) -> DailyStats:
    start, end = _dates(start, end, 30)
    return DailyStats(**heart.daily(db, start, end, metrics or heart.METRICS, step))


# ------------------------------------------------------------------ get_coach_notes


class CoachSuggestion(BaseModel):
    kind: str = Field(description="add_weight, swap_move or easier_week")
    exercise: str | None
    replacement: str | None
    why: str
    status: str = Field(description="valid (waiting for their answer), accepted, dismissed, or rejected by the rules")


class CoachNotes(BaseModel):
    period_start: Date
    period_end: Date
    written_by: str = Field(description="ai, or rules when the AI coach was off")
    headline: str
    improving: list[str]
    stalled: list[str]
    change: list[str]
    suggestions: list[CoachSuggestion]


class LatestNotes(BaseModel):
    review: CoachNotes | None = Field(description="null if no weekly review has been written yet")


def coach_notes(db: Session) -> LatestNotes:
    row = db.scalar(select(CoachReview).where(CoachReview.kind == "weekly")
                    .order_by(CoachReview.period_end.desc(), CoachReview.id.desc()).limit(1))
    if row is None:
        return LatestNotes(review=None)
    body, suggestions = row.body or {}, row.suggestions or []
    ids = {s.get(k) for s in suggestions for k in ("exercise_id", "replacement_id")} - {None, ""}
    names = dict(db.execute(select(Exercise.id, Exercise.name).where(Exercise.id.in_(ids))).all()) if ids else {}
    return LatestNotes(review=CoachNotes(
        period_start=row.period_start, period_end=row.period_end, written_by=row.built_by,
        headline=body.get("headline", ""), improving=body.get("improving", []), stalled=body.get("stalled", []),
        change=body.get("change", []),
        suggestions=[CoachSuggestion(kind=s["kind"], exercise=names.get(s.get("exercise_id")),
                                     replacement=names.get(s.get("replacement_id")),
                                     why=s.get("why", ""), status=s.get("status", "")) for s in suggestions]))
