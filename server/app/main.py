"""Forge Lab API. Every route needs a signed-in person except GET /health and signing in."""

import asyncio
import logging
from contextlib import asynccontextmanager, suppress
from datetime import datetime

from fastapi import Depends, FastAPI
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from . import __version__
from .auth import require_user
from .coach.client import get_coach, off_reason
from .coach.review import latest_week, write_review
from .config import get_settings, local_tz
from .db import new_session
from .models import CoachReview, SessionRow, User
from .routes import account, activities, auth, coach, health, heart, history, household, outside, photos, plans, profiles, sessions, settings

log = logging.getLogger("forgelab")
if not log.handlers:  # uvicorn configures only its own loggers; ours log plan paths at INFO
    _h = logging.StreamHandler()
    _h.setFormatter(logging.Formatter("%(levelname)s %(name)s: %(message)s"))
    log.addHandler(_h)
    log.setLevel(logging.INFO)


def weekly_review_due(now: datetime) -> list[int]:
    """Sunday from COACH_WEEKLY_HOUR on: who has no weekly review for this week yet. Members who
    have never done a session are left out until they have."""
    s = get_settings()
    if s.coach_weekly_hour < 0 or now.weekday() != 6 or now.hour < s.coach_weekly_hour:
        return []
    _, end = latest_week(now.date())
    with new_session() as db:
        users = db.scalars(select(User).where(User.disabled_at.is_(None)).order_by(User.id)).all()
    due = []
    for user in users:
        with new_session(user.id) as db:
            if not user.is_owner and db.scalar(select(SessionRow.id).limit(1)) is None:
                continue
            if db.scalar(select(CoachReview.id).where(
                    CoachReview.kind == "weekly", CoachReview.period_end == end).limit(1)) is None:
                due.append(user.id)
    return due


def write_weekly(now: datetime) -> None:
    """A weekly review for each person due one, from their own data. One failing leaves the others be."""
    start, end = latest_week(now.date())
    coach_ = get_coach()
    for user_id in weekly_review_due(now):
        try:
            with new_session(user_id) as db:
                r = write_review(db, "weekly", start, end, coach_, off_reason="" if coach_ else off_reason())
                log.info("weekly review %s written by %s", r.id, r.built_by)
        except Exception:  # noqa: BLE001 - the next check retries
            log.exception("weekly review failed for user %s", user_id)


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
    if get_settings().auth_dev_login:
        log.warning("AUTH_DEV_LOGIN is on: test logins work without any proof. Turn it off on a real server.")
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
    app.include_router(auth.router)
    protected = [Depends(require_user)]
    for module in (account, household, settings, profiles, plans, sessions, outside, history, heart, activities, coach, photos):
        app.include_router(module.router, dependencies=protected)
    return app


app = create_app()
