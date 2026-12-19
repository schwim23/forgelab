"""One or more unit tests per planner rule."""

from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.planner import pace
from app.planner.builder import (
    PlanError, build_plan, cut_once, estimate_part, estimate_plan, shorten,
    strength_groups,
)
from app.planner.progression import next_target
from app.planner.recovery import hard_days_in_a_row, legs_ready, recommend, sprint_allowed
from app.planner.slots import pick_strength, stations_ok, strength_streak
from app.planner.types import DayRecord, History, PaceZones, PlanOptions, SetRecord
from tests.helpers import OWNER, library

ON = date(2026, 12, 21)  # Monday
Z = OWNER


def plan(lib, focus="upper", minutes=45, hist=History(), on=ON, **kw):
    return build_plan(PlanOptions(focus, minutes, **kw), lib, hist, Z, on)


def moves(p, kind):
    return [s.exercise_id for part in p.parts if part.kind == kind for s in part.steps if s.exercise_id]


def day(offset, kind="own", focus=None, moves=None, zones=()):
    return DayRecord(day=ON - timedelta(days=offset), kind=kind, focus=focus,
                     moves=moves or {}, zones=frozenset(zones))


# --------------------------------------------------------------------------- time budget


@pytest.mark.parametrize("minutes", [30, 45, 60])
@pytest.mark.parametrize("focus", ["upper", "lower", "full", "core"])
def test_minutes_land_near_target_and_parts_follow_the_table(lib, focus, minutes):
    p = plan(lib, focus, minutes).plan
    assert abs(estimate_plan(p, lib) / 60 - minutes) <= 1.5
    kinds = [x.kind for x in p.parts]
    assert kinds[0] == "warmup" and kinds[-1] == "cooldown"
    has_strength = Z.style.budgets[minutes]["strength"] > 0 and focus != "core"
    assert ("strength" in kinds) == has_strength
    assert ("finisher" in kinds) == (Z.style.budgets[minutes]["finisher"] > 0)


def test_thirty_minutes_puts_the_main_patterns_in_the_circuit(lib):
    p = plan(lib, "upper", 30).plan
    slots = [lib.get(i).slot for i in moves(p, "circuit")]
    assert slots == ["horizontal_push", "vertical_pull", "row", "core"]


def test_runs_off_means_no_circuit_runs_and_no_finisher(lib):
    p = plan(lib, "upper", 45, run=False).plan
    assert not any(s.type == "run" for part in p.parts if part.kind == "circuit" for s in part.steps)
    assert "finisher" not in [x.kind for x in p.parts]
    assert abs(p.minutes - 45) <= 2


def test_bad_options_are_rejected(lib):
    with pytest.raises(PlanError):
        plan(lib, "upper", 50)
    with pytest.raises(PlanError):
        plan(lib, "arms", 30)


# --------------------------------------------------------------------------- cut order


def _changed_part(before, after):
    kb = {p.kind: p for p in before.parts}
    ka = {p.kind: p for p in after.parts}
    for kind in ("finisher", "circuit", "strength", "warmup", "cooldown"):
        if kind not in ka or kb.get(kind) != ka.get(kind):
            return kind
    return None


def test_cut_order_is_finisher_then_circuit_rounds_then_strength_sets(lib):
    p = plan(lib, "full", 60).plan
    order = {"finisher": 0, "circuit": 1, "strength": 2, "warmup": 3, "cooldown": 3}
    seen = []
    current = p.model_copy(deep=True)
    while True:
        nxt = current.model_copy(deep=True)
        if not cut_once(nxt.parts, lib):
            break
        seen.append(order[_changed_part(current, nxt)])
        current = nxt
    assert seen == sorted(seen), seen
    kinds = [x.kind for x in current.parts]
    assert "finisher" not in kinds
    circuit = next(x for x in current.parts if x.kind == "circuit")
    assert circuit.rounds == 1
    assert all(m.sets == 1 for m, _, _ in strength_groups(next(x for x in current.parts if x.kind == "strength")))
    # warm-up and cool-down shrink to 3 minutes but are never dropped
    for edge in ("warmup", "cooldown"):
        part = next(x for x in current.parts if x.kind == edge)
        assert estimate_part(part, lib) >= 180


def test_shorten_drops_the_finisher_first(lib):
    p = plan(lib, "full", 60).plan
    short = shorten(p, lib, 54)
    assert "finisher" not in [x.kind for x in short.parts]
    assert next(x for x in short.parts if x.kind == "strength") == next(
        x for x in p.parts if x.kind == "strength")
    assert short.minutes <= 55


# --------------------------------------------------------------------------- slots and variety


def test_slots_are_filled_from_their_pools(lib):
    p = plan(lib, "lower", 60).plan
    mains = [lib.get(m.exercise_id).slot for m, _, _ in strength_groups(p.parts[1])]
    assert mains == ["squat", "hinge", "single_leg"]
    assert [lib.get(i).slot for i in moves(p, "circuit")] == ["single_leg", "glute", "core"]


def test_circuit_move_not_repeated_within_7_days(lib):
    base = plan(lib, "upper", 45).plan
    used = moves(base, "circuit")
    hist = History(days=(day(6, focus="upper", moves={m: "circuit" for m in used}),))
    again = plan(lib, "upper", 45, hist=hist).plan
    assert not set(used) & set(moves(again, "circuit"))
    # exactly 7 days later the moves are fresh again
    hist7 = History(days=(day(7, focus="upper", moves={m: "circuit" for m in used}),))
    assert plan(lib, "upper", 45, hist=hist7).plan == base


def test_repeat_allowed_when_the_pool_runs_out(lib):
    pool = [e.id for e in lib.pool("carry")]
    hist = History(days=(day(2, focus="core", moves={i: "circuit" for i in pool}),))
    p = plan(lib, "core", 30, hist=hist).plan
    carry = [i for i in moves(p, "circuit") if lib.get(i).slot == "carry"]
    assert len(carry) == 1 and carry[0] in pool


def test_banned_and_skipped_moves_never_appear(lib):
    lib2 = library(banned=frozenset({"smith_bench_press", "powerblock_bench_press"}))
    for seed in range(20):
        r = build_plan(PlanOptions("upper", 30, skip=frozenset({"ft2_cable_chest_press"})),
                       lib2, History(), Z, ON, seed=seed)
        ids = set(moves(r.plan, "circuit"))
        assert not ids & {"smith_bench_press", "powerblock_bench_press", "ft2_cable_chest_press"}


def test_favorites_come_up_more_often(lib):
    fav = library(favorites=frozenset({"goblet_squat"}))
    counts = {"plain": 0, "fav": 0}
    for seed in range(200):
        for name, library_ in (("plain", lib), ("fav", fav)):
            r = build_plan(PlanOptions("lower", 30), library_, History(), Z, ON, seed=seed)
            counts[name] += "goblet_squat" in moves(r.plan, "circuit")
    assert counts["fav"] > counts["plain"] * 1.5


def test_strength_lift_held_for_two_weeks_then_rotated(lib):
    def hist_with(start_offset):
        days = tuple(day(o, focus="upper", moves={"smith_bench_press": "strength"})
                     for o in range(start_offset, 0, -4))
        return History(days=days)

    held = hist_with(13)
    assert strength_streak(held, ON, "horizontal_push", lib)[0] == "smith_bench_press"
    assert pick_strength("horizontal_push", lib, held, ON, __import__("random").Random(1),
                         set(), frozenset()).id == "smith_bench_press"
    rotated = hist_with(14)
    for seed in range(10):
        ex = pick_strength("horizontal_push", lib, rotated, ON, __import__("random").Random(seed),
                           set(), frozenset())
        assert ex.id != "smith_bench_press" and ex.slot == "horizontal_push"


def test_circuit_uses_at_most_two_stations_plus_treadmill(lib):
    assert stations_ok(["FT2", "bench"], "floor")
    assert stations_ok(["FT2", "bench"], "treadmill")
    assert not stations_ok(["FT2", "bench"], "PowerBlock")
    for focus in ("upper", "lower", "full", "core"):
        for seed in range(30):
            r = build_plan(PlanOptions(focus, 30), lib, History(), Z, ON, seed=seed)
            stations = {lib.get(i).station for i in moves(r.plan, "circuit")} - {"floor", "treadmill"}
            assert len(stations) <= 2, (focus, seed, stations)


# --------------------------------------------------------------------------- recovery


def test_48_hours_between_leg_heavy_days_counting_alpha_fit(lib):
    hist = History(days=(day(1, kind="alpha_fit", focus="full"),))
    assert not legs_ready(hist, ON)
    rec = recommend(hist, ON, OWNER)
    assert rec.focus in ("upper", "core") and "Alpha Fit" in rec.reason
    assert plan(lib, "lower", 45, hist=hist).warnings
    two_days = History(days=(day(2, kind="alpha_fit", focus="full"),))
    assert legs_ready(two_days, ON)
    assert not plan(lib, "lower", 45, hist=two_days).warnings


def test_no_intervals_the_day_before_alpha_fit(lib):
    tomorrow = DayRecord(day=ON + timedelta(days=1), kind="alpha_fit", focus="full")
    for focus in ("full", "core", "upper"):
        r = plan(lib, focus, 60, hist=History(days=(tomorrow,)), intensity="harder")
        zones = {s.zone for part in r.plan.parts for s in part.steps if s.type == "run"}
        assert not zones & {"hard", "sprint"}, (focus, zones)
    normal = plan(lib, "full", 60)
    assert "hard" in {s.zone for part in normal.plan.parts for s in part.steps}


def test_sprints_at_most_once_a_week(lib):
    def zones_of(hist):
        r = plan(lib, "full", 60, hist=hist, intensity="harder")
        return {s.zone for part in r.plan.parts for s in part.steps if s.type == "run"}

    assert "sprint" in zones_of(History())
    recent = History(days=(day(6, focus="full", zones={"sprint"}),))
    assert not sprint_allowed(recent, ON)
    assert "sprint" not in zones_of(recent)
    week_ago = History(days=(day(7, focus="full", zones={"sprint"}),))
    assert "sprint" in zones_of(week_ago)


def test_recommends_the_focus_trained_longest_ago():
    hist = History(days=(day(5, focus="upper"), day(4, focus="core"), day(3, focus="full"),
                         day(9, focus="lower")))
    assert recommend(hist, ON, OWNER).focus == "lower"
    assert recommend(History(), ON, OWNER).focus == "upper"


def test_two_hard_days_in_a_row_means_an_easy_day():
    hist = History(days=(day(2, focus="upper"), day(1, focus="lower")))
    assert hard_days_in_a_row(hist, ON) == 2
    rec = recommend(hist, ON, OWNER)
    assert rec.focus == "core" and rec.intensity == "easier"


def test_rest_weekday_is_flagged():
    sunday = ON + timedelta(days=6)
    assert recommend(History(), sunday, OWNER).rest_day
    assert not recommend(History(), ON, OWNER).rest_day


# --------------------------------------------------------------------------- pace


def test_run_countdown_is_distance_over_speed():
    assert pace.run_seconds(0.5, 7.5) == 240
    assert pace.run_seconds(0.25, 7.4) == 122
    step = pace.distance_run(Z.zones, "moderate", 0.5)
    assert step.target_mph == 7.2 and step.seconds == 250
    assert step.cue == "Run: half a mile at seven point two"


def test_run_speeds_start_at_the_low_end_of_custom_zones(lib):
    zones = PaceZones(moderate=(7.5, 7.8), hard=(8.5, 9.0))
    r = build_plan(PlanOptions("full", 60), lib, History(), replace(Z, zones=zones), ON)
    for part in r.plan.parts:
        for s in part.steps:
            if s.type == "run":
                assert s.target_mph == zones.range(s.zone)[0]
    assert any(s.target_mph == 7.5 for part in r.plan.parts for s in part.steps)


def test_spoken_numbers():
    assert pace.say_speed(7.5) == "seven point five"
    assert pace.say_speed(10.0) == "ten"
    assert pace.say_distance(0.25) == "a quarter mile"


# --------------------------------------------------------------------------- progression


def test_double_progression(lib):
    bench = lib.get("smith_bench_press")      # 6-10, +5
    squat = lib.get("goblet_squat")           # 8-12, +5
    curl = lib.get("powerblock_curl")         # 10-12, +2.5
    d = ON - timedelta(days=3)
    top = (SetRecord(10, 95, 2), SetRecord(10, 95, None), SetRecord(10, 95, 3))
    assert next_target(bench, [(d, top)]).weight_lb == 100
    short = (SetRecord(10, 95, 2), SetRecord(8, 95, 1))
    assert next_target(bench, [(d, short)]).weight_lb == 95
    grinding = (SetRecord(10, 95, 0),)
    assert next_target(bench, [(d, grinding)]).weight_lb == 95
    assert next_target(squat, [(d, (SetRecord(12, 50, 2),))], lib.powerblock).weight_lb == 55
    assert next_target(curl, [(d, (SetRecord(12, 25, 2),))], lib.powerblock).weight_lb == 27.5
    assert next_target(bench, []).weight_lb is None
    # only the latest session counts, and only sets at the working weight
    old = (ON - timedelta(days=10), (SetRecord(10, 80, 3),))
    mixed = (SetRecord(10, 85, 3), SetRecord(10, 95, 2))
    assert next_target(bench, [old, (d, mixed)]).weight_lb == 100


def test_plan_carries_progression_weights(lib):
    # bench held as the main lift (started 5 days ago), every set topped out at 95 lb
    hist = History(days=(day(5, focus="upper", moves={"smith_bench_press": "strength"}),),
                   sets={"smith_bench_press": ((ON - timedelta(days=5), (SetRecord(10, 95, 2),) * 3),)})
    r = build_plan(PlanOptions("upper", 45), lib, hist, Z, ON)
    main = r.plan.parts[1].steps[0]
    assert main.exercise_id == "smith_bench_press"
    assert main.weight_lb == 100


# --------------------------------------------------------------------------- repeatability


def test_same_inputs_and_date_give_the_same_plan(lib):
    a = plan(lib, "full", 60)
    b = plan(lib, "full", 60)
    assert a.plan == b.plan and a.seed == b.seed
    c = build_plan(PlanOptions("full", 60), lib, History(), Z, ON, seed=a.seed + 1)
    assert c.plan != a.plan
    d = build_plan(PlanOptions("full", 60), lib, History(), Z, ON, seed=a.seed)
    assert d.plan == a.plan


def test_swap_options_come_from_the_same_slot(lib):
    p = plan(lib, "upper", 45).plan
    in_plan = {s.exercise_id for part in p.parts for s in part.steps if s.exercise_id}
    for part in p.parts:
        if part.kind not in ("strength", "circuit"):
            continue
        for s in part.steps:
            if s.exercise_id:
                assert len(s.swap_options) == 2
                for o in s.swap_options:
                    assert lib.get(o.exercise_id).slot == lib.get(s.exercise_id).slot
                    assert o.exercise_id not in in_plan
