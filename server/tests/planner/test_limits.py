"""Limits: what's left out never comes back in any part, whatever else was asked, and speeds are exact."""

import random
import re
from dataclasses import replace
from datetime import date

import pytest

from app.planner import PlanError, PlanOptions, Structure, build_plan, describe
from app.planner.builder import MINUTES
from app.planner.limits import (
    IMPACT, RUNNING, SEATED, Limits, broken, careful, excluded, find_moves, read, restrict, say,
)
from app.planner.structure import main_runs
from app.planner.types import FOCI, History
from app.profiles import apply_profile
from tests.helpers import OWNER, fake_history, library

LIB, ON = library(), date(2026, 12, 19)
ROOM = apply_profile(replace(LIB, kit=None), {}, away=True)
TREADMILL = apply_profile(replace(LIB, kit=None), {"treadmill": True, "dumbbells": {"min_lb": 5, "max_lb": 50, "step_lb": 5},
                                                   "bench": "adjustable", "cable": True}, away=True)
HIST = fake_history(LIB, date(2026, 10, 24))


def make(limits=None, focus="full", minutes=45, lib=LIB, cardio="treadmill", history=History(), on=ON, intensity="standard",
         **shape):
    usual = min(MINUTES, key=lambda m: (abs(m - minutes), m))
    return build_plan(PlanOptions(focus, usual, cardio=cardio, intensity=intensity, run=shape.get("run") != "none",
                                  structure=Structure(minutes, limits=limits, **shape)), lib, history, OWNER, on)


def runs(plan):
    return [s for p in plan.parts for s in p.steps if s.type == "run"]


def ids(plan):
    """Every move in it, the swaps it offers included."""
    return {i for p in plan.parts for s in p.steps for i in (s.exercise_id, *(o.exercise_id for o in s.swap_options)) if i}


def test_every_move_that_jumps_is_known():
    for e in LIB.exercises.values():
        if re.search(r"\b(jump|hop|skip|burpee|bound|land soft)", " ".join((e.name, *e.cues)).lower()) and "burst" not in e.tags:
            assert e.id in IMPACT, e.id
    assert IMPACT | RUNNING | SEATED <= set(LIB.exercises)
    assert not SEATED & IMPACT
    for i in SEATED:
        assert not re.search(r"\bstand|staggered|on the wall|lunge", " ".join(LIB.get(i).cues).lower().replace("sit or stand", "sit")), i


@pytest.mark.parametrize("focus", FOCI)
@pytest.mark.parametrize("minutes", [10, 20, 30, 45, 60, 90])
def test_no_running_is_no_jog_anywhere(focus, minutes):
    for seed in range(8):
        r = make(Limits(no_running=True), focus, minutes, on=date(2026, 12, 1 + seed))
        assert all(s.zone == "walk" and s.target_mph <= 3.5 for s in runs(r.plan)), runs(r.plan)
        assert r.plan.parts[0].kind == "warmup" and runs(r.plan)
        assert "No running." in describe(r.plan) and all(c.startswith(f"{minutes} minutes: ") for c in r.couldnt)


def test_run_type_none_has_no_jog_in_the_warm_up_either():
    """That was the jogging that couldn't be removed."""
    for day in range(1, 20):
        r = make(focus="upper", run="none", on=date(2026, 12, day))
        assert all(s.zone == "walk" for s in runs(r.plan)) and "No running." in describe(r.plan)


def test_no_running_in_a_room_is_no_jumping_jacks():
    for lim in (Limits(no_running=True), Limits(no_impact=True)):
        for focus in FOCI:
            r = make(lim, focus, 30, lib=ROOM, cardio="bodyweight")
            assert {s.name for s in runs(r.plan)} <= {"March in place"}


def test_no_impact():
    for focus in FOCI:
        for day in range(1, 15):
            r = make(Limits(no_impact=True, no_running=True), focus, 30, lib=ROOM, cardio="bodyweight", on=date(2026, 12, day))
            assert not ids(r.plan) & IMPACT


def test_cardio_on_the_bike_is_all_on_the_bike():
    r = make(Limits(cardio="bike", no_running=True), "full", 60)
    assert runs(r.plan) and all(s.mode == "bike" for s in runs(r.plan)) and r.couldnt == []
    assert {"warmup", "circuit", "cooldown"} <= {p.kind for p in r.plan.parts for s in p.steps if s.type == "run"}
    r = make(Limits(cardio="bike"), "upper", 45, run="steady")
    [(_, ride)] = main_runs(r.plan)
    assert ride.mode == "bike" and "One steady ride on the bike" in describe(r.plan)
    # no bike there: walking, not a run, and it says so
    r = make(Limits(cardio="bike"), "full", 45, lib=TREADMILL)
    assert all(s.zone == "walk" for s in runs(r.plan)) and any("there's no bike there" in c for c in r.couldnt)
    r = make(Limits(cardio="none"), "full", 45)
    assert runs(r.plan) == [] and {r.plan.parts[0].kind, r.plan.parts[-1].kind} == {"warmup", "cooldown"}


def test_seated_and_upper_body_only():
    for focus in ("upper", "core"):
        for minutes in (10, 20, 30, 45, 60):
            r = make(Limits(seated=True), focus, minutes)
            assert ids(r.plan) <= SEATED and all(s.mode == "bike" for s in runs(r.plan))
            r = make(Limits(seated=True), focus, minutes, lib=TREADMILL)
            assert ids(r.plan) <= SEATED and runs(r.plan) == []
            r = make(Limits(upper=True), focus, minutes)
            assert runs(r.plan) == [] and not ids(r.plan) & {"bodyweight_squat", "goblet_squat", "quad_stretch", "inchworm"}
    assert Limits(seated=True).foci == Limits(upper=True).foci == ("upper", "core")


def test_exact_speeds():
    r = make(focus="upper", minutes=50, run="steady", run_mi=2, run_mph=5.3, walk_mph=2.7, circuit=False)
    [(_, run)] = main_runs(r.plan)
    assert (run.target_mph, run.distance_mi, run.seconds) == (5.3, 2, round(2 / 5.3 * 3600)) and r.couldnt == []
    assert {s.target_mph for s in runs(r.plan) if s.zone == "walk"} == {2.7}
    assert "at 5.3 mph" in describe(r.plan)
    r = make(focus="full", minutes=60, run="intervals", run_mph=8.1, walk_mph=3.6)
    inside = [s for p in r.plan.parts if p.kind == "run" for s in p.steps]
    assert [s.target_mph for s in inside] == [8.1, 3.6]
    slow = make(focus="full", minutes=60, run="steady", run_mph=3.8)  # the warm-up jog is never faster
    assert all(s.target_mph <= 3.8 for s in runs(slow.plan) if s.zone != "walk")
    fast = make(focus="full", minutes=60, run="steady", run_mph=9)
    assert all(s.target_mph < 9 for s in fast.plan.parts[0].steps if s.type == "run")
    r = make(focus="full", minutes=45, lib=ROOM, cardio="bodyweight", walk_mph=3)
    assert r.couldnt == ["Walking at 3 mph: there's no walk on a treadmill in this one."]


def test_a_walk_of_a_distance_at_a_speed():
    r = make(Limits(no_running=True), "upper", 50, run="walk", run_mi=1, walk_mph=2.5, circuit=False)
    [walk] = [s for p in r.plan.parts if p.kind == "run" for s in p.steps]
    assert (walk.name, walk.distance_mi, walk.target_mph, walk.seconds) == ("Walk 1 mi", 1, 2.5, 1440) and r.couldnt == []
    assert walk.cue.startswith("Walk: ") and "One walk: 1 mile at 2.5 mph, about 24 minutes." in describe(r.plan)
    r = make(None, "upper", 45, run="walk", lib=ROOM, cardio="bodyweight")
    assert r.couldnt and r.couldnt[0].startswith("A walk: there's no treadmill")


def test_a_run_against_the_limits_is_left_out_and_said():
    r = make(Limits(no_running=True), "upper", 45, run="steady", run_mi=2)
    assert main_runs(r.plan) == [] and any(c.startswith("A steady run of 2 miles: ") for c in r.couldnt)


def test_a_lift_they_named_that_goes_against_them():
    r = make(Limits(seated=True), "upper", 45, lifts=("goblet squat", "seated cable row"))
    assert "goblet_squat" not in ids(r.plan) and any(c.startswith("goblet squat: it goes against") for c in r.couldnt)
    assert "seated_cable_row" in {s.exercise_id for p in r.plan.parts for s in p.steps}


def test_names_and_kinds_to_avoid():
    lunges = set(find_moves("lunges", LIB))
    assert {"reverse_lunge", "walking_lunge", "lateral_lunge", "smith_lunge", "alternating_lunge", "crossover_lunge"} <= lunges
    assert find_moves("goblet squats", LIB) == ("goblet_squat", "heel_elevated_goblet_squat", "light_goblet_squat")
    assert {"smith_overhead_press", "arnold_press", "overhead_carry"} <= set(find_moves("anything overhead", LIB))
    assert {"half_kneeling_single_arm_press", "cable_crunch", "cat_cow", "childs_pose"} <= set(find_moves("kneeling", LIB))
    assert {"plank", "side_plank"} <= set(find_moves("planks", LIB)) and find_moves("the barre", LIB) == ()


@pytest.mark.parametrize("text, want", [
    ("Remove the jogging please", Limits(no_running=True)),
    ("no running, jumping or hopping", Limits(no_running=True, no_impact=True)),
    ("can’t run or jump", Limits(no_running=True, no_impact=True)),
    ("low impact only", Limits(no_impact=True)),
    ("upper body only", Limits(upper=True)),
    ("no legs", Limits(upper=True)),
    ("only seated exercises", Limits(seated=True)),
    ("can't put weight on that leg", Limits(seated=True)),
    ("no running, cardio on the bike", Limits(no_running=True, cardio="bike")),
    ("no cardio", Limits(cardio="none")),
    ("no treadmill, use the bike instead", Limits(cardio="bike")),
    ("please no jogging in the warm up", Limits(no_running=True)),
    ("don't do any burpees", Limits(avoid=("burpee",))),
    ("I can't do goblet squats because of my back",
     Limits(avoid=("goblet_squat", "heel_elevated_goblet_squat", "light_goblet_squat"))),
])
def test_plain_words(text, want):
    assert read(text, LIB) == (want, True)


def test_words_it_cannot_read_are_not_claimed():
    for text in ("my wrist is acting up when it bends back", "no zercher anything", "nothing that hurts my wrist"):
        assert read(text, LIB) == (Limits(), False), text
    lim, clear = read("no jogging, lunges, or zerchers", LIB)
    assert lim.no_running and "reverse_lunge" in lim.avoid and not clear
    assert read("I don't want to run late, slept badly", LIB)[0] == Limits()
    assert read("love running, feeling great", LIB)[0] == Limits()
    for text in ("I sprained my knee", "recovering from ankle surgery", "a stress fracture in the shin", "knee pain"):
        assert careful(text) == Limits(no_running=True, no_impact=True), text
    assert careful("sore chest, bad night") == Limits()


def test_any_mix_of_limits_holds_in_every_part():
    """The one that matters: whatever the shape, nothing that's left out is anywhere in the plan or its swaps."""
    rng, built = random.Random(9), 0
    for n in range(700):
        flag = lambda: rng.random() < 0.3  # noqa: E731
        lim = Limits(flag(), flag(), flag(), flag(), rng.choice([None, None, "bike", "none"]),
                     find_moves(rng.choice(["", "lunges", "planks", "overhead", "kneeling", "squats", "press"]), LIB))
        lib, cardio = rng.choice([(LIB, "treadmill"), (TREADMILL, "treadmill"), (ROOM, "bodyweight")])
        run = rng.choice([None, None, "steady", "intervals", "circuit", "walk", "none"])
        shape = {"run": run, "circuit": rng.choice([None, None, True, False]), "finisher": rng.choice([None, True, False]),
                 "strength": rng.choice([None, None, True, False]), "incline": rng.choice([None, True, False]),
                 "run_mph": rng.choice([None, 5.5]), "lifts": rng.choice([(), ("goblet squat", "plank")])}
        focus, minutes = rng.choice(lim.foci), rng.choice([5, 10, 20, 30, 45, 60, 90])
        at = (n, lim, focus, minutes, cardio, shape)
        try:
            r = make(lim, focus, minutes, lib=lib, cardio=cardio, history=rng.choice([History(), HIST]), **shape)
        except PlanError as exc:
            assert "leaves out everything" in str(exc), at
            continue
        built += 1
        assert not ids(r.plan) & excluded(lib, lim), at
        assert broken(r.plan, lib, lim) == [], at
        for s in runs(r.plan):
            assert not lim.no_running or s.mode == "bike" or s.zone == "walk", (at, s)
            assert not (lim.no_impact and s.mode == "bodyweight") or s.name == "March in place", (at, s)
            assert not lim.seated or s.mode == "bike", (at, s)
            assert lim.cardio != "none", at
        assert all(p.steps for p in r.plan.parts) and describe(r.plan), at
        if run in ("steady", "intervals", "circuit") and not any(s.zone != "walk" for _, s in main_runs(r.plan)):
            assert r.couldnt, at
    assert built > 500


def test_the_check_on_the_finished_plan_catches_a_slip():
    plan = make(focus="full", minutes=60).plan
    assert broken(plan, LIB, Limits(no_running=True)) and broken(plan, LIB, Limits(seated=True))
    assert broken(plan, LIB, Limits(avoid=(next(iter(ids(plan))),)))
    assert broken(plan, LIB, Limits()) == []


def test_limits_are_said():
    said = say(Limits(no_running=True, cardio="bike", avoid=("plank",)), LIB)
    assert said == ["No running or jogging, warm-up and cool-down included", "Cardio only on the bike", "Left out: Plank"]
    assert restrict(LIB, Limits()) is LIB
