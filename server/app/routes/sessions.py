import logging
import threading
import uuid
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..config import local_date
from ..coach.client import Coach, get_coach, off_reason
from ..coach.review import recount_weeks, write_review
from ..db import get_db, new_session
from ..models import CoachReview, Exercise, HrSummary, PlanRow, RunSegment, SessionRow, SetLog
from ..planner.progression import next_target
from ..planner.types import SetRecord
from ..schemas import (
    Best, EventsIn, EventsOut, FinishIn, FinishOut, NextWeight, RunEvent, SessionCreate,
    ReviewOut, SessionOut, SetEvent,
)
from ..services import counted_sessions, load_library, saved_by_claude
from .coach import review_out

log = logging.getLogger("forgelab.sessions")
router = APIRouter(tags=["sessions"])


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _session(db: Session, session_id: uuid.UUID, lock: bool = False) -> SessionRow:
    q = select(SessionRow).where(SessionRow.id == session_id)
    if lock:
        q = q.with_for_update()
    row = db.scalar(q)
    if not row:
        raise HTTPException(404, "No such session")
    return row


def _same_session(db: Session, body: SessionCreate) -> SessionOut | None:
    """The session this start already made, when the phone sends it again."""
    row = db.get(SessionRow, body.id)
    if row is None:
        return None
    if row.plan_id != body.plan_id:
        raise HTTPException(409, "That session id belongs to another plan")
    return SessionOut(id=row.id, plan_id=row.plan_id, started_at=row.started_at, status=row.status)


@router.post("/sessions", response_model=SessionOut, status_code=201,
             summary="Start a session from a plan; returns the session id")
def start_session(body: SessionCreate, db: Session = Depends(get_db)) -> SessionOut:
    if not db.get(PlanRow, body.plan_id):
        raise HTTPException(404, "No such plan")
    if body.id and (existing := _same_session(db, body)):
        return existing
    row = SessionRow(id=body.id or uuid.uuid4(), plan_id=body.plan_id,
                     started_at=body.started_at or _now(), status="active", sore=[], notes=[])
    db.add(row)
    try:
        db.commit()
    except IntegrityError as exc:  # sent twice at once, or the id is someone else's session
        db.rollback()
        if existing := _same_session(db, body):
            return existing
        raise HTTPException(404, "No such session") from exc
    return SessionOut(id=row.id, plan_id=row.plan_id, started_at=row.started_at, status=row.status)


@router.post("/sessions/{session_id}/events", response_model=EventsOut,
             summary="Batched set logs, run segments, skips, swaps and notes")
def post_events(session_id: uuid.UUID, body: EventsIn, db: Session = Depends(get_db)) -> EventsOut:
    """Every event carries a client id; sending the same event again is counted as a duplicate
    and changes nothing, so the phone can retry a whole batch safely."""
    s = _session(db, session_id, lock=True)
    ex_ids = {e.exercise_id for e in body.events if isinstance(e, SetEvent)}
    known = set(db.scalars(select(Exercise.id).where(Exercise.id.in_(ex_ids)))) if ex_ids else set()
    missing = sorted(ex_ids - known)
    if missing:
        raise HTTPException(422, f"Unknown exercise ids: {', '.join(missing)}")

    accepted = duplicates = 0
    notes = list(s.notes or [])
    seen_note_ids = {n.get("client_id") for n in notes}
    for ev in body.events:
        if isinstance(ev, SetEvent):
            res = db.execute(insert(SetLog).values(
                user_id=s.user_id, session_id=s.id, client_id=ev.client_id, exercise_id=ev.exercise_id,
                set_no=ev.set_no, reps=ev.reps, weight_lb=ev.weight_lb, rir=ev.rir,
                logged_at=ev.at or _now(),
            ).on_conflict_do_nothing(index_elements=["user_id", "client_id"]).returning(SetLog.id))
        elif isinstance(ev, RunEvent):
            res = db.execute(insert(RunSegment).values(
                user_id=s.user_id, session_id=s.id, client_id=ev.client_id, zone=ev.zone, distance_mi=ev.distance_mi,
                target_mph=ev.target_mph, actual_mph=ev.actual_mph, seconds=ev.seconds,
            ).on_conflict_do_nothing(index_elements=["user_id", "client_id"]).returning(RunSegment.id))
        else:
            if ev.client_id in seen_note_ids:
                duplicates += 1
                continue
            entry = ev.model_dump(mode="json")
            entry["at"] = entry["at"] or _now().isoformat()
            notes.append(entry)
            seen_note_ids.add(ev.client_id)
            accepted += 1
            continue
        # RETURNING gives a row only when the insert happened (rowcount is not reliable here)
        if res.first() is not None:
            accepted += 1
        else:
            duplicates += 1
    s.notes = notes
    db.commit()
    return EventsOut(accepted=accepted, duplicates=duplicates)


@router.post("/sessions/{session_id}/finish", response_model=FinishOut,
             summary="Heart-rate summary, effort, energy, sore spots; returns bests and next weights")
def finish(session_id: uuid.UUID, body: FinishIn, tasks: BackgroundTasks,
           db: Session = Depends(get_db), coach: Coach | None = Depends(get_coach)) -> FinishOut:
    s = _session(db, session_id, lock=True)
    s.status = "finished"
    s.ended_at = body.ended_at or s.ended_at or _now()
    if "effort_rpe" in body.model_fields_set:
        s.effort_rpe = body.effort_rpe
    if "energy" in body.model_fields_set:
        s.energy = body.energy
    if "sore" in body.model_fields_set:
        s.sore = body.sore
    if body.hr:
        hr = db.get(HrSummary, s.id) or HrSummary(session_id=s.id)
        hr.avg_hr, hr.max_hr = body.hr.avg_hr, body.hr.max_hr
        hr.kcal_active, hr.zone_seconds = body.hr.kcal_active, body.hr.zone_seconds
        db.add(hr)
    db.flush()

    plan = db.get(PlanRow, s.plan_id)
    profile = (plan.options or {}).get("profile", "home")
    try:  # a travel session's next weights use that profile's dumbbells
        lib = load_library(db, profile)
    except LookupError:
        lib = load_library(db)
    logs = db.scalars(select(SetLog).where(SetLog.session_id == s.id)
                      .order_by(SetLog.set_no, SetLog.id)).all()
    by_ex: dict[str, list[SetLog]] = {}
    for log in logs:
        by_ex.setdefault(log.exercise_id, []).append(log)

    bests, nexts = [], []
    for ex_id, ex_logs in by_ex.items():
        ex = lib.get(ex_id)
        if not ex:
            continue
        weights = [log.weight_lb for log in ex_logs if log.weight_lb is not None]
        if weights:
            top = max(weights)
            previous = db.scalar(
                select(func.max(SetLog.weight_lb)).join(SessionRow, SetLog.session_id == SessionRow.id)
                .join(PlanRow, SessionRow.plan_id == PlanRow.id)
                .where(SetLog.exercise_id == ex_id, SessionRow.id != s.id,
                       SessionRow.started_at < s.started_at,
                       # bests compare like with like: home with home, a hotel with itself
                       func.coalesce(PlanRow.options["profile"].astext, "home") == profile))
            if previous is not None and top > previous:
                reps = max(log.reps for log in ex_logs if log.weight_lb == top)
                bests.append(Best(exercise_id=ex_id, name=ex.name, weight_lb=top, reps=reps,
                                  previous_best_lb=previous))
        if ex.weighted:
            records = [(local_date(s.started_at),
                        tuple(SetRecord(log.reps, log.weight_lb, log.rir) for log in ex_logs))]
            t = next_target(ex, records, lib.powerblock)
            nexts.append(NextWeight(exercise_id=ex_id, name=ex.name, weight_lb=t.weight_lb,
                                    reps_low=t.reps_low, reps_high=t.reps_high,
                                    progressed=t.progressed, at_max=t.at_max))
    db.commit()
    if plan.focus != "stretch":  # five minutes of stretching isn't worth a paid review
        tasks.add_task(write_session_review, s.user_id, s.id, coach)
    return FinishOut(session_id=s.id, new_bests=bests, next_weights=nexts)


# The app may ask for the recap while the background task is still writing it. One at a time, so the
# second finds the first's review instead of paying for another and hitting the one-per-session rule.
# One lock a person, so nobody waits for someone else's review.
_review_locks: defaultdict[int, threading.Lock] = defaultdict(threading.Lock)


def _session_review(db: Session, s: SessionRow, coach: Coach | None) -> CoachReview:
    find = select(CoachReview).where(CoachReview.session_id == s.id)
    session_id, day = s.id, local_date(s.started_at)
    with _review_locks[s.user_id]:
        row = db.scalar(find)
        if row is None:
            try:
                row = write_review(db, "session", day - timedelta(days=27), day, coach, session_id,
                                   off_reason="" if coach else off_reason())
            except IntegrityError:  # written by another process meanwhile
                db.rollback()
                row = db.scalar(select(CoachReview).where(CoachReview.session_id == session_id))
                if row is None:
                    raise
    return row


def write_session_review(user_id: int, session_id: uuid.UUID, coach: Coach | None) -> None:
    """After a workout: the session's progress review, whose headline is the recap. Runs after
    the finish response is sent, in its own db session; a failure never touches the session."""
    try:
        with new_session(user_id) as db:
            if s := db.get(SessionRow, session_id):  # unless it's been deleted meanwhile
                _session_review(db, s, coach)
    except Exception:  # noqa: BLE001 - a review must never break finishing a workout
        log.exception("session review failed for %s", session_id)


@router.post("/sessions/{session_id}/recap", response_model=ReviewOut,
             summary="The session's progress review; its headline is the two-line recap")
def recap(session_id: uuid.UUID, db: Session = Depends(get_db),
          coach: Coach | None = Depends(get_coach)) -> ReviewOut:
    s = _session(db, session_id)
    if s.status != "finished":
        raise HTTPException(409, "Finish the session first")
    if db.get(PlanRow, s.plan_id).focus == "stretch":
        raise HTTPException(409, "A stretch has no review")
    try:
        return review_out(_session_review(db, s, coach))
    except IntegrityError as exc:  # deleted while it was being written
        raise HTTPException(404, "No such session") from exc


@router.delete("/sessions/{session_id}", status_code=204,
               summary="Delete a workout for good: its sets, runs, heart rate, effort and review")
def delete_session(session_id: uuid.UUID, db: Session = Depends(get_db)) -> None:
    """Everything that adds up workouts reads them live, so it stops counting at once. A weekly review is stored text:
    the ones covering it are written again without it, by the plain rules. Its plan goes too, unless it's one saved
    from Claude that was started and thrown away: that one is ready to start again."""
    s = _session(db, session_id, lock=True)  # a review being written waits here, then finds nothing to belong to
    day, plan_id, unfinished = local_date(s.started_at), s.plan_id, s.status != "finished"
    counted = any(other.id == s.id for other, _ in counted_sessions(db, day))
    for model in (SetLog, RunSegment, HrSummary, CoachReview):
        db.execute(delete(model).where(model.session_id == session_id))
    db.delete(s)
    db.flush()
    plan = db.get(PlanRow, plan_id)
    again = db.scalar(select(SessionRow.id).where(SessionRow.plan_id == plan_id).limit(1))
    if again is None and not (unfinished and saved_by_claude(plan)):
        db.delete(plan)
        db.flush()
    if counted:
        recount_weeks(db, day)
    db.commit()
