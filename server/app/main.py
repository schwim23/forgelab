"""Forge Lab API. Every route needs a device token except GET /health."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime

from fastapi import Depends, FastAPI
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from . import __version__
from .auth import require_token
from .coach.client import get_coach, off_reason
from .coach.review import latest_week, write_review
from .config import get_settings, local_tz
from .db import new_session
from .models import CoachReview
from .routes import coach, health, history, outside, plans, profiles, sessions, settings

log = logging.getLogger("forgelab")
if not log.handlers:  # uvicorn configures only its own loggers; ours log plan paths at INFO
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)


def weekly_review_due(now: datetime) -> bool:
    """Sunday from COACH_WEEKLY_HOUR on, if this week has no weekly review yet."""
    s = get_settings()
    if s.coach_weekly_hour < 0 or now.weekday() != 6 or now.hour < s.coach_weekly_hour:
        return False
    with new_session() as db:
        _, end = latest_week(now.date())
        return db.scalar(select(CoachReview.id).where(
            CoachReview.kind == "weekly", CoachReview.period_end == end)) is None


def write_weekly(now: datetime) -> None:
    start, end = latest_week(now.date())
    coach_ = get_coach()
    with new_session() as db:
        r = write_review(db, "weekly", start, end, coach_, off_reason="" if coach_ else off_reason())
        log.info("weekly review %s written by %s", r.id, r.built_by)


async def weekly_loop() -> None:
    while True:
        await asyncio.sleep(600)
        try:
            now = datetime.now(local_tz())
            if await run_in_threadpool(weekly_review_due, now):
                await run_in_threadpool(write_weekly, now)
        except Exception:  # noqa: BLE001 - keep the loop alive; the next check retries
            log.exception("weekly review check failed")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    task = asyncio.create_task(weekly_loop())
    yield
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task


def create_app() -> FastAPI:
    app = FastAPI(
        title="Forge Lab",
        version=__version__,
        description="Home gym coach: session planner and workout log. Reached over the tailnet only.",
        docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan,
    )
    app.include_router(health.router)
    protected = [Depends(require_token)]
    for module in (settings, profiles, plans, sessions, outside, history, coach):
        app.include_router(module.router, dependencies=protected)
    return app


app = create_app()
