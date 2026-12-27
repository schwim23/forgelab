"""Sessions shaped on request: what was asked for is there, what couldn't be is said, and the description is the plan's."""

import random
from datetime import date, timedelta

import pytest

from app.planner import PlanError, PlanOptions, Structure, build_plan, describe, estimate_plan
from app.planner.builder import MINUTES, PART_ORDER, estimate_part
from app.planner.progression import next_target
from app.planner.structure import find_move, main_runs, run_miles
from app.planner.types import DayRecord, History
from tests.helpers import OWNER, library

LIB, ON = library(), date(2026, 12, 19)
STEADY = {"run": "steady", "run_mi": 2.5, "circuit": False, "finisher": False}


def make(focus="upper", minutes=45, history=History(), cardio="treadmill", intensity="standard", on=ON, **shape):
    usual = min(MINUTES, key=lambda m: (abs(m - minutes), m))
    return build_plan(PlanOptions(focus, usual, cardio=cardio, intensity=intensity, run=shape.get("run") != "none",
                                  structure=Structure(minutes, **shape)), LIB, history, OWNER, on)


def kinds(result):
    return [p.kind for p in result.plan.parts]


def names(result, *parts):
    return [s.name for p in result.plan.parts if p.kind in parts for s in p.steps if s.type != "rest"]


@pytest.mark.parametrize("minutes", [45, 50, 60, 90])
def test_upper_strength_and_one_steady_run(minutes):
    r = make(minutes=minutes, **STEADY)
    assert kinds(r) == ["warmup", "strength", "run", "cooldown"] and r.couldnt == []
    [(part, run)] = main_runs(r.plan)
    assert (part.rounds, run.distance_mi, run.target_mph, run.seconds) == (1, 2.5, 6.0, 1500)
    assert abs(r.plan.minutes - minutes) <= 2 and run_miles(r.plan) == 2.5
    text = describe(r.plan)
    assert "One steady run: 2.5 miles at 6 mph, about 25 minutes." in text and "No circuit or finisher." in text
    assert all(n in text for n in names(r, "strength"))


def test_miles_alone_are_one_steady_run():
    assert kinds(make(run_mi=2.5)) == ["warmup", "strength", "run", "cooldown"]


def test_a_run_that_does_not_fit_is_cut_and_said():
    r = make(minutes=30, **STEADY)
    [(_, run)] = main_runs(r.plan)
    assert run.distance_mi == 1.75 and abs(r.plan.minutes - 30) <= 2
    assert r.couldnt == ["2.5 miles: at 6 mph that takes 25 minutes, and 30 minutes has room for 1.75 miles beside the rest. "
                         "It would take about 40 minutes."]
    assert "1.75 miles" in describe(r.plan) and "2.5" not in describe(r.plan)
    assert make(minutes=40, **STEADY).couldnt == []  # and it's true


def test_without_a_treadmill():
    r = make(cardio="bike", **STEADY)
    [(_, run)] = main_runs(r.plan)
    assert (run.mode, run.seconds) == ("bike", 1500)
    assert r.couldnt == ["2.5 miles: there's no treadmill there to run it on, so it's the same time instead: 25 minutes on "
                         "the bike."]
    assert "One steady ride on the bike: 25 minutes." in describe(r.plan)
    r = make(cardio="bodyweight", **STEADY)
    assert main_runs(r.plan) == [] and r.couldnt == ["A steady run of 2.5 miles: there's no treadmill or bike there."]
    assert make(cardio="bike", incline=True).couldnt == ["An incline walk: there's no treadmill there."]


def test_intervals_and_circuit_runs_come_to_the_miles():
    r = make("full", 60, run="intervals", run_mi=2)
    assert r.couldnt == [] and "Intervals, 10 rounds" in describe(r.plan) and "2 miles with the walks" in describe(r.plan)
    r = make(minutes=45, run="circuit", run_mi=1)
    assert r.couldnt == [] and run_miles(r.plan) == 1 and "run" not in kinds(r)
    r = make(run="circuit", circuit=False)
    assert r.couldnt == ["Runs in the circuit: those runs go inside the circuit, and there isn't one."]


def test_no_intervals_the_day_before_a_class_and_it_says_so():
    tomorrow = History(days=(DayRecord(ON + timedelta(1), "alpha_fit"),))
    r = make(history=tomorrow, run="intervals")
    assert len(main_runs(r.plan)) == 1 and main_runs(r.plan)[0][0].rounds == 1
    assert len(r.couldnt) == 1 and r.couldnt[0].startswith("Intervals: ") and "tomorrow" in r.couldnt[0]


def test_blocks_in_and_out():
    assert kinds(make(strength=False, run="none")) == ["warmup", "circuit", "cooldown"]
    assert kinds(make(minutes=60, circuit=False, finisher=False)) == ["warmup", "strength", "cooldown"]
    r = make("lower", 45, incline=False)
    assert not any(s.incline_pct for p in r.plan.parts for s in p.steps)
    r = make(incline=True)
    assert any(s.incline_pct for p in r.plan.parts if p.kind == "finisher" for s in p.steps)
    r = make(minutes=30, strength=True)  # usually none at 30
    assert "strength" in kinds(r) and r.couldnt == []
    assert make("core", strength=True).couldnt == ["A strength block: a core day has no main lifts unless you name some."]
    with pytest.raises(PlanError, match="leaves out everything"):
        make(strength=False, circuit=False, finisher=False, run="none")


def test_lifts_and_areas():
    r = make(lifts=("bench press", "RDLs", "barbell snatch", "plank"), circuit=False, run="none")
    there = names(r, "strength")
    assert "bench press" in there[0].lower() and any("Romanian deadlift" in n for n in there) and "Plank" in there
    assert r.couldnt == ["barbell snatch: it isn't one of the app's moves."]
    r = make(areas=("vertical_pull", "row"), circuit=False)
    assert {LIB.get(s.exercise_id).slot for p in r.plan.parts if p.kind == "strength" for s in p.steps
            if s.type == "lift"} - {"core"} == {"vertical_pull", "row"}
    assert find_move("dumbbell bench", LIB, "upper")[0].id == "powerblock_bench_press"
    assert find_move("couch stretch", LIB, "lower")[0] is None
    r = make(minutes=20, lifts=("bench press", "seated cable row", "arnold press", "face pull", "cable curl", "smith squat"),
             run_mi=1)
    assert r.couldnt and all(x in names(r, "strength") or any(c.startswith(x.lower()) for c in r.couldnt)
                             for x in ("Arnold press", "Face pull", "Cable curl", "Smith squat"))


def test_a_change_changes_it():
    plans = [make(minutes=60, **s).plan for s in ({}, STEADY, {**STEADY, "run_mi": 2.0}, {**STEADY, "finisher": True},
                                                  {**STEADY, "lifts": ("face pull",)})]
    assert len({p.model_dump_json() for p in plans}) == len(plans) and len({describe(p) for p in plans}) == len(plans)
    assert make(**STEADY).plan == make(**STEADY).plan


def test_any_mix_is_there_or_explained():
    rng = random.Random(5)
    for _ in range(600):
        maybe = lambda: rng.choice([None, None, True, False])  # noqa: E731
        run = rng.choice([None, "steady", "intervals", "circuit", "none"])
        shape = {"run": run, "run_mi": None if run == "none" else rng.choice([None, 0.5, 1, 2.5, 6]),
                 "strength": maybe(), "circuit": maybe(), "finisher": maybe(), "incline": maybe(),
                 "lifts": rng.choice([(), (), ("bench press",), ("goblet squat", "face pull")])}
        focus, minutes = rng.choice(["upper", "lower", "full", "core"]), rng.choice(
            [5, 8, 10, 15, 20, 25, 30, 40, 45, 60, 75, 90, 105, 120])
        cardio = rng.choice(["treadmill", "treadmill", "bike", "bodyweight"])
        try:
            r = make(focus, minutes, cardio=cardio, intensity=rng.choice(["easier", "standard", "harder"]), **shape)
        except PlanError as exc:
            assert "leaves out everything" in str(exc)
            continue
        at, said = (focus, minutes, cardio, shape, describe(r.plan), r.couldnt), " ".join(r.couldnt)
        got = kinds(r)
        assert got == sorted(got, key=PART_ORDER.index), at
        if minutes >= 6:
            assert got[0] == "warmup" and got[-1] == "cooldown", at
            floor = 180 if minutes >= 20 else 60
            assert all(estimate_part(p, LIB) >= floor for p in (r.plan.parts[0], r.plan.parts[-1])), at
        else:
            assert "warmup" not in got and "cooldown" not in got, at
        assert estimate_plan(r.plan, LIB) <= minutes * 60 + 120 or (
            minutes < 20 and (r.plan.minutes - minutes <= 2 or f"{minutes} minutes: what you asked for" in said)), at
        assert abs(r.plan.minutes - minutes) <= 2 or f"{minutes} minutes: what you asked for" in said, at
        for part in ("strength", "circuit", "finisher"):
            assert shape[part] is not False or part not in got, at  # left out means left out
            assert shape[part] is not True or part in got or f"A {part}" in said, at
        runs = main_runs(r.plan)
        if run == "none":
            assert not runs, at
        if run == "steady" and "steady run" not in said:
            assert len(runs) == 1 and runs[0][0].rounds == 1, at
            if shape["run_mi"] and not r.couldnt:
                assert run_miles(r.plan) == shape["run_mi"], at
        if shape["incline"] is False:
            assert not any(s.incline_pct for p in r.plan.parts for s in p.steps), at
        for p in r.plan.parts:
            for s in p.steps:
                ex = LIB.get(s.exercise_id)
                assert not s.exercise_id or ex.active, at
                if s.type == "lift" and p.kind in ("strength", "circuit"):
                    assert s.weight_lb == next_target(ex, (), LIB.powerblock).weight_lb, at
        worked = [s.exercise_id for p in r.plan.parts if p.kind in ("strength", "circuit") for s in p.steps if s.exercise_id]
        assert len(worked) == len(set(worked)), at


# ------------------------------------------------------------------ any length from 5 to 120 minutes


@pytest.mark.parametrize("focus", ["upper", "lower", "full", "core"])
@pytest.mark.parametrize("minutes", [5, 6, 10, 15, 19])
def test_a_short_session_is_built_and_fits(focus, minutes):
    r = make(focus, minutes)
    got = kinds(r)
    assert abs(r.plan.minutes - minutes) <= 2 and r.couldnt == [], (got, r.plan.minutes, r.couldnt)
    assert set(got) - {"warmup", "cooldown"}, got  # some work, not just the edges
    edges = [estimate_part(p, LIB) for p in r.plan.parts if p.kind in ("warmup", "cooldown")]
    if minutes < 6:
        assert edges == [] and "No warm-up or cool-down" in describe(r.plan)
    else:  # shorter than a 20-minute session's, never gone
        assert got[0] == "warmup" and got[-1] == "cooldown" and all(60 <= e <= 300 for e in edges), edges
    assert estimate_plan(r.plan, LIB) <= minutes * 60 + 120


@pytest.mark.parametrize("minutes", [5, 10, 15])
def test_a_short_session_keeps_what_was_asked(minutes):
    r = make("upper", minutes, lifts=("bench press",))
    assert "PowerBlock bench press" in names(r, "strength") and r.couldnt == []
    r = make("upper", minutes, run="none", circuit=True, strength=False)
    assert "circuit" in kinds(r) and "strength" not in kinds(r) and not main_runs(r.plan)
    r = make("upper", minutes, run="steady", circuit=False, finisher=False)
    [(part, run)] = main_runs(r.plan)
    assert part.rounds == 1 and abs(r.plan.minutes - minutes) <= 2 and "circuit" not in kinds(r)


def test_shorter_edges_leave_more_of_a_short_session_for_the_work():
    for minutes in (8, 12, 17):
        r = make("full", minutes, lifts=("goblet squat",))
        warm, cool = (estimate_part(p, LIB) for p in r.plan.parts if p.kind in ("warmup", "cooldown"))
        assert warm + cool < 6 * 60 and abs(r.plan.minutes - minutes) <= 2


def test_what_cannot_fit_a_short_session_is_said():
    r = make("core", 6, run="circuit")
    assert r.couldnt and all(x.endswith(".") for x in r.couldnt)  # too long, and it says so; never an error


@pytest.mark.parametrize("minutes", [100, 120])
def test_a_long_session_is_built(minutes):
    for focus in ("upper", "lower", "full", "core"):
        r = make(focus, minutes)
        assert kinds(r)[0] == "warmup" and kinds(r)[-1] == "cooldown" and "circuit" in kinds(r)
        assert abs(r.plan.minutes - minutes) <= 2 or f"{minutes} minutes: what you asked for" in " ".join(r.couldnt)
    r = make("upper", minutes, **STEADY)  # lifts top out at 5 sets: past about 105 minutes it says so
    assert run_miles(r.plan) == 2.5 and (abs(r.plan.minutes - minutes) <= 2
                                         or f"{minutes} minutes: what you asked for" in " ".join(r.couldnt))


@pytest.mark.parametrize("minutes", [0, 4, 121, 600])
def test_a_length_out_of_bounds_is_refused(minutes):
    with pytest.raises(PlanError, match="a session is 5 to 120 minutes"):
        make(minutes=minutes)
