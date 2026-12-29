"""Daily numbers from Apple Health: readiness and heart trends from three of them, and all of them to look at."""

from __future__ import annotations

from datetime import date as Date
from datetime import timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from ..config import today
from ..db import get_db
from ..heart import METRICS, daily, load_readiness, save_days, trends
from ..planner.readiness import Readiness
from ..schemas import DailyMetric, DailyStats, HeartDaysIn, HeartDaysOut, HeartTrends, ReadinessNumber, ReadinessOut

router = APIRouter(prefix="/heart", tags=["heart"])


def readiness_out(r: Readiness) -> ReadinessOut:
    def number(c) -> ReadinessNumber | None:
        return c and ReadinessNumber(recent=round(c.recent, 1), normal=round(c.normal, 1), off=c.off)
    return ReadinessOut(band=r.band, reason=r.reason, hrv=number(r.hrv), resting_hr=number(r.resting_hr))


@router.post("/days", response_model=HeartDaysOut, summary="Save days of numbers from Apple Health (sending a day again replaces it)")
def add_heart_days(body: HeartDaysIn, db: Session = Depends(get_db)) -> HeartDaysOut:
    return HeartDaysOut(**save_days(db, [(d.metric, d.date, d.value) for d in body.days]))


@router.get("/readiness", response_model=ReadinessOut, summary="How recovered you are, and why")
def get_readiness(on: Date | None = Query(None, alias="date"), db: Session = Depends(get_db)) -> ReadinessOut:
    return readiness_out(load_readiness(db, on))


@router.get("/trends", response_model=HeartTrends,
            summary="Resting heart rate, HRV and VO2 max over time")
def get_heart_trends(days: int | None = Query(None, ge=7, le=20000, description=(
        "How far back; all of it by default. Up to 92 days a point is a day, beyond that a week")),
        db: Session = Depends(get_db)) -> HeartTrends:
    return HeartTrends(**trends(db, days))


@router.get("/daily", response_model=DailyStats, summary="Every daily number from Apple Health over time")
def get_daily_stats(days: int | None = Query(None, ge=1, le=20000, description=(
        "How far back; all of it by default. Up to 92 days a point is a day, beyond that a week")),
        metric: list[DailyMetric] | None = Query(None, description="Only these; all of them by default"),
        db: Session = Depends(get_db)) -> DailyStats:
    to = today()
    return DailyStats(**daily(db, to - timedelta(days=days - 1) if days else None, to, metric or METRICS))
