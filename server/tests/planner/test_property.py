"""500 generated plans over a fake 8-week history, each checked against every rule."""

import random
from datetime import date, timedelta

import pytest

from app.planner.builder import build_plan
from app.planner.builder import plan_moves
from app.planner.recovery import (
    LEG_HEAVY_FOCI, class_tomorrow, legs_ready, recommend, sprint_allowed,
)
from app.planner.slots import is_fresh, strength_streak
from app.planner.types import PlanOptions
from tests.helpers import OWNER, as_of, fake_history, library
from tests.planner.checks import violations

START = date(2026, 10, 26)  # a Monday; eight weeks ends Dec 20
N_PLANS = 500


@pytest.fixture(scope="module")
def world():
    lib = library(favorites=frozenset({"goblet_squat", "face_pull", "dead_bug"}),
                  banned=frozenset({"walking_lunge"}))
    return lib, fake_history(lib, START, weeks=8, seed=7)


def test_500_plans_follow_every_rule(world):
    lib, full = world
    rng = random.Random(2026)
    failures = []
    seen = {"alpha_fit_tomorrow": 0, "legs_not_ready": 0, "sprint_blocked": 0, "sprinted": 0,
            "repeat_forced": 0, "lift_held": 0, "lift_rotated": 0}
    for i in range(N_PLANS):
        on = START + timedelta(days=rng.randint(14, 8 * 7 + 3))
        hist = as_of(full, on)
        skip = frozenset(rng.sample(sorted(lib.exercises), rng.choice([0, 0, 1, 3])))
        focus = rng.choice(["upper", "lower", "full", "core", "recommended"])
        if focus == "recommended":
            focus = recommend(hist, on, OWNER).focus
        opts = PlanOptions(
            focus=focus, minutes=rng.choice([30, 45, 60]), run=rng.random() < 0.85,
            run_distance_mi=rng.choice([None, 0.25, 0.5]),
            intensity=rng.choice(["easier", "standard", "harder"]), skip=skip,
        )
        result = build_plan(opts, lib, hist, OWNER, on)
        problems = violations(result.plan, opts, lib, hist, on, OWNER.zones, result.warnings)
        again = build_plan(opts, lib, hist, OWNER, on)
        if again.plan != result.plan:
            problems.append("not repeatable with the same inputs and date")
        if problems:
            failures.append(f"plan {i} {on} {opts}: {problems}")
        plan = result.plan
        seen["alpha_fit_tomorrow"] += class_tomorrow(hist, on)
        seen["legs_not_ready"] += not legs_ready(hist, on)
        seen["sprint_blocked"] += not sprint_allowed(hist, on)
        seen["sprinted"] += any(s.zone == "sprint" for p in plan.parts for s in p.steps)
        for ex_id, part in plan_moves(plan).items():
            if part in ("warmup", "stretch"):  # these rotate by their own rule (test_edges.py)
                continue
            if part != "strength":
                seen["repeat_forced"] += not is_fresh(hist, on, ex_id)
                continue
            streak = strength_streak(hist, on, lib.get(ex_id).slot, lib)
            if streak:
                seen["lift_held" if streak[0] == ex_id else "lift_rotated"] += 1
    assert all(seen.values()), f"some rules were never exercised: {seen}"
    assert not failures, f"{len(failures)} of {N_PLANS} plans broke rules:\n" + "\n".join(failures[:15])


def test_recommendation_respects_48_hours_every_day(world):
    lib, full = world
    for k in range(8 * 7 + 3):
        on = START + timedelta(days=k)
        hist = as_of(full, on)
        rec = recommend(hist, on, OWNER)
        if not legs_ready(hist, on):
            assert rec.focus not in LEG_HEAVY_FOCI, (on, rec)


def test_history_actually_exercises_the_rules(world):
    """Guard against a vacuous property test: the fake history must contain the situations."""
    _, full = world
    kinds = {d.kind for d in full.days}
    assert {"own", "alpha_fit", "peloton"} <= kinds
    assert any("sprint" in d.zones for d in full.days)
    assert any(part == "strength" for d in full.days for part in d.moves.values())
    assert sum(1 for d in full.days if d.kind == "own") >= 20
