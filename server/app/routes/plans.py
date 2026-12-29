import logging
import random
import uuid
from dataclasses import asdict
from datetime import date as Date

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from ..config import today
from ..db import get_db
from ..heart import load_readiness
from ..models import PlanRow
from ..planner import PlanError, PlanOptions, build_plan, recommend, swap_options_for
from ..planner.builder import find_step, move_step
from ..planner.limits import excluded, say
from ..planner.progression import next_target
from ..planner.readiness import EASIER, EASIER_AS_ASKED
from ..planner.short import ShortOptions, build_short
from ..planner.types import Library, Plan, Structure
from ..profiles import cardio_mode
from ..schemas import PlanOut, PlanRequest, RecommendationOut, ShortPlanRequest, SwapOut, SwapRequest
from ..services import get_settings_row, load_history, load_library, load_person, saved_by, saved_plans, stretch_for_now
from .heart import readiness_out

log = logging.getLogger("forgelab.plans")
router = APIRouter(tags=["plans"])


@router.get("/recommendation", response_model=RecommendationOut,
            summary="Focus the planner suggests today and why")
def recommendation(on: Date | None = Query(None, alias="date"),
                   db: Session = Depends(get_db)) -> RecommendationOut:
    on = on or today()
    rec = recommend(load_history(db, on), on, load_person(db))
    return RecommendationOut(date=on, **rec.__dict__, readiness=readiness_out(load_readiness(db, on)))


def _plan_out(row: PlanRow) -> PlanOut:
    return PlanOut(id=row.id, plan_date=row.plan_date, seed=row.seed, created_at=row.created_at,
                   warnings=row.options.get("warnings", []),
                   built_by=row.built_by, coach=row.coach, name=row.options.get("name"), saved_by=saved_by(row),
                   profile=row.options.get("profile", "home"),
                   plan=Plan.model_validate(row.plan_json))


def _library(db: Session, body: PlanRequest | ShortPlanRequest) -> Library:
    try:
        return load_library(db, body.profile)
    except LookupError as exc:
        raise HTTPException(422, str(exc)) from exc


def _check_skip(body: PlanRequest | ShortPlanRequest, lib: Library) -> None:
    unknown = sorted(set(body.skip) - set(lib.exercises))
    if unknown:
        raise HTTPException(422, f"Unknown exercise ids in skip: {', '.join(unknown)}")


def build(db: Session, body: PlanRequest, lib: Library | None = None,
          built_by: str = "rules", coach: dict | None = None, structure: Structure | None = None,
          cant: list[str] | None = None) -> PlanRow:
    """Build with the planner rules, without storing it. The coach comes through here too, with its
    picks in `lib.prefer`, so every plan obeys the same rules whoever asked for it."""
    on = body.date or today()
    lib = lib or _library(db, body)
    _check_skip(body, lib)
    intensity, pre_warnings = body.intensity, []
    easy_until = get_settings_row(db).easy_until
    if easy_until and on <= easy_until and intensity == "standard":
        intensity = "easier"
        pre_warnings.append(f"Easier week until {easy_until:%a %b %-d} (a coach suggestion you accepted).")
    if intensity == "standard" and body.use_readiness and (ready := load_readiness(db, on)).low:
        intensity = "easier"
        kept = structure and structure.run == "intervals"
        pre_warnings.append(f"Readiness is low. {ready.reason} {EASIER_AS_ASKED if kept else EASIER}")
    opts = PlanOptions(focus=body.focus, minutes=body.minutes, run=body.run,
                       run_distance_mi=body.run_distance_mi, intensity=intensity,
                       skip=frozenset(body.skip), cardio=cardio_mode(lib.kit), structure=structure)
    try:
        result = build_plan(opts, lib, load_history(db, on, body.profile, lib), load_person(db), on,
                            body.seed)
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from exc
    warnings = pre_warnings + result.warnings
    options = body.model_dump(mode="json", exclude={"date", "seed"})
    options["intensity"] = intensity
    options["warnings"] = warnings
    if structure:  # the app shows what couldn't be done with the other warnings
        couldnt = [*(cant or []), *result.couldnt]
        options |= {"minutes": structure.minutes, "structure": asdict(structure), "couldnt": couldnt,
                    "warnings": [*(f"Not as asked. {c}" for c in couldnt), *warnings]}
        if structure.limits:  # `skip` keeps them out of the swaps the phone asks for later, too
            options |= {"kept_out": say(structure.limits, lib),
                        "skip": sorted({*body.skip, *excluded(lib, structure.limits)})}
    return PlanRow(plan_date=on, focus=body.focus, minutes=structure.minutes if structure else body.minutes, options=options,
                   plan_json=result.plan.model_dump(mode="json"), seed=result.seed,
                   built_by=built_by, coach=coach)


def store(db: Session, row: PlanRow) -> PlanOut:
    db.add(row)
    db.commit()
    db.refresh(row)
    log.info("plan %s built_by=%s focus=%s minutes=%s%s", row.id, row.built_by, row.focus, row.minutes,
             f" fallback={row.coach.get('fallback_reason')}" if row.coach and row.coach.get("fallback_reason") else "")
    return _plan_out(row)


@router.post("/plans", response_model=PlanOut, status_code=201,
             summary="Build a full session plan")
def create_plan(body: PlanRequest, db: Session = Depends(get_db)) -> PlanOut:
    return store(db, build(db, body))


@router.post("/plans/short", response_model=PlanOut, status_code=201,
             summary="Build a ten-minute workout or a five-minute stretch")
def create_short_plan(body: ShortPlanRequest, db: Session = Depends(get_db)) -> PlanOut:
    on = body.date or today()
    lib = _library(db, body)
    _check_skip(body, lib)
    opts = ShortOptions(kind=body.kind, style=body.style, bursts_on=body.bursts_on, skip=frozenset(body.skip),
                        cardio=cardio_mode(lib.kit),
                        context=stretch_for_now(db) if body.kind == "stretch" else "reset")
    try:
        result = build_short(opts, lib, load_history(db, on, body.profile, lib), load_person(db), on, body.seed)
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from exc
    options = body.model_dump(mode="json", exclude={"date", "seed"})
    options |= {"style": result.plan.style, "intensity": "standard", "warnings": result.warnings}
    return store(db, PlanRow(plan_date=on, focus=body.kind, minutes=result.plan.minutes, options=options,
                             plan_json=result.plan.model_dump(mode="json"), seed=result.seed, built_by="rules"))


@router.get("/plans/saved", response_model=list[PlanOut],
            summary="Workouts saved by an AI app and not started yet, newest first")
def list_saved_plans(db: Session = Depends(get_db)) -> list[PlanOut]:
    """Kept for 14 days. Started like any other plan."""
    return [_plan_out(row) for row in saved_plans(db)]


@router.get("/plans/{plan_id}", response_model=PlanOut, summary="A plan built earlier")
def get_plan(plan_id: uuid.UUID, db: Session = Depends(get_db)) -> PlanOut:
    row = db.get(PlanRow, plan_id)
    if not row:
        raise HTTPException(404, "No such plan")
    return _plan_out(row)


@router.post("/plans/{plan_id}/swap", response_model=SwapOut,
             summary="Two other moves from the same slot")
def swap(plan_id: uuid.UUID, body: SwapRequest, db: Session = Depends(get_db)) -> SwapOut:
    row = db.get(PlanRow, plan_id)
    if not row:
        raise HTTPException(404, "No such plan")
    plan = Plan.model_validate(row.plan_json)
    profile = (row.options or {}).get("profile", "home")
    lib = load_library(db, profile)
    history = load_history(db, row.plan_date, profile, lib)
    try:
        _, step = find_step(plan, body.item_id)
        options = swap_options_for(plan, body.item_id, lib, history, row.plan_date, row.seed,
                                   frozenset(row.options.get("skip", [])))
    except PlanError as exc:
        raise HTTPException(422, str(exc)) from exc
    rng = random.Random(f"{row.seed}:{body.item_id}:steps")
    steps = []
    for ex in options:
        s = move_step(ex, rng, step.sets or 1)
        if s.type == "lift":
            t = next_target(ex, history.sets.get(ex.id, ()), lib.powerblock)
            s.weight_lb, s.reps_low, s.reps_high = t.weight_lb, t.reps_low, t.reps_high
        steps.append(s)
    return SwapOut(item_id=body.item_id, options=steps)
