"""Home gym fit: PowerBlock steps and max, equipment tags, pattern variety, compound main lifts."""

from collections import Counter
from datetime import date, timedelta

import pytest

from app.exercise_library import load_powerblock, load_rows
from app.planner.builder import build_plan
from app.planner.progression import next_target, snap_powerblock
from app.planner.types import EQUIPMENT, STATIONS, History, PaceZones, PlanOptions, PowerBlockLimits, SetRecord
from tests.helpers import library

ON = date(2026, 12, 21)
Z = PaceZones()
D = ON - timedelta(days=3)
PB = PowerBlockLimits()


@pytest.fixture(scope="module")
def lib():
    return library()


def moves(plan, kind=None):
    return [s.exercise_id for p in plan.parts if kind in (None, p.kind) for s in p.steps if s.exercise_id]


# --------------------------------------------------------------------------- PowerBlock steps

def test_snap_goes_to_a_step_the_handles_make():
    assert snap_powerblock(50, PB) == 50
    assert snap_powerblock(52.5, PB, up=True) == 55        # no 52.5 in the 50-70 kit
    assert snap_powerblock(62.5, PB, up=True) == 65
    assert snap_powerblock(61, PB) == 60                    # an odd logged weight: nearest step
    assert snap_powerblock(3, PB) == 5
    assert snap_powerblock(95, PB) == 70                    # never above the max
    assert snap_powerblock(95, PB, up=True) == 70


def test_progression_snaps_and_caps(lib):
    squat = lib.get("goblet_squat")                         # 8-12, +5, PowerBlock
    topped = lambda w: [(D, (SetRecord(12, w, 2),) * 3)]
    assert next_target(squat, topped(50), PB).weight_lb == 55
    assert next_target(squat, topped(60), PB).weight_lb == 65
    t = next_target(squat, topped(67.5), PB)
    assert t.weight_lb == 70 and t.progressed and t.at_max
    t = next_target(squat, topped(70), PB)                  # at the max: more reps, not weight
    assert t.weight_lb == 70 and not t.progressed and t.at_max
    short = [(D, (SetRecord(9, 61, 2),))]
    assert next_target(squat, short, PB).weight_lb == 60    # logged 61 snaps to 60
    assert not next_target(squat, topped(40), PB).at_max


def test_custom_max_is_honored(lib):
    squat = lib.get("goblet_squat")
    capped = PowerBlockLimits(max_lb=50)
    assert capped.usable[-1] == 50
    t = next_target(squat, [(D, (SetRecord(12, 50, 2),))], capped)
    assert t.weight_lb == 50 and t.at_max


def test_non_powerblock_moves_keep_plain_rounding(lib):
    bench = lib.get("smith_bench_press")
    assert next_target(bench, [(D, (SetRecord(10, 95, 2),) * 3)], PB).weight_lb == 100
    assert next_target(bench, [(D, (SetRecord(10, 135, 2),) * 3)], PB).weight_lb == 140


def test_powerblock_config_comes_from_the_yaml(tmp_path):
    cfg = load_powerblock()
    assert cfg.max_lb == 70 and cfg.usable[0] == 5 and cfg.usable[-1] == 70
    assert 52.5 not in cfg.usable and 62.5 not in cfg.usable
    f = tmp_path / "x.yaml"
    f.write_text("powerblock:\n  max_lb: 90\n  steps_lb: [5, 10, 90]\n")
    assert load_powerblock(f).usable == (5.0, 10.0, 90.0)
    f.write_text("exercises: []\n")
    assert load_powerblock(f) == PowerBlockLimits()
    f.write_text("powerblock:\n  max_lb: 2\n  steps_lb: [5]\n")
    with pytest.raises(ValueError):
        load_powerblock(f)


def test_plans_only_suggest_dialable_weights(lib):
    sets = {e.id: ((ON - timedelta(days=4), (SetRecord(12, 69, 2),) * 3),)
            for e in lib.exercises.values() if e.uses_powerblock}
    hist = History(sets=sets)
    for focus in ("upper", "lower", "full", "core"):
        for minutes in (30, 45, 60):
            r = build_plan(PlanOptions(focus, minutes), lib, hist, Z, ON, seed=minutes)
            for p in r.plan.parts:
                for s in p.steps:
                    ex = lib.get(s.exercise_id)
                    if ex and ex.uses_powerblock and s.weight_lb is not None:
                        assert s.weight_lb in PB.usable and s.weight_lb <= 70, (ex.id, s.weight_lb)


# --------------------------------------------------------------------------- catalog

def test_every_move_is_tagged_with_home_equipment_and_a_pattern():
    for r in load_rows():
        assert r["station"] in STATIONS, r["id"]
        assert set(r.get("equipment", [])) <= set(EQUIPMENT), r["id"]
        if r["slot"] not in ("warmup", "stretch"):
            assert r.get("pattern"), r["id"]


def test_requested_moves_exist():
    ids = {r["id"] for r in load_rows()}
    for want in ("cable_fly", "woodchop", "pallof_press", "cable_curl", "single_arm_cable_press",
                 "step_up", "powerblock_split_squat", "renegade_row", "smith_lunge"):
        assert any(want in i for i in ids), want


def test_each_muscle_slot_has_choices_on_more_than_one_piece_of_kit(lib):
    for slot in ("horizontal_push", "vertical_push", "row", "vertical_pull", "squat", "hinge",
                 "single_leg", "glute", "core", "accessory"):
        pool = lib.pool(slot)
        if not pool:
            continue
        assert len(pool) >= 4, slot
        if slot != "vertical_pull":           # at home only the FT2 can pull from overhead
            assert len({e.station for e in pool}) >= 2, slot


# --------------------------------------------------------------------------- session variety

def test_main_lifts_are_compound(lib):
    for focus in ("upper", "lower", "full"):
        for seed in range(40):
            r = build_plan(PlanOptions(focus, 60), lib, History(), Z, ON, seed=seed)
            for s in next(p for p in r.plan.parts if p.kind == "strength").steps:
                ex = lib.get(s.exercise_id)
                if s.type == "lift" and ex.slot != "core":
                    assert ex.compound, (focus, seed, ex.id)


def test_core_day_varies_the_pattern(lib):
    for seed in range(30):
        r = build_plan(PlanOptions("core", 45), lib, History(), Z, ON, seed=seed)
        pats = [lib.get(i).pattern for i in moves(r.plan, "circuit") if lib.get(i).slot == "core"]
        if len(pats) <= 4:
            assert len(set(pats)) == len(pats), (seed, pats)


def test_upper_and_full_always_row_or_pull(lib):
    for focus in ("upper", "full"):
        for minutes in (30, 45, 60):
            for seed in range(20):
                r = build_plan(PlanOptions(focus, minutes), lib, History(), Z, ON, seed=seed)
                slots = Counter(lib.get(i).slot for i in moves(r.plan))
                assert slots["row"] or slots["vertical_pull"], (focus, minutes, seed)
