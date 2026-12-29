"""Workouts from every app that saves to Apple Health, with Forge Lab's own."""

from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from pydantic import AwareDatetime
from sqlalchemy.orm import Session

from .. import activities
from ..db import get_db
from ..schemas import ActivitiesIn, ActivitiesOut, ActivitiesSaved

router = APIRouter(prefix="/activities", tags=["activities"])


@router.post("", response_model=ActivitiesSaved,
             summary="Save workouts from Apple Health (sending one again replaces it), and take out deleted ones")
def add_activities(body: ActivitiesIn, db: Session = Depends(get_db)) -> ActivitiesSaved:
    return ActivitiesSaved(**activities.save(db, body.added, body.deleted))


@router.get("", response_model=ActivitiesOut, summary="Workouts from every app, and Forge Lab's own, newest first")
def list_activities(before: AwareDatetime | None = Query(None, description="Only those that started before this"),
                    limit: int = Query(50, ge=1, le=200), db: Session = Depends(get_db)) -> ActivitiesOut:
    found = activities.listing(db, before=before, limit=limit + 1)
    return ActivitiesOut(activities=found[:limit], more=len(found) > limit)
