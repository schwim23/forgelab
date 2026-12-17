import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..config import local_date
from ..db import get_db
from ..models import Exercise, HrSummary, PlanRow, RunSegment, SessionRow, SetLog
from ..planner.progression import next_target
from ..planner.types import SetRecord
from ..schemas import (
    Best, EventsIn, EventsOut, FinishIn, FinishOut, NextWeight, RunEvent, SessionCreate,
    SessionOut, SetEvent,
)
from ..services import load_library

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


@router.post("/sessions", response_model=SessionOut, status_code=201,
             summary="Start a session from a plan; returns the session id")
def start_session(body: SessionCreate, db: Session = Depends(get_db)) -> SessionOut:
    if not db.get(PlanRow, body.plan_id):
        raise HTTPException(404, "No such plan")
    if body.id:
        existing = db.get(SessionRow, body.id)
        if existing:
            if existing.plan_id != body.plan_id:
                raise HTTPException(409, "That session id belongs to another plan")
            return SessionOut(id=existing.id, plan_id=existing.plan_id,
                              started_at=existing.started_at, status=existing.status)
    row = SessionRow(id=body.id or uuid.uuid4(), plan_id=body.plan_id,
                     started_at=body.started_at or _now(), status="active", sore=[], notes=[])
    db.add(row)
    db.commit()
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
                session_id=s.id, client_id=ev.client_id, exercise_id=ev.exercise_id,
                set_no=ev.set_no, reps=ev.reps, weight_lb=ev.weight_lb, rir=ev.rir,
                logged_at=ev.at or _now(),
            ).on_conflict_do_nothing(index_elements=["client_id"]).returning(SetLog.id))
        elif isinstance(ev, RunEvent):
            res = db.execute(insert(RunSegment).values(
                session_id=s.id, client_id=ev.client_id, zone=ev.zone, distance_mi=ev.distance_mi,
                target_mph=ev.target_mph, actual_mph=ev.actual_mph, seconds=ev.seconds,
            ).on_conflict_do_nothing(index_elements=["client_id"]).returning(RunSegment.id))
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
def finish(session_id: uuid.UUID, body: FinishIn, db: Session = Depends(get_db)) -> FinishOut:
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
                .where(SetLog.exercise_id == ex_id, SessionRow.id != s.id,
                       SessionRow.started_at < s.started_at))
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
    return FinishOut(session_id=s.id, new_bests=bests, next_weights=nexts)


@router.post("/sessions/{session_id}/recap", status_code=501,
             summary="Optional two-line recap through the Claude API (not built yet)")
def recap(session_id: uuid.UUID, db: Session = Depends(get_db)) -> dict:
    _session(db, session_id)
    raise HTTPException(501, "Recap is not built yet; it arrives in M6 and stays off by default")
