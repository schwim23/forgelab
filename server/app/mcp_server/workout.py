"""build_workout: the app's own coach and rules (routes/coach.py), and saving one only when asked.

A workout that was built but not saved is kept in memory for a while, so what gets saved is what they saw.
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import date as Date
from threading import Lock
from typing import Literal

from fastapi import HTTPException
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..coach.client import get_coach
from ..config import today
from ..models import EquipmentProfile, PlanRow
from ..planner.types import Plan, Step
from ..profiles import HOME
from ..routes.coach import build_day
from ..schemas import DayRequest
from ..services import get_settings_row
from .reader import reader
from .writer import writer

KEEP_SECONDS = 2 * 3600
KEEP_EACH = 10
# Each of these can be a paid call to Claude, and a chat can ask many times over. After that, the rules build.
COACH_A_DAY = 20


class Move(BaseModel):
    name: str
    type: str = Field(description="lift, run, hold, rest or stretch")
    sets: int | None = None
    reps: str | None = Field(None, description="e.g. 8-12")
    weight_lb: float | None = None
    seconds: int | None = None
    distance_mi: float | None = None
    pace: str | None = Field(None, description="How hard, for a run: walk, easy, moderate, hard or sprint")
    mph: float | None = None
    cue: str | None = None


class Section(BaseModel):
    kind: str = Field(description="warmup, strength, circuit, finisher or cooldown")
    minutes: int
    rounds: int = Field(description="How many times through the moves")
    moves: list[Move]


class Built(BaseModel):
    workout_id: str = Field(description="To save this one later, for the next two hours")
    saved: bool
    date: Date
    location: str
    location_notes: str | None
    focus: str
    minutes: int
    intensity: str = Field(description="easier, standard or harder")
    sections: list[Section]
    why: str = Field(description="Why this workout today")
    built_by: Literal["ai", "rules"] = Field(description="ai: the coach picked the moves. rules: the plain rules did")
    coach_unavailable: str | None = Field(description="If the rules built it, why the coach didn't")
    warnings: list[str]
    note: str | None = None


@dataclass
class Draft:
    user_id: int
    plan: dict  # PlanRow's columns
    shown: Built
    ends: float


class Drafts:
    def __init__(self) -> None:
        self._items: dict[str, Draft] = {}
        self._lock = Lock()  # the tools run in threads

    def add(self, draft: Draft) -> None:
        with self._lock:
            now = time.monotonic()
            self._items = {k: d for k, d in self._items.items() if d.ends > now}
            theirs = [k for k, d in self._items.items() if d.user_id == draft.user_id]
            for k in theirs[:max(0, len(theirs) - KEEP_EACH + 1)]:
                del self._items[k]
            self._items[draft.shown.workout_id] = draft

    def get(self, user_id: int, workout_id: str) -> Draft | None:
        draft = self._items.get(workout_id)
        return draft if draft and draft.user_id == user_id and draft.ends > time.monotonic() else None


class Allowance:
    def __init__(self) -> None:
        self._used: dict[int, deque[float]] = defaultdict(deque)
        self._lock = Lock()

    def take(self, user_id: int) -> bool:
        with self._lock:
            used, now = self._used[user_id], time.monotonic()
            while used and used[0] < now - 24 * 3600:
                used.popleft()
            if len(used) >= COACH_A_DAY:
                return False
            used.append(now)
            return True


drafts, allowance = Drafts(), Allowance()


def _location(db: Session, asked: str | None) -> tuple[str, str, str | None]:
    """(id, name, notes) of the equipment profile they mean."""
    rows = {r.id: r for r in db.scalars(select(EquipmentProfile).order_by(EquipmentProfile.name))}
    if asked is None:
        row = rows.get(get_settings_row(db).equipment_profile) or rows.get(HOME)
    else:
        want = " ".join(asked.split()).casefold()
        row = rows.get(want) or next((r for r in rows.values() if r.name.casefold() == want), None)
        if row is None and want != HOME:
            there = ", ".join(f"{r.name} ({r.id})" for r in rows.values()) or "only home"
            raise ToolError(f"There's no equipment profile called {asked}. There are: {there}. "
                            "create_equipment_profile makes a new one.")
    return (row.id, row.name, row.notes) if row else (HOME, "Home", None)


def _usual_minutes(db: Session, on: Date) -> int:
    row = get_settings_row(db)
    return row.weekday_minutes if on.weekday() < 5 else row.weekend_minutes


def build(user_id: int, minutes: int | None, location: str | None, focus: str, energy: int | None,
          sore: list[str], notes: str, run: bool, save_it: bool) -> Built:
    on = today()
    with reader(user_id) as db:
        pid, place, place_notes = _location(db, location)
        day = DayRequest(minutes=minutes or _usual_minutes(db, on), profile=pid, focus=focus, energy=energy,
                         soreness=sore, notes=notes, run=run, date=on)
        coach, why_off = get_coach(), ""
        if coach and not allowance.take(user_id):
            coach, why_off = None, f"that's {COACH_A_DAY} from the coach in a day"
        try:
            row = build_day(db, day, coach, why_off)
        except HTTPException as exc:  # the rules can't make one out of this
            raise ToolError(str(exc.detail)) from exc
    plan = {c: getattr(row, c) for c in ("plan_date", "focus", "minutes", "options", "plan_json", "seed", "built_by",
                                         "coach")}
    shown = _shown(plan, place, place_notes)
    drafts.add(Draft(user_id, plan, shown, time.monotonic() + KEEP_SECONDS))
    return save(user_id, shown.workout_id, True) if save_it else shown


def save(user_id: int, workout_id: str, save_it: bool) -> Built:
    draft = drafts.get(user_id, workout_id)
    if draft is None:
        raise ToolError("That workout isn't here any more, so nothing was saved. Build a new one.")
    if save_it and not draft.shown.saved:
        with writer(user_id) as db:
            db.add(PlanRow(id=uuid.UUID(workout_id), **draft.plan))
            try:
                db.commit()
            except IntegrityError:  # asked twice at once: the other one saved it
                db.rollback()
        draft.shown = draft.shown.model_copy(update={
            "saved": True, "note": "Saved to their Forge Lab account. The iPhone app can't open a workout saved from "
                                   "here yet, so tell them that."})
    return draft.shown


def _shown(plan: dict, place: str, place_notes: str | None) -> Built:
    coach, built = plan["coach"] or {}, Plan.model_validate(plan["plan_json"])
    return Built(
        workout_id=str(uuid.uuid4()), saved=False, date=plan["plan_date"], location=place, location_notes=place_notes,
        focus=plan["focus"], minutes=plan["minutes"], intensity=plan["options"]["intensity"],
        sections=[Section(kind=p.kind, minutes=p.minutes, rounds=p.rounds, moves=[_move(s) for s in p.steps])
                  for p in built.parts],
        why=coach.get("reason", ""), built_by=plan["built_by"], coach_unavailable=coach.get("fallback_reason"),
        warnings=plan["options"].get("warnings", []))


def _move(s: Step) -> Move:
    reps = None if s.reps_low is None else str(s.reps_low) if s.reps_high in (None, s.reps_low) else (
        f"{s.reps_low}-{s.reps_high}")
    return Move(name=s.name, type=s.type, sets=s.sets, reps=reps, weight_lb=s.weight_lb, seconds=s.seconds,
                distance_mi=s.distance_mi, pace=s.zone, mph=s.target_mph, cue=s.cue)
