"""Travel mode in the planner: profiles filter the catalog, cardio adapts, rules still hold."""

from datetime import date

import pytest

from app.coach.describe import from_answer, read_keywords
from app.planner.builder import build_plan
from app.planner.types import History, PlanOptions
from app.profiles import apply_profile, cardio_mode, coverage, dumbbell_limits, items_to_kit
from tests.helpers import OWNER, library
from tests.planner.checks import violations

ON = date(2026, 12, 21)
Z = OWNER
ROOM = {"dumbbells": None, "bench": "none"}
HOTEL = {"dumbbells": {"min_lb": 5, "max_lb": 50, "step_lb": 5}, "cable": True, "treadmill": True,
         "bench": "flat"}
BIKE_BANDS = {"bike": True, "bands": True}


@pytest.fixture(scope="module")
def home():
    return library()


def moves(plan, kind=None):
    return [s for p in plan.parts if kind in (None, p.kind) for s in p.steps if s.exercise_id]


def build(lib, focus, minutes, seed=None, hist=History()):
    opts = PlanOptions(focus, minutes, cardio=cardio_mode(lib.kit if lib.away else None))
    return build_plan(opts, lib, hist, Z, ON, seed=seed), opts


def test_kit_and_dumbbell_steps():
    assert items_to_kit(HOTEL) == {"dumbbells", "cable", "treadmill", "bench"}
    assert items_to_kit({"bench": "adjustable"}) == {"bench", "adjustable_bench"}
    assert items_to_kit(ROOM) == frozenset()
    assert dumbbell_limits(HOTEL).usable == tuple(float(x) for x in range(5, 55, 5))
    assert dumbbell_limits({"dumbbells": {"min_lb": 2.5, "max_lb": 12.5, "step_lb": 2.5}}).usable[-1] == 12.5
    assert dumbbell_limits({"dumbbells": {"min_lb": 5, "max_lb": 52, "step_lb": 5}}).usable[-2:] == (50, 52)
    assert cardio_mode(None) == "treadmill"
    assert cardio_mode(frozenset({"bike"})) == "bike" and cardio_mode(frozenset()) == "bodyweight"


def test_home_keeps_the_home_gym(home):
    assert not home.away and cardio_mode(home.kit) == "treadmill"  # the bike is for whole classes
    # its checklist covers every move in the catalog that isn't for travel or the straps: nothing was lost by writing it down
    assert all(home.usable(e) for e in home.exercises.values() if "travel" not in e.tags and "TRX" not in e.equipment)
    for slot in ("row", "horizontal_push", "accessory"):
        assert all("travel" not in e.tags and "bands" not in e.equipment for e in home.pool(slot))


@pytest.mark.parametrize("items", [ROOM, HOTEL, BIKE_BANDS])
def test_every_slot_has_a_move_on_every_profile(home, items):
    gaps = [s for s, n in coverage(apply_profile(home, items)).items() if n == 0]
    assert not gaps, gaps


@pytest.mark.parametrize("items, mode", [(ROOM, "bodyweight"), (HOTEL, None), (BIKE_BANDS, "bike")])
def test_travel_plans_use_only_that_kit_and_follow_the_rules(home, items, mode):
    lib = apply_profile(home, items)
    have = lib.kit | ({"bench"} if "adjustable_bench" in lib.kit else set())
    for focus in ("upper", "lower", "full", "core"):
        for minutes in (20, 30, 45):
            for seed in range(8):
                r, opts = build(lib, focus, minutes, seed)
                for s in moves(r.plan):
                    ex = lib.get(s.exercise_id)
                    assert ex.kit <= have, (items, ex.id)
                    assert "PowerBlock" not in s.name
                    for o in s.swap_options:
                        assert lib.get(o.exercise_id).kit <= have
                runs = [s for p in r.plan.parts for s in p.steps if s.type == "run"]
                assert runs and all(s.mode == mode for s in runs)
                if mode:
                    assert all(s.target_mph is None and s.seconds for s in runs)
                # same structure: warm-up, circuit, cool-down with stretches
                kinds = [p.kind for p in r.plan.parts]
                assert kinds[0] == "warmup" and kinds[-1] == "cooldown" and "circuit" in kinds
                assert any(s.type == "stretch" for s in r.plan.parts[-1].steps)
                assert abs(r.plan.minutes - minutes) <= 2, (focus, minutes, r.plan.minutes)
                assert violations(r.plan, opts, lib, History(), ON, Z.zones, r.warnings) == []


def test_travel_dumbbell_weights_snap_to_the_rack(home):
    from datetime import timedelta

    from app.planner.types import SetRecord

    lib = apply_profile(home, HOTEL)
    hist = History(sets={"goblet_squat": ((ON - timedelta(days=3), (SetRecord(12, 60, 2),) * 3),)})
    r, _ = build(lib, "lower", 30, seed=1, hist=hist)
    for s in moves(r.plan):
        if lib.get(s.exercise_id).uses_powerblock and s.weight_lb is not None:
            assert s.weight_lb in lib.powerblock.usable and s.weight_lb <= 50


def test_twenty_minutes_at_home_too(home):
    r, opts = build(home, "upper", 20)
    assert abs(r.plan.minutes - 20) <= 2
    assert violations(r.plan, opts, home, History(), ON, Z.zones, r.warnings) == []


# --------------------------------------------------------------------------- quick setup, no AI

@pytest.mark.parametrize("text, expect", [
    ("Small hotel gym: dumbbells 5-50, a treadmill, a flat bench and a cable crossover",
     dict(dumbbells=(5, 50, 5), treadmill=True, cable=True, bench="flat")),
    ("Peloton bike and some bands in the room", dict(dumbbells=None, bike=True, bands=True)),
    ("Dumbbells up to 30 kg in 2.5 steps, adjustable bench, Smith machine",
     dict(dumbbells=(5, 65, 2.5), bench="adjustable", smith=True)),
    ("TRX straps on the door and a bike", dict(trx=True, bike=True, bands=False)),
    ("A suspension trainer and resistance bands", dict(trx=True, bands=True)),
    ("Nothing, just my room", dict(trx=False, dumbbells=None, treadmill=False, bench="none")),
])
def test_keyword_reader(text, expect):
    items, _ = read_keywords(text)
    for k, v in expect.items():
        got = getattr(items, k)
        if k == "dumbbells":
            got = None if got is None else (got.min_lb, got.max_lb, got.step_lb)
        assert got == v, (k, got)


def test_keyword_reader_notes_what_it_cannot_use():
    _, unclear = read_keywords("treadmill, kettlebells and a rowing machine")
    assert "kettlebell" in unclear and "rowing" in unclear


def test_coach_answer_is_checked():
    ok = from_answer({"dumbbells_min_lb": 5, "dumbbells_max_lb": 50, "dumbbells_step_lb": 4,
                      "cable": True, "bench": "flat"})
    assert ok.dumbbells.step_lb == 5 and ok.cable
    assert from_answer({"dumbbells_max_lb": 0}).dumbbells is None
    with pytest.raises(ValueError):
        from_answer({"dumbbells_min_lb": 40, "dumbbells_max_lb": 20})
    with pytest.raises(ValueError):
        from_answer({"dumbbells_max_lb": 500})
