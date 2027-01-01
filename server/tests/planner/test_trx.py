"""TRX: its moves are there only with the straps, mixed in with the rest, and kept out by limits like any other."""

from collections import Counter
from dataclasses import replace
from datetime import date, timedelta

import pytest

from app.planner import PlanOptions, Structure, build_plan
from app.planner.limits import Limits, broken, excluded, find_moves, read, restrict
from app.planner.short import ShortOptions, build_short
from app.planner.structure import find_move
from app.planner.types import FOCI, KIT, SLOTS, History, Library
from app.profiles import apply_profile, cardio_mode
from tests.helpers import OWNER, fake_history, library, migration_0009
from tests.planner.checks import violations

ON, HOME = date(2026, 12, 21), migration_0009().HOME
OFF = library()
ALL = replace(OFF, kit=None)
HAVE = apply_profile(ALL, {**HOME, "trx": True}, away=False)
TRX = frozenset(e.id for e in OFF.exercises.values() if "TRX" in e.equipment)
HIST = fake_history(HAVE, ON - timedelta(weeks=8))


def ids(plan):
    """Every move in it, the swaps it offers included."""
    return {i for p in plan.parts for s in p.steps for i in (s.exercise_id, *(o.exercise_id for o in s.swap_options)) if i}


def main_moves(plan):
    return [s.exercise_id for p in plan.parts if p.kind in ("strength", "circuit") for s in p.steps if s.exercise_id]


def plans(lib, minutes=(30, 45, 60), seeds=12, history=History(), structure=None):
    for focus in FOCI:
        for m in minutes:
            for seed in range(seeds):
                opts = PlanOptions(focus, m, cardio=cardio_mode(lib.kit),
                                   structure=structure and replace(structure, minutes=m))
                yield opts, build_plan(opts, lib, history, OWNER, ON, seed=seed)


def shorts(lib, seeds=12):
    for kind, style in (("quick", "strength"), ("quick", "circuit"), ("quick", "bursts"), ("stretch", "reset")):
        for day in range(seeds):
            yield build_short(ShortOptions(kind, style, cardio=cardio_mode(lib.kit)), lib, History(), OWNER,
                              ON + timedelta(days=day)).plan


def test_the_moves_cover_the_body():
    slots = Counter(OFF.get(i).slot for i in TRX)
    assert set(slots) == set(SLOTS) - {"carry", "warmup", "stretch", "burst"} and len(TRX) >= 25
    for i in TRX:
        e = OFF.get(i)
        assert e.name.startswith("TRX ") and e.station == "TRX" and e.equipment == ("TRX",) and e.kit == {"trx"}
        assert not e.weighted and len(e.cues) == 3 and "travel" not in e.tags, i


@pytest.mark.parametrize("lib", [
    OFF, ALL, apply_profile(ALL, {}), apply_profile(ALL, {"bands": True, "bike": True}),
    apply_profile(ALL, {**HOME, "gear": ["TRX straps"]}, away=False),  # only a name to read, as before
], ids=["home", "never filled in", "room", "bands", "only in gear"])
def test_without_the_straps_there_is_no_trx(lib):
    assert not TRX & {e.id for s in SLOTS for e in lib.pool(s)}
    for _, r in plans(lib, seeds=5):
        assert not TRX & ids(r.plan)
    for plan in shorts(lib):
        assert not TRX & ids(plan)
    assert find_move("TRX row", lib, "upper") == (None, "it needs equipment that isn't there")


def test_plans_without_the_straps_are_the_same_as_before_they_existed():
    before = replace(OFF, exercises={k: e for k, e in OFF.exercises.items() if k not in TRX})
    assert isinstance(before, Library) and len(before.exercises) == len(OFF.exercises) - len(TRX)
    for lib, old in ((OFF, before), (apply_profile(OFF, {"bench": "flat"}), apply_profile(before, {"bench": "flat"}))):
        for (_, a), (_, b) in zip(plans(lib, seeds=4), plans(old, seeds=4), strict=True):
            assert a.plan == b.plan


def test_with_the_straps_they_take_turns_with_the_other_moves():
    used, plans_with, n = Counter(), 0, 0
    for opts, r in plans(HAVE, seeds=25):
        got = main_moves(r.plan)
        used.update(got)
        plans_with += bool(TRX & set(got))
        n += 1
        assert violations(r.plan, opts, HAVE, History(), ON, OWNER.zones, r.warnings) == []
    share = sum(c for i, c in used.items() if i in TRX) / used.total()
    assert 0.1 < share < 0.6, share
    assert 0.3 < plans_with / n, plans_with / n
    assert len(TRX & set(used)) >= 20, TRX - set(used)
    assert any(TRX & ids(p) for p in shorts(HAVE))


def test_the_variety_rules_hold_with_them():
    for opts, r in plans(HAVE, seeds=6, history=HIST):
        assert violations(r.plan, opts, HAVE, HIST, ON, OWNER.zones, r.warnings) == []
        circuit = [s.exercise_id for p in r.plan.parts if p.kind == "circuit" for s in p.steps if s.exercise_id]
        assert len({HAVE.get(i).station for i in circuit} - {"floor", "treadmill"}) <= 2
    done = {i for d in HIST.days for i in d.moves}
    assert done & TRX and done - TRX


def test_the_light_ones_are_not_main_lifts_next_to_weights():
    for _, r in plans(HAVE, minutes=(60,), seeds=40):
        for p in r.plan.parts:
            if p.kind == "strength":
                lifts = [HAVE.get(s.exercise_id) for s in p.steps if s.type == "lift"]
                assert all(e.compound for e in lifts if e.slot != "core"), [e.id for e in lifts]


def test_a_place_with_only_the_straps():
    lib = apply_profile(ALL, {"trx": True})
    for opts, r in plans(lib, minutes=(20, 30, 45), seeds=6):
        assert violations(r.plan, opts, lib, History(), ON, OWNER.zones, r.warnings) == []
        assert all(lib.get(i).kit <= {"trx"} for i in ids(r.plan))


@pytest.mark.parametrize("limits", [
    Limits(no_impact=True), Limits(no_running=True), Limits(upper=True), Limits(seated=True),
    Limits(avoid=tuple(sorted(TRX))), Limits(no_impact=True, upper=True, avoid=("trx_row", "trx_push_up")),
], ids=["no impact", "no running", "upper", "seated", "no TRX", "several"])
def test_limits_hold_with_the_straps(limits):
    out, left, used = excluded(HAVE, limits), restrict(HAVE, limits), set()
    for focus in limits.foci:
        for seed in range(12):
            r = build_plan(PlanOptions(focus, 45, structure=Structure(45, limits=limits)), left, History(), OWNER, ON, seed=seed)
            assert broken(r.plan, HAVE, limits) == [] and not out & ids(r.plan)
            used |= ids(r.plan) & TRX
    legs = {i for i in TRX if HAVE.get(i).slot in ("squat", "hinge", "single_leg", "glute")}
    if limits.upper:
        assert legs <= out and not legs & used
    if limits.seated:
        assert TRX - out == {"trx_kneeling_fallout"}  # the rest stand, or have their feet in the straps
    assert bool(used) == (not TRX <= out)


def test_their_words_for_it():
    assert set(find_moves("TRX", HAVE)) == set(find_moves("suspension straps", HAVE)) == TRX
    assert read("no TRX today", HAVE) == (Limits(avoid=tuple(sorted(TRX))), True)
    assert {"trx_pike", "trx_pike_push_up"} <= set(find_moves("pikes", HAVE))
    assert "trx_kneeling_fallout" in find_moves("kneeling", HAVE)
    assert find_move("TRX rows", HAVE, "upper")[0].id == "trx_row"
    for plain in ("row", "curl", "reverse lunge", "plank", "chest press"):  # not TRX unless they say so
        assert "TRX" not in find_move(plain, HAVE, "full")[0].equipment, plain


def test_trx_is_kit_a_profile_can_have():
    assert "trx" in KIT and "trx" in HAVE.kit and "trx" not in OFF.kit
