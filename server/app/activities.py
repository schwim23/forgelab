"""Workouts from every app that saves to Apple Health, listed with Forge Lab's own sessions, each once.

A Forge Lab session is saved to Apple Health too, by the Watch or the phone. That copy comes back marked `own`, and is
matched to its session by when it was. Two other apps that recorded the same run are two activities: nothing says for
sure that they're one.
"""

from __future__ import annotations

import re
from bisect import bisect_left
from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from uuid import UUID

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from .config import local_date
from .db import current_user_id
from .models import Activity, HrSummary, PlanRow, RunSegment, SessionRow
from .schemas import ActivityIn, ActivityOut

LONGEST = timedelta(days=7)  # a bad clock, not a workout
OURS = "functional_strength_training"  # what the Watch and the phone save a session as


def _between(value: float | None, low: float, high: float) -> float | None:
    """A bad reading is dropped, not an error, so one can't hold up the rest of someone's history."""
    return value if value is not None and low <= value <= high else None


def _row(a: ActivityIn, user_id: int) -> dict:
    length = (a.ended_at - a.started_at).total_seconds()
    avg, top = _between(a.avg_hr, 25, 250), _between(a.max_hr, 25, 250)
    return {
        "user_id": user_id, "health_id": a.id, "own": a.own,
        "type": re.sub("[^a-z0-9]+", "_", a.type.lower()).strip("_")[:40] or "other",
        "source": " ".join(a.source.replace("\x00", "").split())[:80] or "Apple Health",
        "started_at": a.started_at, "ended_at": a.ended_at,
        "seconds": round(a.seconds if 0 < a.seconds <= length else length),
        "distance_mi": _between(a.distance_mi, 0.001, 1000), "kcal": _between(a.kcal, 0.1, 50_000),
        "avg_hr": round(avg) if avg else None, "max_hr": round(top) if top else None}


def save(db: Session, added: Iterable[ActivityIn], deleted: Iterable[UUID]) -> dict[str, int]:
    """Adds or replaces what's in Apple Health, and takes out what no longer is. Sending the same again changes nothing."""
    uid = current_user_id(db)
    latest = datetime.now(timezone.utc) + timedelta(days=1)
    rows, skipped = {}, 0
    for a in added:
        if not timedelta(0) < a.ended_at - a.started_at <= LONGEST or a.ended_at > latest:
            skipped += 1
        else:
            rows[a.id] = _row(a, uid)
    removed = 0
    if gone := set(deleted) - set(rows):
        removed = db.execute(delete(Activity).where(Activity.health_id.in_(gone))
                             .execution_options(synchronize_session=False)).rowcount
    if rows:
        # Health on a new phone can give the same workout a new id.
        same = [(r["source"], r["type"], r["started_at"]) for r in rows.values()]
        db.execute(delete(Activity).where(tuple_(Activity.source, Activity.type, Activity.started_at).in_(same),
                                          Activity.health_id.not_in(rows)).execution_options(synchronize_session=False))
        new = insert(Activity).values(list(rows.values()))
        db.execute(new.on_conflict_do_update(
            index_elements=["user_id", "health_id"],
            set_={c: new.excluded[c] for c in next(iter(rows.values())) if c not in ("user_id", "health_id")}))
    db.commit()
    return {"saved": len(rows), "removed": removed, "skipped": skipped}


def _copies(sessions: list[SessionRow], own: Iterable[Activity]) -> tuple[dict[UUID, Activity], list[Activity]]:
    """Each session's copy in Apple Health (the longest, if both the Watch and the phone saved one), and the copies of
    no session here: one deleted in the app, say."""
    copies: dict[UUID, Activity] = {}
    loose = []
    starts = [s.started_at for s in sessions]
    for a in own:
        best, most = None, timedelta(0)
        for s in sessions[bisect_left(starts, a.started_at - LONGEST):bisect_left(starts, a.ended_at)]:
            both = min(a.ended_at, s.ended_at) - max(a.started_at, s.started_at)
            if both > most:
                best, most = s, both
        if best is None:
            loose.append(a)
        elif best.id not in copies or copies[best.id].seconds < a.seconds:
            copies[best.id] = a
    return copies, loose


def listing(db: Session, *, since: datetime | None = None, before: datetime | None = None, type: str | None = None,
            limit: int | None = None) -> list[ActivityOut]:
    """Activities that started in [since, before), newest first."""
    def wanted(column):
        return ([column >= since] if since else []) + ([column < before] if before else [])

    others = (select(Activity).where(Activity.own.is_(False), *wanted(Activity.started_at))
              .order_by(Activity.started_at.desc(), Activity.id.desc()))
    if type:
        others = others.where(Activity.type == type)
    if limit:
        others = others.limit(limit)
    sessions = list(db.scalars(select(SessionRow).where(SessionRow.status == "finished", SessionRow.ended_at.is_not(None))
                               .order_by(SessionRow.started_at, SessionRow.id)))
    copies, loose = _copies(sessions, db.scalars(select(Activity).where(Activity.own)))

    def inside(start: datetime) -> bool:
        return (since is None or start >= since) and (before is None or start < before)

    found: list[tuple[datetime, SessionRow | Activity]] = [(a.started_at, a) for a in db.scalars(others)]
    found += [(a.started_at, a) for a in loose if inside(a.started_at) and type in (None, a.type)]
    found += [(s.started_at, s) for s in sessions if inside(s.started_at) and type in (None, OURS)]
    found.sort(key=lambda f: (f[0], str(f[1].id)), reverse=True)
    found = found[:limit]

    ids = [x.id for _, x in found if isinstance(x, SessionRow)]
    miles, hrs, focus = {}, {}, {}
    if ids:
        miles = dict(db.execute(select(RunSegment.session_id, func.sum(RunSegment.distance_mi))
                                .where(RunSegment.session_id.in_(ids)).group_by(RunSegment.session_id)).all())
        hrs = {h.session_id: h for h in db.scalars(select(HrSummary).where(HrSummary.session_id.in_(ids)))}
        focus = dict(db.execute(select(SessionRow.id, PlanRow.focus).join(PlanRow, SessionRow.plan_id == PlanRow.id)
                                .where(SessionRow.id.in_(ids))).all())
    return [_session(x, copies.get(x.id), hrs.get(x.id), miles.get(x.id), focus.get(x.id)) if isinstance(x, SessionRow)
            else _activity(x) for _, x in found]


def _activity(a: Activity) -> ActivityOut:
    return ActivityOut(
        id=a.health_id, type=a.type, source=a.source, date=local_date(a.started_at), started_at=a.started_at,
        ended_at=a.ended_at, minutes=round(a.seconds / 60), distance_mi=a.distance_mi and round(a.distance_mi, 2),
        kcal=a.kcal and round(a.kcal), avg_hr=a.avg_hr, max_hr=a.max_hr, session_id=None, focus=None)


def _session(s: SessionRow, copy: Activity | None, hr: HrSummary | None, miles: float | None, focus: str | None) -> ActivityOut:
    """What the session kept, and what only its copy in Apple Health knows."""
    def first(name: str, theirs: str | None = None):
        return (hr and getattr(hr, name)) or (copy and getattr(copy, theirs or name)) or None

    kcal = first("kcal_active", "kcal")
    return ActivityOut(
        id=s.id, type=OURS, source="Forge Lab", date=local_date(s.started_at), started_at=s.started_at, ended_at=s.ended_at,
        minutes=round((s.ended_at - s.started_at).total_seconds() / 60), distance_mi=round(miles, 2) if miles else None,
        kcal=kcal and round(kcal), avg_hr=first("avg_hr"), max_hr=first("max_hr"), session_id=s.id, focus=focus)
