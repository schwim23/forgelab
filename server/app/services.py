"""Turn database rows into planner inputs, and shared queries for the routes."""

from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .config import local_date, local_tz, today
from .db import current_user_id
from .exercise_library import to_exercise
from .profiles import HOME, apply_profile, dumbbell_limits
from .models import Exercise as ExerciseRow
from .models import (
    EquipmentProfile, ExercisePref, HrSummary, OutsideSession, PlanRow, RunSegment, SessionRow, SetLog, Setting,
)
from .planner.builder import plan_moves
from .planner.edges import opener_of
from .planner.person import Person
from .planner.variety import regions
from .planner.types import (
    DayRecord, History, Library, PaceZones, Plan, PowerBlockLimits, SetRecord,
)
from .schemas import HistorySession

HISTORY_DAYS = 63  # nine weeks covers the 7-day and last-two-sessions rules with room to spare
PROGRESSION_DAYS = 365


def get_settings_row(db: Session) -> Setting:
    """The current user's settings, made from the general defaults the first time they're asked for."""
    uid = current_user_id(db)
    row = db.get(Setting, uid)
    if row is None and db.info.get("read_only"):  # the MCP server: the same defaults, not saved
        fill = {c.name: c.default.arg(None) if c.default.is_callable else c.default.arg
                for c in Setting.__table__.columns if c.default is not None}
        return Setting(user_id=uid, pace_zones=PaceZones().as_dict(), **fill)
    if row is None:
        db.execute(insert(Setting).values(user_id=uid, pace_zones=PaceZones().as_dict(),
                                          units="imperial").on_conflict_do_nothing())
        db.commit()
        row = db.get(Setting, uid)
    return row


def _until(entries: dict | None, on: date) -> frozenset[str]:
    return frozenset(k for k, until in (entries or {}).items() if date.fromisoformat(until) >= on)


def resting_moves(db: Session, on: date | None = None) -> frozenset[str]:
    """Moves a coach suggestion rested ("swap a stuck move"), until their date passes."""
    return _until(get_settings_row(db).resting, on or today())


def coach_preferred(db: Session, on: date | None = None) -> frozenset[str]:
    """Replacements from accepted swap suggestions: preferred, under the same rules, for 2 weeks."""
    return _until(get_settings_row(db).coach_prefer, on or today())


def profile_items(db: Session, profile: str) -> dict | None:
    """A profile's checklist; None for a home that hasn't been filled in. LookupError if there's no such one."""
    row = db.get(EquipmentProfile, profile)
    if not row:
        if profile == HOME:
            return None
        raise LookupError(f"No equipment profile '{profile}'")
    return row.items


def load_library(db: Session, profile: str = HOME) -> Library:
    """The catalog with your favorites, bans and rests, seen from an equipment profile."""
    items = profile_items(db, profile)
    rows = db.scalars(select(ExerciseRow)).all()
    exercises = {
        r.id: to_exercise({
            "id": r.id, "name": r.name, "slot": r.slot, "station": r.station,
            "equipment": r.equipment, "unilateral": r.unilateral, "rep_range": r.rep_range,
            "load_increment_lb": r.load_increment_lb, "cues": r.cues, "measure": r.measure,
            "tags": r.tags, "active": r.active, "pattern": r.pattern, "compound": r.compound,
        })
        for r in rows
    }
    prefs = db.scalars(select(ExercisePref)).all()
    lib = Library(
        exercises=exercises,
        favorites=frozenset(p.exercise_id for p in prefs if p.state == "favorite"),
        banned=frozenset(p.exercise_id for p in prefs if p.state == "banned") | resting_moves(db),
        prefer=coach_preferred(db),
    )
    return apply_profile(lib, items, away=profile != HOME)


def home_dumbbells(db: Session) -> PowerBlockLimits:
    """The weights the home gym's dumbbells make."""
    items = profile_items(db, HOME)
    return dumbbell_limits(items) if items and items.get("dumbbells") else PowerBlockLimits()


def load_person(db: Session) -> Person:
    """The current user as the planner and the coach see them."""
    row = get_settings_row(db)
    return Person(zones=PaceZones.from_dict(row.pace_zones), goals=frozenset(row.goals), incline_pct=row.incline_pct,
                  rest_weekday=row.rest_weekday, weekday_minutes=row.weekday_minutes,
                  weekend_minutes=row.weekend_minutes, max_hr=row.max_hr, program=row.program,
                  class_names={"alpha_fit": row.full_body_class, "peloton": row.cardio_class})


def start_of(day: date) -> datetime:
    return datetime.combine(day, time.min, tzinfo=local_tz())


def session_moves(plan: Plan, notes: list[dict], logged: set[str]) -> dict[str, str]:
    """What was actually done: the plan, with swaps and skips applied, plus anything logged."""
    moves = plan_moves(plan)
    for ev in notes:
        if ev.get("type") == "swap" and ev.get("from_exercise_id") in moves:
            moves[ev["to_exercise_id"]] = moves.pop(ev["from_exercise_id"])
        elif ev.get("type") == "skip" and ev.get("exercise_id") in moves:
            if ev["exercise_id"] not in logged:
                moves.pop(ev["exercise_id"])
    for ex_id in logged:
        moves.setdefault(ex_id, "circuit")
    return moves


def counted_sessions(db: Session, since: date) -> list[tuple[SessionRow, PlanRow]]:
    """Sessions that happened: finished, or with at least one logged set or run."""
    rows = db.execute(
        select(SessionRow, PlanRow).join(PlanRow, SessionRow.plan_id == PlanRow.id)
        .where(SessionRow.started_at >= start_of(since), SessionRow.status != "abandoned")
        .order_by(SessionRow.started_at, SessionRow.id)
    ).all()
    ids = [s.id for s, _ in rows]
    with_logs = set()
    if ids:
        with_logs |= set(db.scalars(select(SetLog.session_id).where(SetLog.session_id.in_(ids))))
        with_logs |= set(db.scalars(select(RunSegment.session_id).where(RunSegment.session_id.in_(ids))))
    return [(s, p) for s, p in rows if s.status == "finished" or s.id in with_logs]


def session_summaries(db: Session, since: date) -> list[HistorySession]:
    """Each counted session's totals, oldest first."""
    sessions = counted_sessions(db, since)
    ids = [s.id for s, _ in sessions]
    sets = defaultdict(lambda: [0, 0.0])
    runs = defaultdict(float)
    hrs = {}
    if ids:
        for log in db.scalars(select(SetLog).where(SetLog.session_id.in_(ids))):
            sets[log.session_id][0] += 1
            sets[log.session_id][1] += log.reps * (log.weight_lb or 0)
        for seg in db.scalars(select(RunSegment).where(RunSegment.session_id.in_(ids))):
            runs[seg.session_id] += seg.distance_mi
        hrs = {h.session_id: h for h in db.scalars(select(HrSummary).where(HrSummary.session_id.in_(ids)))}
    out = []
    for s, p in sessions:
        hr = hrs.get(s.id)
        minutes = round((s.ended_at - s.started_at).total_seconds() / 60) if s.ended_at else None
        out.append(HistorySession(
            id=s.id, date=local_date(s.started_at), focus=p.focus, plan_minutes=p.minutes,
            minutes=minutes, status=s.status, sets=sets[s.id][0],
            total_weight_lb=round(sets[s.id][1], 1), run_mi=round(runs[s.id], 2),
            avg_hr=hr.avg_hr if hr else None, kcal_active=hr.kcal_active if hr else None,
            effort_rpe=s.effort_rpe, energy=s.energy,
        ))
    return out


SAVED_DAYS = 14  # after that its weights are out of date


SAVED_FROM = "mcp"  # options.saved_from of a workout an AI app saved; options.saved_by is that app's name
OLD_SAVED_FROM = "claude"  # the same, from before the name was kept: Claude was the only one


def saved_by_ai(plan: PlanRow) -> bool:
    return (plan.options or {}).get("saved_from") in (SAVED_FROM, OLD_SAVED_FROM)


def saved_by(plan: PlanRow) -> str | None:
    """The AI app that saved it, if one did and it gave a name."""
    if plan.options.get("saved_from") == OLD_SAVED_FROM:
        return plan.options.get("saved_by") or "Claude"
    return plan.options.get("saved_by")


def saved_plans(db: Session) -> list[PlanRow]:
    """Workouts an AI app saved (mcp_server/workout.py) and not started yet, newest first."""
    return list(db.scalars(select(PlanRow).where(
        PlanRow.options["saved_from"].astext.in_((SAVED_FROM, OLD_SAVED_FROM)),
        PlanRow.created_at >= datetime.now(timezone.utc) - timedelta(days=SAVED_DAYS),
        ~select(SessionRow.id).where(SessionRow.plan_id == PlanRow.id).exists(),
    ).order_by(PlanRow.created_at.desc()).limit(10)))


STRETCH_WINDOW = timedelta(hours=3)  # how long a workout just built, or just done, decides the stretch


def stretch_for_now(db: Session) -> str:
    """The stretch that suits the moment: a primer with a workout built and not started, a cool-down after one,
    else a reset. A class logged today counts as done; its time isn't known."""
    now = datetime.now(timezone.utc)
    workout = PlanRow.focus != "stretch"
    done = [s.ended_at or s.started_at for s, p in counted_sessions(db, today()) if p.focus != "stretch"]
    last = max(done, default=None)
    built = db.scalar(select(func.max(PlanRow.created_at)).where(
        workout, PlanRow.created_at >= now - STRETCH_WINDOW,
        ~select(SessionRow.id).where(SessionRow.plan_id == PlanRow.id).exists()))
    if built and (last is None or built > last):
        return "primer"
    if last and last >= now - STRETCH_WINDOW:
        return "cooldown"
    return "cooldown" if db.scalar(select(OutsideSession.id).where(OutsideSession.date == today()).limit(1)) else "reset"


def load_history(db: Session, on: date, profile: str = HOME, lib: Library | None = None) -> History:
    """Every session counts for recovery and variety, wherever it was. For weights, home plans
    read home sets only (travel dumbbells differ); a travel plan reads that profile's own sets,
    and for dumbbell moves it hasn't done there yet, the home sets capped to its dumbbells."""
    since = on - timedelta(days=HISTORY_DAYS)
    days: list[DayRecord] = []

    sessions = counted_sessions(db, since)
    ids = [s.id for s, _ in sessions]
    logged: dict = defaultdict(set)
    zones: dict = defaultdict(set)
    if ids:
        for sid, ex_id in db.execute(select(SetLog.session_id, SetLog.exercise_id)
                                     .where(SetLog.session_id.in_(ids))):
            logged[sid].add(ex_id)
        for sid, zone in db.execute(select(RunSegment.session_id, RunSegment.zone)
                                    .where(RunSegment.session_id.in_(ids))):
            zones[sid].add(zone)
    slot_of = {i: slot for i, slot in db.execute(select(ExerciseRow.id, ExerciseRow.slot))} if sessions else {}
    for s, p in sessions:
        day = local_date(s.started_at)
        if day > on:
            continue
        plan = Plan.model_validate(p.plan_json)
        planned_zones = {st.zone for part in plan.parts if part.kind in ("circuit", "run", "finisher", "bursts")
                         for st in part.steps if st.type == "run" and st.zone}
        moves = session_moves(plan, s.notes or [], logged[s.id])
        days.append(DayRecord(
            day=day, kind="own", focus=p.focus, moves=moves,
            zones=frozenset(planned_zones | zones[s.id]), opener=opener_of(plan),
            regions=regions(slot_of.get(i, "") for i, part in moves.items() if part in ("strength", "circuit")),
        ))

    # Outside sessions, including ones booked ahead (the day-before-a-class rule reads them).
    for o in db.scalars(select(OutsideSession).where(
            OutsideSession.date >= since, OutsideSession.date <= on + timedelta(days=7))):
        days.append(DayRecord(day=o.date, kind=o.kind, focus="full" if o.kind == "alpha_fit" else None))

    sets = load_set_history(db, on, profile=profile)
    if profile != HOME and lib is not None:
        for ex_id, records in load_set_history(db, on, profile=HOME).items():
            ex = lib.get(ex_id)
            if ex_id not in sets and ex and ex.uses_powerblock:
                sets[ex_id] = records
    return History(days=tuple(sorted(days, key=lambda d: d.day)), sets=sets)


def load_set_history(db: Session, on: date, session_ids: list | None = None,
                     profile: str | None = HOME) -> dict:
    """exercise id -> ((day, (SetRecord, ...)), ...) oldest first, one entry per session,
    from sessions on one equipment profile (None: every profile)."""
    q = (select(SetLog, SessionRow.started_at).join(SessionRow, SetLog.session_id == SessionRow.id)
         .join(PlanRow, SessionRow.plan_id == PlanRow.id)
         .where(SessionRow.started_at >= start_of(on - timedelta(days=PROGRESSION_DAYS)),
                SessionRow.started_at < start_of(on + timedelta(days=1)))
         .order_by(SessionRow.started_at, SetLog.set_no, SetLog.id))
    if session_ids is not None:
        q = q.where(SetLog.session_id.in_(session_ids))
    if profile is not None:
        q = q.where(func.coalesce(PlanRow.options["profile"].astext, HOME) == profile)
    grouped: dict[str, dict] = defaultdict(dict)
    for log, started in db.execute(q):
        per_ex = grouped[log.exercise_id]
        key = (started, log.session_id)
        per_ex.setdefault(key, []).append(SetRecord(log.reps, log.weight_lb, log.rir))
    return {
        ex_id: tuple((local_date(k[0]), tuple(v)) for k, v in sorted(per.items(), key=lambda kv: kv[0][0]))
        for ex_id, per in grouped.items()
    }
