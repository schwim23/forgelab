"""build_workout: the app's own coach and rules (routes/coach.py), and saving one only when asked.

A workout that was built but not saved is kept in memory for a while, so what gets saved is what they saw.
"""

from __future__ import annotations

import re
import time
import uuid
from collections import defaultdict, deque
from dataclasses import dataclass, fields, replace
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
from ..planner import Structure, describe
from ..planner.builder import MINUTES
from ..planner.types import Plan, Step
from ..profiles import HOME
from ..routes.coach import build_day
from ..schemas import DayRequest
from ..services import SAVED_DAYS, SAVED_FROM, get_settings_row
from .auth import client_name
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
    incline_pct: int | None = Field(None, description="Treadmill grade")
    cue: str | None = None


class Section(BaseModel):
    kind: str = Field(description="warmup, strength, circuit, run, finisher or cooldown")
    minutes: int
    rounds: int = Field(description="How many times through the moves")
    moves: list[Move]


FOCUS_NAMES = {"upper": "Upper body", "lower": "Lower body", "full": "Full body", "core": "Core and running"}


class Built(BaseModel):
    workout_id: str = Field(description="To save this one later, for the next two hours")
    saved: bool
    name: str = Field(description="What it's called in the app")
    date: Date
    location: str
    location_notes: str | None
    focus: str
    minutes: int
    intensity: str = Field(description="easier, standard or harder")
    sections: list[Section]
    description: str = Field(description="What's in it, read off the plan itself. Describe it this way, not as it was asked for")
    couldnt_do: list[str] = Field(description="What they asked for that isn't in it, and why. Always tell them")
    built_by: Literal["ai", "rules"] = Field(description="ai: the coach picked the moves. rules: the plain rules did")
    coach_unavailable: str | None = Field(description="If the rules built it, why the coach didn't")
    warnings: list[str]
    note: str | None = None


@dataclass(frozen=True)
class Ask:
    """What build_workout was asked. None: not said."""

    minutes: int | None = None
    location: str | None = None
    focus: str | None = None
    energy: int | None = None
    sore: list[str] | None = None
    notes: str | None = None
    name: str | None = None
    run_type: str | None = None
    run_miles: float | None = None
    strength: bool | None = None
    circuit: bool | None = None
    finisher: bool | None = None
    incline_walk: bool | None = None
    strength_areas: list[str] | None = None
    lifts: list[str] | None = None

    def changed(self, new: Ask) -> Ask:
        """This one, with what's said in `new` in its place."""
        said = {f.name: v for f in fields(new) if (v := getattr(new, f.name)) is not None}
        if said.get("run_type") and "run_miles" not in said:
            said["run_miles"] = None  # those miles were for the other run
        if said.get("run_miles") and "run_type" not in said and self.run_type == "none":
            said["run_type"] = None  # now they do want one
        return replace(self, **said)

    @property
    def shaped(self) -> bool:
        return any(getattr(self, f) not in (None, []) for f in (
            "run_type", "run_miles", "strength", "circuit", "finisher", "incline_walk", "strength_areas", "lifts"))


@dataclass
class Draft:
    user_id: int
    plan: dict  # PlanRow's columns
    shown: Built
    ends: float
    ask: Ask | None = None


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


# Structure in the notes reaches the coach, but only the fields shape the plan.
SHAPE_WORDS = re.compile(r"\b(steady|intervals?|circuits?|finishers?|incline|treadmill|\d+(\.\d+)?[ -]?(mi|miles?))\b", re.I)


def build(user_id: int, ask: Ask, save_it: bool) -> Built:
    on = today()
    with reader(user_id) as db:
        pid, place, place_notes = _location(db, ask.location)
        minutes = ask.minutes or _usual_minutes(db, on)
        usual = min(MINUTES, key=lambda m: (abs(m - minutes), m))
        structure = None
        if ask.shaped or minutes != usual:
            structure = Structure(
                minutes, ask.run_type, ask.run_miles, ask.strength, ask.circuit, ask.finisher, ask.incline_walk,
                tuple(ask.strength_areas or ()), tuple(" ".join(x.split()) for x in ask.lifts or () if x.strip()))
        day = DayRequest(minutes=usual, profile=pid, focus=ask.focus or "any", energy=ask.energy,
                         soreness=ask.sore or [], notes=ask.notes or "", run=ask.run_type != "none", date=on)
        coach, why_off = get_coach(), ""
        if coach and not allowance.take(user_id):
            coach, why_off = None, f"that's {COACH_A_DAY} from the coach in a day"
        try:
            row = build_day(db, day, coach, why_off, structure)
        except HTTPException as exc:  # the rules can't make one out of this
            raise ToolError(str(exc.detail)) from exc
    plan = {c: getattr(row, c) for c in ("plan_date", "focus", "minutes", "options", "plan_json", "seed", "built_by",
                                         "coach")}
    # How the app knows it from a plan of its own (services.saved_plans), and what it calls it. save() adds who saved it.
    named = FOCUS_NAMES[row.focus] + ("" if pid == HOME else f" at {place}")
    plan["options"] = {**plan["options"], "saved_from": SAVED_FROM, "name": " ".join((ask.name or "").split()) or named}
    # The coach wrote its reason before the plan was built, so it can promise what isn't there. Say what is, here and in
    # the app.
    plan["coach"] = {**(plan["coach"] or {}), "reason": describe(Plan.model_validate(plan["plan_json"]))}
    shown = _shown(plan, place, place_notes)
    if not ask.shaped and SHAPE_WORDS.search(ask.notes or ""):
        shown.couldnt_do.append("The notes don't change the run or the blocks. If they asked for a kind of run, a distance, "
                                "or to have or leave out a block, build it again with run_type, run_miles, circuit, "
                                "finisher and the other fields.")
    drafts.add(Draft(user_id, plan, shown, time.monotonic() + KEEP_SECONDS, ask))
    return save(user_id, shown.workout_id, "", True) if save_it else shown


def rebuild(user_id: int, workout_id: str, changes: Ask, save_it: bool) -> Built:
    """A new one: the earlier request, with changes."""
    draft = drafts.get(user_id, workout_id)
    if draft is None or draft.ask is None:
        raise ToolError("That workout isn't here any more. Build a new one with everything they want in it.")
    was = draft.ask if draft.ask.focus not in (None, "any") else replace(draft.ask, focus=draft.shown.focus)
    out = build(user_id, was.changed(changes), save_it)
    if draft.shown.saved:
        out = out.model_copy(update={"note": " ".join(filter(None, [
            out.note, "The earlier one is still saved, so it stays on Today too."]))})
    return out


def save(user_id: int, workout_id: str, name: str, save_it: bool) -> Built:
    draft = drafts.get(user_id, workout_id)
    if draft is None:
        raise ToolError("That workout isn't here any more, so nothing was saved. Build a new one.")
    if save_it and not draft.shown.saved:
        if name := " ".join(name.split()):
            draft.plan["options"] = {**draft.plan["options"], "name": name}
            draft.shown = draft.shown.model_copy(update={"name": name})
        draft.plan["options"] = {**draft.plan["options"], "saved_by": client_name()}
        with writer(user_id) as db:
            db.add(PlanRow(id=uuid.UUID(workout_id), **draft.plan))
            try:
                db.commit()
            except IntegrityError:  # asked twice at once: the other one saved it
                db.rollback()
        draft.shown = draft.shown.model_copy(update={
            "saved": True, "note": "Saved. It's on Today in their iPhone app, ready to start, for the next "
                                   f"{SAVED_DAYS} days."})
    return draft.shown


def _shown(plan: dict, place: str, place_notes: str | None) -> Built:
    coach, built = plan["coach"] or {}, Plan.model_validate(plan["plan_json"])
    return Built(
        workout_id=str(uuid.uuid4()), saved=False, name=plan["options"]["name"], date=plan["plan_date"],
        location=place, location_notes=place_notes,
        focus=plan["focus"], minutes=plan["minutes"], intensity=plan["options"]["intensity"],
        sections=[Section(kind=p.kind, minutes=p.minutes, rounds=p.rounds, moves=[_move(s) for s in p.steps])
                  for p in built.parts],
        description=coach.get("reason", ""), couldnt_do=list(plan["options"].get("couldnt", [])),
        built_by=plan["built_by"], coach_unavailable=coach.get("fallback_reason"),
        warnings=[w for w in plan["options"].get("warnings", []) if not w.startswith("Not as asked.")])


def _move(s: Step) -> Move:
    reps = None if s.reps_low is None else str(s.reps_low) if s.reps_high in (None, s.reps_low) else (
        f"{s.reps_low}-{s.reps_high}")
    return Move(name=s.name, type=s.type, sets=s.sets, reps=reps, weight_lb=s.weight_lb, seconds=s.seconds,
                distance_mi=s.distance_mi, pace=s.zone, mph=s.target_mph, incline_pct=s.incline_pct, cue=s.cue)
