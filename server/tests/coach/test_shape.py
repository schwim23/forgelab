"""Shaping the day with the coach mocked: picks are checked, rules still build, fallbacks work."""

from datetime import date, timedelta

import pytest

from app.coach.client import CoachUnavailable
from app.coach.shape import DayInput, settle, shape_day
from app.planner.builder import build_plan
from app.planner.recovery import recommend
from app.planner.types import DayRecord, History, PlanOptions
from tests.helpers import OWNER, library

ON = date(2026, 12, 21)  # Monday
Z = OWNER


class FakeCoach:
    model = "fake"

    def __init__(self, answer):
        self.answer, self.calls = answer, []

    def ask(self, system, payload, schema, max_tokens=4000):
        self.calls.append(payload)
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture(scope="module")
def lib():
    return library()


def shape(lib, coach, hist=History(), **day):
    rec = recommend(hist, ON, OWNER)
    return shape_day(DayInput(**{"minutes": 45, **day}), lib, hist, ON, rec, OWNER, coach, "off")


def build(d, minutes=45, hist=History()):
    r = build_plan(PlanOptions(d.focus, minutes, intensity=d.intensity), d.lib, hist, Z, ON)
    return r.plan, {s.exercise_id for p in r.plan.parts for s in p.steps if s.exercise_id}


def test_no_coach_gives_the_rules_day(lib):
    d = shape(lib, None)
    assert d.built_by == "rules" and d.coach["fallback_reason"] == "off"
    assert d.focus == recommend(History(), ON, OWNER).focus


def test_valid_picks_are_used_and_the_rules_still_build(lib):
    answer = {"focus": "upper", "intensity": "standard", "strength": ["powerblock_bench_press"],
              "circuit": ["cable_fly", "renegade_row"], "reason": "Fresh upper day."}
    coach = FakeCoach(answer)
    d = shape(lib, coach)
    assert d.built_by == "ai" and d.focus == "upper"
    assert set(d.coach["picks"]) == {"powerblock_bench_press", "cable_fly", "renegade_row"}
    plan, moves = build(d)
    assert "powerblock_bench_press" in moves         # nothing held, so the pick is the main lift
    meta = settle(d, moves)
    assert set(meta["used"]) | {x["exercise_id"] for x in meta["dropped"]} >= set(d.coach["picks"])
    assert abs(plan.minutes - 45) <= 2               # time still fitted by the rules
    # the payload carries the catalog, not free text about the person
    p = coach.calls[0]
    assert {"catalog", "minutes", "rules_suggestion"} <= set(p) and len(p["catalog"]) > 50


def test_bad_picks_are_dropped_with_the_rule(lib):
    answer = {"focus": "upper", "intensity": "standard",
              "strength": ["cable_curl", "goblet_squat"],         # isolation; a leg move
              "circuit": ["made_up_move", "cable_fly"], "reason": "x"}
    d = shape(lib, FakeCoach(answer))
    why = {x["exercise_id"]: x["why"] for x in d.coach["dropped"]}
    assert "compound" in why["cable_curl"]
    assert "isn't trained" in why["goblet_squat"]
    assert why["made_up_move"] == "not in the catalog"
    assert d.coach["picks"] == ["cable_fly"]


def test_mostly_invented_ids_fall_back(lib):
    answer = {"focus": "upper", "intensity": "standard", "strength": ["a", "b"], "circuit": ["c", "cable_fly"],
              "reason": "x"}
    d = shape(lib, FakeCoach(answer))
    assert d.built_by == "rules" and "weren't in the catalog" in d.coach["fallback_reason"]


@pytest.mark.parametrize("answer, reason", [
    (CoachUnavailable("timeout"), "timeout"),
    ({"focus": "upper"}, "answer didn't match the schema"),
    ({"focus": "arms", "intensity": "standard", "strength": [], "circuit": [], "reason": ""},
     "unknown focus or intensity"),
])
def test_failures_fall_back_to_rules(lib, answer, reason):
    d = shape(lib, FakeCoach(answer))
    assert d.built_by == "rules" and d.coach["fallback_reason"] == reason


def test_rules_cap_the_coach(lib):
    legs_yesterday = History(days=(DayRecord(day=ON - timedelta(days=1), kind="own", focus="lower"),))
    answer = {"focus": "lower", "intensity": "harder", "strength": [], "circuit": [], "reason": "x"}
    d = shape(lib, FakeCoach(answer), hist=legs_yesterday, energy=2)
    assert d.focus != "lower"                         # 48 hours between leg days
    assert d.intensity == "easier"                    # low energy
    # a focus you named beats the coach's
    d = shape(lib, FakeCoach(dict(answer, focus="core", intensity="standard")), focus="upper")
    assert d.focus == "upper"


def test_rules_day_avoids_what_is_sore(lib):
    d = shape(lib, None, soreness=("chest", "shoulders"))
    assert d.focus != "upper"
