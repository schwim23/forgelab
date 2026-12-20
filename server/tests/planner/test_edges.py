"""Warm-ups and cool-downs of the 20 to 60 minute sessions: specific, varied, pictured, and never on the home bike."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.photos import photo_map
from app.planner.builder import build_plan, estimate_part, plan_moves, shorten
from app.planner.edges import COOLDOWN_REGIONS, FOCUS_REGIONS, TIMED_REPS, opener_of, stretch_seconds
from app.planner.person import GOALS, Person
from app.planner.types import DayRecord, History, PaceZones, PlanOptions, SetRecord, Step, Structure
from app.profiles import apply_profile, cardio_mode
from tests.helpers import OWNER, library
from tests.planner.test_short import AI_IMAGES, PROFILES, build as build_short, places

ON = date(2026, 12, 21)
FOCI = ("upper", "lower", "full", "core")
MINUTES = (20, 30, 45, 60)
MIKE = PaceZones(walk=(3.5, 4.0), easy=(6.0, 7.0), moderate=(7.2, 7.6), hard=(8.3, 8.8), sprint=(10.0, 11.0))


@pytest.fixture(scope="module")
def lib():
    return library()


def edge(plan, kind):
    return next(p for p in plan.parts if p.kind == kind)


def moves(plan, kind, lib):
    slot = {"warmup": "warmup", "cooldown": "stretch"}[kind]
    return [s.exercise_id for s in edge(plan, kind).steps if s.exercise_id and lib.get(s.exercise_id).slot == slot]


def several(lib, focus, minutes, times=10, person=OWNER, history=History(), **kw):
    """The same focus again and again, each done before the next is built."""
    for i in range(times):
        on = ON + timedelta(days=2 * i)
        plan = build_plan(PlanOptions(focus, minutes, cardio=cardio_mode(lib.kit), **kw), lib, history, person, on).plan
        yield plan
        history = replace(history, days=(*history.days, DayRecord(on, "own", focus, plan_moves(plan),
                                                                  opener=opener_of(plan))))


# --------------------------------------------------------------------------- variety


@pytest.mark.parametrize("focus", FOCI)
@pytest.mark.parametrize("minutes", MINUTES)
def test_nothing_comes_back_in_the_next_session_of_the_same_focus(lib, focus, minutes):
    for where in places(lib):
        last, opener, seen = set(), None, set()
        for plan in several(where, focus, minutes, 8):
            now = set(moves(plan, "warmup", where)) | set(moves(plan, "cooldown", where))
            assert now and not now & last, (where.kit, now & last)
            if cardio_mode(where.kit) == "treadmill":
                assert opener_of(plan) != opener
            last, opener, seen = now, opener_of(plan), seen | now
        assert len(seen) >= 2 * len(last)


def test_every_active_move_gets_its_turn(lib):
    seen = set()
    for focus in FOCI:
        for plan in several(lib, focus, 60, 25):
            seen |= set(moves(plan, "warmup", lib)) | set(moves(plan, "cooldown", lib))
    assert {e.id for e in lib.exercises.values() if e.active and lib.usable(e) and (
        e.slot == "warmup" and e.tags != ("reset/active",)
        or any(t.startswith("cooldown/") for t in e.tags))} - seen == set()


def test_the_openers_are_a_jog_an_incline_walk_and_a_build_up(lib):
    plans = list(several(lib, "core", 60, 12, Person(zones=MIKE, incline_pct=6)))
    assert {opener_of(p) for p in plans} == {"jog", "incline", "build"}
    runs = [s for p in plans for s in edge(p, "warmup").steps if s.type == "run"]
    assert {(s.zone, s.target_mph, s.incline_pct) for s in runs} == {
        ("walk", 3.5, None), ("walk", 3.5, 6), ("easy", 6.0, None), ("moderate", 7.2, None)}
    assert {opener_of(p) for p in several(lib, "core", 60, 6, run=False)} == {"jog", "incline"}
    assert {opener_of(p) for p in several(lib, "core", 60, 6, Person(incline_pct=0), run=False)} == {"jog"}


# --------------------------------------------------------------------------- what's in them


@pytest.mark.parametrize("focus", FOCI)
@pytest.mark.parametrize("minutes", MINUTES)
def test_the_warm_up_suits_the_day_and_ends_with_a_light_first_lift(lib, focus, minutes):
    for plan in several(lib, focus, minutes, 6):
        warm = edge(plan, "warmup")
        picked = moves(plan, "warmup", lib)
        assert len(picked) == {20: 2, 30: 2, 45: 3, 60: 4}[minutes]
        assert all({focus, "cardio"} & set(lib.get(i).tags) for i in picked)
        assert 180 <= estimate_part(warm, lib) <= {20: 240, 30: 240, 45: 300, 60: 360}[minutes]
        for s in warm.steps:
            assert (s.seconds or s.reps_low) and s.cue
            assert s.target_mph if s.type == "run" else (s.exercise_id and s.reps_low)
        lifts = [s for p in plan.parts if p.kind in ("strength", "circuit") for s in p.steps
                 if s.type == "lift" and lib.get(s.exercise_id).slot != "core" and lib.get(s.exercise_id).measure == "reps"]
        if focus == "core":
            assert "cardio" in lib.get(picked[0]).tags or any("cardio" in lib.get(i).tags for i in picked)
        else:
            assert warm.steps[-1].exercise_id == lifts[0].exercise_id
            assert warm.steps[-1].name.startswith("Light ramp set: ")
        if focus == "upper":
            assert sum(lib.get(i).station == "FT2" for i in picked) == 1


def test_a_timed_move_has_time_for_its_reps_and_strength_work_has_no_clock(lib):
    """A workout of 2026-12-20 had 5 of the world's greatest stretch, each side, in 15 seconds."""
    # what one rep takes at the very least, from how the move is done
    slow = {"worlds_greatest_stretch": 5, "inchworm": 6, "cat_cow": 4, "hip_hinge_drill": 3}
    assert all(lib.get(i).slot == "warmup" and lib.get(i).station == "floor" for i in TIMED_REPS)
    seen = set()
    for shape in (None, Structure(50, "steady", 2.0, circuit=False)):  # the app's own, and one shaped in Claude
        for focus in FOCI:
            for plan in several(lib, focus, 45, 10, structure=shape):
                for s in edge(plan, "warmup").steps:
                    if s.type == "run":
                        continue
                    if s.name.startswith("Light ramp set") or s.exercise_id not in TIMED_REPS:
                        assert s.seconds is None and s.reps_low, s.name
                    else:
                        assert s.seconds >= s.reps_high * max(TIMED_REPS[s.exercise_id], slow.get(s.exercise_id, 1))
                        seen.add(s.exercise_id)
                for p in plan.parts:
                    if p.kind in ("strength", "circuit"):
                        for s in p.steps:
                            if s.type == "lift":
                                assert s.reps_low and s.seconds is None, s.name
                            elif s.exercise_id:
                                assert lib.get(s.exercise_id).measure == "seconds"  # only planks and other holds
    assert "worlds_greatest_stretch" in seen and len(seen) >= 8


def test_changing_moves_and_sides_is_counted(lib):
    def step(i, seconds=None, reps=None):
        return Step(type="stretch", exercise_id=i, name=i, seconds=seconds, reps_low=reps, reps_high=reps)
    assert stretch_seconds(step("worlds_greatest_stretch", 30, 5), lib) == 10 + 30 + 5 + 30
    assert stretch_seconds(step("cobra", 60), lib) == 10 + 60
    assert stretch_seconds(step("warmup_push_up", reps=10), lib) == 10 + 30
    for focus in FOCI:
        for part in next(several(lib, focus, 45)).parts:
            if part.kind in ("warmup", "cooldown"):
                assert estimate_part(part, lib) == sum(
                    s.seconds if s.type == "run" else stretch_seconds(s, lib) for s in part.steps)


def test_the_ramp_set_is_half_the_working_weight(lib):
    lift = edge(next(several(lib, "upper", 45)), "strength").steps[0].exercise_id
    done = History(sets={lift: ((ON - timedelta(days=9), (SetRecord(5, 40.0),)),)})
    plan = next(several(lib, "upper", 45, history=done))
    assert edge(plan, "strength").steps[0].weight_lb == 40
    ramp = edge(plan, "warmup").steps[-1]
    assert (ramp.exercise_id, ramp.weight_lb, ramp.reps_low) == (lift, 20, 8)


def test_the_warm_up_never_repeats_the_first_lift(lib):
    for focus in FOCI:
        for plan in several(lib, focus, 60, 12):
            names = {s.name.lower() for p in plan.parts if p.kind in ("strength", "circuit") for s in p.steps}
            assert not names & {lib.get(i).name.lower().removeprefix("light ") for i in moves(plan, "warmup", lib)}


@pytest.mark.parametrize("focus", FOCI)
@pytest.mark.parametrize("minutes", MINUTES)
def test_the_cool_down_holds_the_trained_muscles_for_a_minute_each(lib, focus, minutes):
    for plan in several(lib, focus, minutes, 6):
        steps = edge(plan, "cooldown").steps
        walk, holds = steps[0], steps[1:]
        assert (walk.zone, walk.target_mph) == ("walk", 3.0) and walk.seconds >= 60
        assert all(s.type == "stretch" and "breath" in s.cue.lower() for s in holds)
        assert len({s.exercise_id for s in holds}) == len(holds)  # one hold each, never the same one again
        held = {}
        for s in holds:
            held[s.exercise_id] = held.get(s.exercise_id, 0) + s.seconds * (2 if lib.get(s.exercise_id).unilateral else 1)
        assert set(held.values()) == {60} and len(held) >= {20: 2, 30: 4, 45: 4, 60: 4}[minutes]
        regions = {next(t for t in lib.get(i).tags if t.startswith("cooldown/")).split("/")[1] for i in held}
        assert len(regions) == len(held) and regions <= set(COOLDOWN_REGIONS)
        wanted = set(FOCUS_REGIONS[focus])
        assert wanted <= regions if minutes > 20 else len(wanted & regions) >= min(2, len(wanted))


def test_the_cool_down_walk_is_three_or_the_persons_own_if_slower(lib):
    def walk(low):
        zones = replace(MIKE, walk=(low, 4.0))
        plans = [next(several(lib, "full", 30, person=Person(zones=zones))),
                 build_short(lib, "quick", "circuit", person=Person(zones=zones)).plan]
        return {edge(p, "cooldown").steps[0].target_mph for p in plans}
    assert (walk(3.5), walk(3.0), walk(2.5)) == ({3.0}, {3.0}, {2.5})


def test_never_the_bike_at_home(lib):
    for goals in (frozenset(), frozenset(GOALS)):
        for items in ({"bike": True}, {"bike": True, "treadmill": True}):
            for away in (False, True):
                where = apply_profile(replace(lib, kit=None), items, away=away)
                person = replace(OWNER, goals=goals)
                plans = [p for f in FOCI for p in several(where, f, 45, 3, person)]
                plans += [build_short(where, "quick", s, person=person, bursts_on=b).plan
                          for s in ("strength", "bursts", "circuit") for b in ("cardio", "floor")]
                on_bike = {p.kind for plan in plans for p in plan.parts for s in p.steps if s.mode == "bike"}
                if "treadmill" in items:
                    assert not on_bike
                else:
                    assert on_bike & {"circuit", "bursts"} and bool(on_bike & {"warmup", "cooldown"}) == away


def test_every_one_has_a_picture_and_three_cues(lib):
    pictured = set(photo_map().photos) | AI_IMAGES
    edges = [e for e in lib.exercises.values() if e.slot in ("warmup", "stretch")]
    assert all(len(e.cues) == 3 and "breath" in e.cues[2].lower() for e in edges)
    assert {e.id for e in edges if e.active} <= pictured
    waiting = {e.id for e in edges if not e.active}
    assert waiting == {"chest_stretch", "all_fours_spine_rotation", "couch_stretch", "ninety_ninety_stretch",
                       "pigeon_stretch", "childs_pose_side_reach", "rail_calf_stretch"}
    assert not waiting & pictured  # one that has its images now: `active: true`
    for items in [None, *PROFILES.values()]:
        where = lib if items is None else apply_profile(replace(lib, kit=None), items, away=True)
        for focus in FOCI:
            for plan in several(where, focus, 60, 8):
                shown = {s.exercise_id for k in ("warmup", "cooldown") for s in edge(plan, k).steps if s.exercise_id}
                assert shown <= pictured, shown - pictured


def test_cutting_takes_a_whole_stretch_and_keeps_the_ramp_set(lib):
    for focus in FOCI:
        plan = next(several(lib, focus, 60))
        short = shorten(plan, lib, 8)
        assert estimate_part(edge(short, "warmup"), lib) >= 180 <= estimate_part(edge(short, "cooldown"), lib)
        for i in set(moves(short, "cooldown", lib)):
            assert moves(short, "cooldown", lib).count(i) == 1
        if focus != "core":
            assert edge(short, "warmup").steps[-1].name.startswith("Light ramp set")


def test_with_every_edge_move_banned_there_is_still_a_walk(lib):
    banned = frozenset(e.id for e in lib.exercises.values() if e.slot in ("warmup", "stretch"))
    plan = next(several(replace(lib, banned=banned), "core", 30))
    assert {s.type for k in ("warmup", "cooldown") for s in edge(plan, k).steps} == {"run"}


def test_they_count_for_variety_and_nothing_else(lib):
    plan = next(several(lib, "upper", 45))
    kinds = plan_moves(plan)
    assert {kinds[i] for i in moves(plan, "warmup", lib)} == {"warmup"}
    assert {kinds[i] for i in moves(plan, "cooldown", lib)} == {"stretch"}
    assert kinds[edge(plan, "warmup").steps[-1].exercise_id] == "strength"  # the ramp set is still that lift
