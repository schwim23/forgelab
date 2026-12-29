"""AI coach (M6): shaping the day, progress reviews and checked plan suggestions."""

from __future__ import annotations

import logging
from dataclasses import replace
from datetime import date as Date
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from ..coach.client import Coach, get_coach, off_reason
from ..coach.review import apply_suggestion, write_review
from ..coach.shape import DayInput, settle, shape_day
from ..config import get_settings, today
from ..db import current_user_id, get_db
from ..heart import load_readiness
from ..models import BodyWeight, CoachReview, PlanRow
from ..planner import Structure, recommend
from ..planner.structure import FOCUS
from ..schemas import (
    BodyWeightIn, BodyWeightOut, CoachStatus, DayRequest, PlanOut, PlanRequest, ReviewOut,
)
from ..services import load_history, load_library, load_person
from .plans import build, store

log = logging.getLogger("forgelab.coach")
router = APIRouter(tags=["coach"])


def review_out(r: CoachReview) -> ReviewOut:
    b = r.body or {}
    return ReviewOut(id=r.id, kind=r.kind, session_id=r.session_id, period_start=r.period_start,
                     period_end=r.period_end, created_at=r.created_at, built_by=r.built_by,
                     model=r.model, fallback_reason=r.fallback_reason,
                     headline=b.get("headline", ""), improving=b.get("improving", []),
                     stalled=b.get("stalled", []), change=b.get("change", []), heart=b.get("heart", []),
                     suggestions=r.suggestions or [])


@router.get("/coach/status", response_model=CoachStatus, summary="Is the AI coach on?")
def status() -> CoachStatus:
    s = get_settings()
    return CoachStatus(enabled=s.coach_ready, model=s.coach_model_id if s.coach_ready else None,
                       reason=None if s.coach_ready else off_reason())


def build_day(db: Session, body: DayRequest, coach: Coach | None, why_off: str = "",
              structure: Structure | None = None, limits_text: str = "", limits_clear: bool = True) -> PlanRow:
    """The coach's plan for the day, or the rules' without one. Not stored. The MCP server builds here too.
    `limits_text`: limits in their own words, for the coach to read on top of `structure.limits`. `limits_clear`: those
    already say all of it, so nothing is lost if the coach can't."""
    on = body.date or today()
    try:
        lib = load_library(db, body.profile)
    except LookupError as exc:
        raise HTTPException(422, str(exc)) from exc
    history = load_history(db, on, body.profile, lib)
    person = load_person(db)
    rec = recommend(history, on, person)
    decision = shape_day(
        DayInput(minutes=body.minutes, focus=body.focus, energy=body.energy,
                 soreness=tuple(body.soreness), notes=body.notes, structure=structure, limits_text=limits_text,
                 readiness=load_readiness(db, on).band if body.use_readiness else None),
        lib, history, on, rec, person, coach, "" if coach else why_off or off_reason())
    req = PlanRequest(focus=decision.focus, minutes=body.minutes, run=body.run,
                      intensity=decision.intensity, use_readiness=body.use_readiness, date=on, profile=body.profile)
    cant = list(decision.not_done)
    if body.focus not in ("any", *decision.limits.foci):
        cant.append(f"{FOCUS[body.focus]}: their limits leave out the legs, so it's "
                    f"{'the core' if decision.focus == 'core' else 'upper body'} instead.")
    if limits_text and not decision.limits_read and not limits_clear:
        cant.append("Some of the limits in their own words: the coach couldn't read them "
                    f"({decision.coach.get('fallback_reason') or 'no answer'}), so only the ones listed were kept to. "
                    "Check the moves before starting.")
    if structure:
        structure = replace(structure, limits=decision.limits or None)
    row = build(db, req, decision.lib, decision.built_by, decision.coach, structure, cant)
    if limits_text:
        row.options = {**row.options, "limits_read": decision.limits_read}
    row.coach = settle(decision, {s["exercise_id"] for p in row.plan_json["parts"] for s in p["steps"]
                                  if s["exercise_id"]})
    return row


@router.post("/coach/day", response_model=PlanOut, status_code=201,
             summary="Shape today from how the day looks; the rules check and build the plan")
def coach_day(body: DayRequest, db: Session = Depends(get_db),
              coach: Coach | None = Depends(get_coach)) -> PlanOut:
    return store(db, build_day(db, body, coach))


@router.get("/coach/reviews", response_model=list[ReviewOut], summary="Stored progress reviews, newest first")
def reviews(kind: str | None = Query(None, pattern="^(session|weekly)$"),
            limit: int = Query(20, ge=1, le=200), db: Session = Depends(get_db)) -> list[ReviewOut]:
    q = select(CoachReview).order_by(CoachReview.period_end.desc(), CoachReview.id.desc()).limit(limit)
    if kind:
        q = q.where(CoachReview.kind == kind)
    return [review_out(r) for r in db.scalars(q)]


@router.post("/coach/reviews/weekly", response_model=ReviewOut, status_code=201,
             summary="Write a weekly review now, for the 7 days ending on `date` (default today)")
def weekly(on: Date | None = Query(None, alias="date"), db: Session = Depends(get_db),
           coach: Coach | None = Depends(get_coach)) -> ReviewOut:
    end = on or today()
    start = end - timedelta(days=6)
    return review_out(write_review(db, "weekly", start, end, coach,
                                   off_reason="" if coach else off_reason()))


def _suggestion(db: Session, review_id: int, index: int, accept: bool) -> ReviewOut:
    r = db.get(CoachReview, review_id)
    if not r:
        raise HTTPException(404, "No such review")
    if accept:
        try:
            apply_suggestion(db, r, index)
        except LookupError as exc:
            raise HTTPException(404, str(exc)) from exc
        except ValueError as exc:
            raise HTTPException(409, f"The rules said no: {exc}") from exc
    else:
        items = list(r.suggestions or [])
        if not 0 <= index < len(items):
            raise HTTPException(404, "no such suggestion")
        items[index] = {**items[index], "status": "dismissed"}
        r.suggestions = items
        db.commit()
    db.refresh(r)
    return review_out(r)


@router.post("/coach/reviews/{review_id}/suggestions/{index}/accept", response_model=ReviewOut,
             summary="Accept a suggestion; the rules re-check it first (409 if they now say no)")
def accept(review_id: int, index: int, db: Session = Depends(get_db)) -> ReviewOut:
    return _suggestion(db, review_id, index, True)


@router.post("/coach/reviews/{review_id}/suggestions/{index}/dismiss", response_model=ReviewOut,
             summary="Dismiss a suggestion")
def dismiss(review_id: int, index: int, db: Session = Depends(get_db)) -> ReviewOut:
    return _suggestion(db, review_id, index, False)


@router.post("/body-weight", response_model=BodyWeightOut, status_code=201,
             summary="Log body weight (idempotent by client_id)")
def add_body_weight(body: BodyWeightIn, db: Session = Depends(get_db)) -> BodyWeightOut:
    db.execute(insert(BodyWeight).values(user_id=current_user_id(db), client_id=body.client_id, date=body.date, lb=body.lb)
               .on_conflict_do_nothing(index_elements=["user_id", "client_id"]))
    db.commit()
    return BodyWeightOut(date=body.date, lb=body.lb)


@router.get("/body-weight", response_model=list[BodyWeightOut], summary="Body weight log, oldest first")
def body_weight(days: int = Query(180, ge=1, le=3650), db: Session = Depends(get_db)) -> list[BodyWeightOut]:
    since = today() - timedelta(days=days)
    return [BodyWeightOut(date=b.date, lb=b.lb) for b in db.scalars(
        select(BodyWeight).where(BodyWeight.date >= since).order_by(BodyWeight.date, BodyWeight.id))]
