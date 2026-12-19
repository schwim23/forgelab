import uuid

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..config import today
from ..db import get_db
from ..models import BodyWeight, EquipmentProfile, Exercise, ExercisePref
from ..planner.person import GOALS
from ..planner.types import ZONES
from ..profiles import HOME
from ..schemas import PowerBlockOut, SettingsOut, SettingsUpdate
from ..services import get_settings_row, powerblock_limits

router = APIRouter(tags=["settings"])
# Settings where null means nothing, so it's ignored; the others can be cleared.
PLAIN = ("weekday_minutes", "weekend_minutes", "incline_pct", "full_body_class", "cardio_class", "units")


def _out(db: Session) -> SettingsOut:
    row = get_settings_row(db)
    prefs = db.scalars(select(ExercisePref).order_by(ExercisePref.exercise_id)).all()
    equipment = sorted({e for row in db.scalars(select(Exercise.equipment).where(Exercise.active))
                        for e in row} | {"treadmill"})
    limits = powerblock_limits()
    pick = row.equipment_profile
    return SettingsOut(
        goals=[g for g in GOALS if g in row.goals], goals_set=bool(row.goals), program=row.program,
        weekday_minutes=row.weekday_minutes, weekend_minutes=row.weekend_minutes, incline_pct=row.incline_pct,
        full_body_class=row.full_body_class, cardio_class=row.cardio_class,
        equipment_profile=pick if db.get(EquipmentProfile, pick) else HOME,
        body_weight_lb=db.scalar(select(BodyWeight.lb).order_by(BodyWeight.date.desc(), BodyWeight.id.desc()).limit(1)),
        pace_zones={z: row.pace_zones[z] for z in ZONES if z in row.pace_zones},
        max_hr=row.max_hr, rest_weekday=row.rest_weekday, units=row.units,
        equipment=equipment,
        powerblock=PowerBlockOut(max_lb=limits.max_lb, steps_lb=list(limits.usable)),
        favorites=[p.exercise_id for p in prefs if p.state == "favorite"],
        banned=[p.exercise_id for p in prefs if p.state == "banned"],
    )


@router.get("/settings", response_model=SettingsOut,
            summary="Your goals, program, speeds, max heart rate and moves, and the gym's equipment")
def get_settings_(db: Session = Depends(get_db)) -> SettingsOut:
    return _out(db)


@router.put("/settings", response_model=SettingsOut, summary="Change any of the settings")
def put_settings(body: SettingsUpdate, db: Session = Depends(get_db)) -> SettingsOut:
    row = get_settings_row(db)
    fields = body.model_fields_set
    if "pace_zones" in fields and body.pace_zones is not None:
        row.pace_zones = {**row.pace_zones, **body.pace_zones}
    if "max_hr" in fields:
        row.max_hr = body.max_hr
    if "rest_weekday" in fields:
        row.rest_weekday = body.rest_weekday
    for name in PLAIN:
        if getattr(body, name) is not None:
            setattr(row, name, getattr(body, name))
    if body.goals:
        row.goals = [g for g in GOALS if g in body.goals]
    if "program" in fields:
        row.program = body.program.model_dump(mode="json") if body.program else None
    if body.equipment_profile:
        if body.equipment_profile != HOME and not db.get(EquipmentProfile, body.equipment_profile):
            raise HTTPException(422, f"No equipment profile '{body.equipment_profile}'")
        row.equipment_profile = body.equipment_profile
    if body.body_weight_lb is not None:
        db.add(BodyWeight(client_id=str(uuid.uuid4()), date=today(), lb=body.body_weight_lb))
    for state, ids in (("favorite", body.favorites), ("banned", body.banned)):
        if ids is None:
            continue
        known = set(db.scalars(select(Exercise.id).where(Exercise.id.in_(ids))))
        unknown = sorted(set(ids) - known)
        if unknown:
            raise HTTPException(422, f"Unknown exercise ids: {', '.join(unknown)}")
        db.execute(delete(ExercisePref).where(ExercisePref.state == state))
        db.execute(delete(ExercisePref).where(ExercisePref.exercise_id.in_(ids)))
        db.add_all(ExercisePref(exercise_id=i, state=state) for i in dict.fromkeys(ids))
        db.flush()
    db.commit()
    return _out(db)

