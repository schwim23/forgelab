"""Shared test helpers: the real exercise library and a realistic fake history."""

from __future__ import annotations

import importlib.util
import json
import random
from datetime import date, timedelta

from pathlib import Path

from app.exercise_library import load_rows, to_exercise
from app.planner.builder import build_plan, plan_moves
from app.planner.edges import opener_of
from app.planner.recovery import recommend
from app.planner.person import Person
from app.profiles import apply_profile
from app.planner.types import DayRecord, History, Library, PaceZones, PlanOptions, SetRecord


def migration_0008():
    """The migration that moved the owner's numbers out of the code: the one place they're written."""
    return _migration("0008_personal_settings")


def migration_0009():
    """The same for the home gym."""
    return _migration("0009_home_gym")


def _migration(name: str):
    path = Path(__file__).parents[1] / "migrations" / "versions" / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"m{name}", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def owner_person() -> Person:
    """The owner as the planner sees them after the migration."""
    m = migration_0008()
    o = m.OWNER
    return Person(zones=PaceZones.from_dict(m.PACE_ZONES), goals=frozenset(json.loads(o["goals"])),
                  incline_pct=o["incline_pct"], rest_weekday=m.REST_WEEKDAY, weekday_minutes=o["weekday_minutes"],
                  weekend_minutes=o["weekend_minutes"], program=json.loads(o["program"]),
                  class_names={"alpha_fit": o["full_body_class"], "peloton": o["cardio_class"]})


OWNER = owner_person()


def library(**kw) -> Library:
    """The catalog as the owner's home gym sees it."""
    return apply_profile(Library({r["id"]: to_exercise(r) for r in load_rows()}, **kw), migration_0009().HOME, away=False)


def as_of(full: History, on: date) -> History:
    """What the server would know on `on`: past days, booked outside classes, past sets."""
    days = tuple(d for d in full.days
                 if d.day <= on or (d.kind != "own" and d.day <= on + timedelta(days=7)))
    sets = {k: tuple(r for r in v if r[0] <= on) for k, v in full.sets.items()}
    return History(days=days, sets={k: v for k, v in sets.items() if v})


def fake_history(lib: Library, start: date, weeks: int = 8, seed: int = 1, person: Person = OWNER) -> History:
    """Eight weeks lived through the planner itself: 3 to 5 sessions a week, Alpha Fit most
    Fridays, the odd Peloton class, sets logged around each plan's targets."""
    rng = random.Random(seed)
    days: list[DayRecord] = []
    sets: dict[str, list] = {}
    for i in range(weeks * 7):
        on = start + timedelta(days=i)
        hist = History(days=tuple(days), sets={k: tuple(v) for k, v in sets.items()})
        if on.weekday() == 4 and rng.random() < 0.85:
            days.append(DayRecord(day=on, kind="alpha_fit", focus="full"))
            continue
        if rng.random() < 0.08:
            days.append(DayRecord(day=on, kind="peloton"))
            continue
        if on.weekday() == 6 or rng.random() < 0.35:
            continue
        rec = recommend(hist, on, person)
        focus = rec.focus if rng.random() < 0.7 else rng.choice(["upper", "lower", "full", "core"])
        opts = PlanOptions(
            focus=focus, minutes=rng.choice([30, 45, 60]), run=rng.random() < 0.85,
            run_distance_mi=rng.choice([None, 0.25, 0.5]),
            intensity=rng.choice(["easier", "standard", "standard", "harder"]),
        )
        if on.weekday() == 5 and rng.random() < 0.6:
            # the sample week's Saturday: full body, 60 minutes, pushed hard (sprints when allowed)
            opts = PlanOptions(focus="full", minutes=60, intensity="harder")
        plan = build_plan(opts, lib, hist, person, on).plan
        zones_used = {s.zone for p in plan.parts if p.kind in ("circuit", "finisher")
                      for s in p.steps if s.type == "run" and s.zone}
        days.append(DayRecord(day=on, kind="own", focus=focus, moves=plan_moves(plan),
                              zones=frozenset(zones_used), opener=opener_of(plan)))
        for part in plan.parts:
            for step in part.steps:
                ex = lib.get(step.exercise_id)
                if step.type != "lift" or not ex or part.kind not in ("strength", "circuit"):
                    continue
                weight = step.weight_lb
                if ex.weighted and weight is None:
                    weight = float(rng.choice([20, 25, 30, 40, 50, 60, 80, 100]))
                n = (step.sets or 1) * (part.rounds if part.kind == "circuit" else 1)
                done = tuple(
                    SetRecord(reps=rng.randint(ex.rep_low - 1, ex.rep_high),
                              weight_lb=weight if ex.weighted else None,
                              rir=rng.choice([None, 1, 2, 3]))
                    for _ in range(n))
                sets.setdefault(ex.id, []).append((on, done))
    # A couple of Alpha Fit classes booked ahead, as the phone would log them.
    end = start + timedelta(days=weeks * 7)
    for k in range(7):
        d = end + timedelta(days=k)
        if d.weekday() == 4:
            days.append(DayRecord(day=d, kind="alpha_fit", focus="full"))
    return History(days=tuple(sorted(days, key=lambda d: d.day)),
                   sets={k: tuple(v) for k, v in sets.items()})
