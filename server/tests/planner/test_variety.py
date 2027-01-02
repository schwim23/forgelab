"""Sessions don't repeat the last ones: not the main lifts, not the moves, and not the muscles where there's a choice.
What someone asks for by name comes first."""

import random
from datetime import date, timedelta

import pytest

from app.coach.shape import DayInput, shape_day
from app.planner import PlanOptions, Structure, build_plan, recommend
from app.planner.builder import plan_moves
from app.planner.limits import Limits
from app.planner.types import DayRecord, History
from app.planner.variety import FOCUS_REGIONS, fresh_foci, regions, take_turns
from tests.helpers import OWNER, library

ON = date(2026, 12, 21)
LIB = library()
WORK = ("strength", "strength_pair", "circuit")


def did(back, focus, kind="own", **moves):
    return DayRecord(ON - timedelta(days=back), kind, focus, moves)


def live(seed, days=70, limits=None, minutes=(30, 45, 45, 60)):
    """Ten weeks of doing what's recommended: each day's record, with its plan's moves."""
    rng, out = random.Random(seed), []
    for i in range(days):
        on = ON + timedelta(days=i)
        if rng.random() < 0.45:
            continue
        hist = History(days=tuple(out))
        mins = rng.choice(minutes)
        s = Structure(mins, limits=limits) if limits else None
        d = shape_day(DayInput(mins, structure=s), LIB, hist, on, recommend(hist, on, OWNER), OWNER, None)
        moves = plan_moves(build_plan(PlanOptions(d.focus, mins, structure=s), d.lib, hist, OWNER, on).plan)
        out.append(DayRecord(on, "own", d.focus, moves,
                             regions=regions(LIB.get(m).slot for m, p in moves.items() if p in ("strength", "circuit"))))
    return out


def test_no_main_lift_or_move_from_the_last_two_sessions():
    repeated = total = 0
    for seed in range(4):
        days = live(seed)
        for i in range(2, len(days)):
            before = days[i - 1].moves.keys() | days[i - 2].moves.keys()
            mains = {m for m, p in days[i].moves.items() if p == "strength"}
            assert not mains & before, (seed, days[i].day)
            work = {m for m, p in days[i].moves.items() if p in WORK}
            repeated, total = repeated + len(work & before), total + len(work)
    assert repeated / total < 0.02, (repeated, total)  # only where a pool has run out


def test_the_muscles_rotate_through_the_week():
    for seed in range(4):
        foci = [d.focus for d in live(seed)]
        assert all(a != b for a, b in zip(foci, foci[1:]))
        assert {*foci} == {"upper", "lower", "full", "core"}
        shared = sum(bool(FOCUS_REGIONS[a] & FOCUS_REGIONS[b]) for a, b in zip(foci, foci[1:]))
        assert shared / len(foci) < 0.3, foci


def test_with_the_legs_left_out_it_still_takes_turns():
    foci = [d.focus for d in live(1, limits=Limits(upper=True))]
    assert all(a != b for a, b in zip(foci, foci[1:])) and {*foci} == {"upper", "core"}


@pytest.mark.parametrize("last, best", [
    (["upper"], {"lower", "core"}), (["upper", "lower"], {"core"}), (["lower", "core"], {"upper", "full"}),
    (["core", "full"], {"upper", "lower"}), (["upper", "core"], {"lower", "full"}), ([], {"upper", "lower", "full", "core"})])
def test_the_focus_that_repeats_least(last, best):  # `last`: oldest first
    hist = History(days=tuple(did(2 * (len(last) - i), f) for i, f in enumerate(last)))
    assert {*fresh_foci(hist, ON, ("upper", "lower", "full", "core"))} == best


def test_it_goes_by_what_was_trained_not_by_the_name():
    legs = DayRecord(ON - timedelta(days=2), "own", "upper", regions=frozenset({"legs"}))
    assert "lower" not in fresh_foci(History(days=(legs,)), ON, ("upper", "lower", "full", "core"))
    assert "upper" not in fresh_foci(History(days=(did(1, "full", "alpha_fit"),)), ON, ("upper", "core"))


def test_a_main_lifts_slot_gives_way_when_it_was_just_trained():
    hist = History(days=(did(2, "full", smith_bench_press="strength", goblet_squat="strength", trx_row="circuit"),))
    assert take_turns("upper", ["horizontal_push", "vertical_pull", "row"], LIB, hist, ON) == [
        "vertical_push", "vertical_pull", "row"]
    assert take_turns("full", ["horizontal_push", "squat", "row"], LIB, hist, ON) == ["vertical_push", "hinge", "row"]
    plan = build_plan(PlanOptions("upper", 45), LIB, hist, OWNER, ON).plan
    slots = [LIB.get(m).slot for m, p in plan_moves(plan).items() if p == "strength"]
    assert slots == ["vertical_push", "vertical_pull"]


HIST = History(days=(
    did(3, "upper", smith_bench_press="strength", wide_grip_pulldown="strength"),
    did(1, "upper", powerblock_bench_press="strength", seated_cable_row="strength")))


def test_a_lift_asked_for_by_name_wins():
    for named in ("smith_bench_press", "powerblock_bench_press", "seated_cable_row"):
        r = build_plan(PlanOptions("upper", 45, structure=Structure(45, lifts=(named,))), LIB, HIST, OWNER, ON)
        moves = plan_moves(r.plan)
        assert moves[named] == "strength" and r.couldnt == []
        others = {m for m, p in moves.items() if p in WORK} - {named}
        assert not others & {m for d in HIST.days for m in d.moves}  # the rest is still varied


def test_areas_asked_for_win_and_their_moves_still_vary():
    s = Structure(60, areas=("horizontal_push", "row"))
    r = build_plan(PlanOptions("upper", 60, structure=s), LIB, HIST, OWNER, ON)
    mains = [m for m, p in plan_moves(r.plan).items() if p == "strength"]
    assert {LIB.get(m).slot for m in mains} == {"horizontal_push", "row"}
    assert not {*mains} & {m for d in HIST.days for m in d.moves}


def test_what_cannot_be_done_is_said():
    s = Structure(45, lifts=("smith_bench_press", "zercher squat"), limits=Limits(avoid=("smith_bench_press",)))
    r = build_plan(PlanOptions("upper", 45, structure=s), LIB, HIST, OWNER, ON)
    assert len(r.couldnt) == 2 and "smith_bench_press" not in plan_moves(r.plan)


class Coach:
    model = "fake"

    def __init__(self, focus, strength=()):
        self.focus, self.strength = focus, list(strength)

    def ask(self, system, payload, schema, max_tokens=0):
        self.payload = payload
        return {"focus": self.focus, "intensity": "standard", "strength": self.strength, "circuit": [], "reason": "x"}


def shaped(coach, **day):
    return shape_day(DayInput(45, **day), LIB, HIST, ON, recommend(HIST, ON, OWNER), OWNER, coach)


def test_the_coach_cannot_repeat_the_last_sessions():
    coach = Coach("upper", ["smith_bench_press"])
    d = shaped(coach)
    assert d.built_by == "ai" and d.focus != "upper" and "repeats the last sessions" in " ".join(d.coach["rule_notes"])
    told = coach.payload["last_sessions"]
    assert [s["focus"] for s in told] == ["upper", "upper"] and "powerblock_bench_press" in told[0]["main_moves"]
    # a pick from the last sessions isn't used, even on the same focus
    d = shaped(coach, focus="upper")
    moves = plan_moves(build_plan(PlanOptions("upper", 45), d.lib, HIST, OWNER, ON).plan)
    assert d.focus == "upper" and "smith_bench_press" not in moves


def test_a_focus_they_asked_for_wins_in_the_field_or_in_the_notes():
    assert shaped(Coach("lower"), focus="upper").focus == "upper"
    assert shaped(Coach("upper"), notes="chest again please").focus == "upper"
    assert shaped(None, focus="upper").focus == "upper"


def test_soreness_does_not_always_end_in_the_same_place():
    after_upper = History(days=(did(1, "upper"),))
    d = shape_day(DayInput(45, soreness=("legs",)), LIB, after_upper, ON, recommend(after_upper, ON, OWNER), OWNER, None)
    assert d.focus == "core"
