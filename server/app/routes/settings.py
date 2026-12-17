from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import Exercise, ExercisePref
from ..planner.types import ZONES
from ..schemas import PowerBlockOut, SettingsOut, SettingsUpdate
from ..services import get_settings_row, powerblock_limits

router = APIRouter(tags=["settings"])


def _out(db: Session) -> SettingsOut:
    row = get_settings_row(db)
    prefs = db.scalars(select(ExercisePref).order_by(ExercisePref.exercise_id)).all()
    equipment = sorted({e for row in db.scalars(select(Exercise.equipment).where(Exercise.active))
                        for e in row} | {"treadmill"})
    limits = powerblock_limits()
    return SettingsOut(
        pace_zones={z: row.pace_zones[z] for z in ZONES if z in row.pace_zones},
        max_hr=row.max_hr, rest_weekday=row.rest_weekday, units=row.units,
        equipment=equipment,
        powerblock=PowerBlockOut(max_lb=limits.max_lb, steps_lb=list(limits.usable)),
        favorites=[p.exercise_id for p in prefs if p.state == "favorite"],
        banned=[p.exercise_id for p in prefs if p.state == "banned"],
    )


@router.get("/settings", response_model=SettingsOut,
            summary="Pace zones, max heart rate, equipment, banned and favorite moves")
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
    if "units" in fields and body.units:
        row.units = body.units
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

