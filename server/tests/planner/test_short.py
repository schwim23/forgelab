"""Quick 10 and Stretch 5: exact to the second, the gym's kit, the person's numbers, and moves that rotate."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.photos import photo_map
from app.planner.builder import PlanError, build_plan, plan_moves
from app.planner.person import GOALS, STYLES as GOAL_STYLES, Person
from app.planner.recovery import is_hard, is_leg_heavy
from app.planner.short import (
    COOLDOWN_REGIONS, PRIMER_REGIONS, RESET_REGIONS, STYLES, ShortOptions, build_short, seconds,
)
from app.planner.types import DayRecord, History, PaceZones, PlanOptions, SetRecord
from app.profiles import apply_profile, cardio_mode
from tests.helpers import OWNER, library

DAY = date(2026, 12, 19)
EVERY = [(kind, style) for kind, styles in STYLES.items() for style in styles]
PROFILES = {
    "nothing": {},
    "dumbbells": {"dumbbells": {"min_lb": 5, "max_lb": 50, "step_lb": 5}},
    "bands": {"bands": True},
    "bike": {"bike": True, "dumbbells": {"min_lb": 5, "max_lb": 50, "step_lb": 5}, "bench": "flat"},
    "machines": {"cable": True, "smith": True, "treadmill": True, "bench": "adjustable"},
}


@pytest.fixture(scope="module")
def lib():
    return library()


def build(lib, kind, style=None, history=History(), person=OWNER, on=DAY, **kw):
    return build_short(ShortOptions(kind, style, cardio=cardio_mode(lib.kit), **kw), lib, history, person, on)


def steps(plan, *kinds):
    return [s for p in plan.parts if not kinds or p.kind in kinds for s in p.steps]


def ids(plan):
    return {s.exercise_id for s in steps(plan) if s.exercise_id}


def after(history, plan, on):
    """The history once the plan has been done."""
    zones = frozenset(s.zone for s in steps(plan, "bursts") if s.zone)
    return replace(history, days=(*history.days, DayRecord(on, "own", plan.focus, plan_moves(plan), zones)))


def places(lib):
    yield lib
    for items in PROFILES.values():
        for away in (True, False):
            yield apply_profile(replace(lib, kit=None, away=False), items, away=away)


# --------------------------------------------------------------------------- the clock


@pytest.mark.parametrize("kind, style", EVERY)
def test_every_session_is_exactly_its_length_wherever_it_is(lib, kind, style):
    for where in places(lib):
        history = History()
        for i in range(8):
            for on_floor in ("floor", "cardio", None):
                plan = build(where, kind, style, history, on=DAY + timedelta(days=i), bursts_on=on_floor).plan
                assert seconds(plan) == {"quick": 600, "stretch": 300}[kind] == plan.minutes * 60
                assert plan.exact and all(p.rounds == 1 for p in plan.parts)
                assert all(s.seconds and s.seconds > 0 and (s.sets or 1) == 1 for s in steps(plan))
            history = after(history, plan, DAY + timedelta(days=i))


def test_quick_is_two_minutes_seven_minutes_and_one(lib):
    for style in STYLES["quick"]:
        plan = build(lib, "quick", style).plan
        assert [sum(s.seconds for s in p.steps) for p in plan.parts] == [120, 420, 60]
        assert [p.minutes for p in plan.parts] == [2, 7, 1]
        warmup, cooldown = plan.parts[0], plan.parts[-1]
        assert all("cooldown/" not in t for s in warmup.steps if s.exercise_id for t in lib.get(s.exercise_id).tags
                   if lib.get(s.exercise_id).slot == "stretch")  # nothing held
        assert cooldown.steps[0].zone == "walk" and cooldown.steps[-1].type == "stretch"


def test_each_side_gets_the_same_time_and_the_switch_is_counted(lib):
    seen = 0
    for style, switch in (("primer", 4), ("cooldown", 5), ("reset", 4)):
        for i in range(6):
            got = steps(build(lib, "stretch", style, on=DAY + timedelta(days=i)).plan)
            for n, s in enumerate(got):
                if s.type != "stretch":
                    continue
                assert bool(s.side) == lib.get(s.exercise_id).unilateral
                if s.side == "left":
                    seen += 1
                    change, right = got[n + 1], got[n + 2]
                    assert (change.type, change.seconds) == ("rest", switch)
                    assert (right.exercise_id, right.side, right.seconds) == (s.exercise_id, "right", s.seconds)
    assert seen


# --------------------------------------------------------------------------- images


# The moves with AI-made pairs on the live server (server/README.md, "AI images"). They're checked by eye before they
# go there, and not in this repo, so this is the list to change when one is added.
AI_IMAGES = set("""
    band_chest_press band_curl band_face_pull band_pallof_press band_pulldown band_row bear_crawl
    bodyweight_reverse_lunge bodyweight_split_squat burpee cable_hip_abduction cable_pull_apart cable_romanian_deadlift
    cat_cow cobra front_rack_carry good_morning_bodyweight half_kneeling_cable_lift half_kneeling_single_arm_press
    hamstring_stretch heel_elevated_goblet_squat hip_hinge_drill hollow_hold lat_stretch lateral_lunge overhead_carry
    pike_push_up plank_shoulder_tap powerblock_staggered_rdl powerblock_thruster powerblock_z_press prone_w_pull
    prone_y_t_raise quad_stretch single_arm_cable_overhead_press single_arm_cable_press single_leg_rdl_bodyweight
    smith_lunge smith_split_squat suitcase_carry thread_the_needle
""".split())


def test_every_move_has_photos_or_ai_images(lib):
    photos = photo_map()
    assert AI_IMAGES <= set(photos.none)
    pictured = set(photos.photos) | AI_IMAGES
    short = {e.id for e in lib.exercises.values() if e.active and any("/" in t or t in ("finish", "burst") for t in e.tags)}
    assert short <= pictured, short - pictured
    for where in places(lib):
        history = History()
        for i in range(12):
            for kind, style in EVERY:
                plan = build(where, kind, style, history, on=DAY + timedelta(days=i)).plan
                shown = ids(plan) | {o.exercise_id for s in steps(plan) for o in s.swap_options}
                assert shown <= pictured, shown - pictured
                # what has no picture is a treadmill or a bike
                assert all(s.exercise_id or s.zone or s.name in ("Next: the treadmill", "Next: the bike",
                                                                 "Next: easy jumping jacks")
                           for s in steps(plan))
                history = after(history, plan, DAY + timedelta(days=i))


# --------------------------------------------------------------------------- equipment, bans


def test_only_moves_the_profile_has_kit_for(lib):
    for where in places(lib):
        for kind, style in EVERY:
            plan = build(where, kind, style, bursts_on="floor").plan
            for i in ids(plan) | {o.exercise_id for s in steps(plan) for o in s.swap_options}:
                assert where.has_kit(where.get(i)), (i, where.kit)


def test_a_reset_needs_nothing_but_a_chair(lib):
    assert all(not e.equipment for e in lib.exercises.values() if any(t.startswith("reset/") for t in e.tags))


def test_banned_and_skipped_moves_stay_out(lib):
    for kind, style in EVERY:
        first = sorted(ids(build(lib, kind, style).plan))
        banned, skip = frozenset(first[::2]), frozenset(first[1::2])
        again = build(replace(lib, banned=banned), kind, style, skip=skip).plan
        assert not ids(again) & (banned | skip)
        assert seconds(again) == again.minutes * 60


def test_with_everything_banned_it_says_so(lib):
    for kind, style in EVERY:
        with pytest.raises(PlanError):
            build(replace(lib, banned=frozenset(lib.exercises)), kind, style, bursts_on="floor")


# --------------------------------------------------------------------------- the person's own numbers


def test_speeds_heart_rate_and_weights_are_the_persons(lib):
    zones = PaceZones(walk=(2.6, 3.0), easy=(4.4, 5.0), sprint=(8.7, 9.5))
    for max_hr, beats in ((200, "170"), (160, "136")):
        plan = build(lib, "quick", "bursts", person=Person(zones=zones, max_hr=max_hr), bursts_on="cardio").plan
        runs = steps(plan, "bursts")
        assert {s.zone: s.target_mph for s in steps(plan) if s.zone} == {"walk": 2.6, "easy": 4.4, "sprint": 8.7}
        assert all(beats in s.cue for s in runs if s.zone == "sprint")
        assert [s.zone for s in runs] == ["easy", "sprint"] * 3 + ["easy"]
        assert [s.seconds for s in runs] == [40, 20, 100, 20, 100, 20, 120]
        assert all("8.7 mph" in s.cue for s in runs[:-1] if s.zone == "easy")
    assert "beats" not in steps(build(lib, "quick", "bursts", person=Person()).plan, "bursts")[1].cue

    lift = next(s for s in steps(build(lib, "quick", "strength").plan, "strength") if lib.get(s.exercise_id).weighted
                and s.type == "lift")
    done = History(sets={lift.exercise_id: ((DAY - timedelta(days=9), (SetRecord(5, 40.0),)),)})
    plan = build(lib, "quick", "strength", done).plan
    same = [s for s in steps(plan) if s.exercise_id == lift.exercise_id]
    assert {s.weight_lb for s in same if s.type == "lift"} == {40.0}
    assert all(s.weight_lb == 20.0 for s in same if s.name.startswith("Light ramp"))
    assert all((s.reps_low, s.reps_high) == (8, 12) and "2 reps left" in s.cue
               for s in steps(plan, "strength") if s.type == "lift")


def test_the_style_comes_from_the_goals_unless_they_pick(lib):
    assert set(GOAL_STYLES) == {g for g in GOAL_STYLES}  # every mix has one
    for goals in GOAL_STYLES:
        plan = build(lib, "quick", person=Person(goals=goals)).plan
        assert plan.style in STYLES["quick"] and plan.why
    style = {g: build(lib, "quick", person=Person(goals=frozenset({g}))).plan.style for g in GOALS}
    assert style == {"strength": "strength", "endurance": "bursts", "calorie_burn": "circuit"}
    picked = build(lib, "quick", "circuit", person=Person(goals=frozenset({"strength"}))).plan
    assert (picked.style, picked.why) == ("circuit", None)


def test_bursts_are_not_the_default_after_sprints_or_before_a_class(lib):
    runner = Person(goals=frozenset({"endurance"}))
    sprinted = History((DayRecord(DAY - timedelta(days=3), "own", "core", {}, frozenset({"sprint"})),))
    booked = History((DayRecord(DAY + timedelta(days=1), "alpha_fit", "full"),))
    for history in (sprinted, booked):
        assert build(lib, "quick", history=history, person=runner).plan.style == "circuit"
        asked = build(lib, "quick", "bursts", history, runner)
        assert asked.plan.style == "bursts" and asked.warnings


def test_tired_legs_get_an_upper_body_ten_minutes(lib):
    legs = History((DayRecord(DAY - timedelta(days=1), "own", "lower"),))
    for style in ("strength", "circuit"):
        result = build(lib, "quick", style, legs)
        main = {lib.get(s.exercise_id).slot for s in steps(result.plan, style)}
        assert not main & {"squat", "hinge", "single_leg", "glute"} and result.warnings


# --------------------------------------------------------------------------- what's in them


def test_strength_is_two_pairs_twice(lib):
    for i in range(10):
        lifts = [s.exercise_id for s in steps(build(lib, "quick", "strength", on=DAY + timedelta(days=i)).plan, "strength")
                 if s.type == "lift"]
        assert lifts[:2] == lifts[2:4] and lifts[4:6] == lifts[6:] and len(set(lifts)) == 4
        assert all(lib.get(x).compound and not lib.get(x).unilateral for x in lifts)


def test_a_circuit_is_four_moves_on_for_forty_off_for_twenty(lib):
    main = steps(build(lib, "quick", "circuit").plan, "circuit")
    assert [s.seconds for s in main] == [20, 40] * 7
    moves = [s.exercise_id for s in main if s.type != "rest"]
    assert len(set(moves)) == 4 and moves[4:] == moves[:3]


def test_stretches_hold_or_move_as_they_should(lib):
    primer, cooldown, reset = (steps(build(lib, "stretch", s).plan) for s in STYLES["stretch"])
    assert all(lib.get(s.exercise_id).slot == "warmup" for s in primer)
    assert all(lib.get(s.exercise_id).slot == "stretch" for s in cooldown)
    for s in cooldown:  # a minute a muscle: 30 seconds a side, or one hold for both
        if s.type == "stretch":
            assert s.seconds == (30 if lib.get(s.exercise_id).unilateral else 65)
    active = {s.exercise_id for s in reset if "reset/active" in lib.get(s.exercise_id).tags}
    assert len(active) == 2


def test_never_the_same_stretch_twice_in_a_row(lib):
    for where in places(lib):
        for i in range(12):
            for kind, style in EVERY:
                got = [s for s in steps(build(where, kind, style, on=DAY + timedelta(days=i)).plan) if s.type == "stretch"]
                assert not [a.name for a, b in zip(got, got[1:]) if (a.exercise_id, a.side) == (b.exercise_id, b.side)]


def test_the_cooldown_is_for_what_was_trained_today(lib):
    def regions(*days):
        plan = build(lib, "stretch", "cooldown", History(days)).plan
        return {t.split("/")[1] for i in ids(plan) for t in lib.get(i).tags if t.startswith("cooldown/")}

    push = DayRecord(DAY, "own", "upper", {"smith_bench_press": "strength", "seated_cable_row": "strength"})
    assert {"chest", "back", "shoulders"} <= regions(push)
    legs = DayRecord(DAY, "own", "lower", {"goblet_squat": "strength", "powerblock_rdl": "strength"})
    assert {"quads", "hamstrings", "glutes"} <= regions(legs)
    assert regions(DayRecord(DAY, "peloton")) == {"calves", "quads", "hamstrings", "glutes"}
    assert len(regions()) == 4


def test_every_stretch_has_three_cues_and_every_region_three_choices(lib):
    bare = apply_profile(replace(lib, kit=None), {}, away=False)
    for style, regions in (("primer", PRIMER_REGIONS), ("cooldown", COOLDOWN_REGIONS), ("reset", RESET_REGIONS)):
        for region in regions:
            moves = [e for e in lib.exercises.values() if f"{style}/{region}" in e.tags]
            assert len([e for e in moves if e.active and bare.has_kit(e)]) >= 3, (style, region)
            assert all(len(e.cues) == 3 and "breath" in e.cues[2].lower() for e in moves), region


# --------------------------------------------------------------------------- rotation


@pytest.mark.parametrize("items", [None, *PROFILES.values()])
@pytest.mark.parametrize("style", STYLES["stretch"])
def test_stretches_back_to_back_share_no_move(lib, style, items):
    where = lib if items is None else apply_profile(replace(lib, kit=None), items, away=True)
    history, last = History(), set()
    for i in range(10):
        on = DAY + timedelta(days=i // 2)  # some on the same day
        plan = build(where, "stretch", style, history, on=on).plan
        assert not ids(plan) & last
        history, last = after(history, plan, on), ids(plan)


@pytest.mark.parametrize("style", STYLES["quick"])
def test_quick_sessions_back_to_back_differ(lib, style):
    history, last, spots = History(), set(), []
    for i in range(8):
        plan = build(lib, "quick", style, history, on=DAY + timedelta(days=i)).plan
        main = {s.exercise_id for s in steps(plan, "strength", "circuit", "bursts") if s.exercise_id} - {"march_in_place"}
        assert not main & last
        spots.append(bool(main))
        history, last = after(history, plan, DAY + timedelta(days=i)), main
    if style == "bursts":  # the treadmill and the floor take turns
        assert spots == [False, True] * 4


def test_the_same_day_and_history_give_the_same_session(lib):
    for kind, style in EVERY:
        assert build(lib, kind, style) == build(lib, kind, style)


# --------------------------------------------------------------------------- the longer sessions


def test_they_do_not_count_as_hard_or_leg_days_or_change_the_main_lifts(lib):
    history = History((DayRecord(DAY - timedelta(days=3), "own", "upper", {"smith_bench_press": "strength"}),))
    for style in STYLES["quick"]:
        done = after(history, build(lib, "quick", style, history).plan, DAY)
        assert not is_hard(done.days[-1]) and not is_leg_heavy(done.days[-1])
        assert "strength" not in done.days[-1].moves.values()


def test_the_longer_sessions_never_pick_the_bursts_or_the_ones_for_a_desk(lib):
    only_short = {e.id for e in lib.exercises.values() if e.slot == "burst" or (
        e.slot == "stretch" and not any(t.startswith("cooldown/") for t in e.tags)) or e.tags == ("reset/active",)}
    assert len(only_short) == 15
    for focus in ("upper", "lower", "full", "core"):
        for i in range(15):
            plan = build_plan(PlanOptions(focus, 60), lib, History(), OWNER, DAY + timedelta(days=i)).plan
            assert not ids(plan) & only_short and not plan.exact
