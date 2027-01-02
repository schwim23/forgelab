"""Each mix of goals builds its own sessions, inside the same rules; the owner's are what they were."""

import hashlib
import itertools
import json
import random
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.exercise_library import load_rows
from app.planner import GOALS, Person, PlanOptions, build_plan, recommend
from app.planner.builder import estimate_part
from app.planner.person import STYLES
from app.planner.types import DayRecord, History
from tests.helpers import OWNER, as_of, fake_history, library
from tests.planner.checks import violations

START = date(2026, 10, 26)
ON = date(2026, 12, 21)
MIXES = [frozenset(c) for n in range(len(GOALS) + 1) for c in itertools.combinations(GOALS, n)]


@pytest.fixture(scope="module")
def lib():
    return library()


def minutes_in(plan, lib):
    return {p.kind: estimate_part(p, lib) / 60 for p in plan.parts}


def sessions(lib, *goals, minutes=60, focus="upper", **kw):
    person = replace(Person(), goals=frozenset(goals))
    return build_plan(PlanOptions(focus, minutes, **kw), lib, History(), person, ON, seed=1).plan


def test_every_mix_has_a_style_that_adds_up():
    assert set(STYLES) == set(MIXES)
    for goals, style in STYLES.items():
        assert all(sum(b.values()) == minutes for minutes, b in style.budgets.items()), goals
        assert sorted(style.order) == ["core", "full", "lower", "upper"]


@pytest.mark.parametrize("goals", MIXES, ids=lambda g: "+".join(sorted(g)) or "none")
@pytest.mark.parametrize("base", [Person(), OWNER], ids=["new", "owner"])
def test_plans_for_every_mix_follow_every_rule(lib, goals, base):
    person = replace(base, goals=goals)
    full = fake_history(lib, START, weeks=5, seed=3, person=person)
    rng = random.Random(11)
    failures = []
    for i in range(60):
        on = START + timedelta(days=rng.randint(0, 5 * 7 + 3))
        hist = as_of(full, on)
        opts = PlanOptions(rng.choice(["upper", "lower", "full", "core"]), rng.choice([20, 30, 45, 60]),
                           run=rng.random() < 0.85, run_distance_mi=rng.choice([None, 0.25, 0.5]),
                           intensity=rng.choice(["easier", "standard", "harder"]),
                           cardio=rng.choice(["treadmill", "treadmill", "bike", "bodyweight"]))
        r = build_plan(opts, lib, hist, person, on)
        if problems := violations(r.plan, opts, lib, hist, on, person.zones, r.warnings):
            failures.append(f"{on} {opts}: {problems}")
    assert not failures, "\n".join(failures[:10])


def test_goals_change_the_session(lib):
    part = {g: minutes_in(sessions(lib, *g), lib) for g in MIXES}
    strength, endurance, burn = (part[frozenset({g})] for g in ("strength", "endurance", "calorie_burn"))
    everything, owners = part[frozenset(GOALS)], part[frozenset({"strength", "calorie_burn"})]
    assert strength["strength"] > owners["strength"] > everything["strength"] > endurance["strength"]
    assert "finisher" not in strength
    assert endurance["finisher"] > everything["finisher"] > owners["finisher"]
    assert burn["circuit"] > owners["circuit"]


def test_endurance_finishes_with_a_steady_run_and_calorie_burn_with_intervals(lib):
    def finisher(*goals, **kw):
        return sessions(lib, *goals, **kw).parts[-2]
    run = finisher("endurance")
    assert run.kind == "finisher" and [s.zone for s in run.steps] == ["easy"] and run.steps[0].seconds >= 900
    assert [s.zone for s in finisher("endurance", intensity="harder").steps] == ["moderate"]
    assert {s.zone for s in finisher("calorie_burn").steps} == {"hard", "walk"}


def test_goals_decide_what_comes_first_when_nothing_is_due():
    first = {g: recommend(History(), ON, replace(Person(), goals=g)).focus for g in MIXES}
    assert first[frozenset({"strength"})] == "upper" and first[frozenset({"endurance"})] == "core"
    assert first[frozenset(GOALS)] == "full"


def test_the_spoken_lines_use_your_own_numbers(lib):
    def lines(person):
        hist = History(days=(DayRecord(day=ON + timedelta(days=1), kind="alpha_fit", focus="full"),))
        r = build_plan(PlanOptions("upper", 60), lib, hist, person, ON, seed=1)
        return " | ".join([s.cue or "" for p in r.plan.parts for s in p.steps] + r.warnings)
    new, owner = lines(Person()), lines(OWNER)
    assert "Walk to warm up, three |" in new and "Incline walk at three, four percent grade" in new
    assert "Group class is tomorrow" in new
    assert "Walk to warm up, three point five" in owner and "at three point five, eight percent grade" in owner
    assert "Alpha Fit is tomorrow" in owner


# What the planner gave the owner before any of this was per person (commit c3bc4b9): 960 plans, with
# their seeds and warnings, and 60 days of recommendations. Recorded again when the short sessions' moves came in:
# the same plans, with new cues for the warm-ups and stretches. And again with the new warm-ups and cool-downs: every
# session kept its strength and circuit moves; only rests and lengths moved to make room. And again when warm-up moves got
# the time their reps take: all 960 kept their moves. The TRX moves changed only LIBRARY: without the straps, every plan is
# the same. And again when main lifts and muscle groups started taking turns (variety.py): plans and recommendations both moved.
LIBRARY = "9327c361986d5dfc"
PLANS = "6a017025b54aa4a5b9abe3b3ea08030253d8cf35adccd920abfc4f166b4d38ec"
RECOMMENDATIONS = "a5b9c968f1789fb7555625debf1e25db1c3771930827273fb40222fde895bfea"


def test_the_owners_plans_and_recommendations_are_unchanged(lib):
    if hashlib.sha256(json.dumps(load_rows(), sort_keys=True).encode()).hexdigest()[:16] != LIBRARY:
        pytest.skip("exercises.yaml has changed since these were recorded, so the plans have too")
    full = fake_history(lib, START, weeks=8, seed=7)
    plans, recs = hashlib.sha256(), hashlib.sha256()
    for k in range(14, 60, 5):
        on = START + timedelta(days=k)
        hist = as_of(full, on)
        for focus, minutes, intensity, cardio in itertools.product(
                ("upper", "lower", "full", "core"), (20, 30, 45, 60), ("easier", "standard", "harder"),
                ("treadmill", "bike")):
            r = build_plan(PlanOptions(focus, minutes, intensity=intensity, cardio=cardio), lib, hist, OWNER, on)
            plans.update(json.dumps([r.plan.model_dump(mode="json"), r.seed, r.warnings], sort_keys=True).encode())
    for k in range(60):
        on = START + timedelta(days=k)
        recs.update(json.dumps(recommend(as_of(full, on), on, OWNER).__dict__, sort_keys=True).encode())
    assert plans.hexdigest() == PLANS
    assert recs.hexdigest() == RECOMMENDATIONS
