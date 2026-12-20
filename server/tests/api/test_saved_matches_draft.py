"""What's saved from build_workout is what was shown: the same plan, field by field, however the saving is asked for."""

import pytest
from sqlalchemy import select

from app.db import new_session
from app.mcp_server import workout
from app.models import PlanRow
from app.planner.types import Part, Plan, Step, SwapOption
from tests.api.test_claude_workouts import saved
from tests.api.test_coach_api import DAY, FakeCoach
from tests.api.test_mcp import ANA, OWNER, call, key_for, mcp, settings  # noqa: F401
from tests.api.test_mcp_write import plans

SCOPES = ("forgelab:read", "forgelab:write")
UPPER = DAY
LOWER = {**DAY, "focus": "lower", "strength": [], "circuit": []}


@pytest.fixture
def key():
    return key_for(OWNER, SCOPES)


def coach(monkeypatch, *answers):
    fake = FakeCoach(answers)
    monkeypatch.setattr(workout, "get_coach", lambda: fake)
    return fake


# Between them, the steps set every field a step has, and the plan every field of its own.
EVERYTHING = Plan(focus="upper", minutes=42, exact=True, style="circuit", why="You slept badly", parts=[
    Part(kind="warmup", minutes=5, rounds=1, steps=[
        Step(type="run", name="Incline walk", cue="Tall, short steps", seconds=80, zone="walk", target_mph=3.5, incline_pct=8),
        Step(type="run", name="Bike", seconds=60, zone="easy", mode="bike")]),
    Part(kind="circuit", minutes=30, rounds=3, steps=[
        Step(type="lift", exercise_id="single_arm_cable_row", name="Single-arm cable row", cue="Elbow to hip", sets=3,
             reps_low=10, reps_high=12, weight_lb=27.5, side="left",
             swap_options=[SwapOption(exercise_id="seated_cable_row", name="Seated cable row")]),
        Step(type="rest", name="Rest", seconds=45)]),
    Part(kind="run", minutes=7, rounds=1, steps=[
        Step(type="run", name="Run", distance_mi=0.75, zone="moderate", target_mph=7.2, incline_pct=1, seconds=375)]),
    Part(kind="cooldown", minutes=1, steps=[Step(type="stretch", name="Pigeon stretch", seconds=30, side="right")])])


def differences(a, b, at="plan"):
    """Every place two plans differ, by name."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted(a.keys() | b.keys()) for d in differences(a.get(k, "missing"), b.get(k, "missing"), f"{at}.{k}")]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [d for i, (x, y) in enumerate(zip(a, b)) for d in differences(x, y, f"{at}[{i}]")]
    return [] if a == b else [f"{at}: {a!r} -> {b!r}"]


def test_every_field_of_every_step_is_saved(client, auth, mcp, key, monkeypatch):  # noqa: F811
    steps = [s for p in EVERYTHING.parts for s in p.steps]
    unset = {n for n, f in Step.model_fields.items()
             if all(getattr(s, n) == f.get_default(call_default_factory=True) for s in steps)}
    unset |= {n for n, f in Plan.model_fields.items() if getattr(EVERYTHING, n) == f.default}
    unset |= {n for n, f in Part.model_fields.items() if all(getattr(p, n) == f.default for p in EVERYTHING.parts)}
    assert unset == set()  # a new field has to be added above
    build_day = workout.build_day

    def with_everything(*args):
        row = build_day(*args)
        row.plan_json = EVERYTHING.model_dump(mode="json")
        return row

    monkeypatch.setattr(workout, "build_day", with_everything)
    shown = call(mcp, "build_workout", key, minutes=45, focus="upper")
    draft = workout.drafts.get(OWNER, shown["workout_id"]).plan["plan_json"]
    assert differences(EVERYTHING.model_dump(mode="json"), draft) == []
    kept = call(mcp, "build_workout", key, workout_id=shown["workout_id"], save=True)
    assert differences(shown["sections"], kept["sections"]) == []
    assert (shown["sections"][0]["moves"][0]["incline_pct"], shown["sections"][0]["moves"][0]["mph"]) == (8, 3.5)
    with new_session(OWNER) as db:
        assert differences(draft, db.scalar(select(PlanRow)).plan_json) == []
    [listed] = saved(client, auth)
    assert differences(draft, listed["plan"]) == []
    assert differences(draft, client.get(f"/plans/{shown['workout_id']}", headers=auth).json()["plan"]) == []


def keeps_the_one_shown(client, auth, shown, kept):
    assert (kept["workout_id"], kept["saved"]) == (shown["workout_id"], True)
    assert differences(shown["sections"], kept["sections"]) == []
    [listed] = saved(client, auth)
    assert listed["id"] == shown["workout_id"]
    draft = workout.drafts.get(OWNER, shown["workout_id"]).plan["plan_json"]
    assert differences(draft, listed["plan"]) == []


# The bug: anything said along with `save` built it again and saved that, which nobody had seen. The coach can answer the same
# question differently, and any detail given again, true or not, changed the dice: the first of these lost its 8% incline walk
# for a jog.
@pytest.mark.parametrize("asked, with_id, again", [
    ({"minutes": 40, "focus": "upper"}, True, {"circuit": True, "strength": False}),  # as it already is
    ({"minutes": 40}, True, {"minutes": 40}),
    ({"minutes": 40}, True, {"minutes": 40, "focus": "upper", "location": "Home", "notes": " "}),  # as it was settled
    ({"minutes": 40}, False, {"minutes": 40}),
    ({"minutes": 40, "notes": "Slept badly"}, False, {"minutes": 40, "focus": "any", "notes": "slept  badly"}),
    ({"run_miles": 2, "circuit": False, "lifts": ["Face pull"], "sore": ["chest", "core"]}, True,
     {"run_miles": 2, "run_type": "steady", "circuit": False, "lifts": ["face pull"], "sore": ["core", "chest"]}),
])
def test_asking_again_with_save_keeps_the_one_shown(client, auth, mcp, key, monkeypatch, asked, with_id, again):  # noqa: F811
    fake = coach(monkeypatch, UPPER, LOWER)
    shown = call(mcp, "build_workout", key, **asked)
    if asked.get("minutes") == 40 and "notes" not in asked:
        assert any(m["incline_pct"] == 8 for m in shown["sections"][0]["moves"])
    kept = call(mcp, "build_workout", key, **again, save=True, name="Friday",
                **({"workout_id": shown["workout_id"]} if with_id else {}))
    keeps_the_one_shown(client, auth, shown, kept)
    assert kept["name"] == "Friday" and len(fake.calls) == 1  # and no second paid call


@pytest.mark.parametrize("change", [{"minutes": 60}, {"strength": True}, {"circuit": False}])
def test_a_real_change_is_a_new_one_to_look_at_first(client, auth, mcp, key, change):  # noqa: F811
    shown = call(mcp, "build_workout", key, minutes=40, focus="upper")
    new = call(mcp, "build_workout", key, workout_id=shown["workout_id"], save=True, **change)
    assert new["workout_id"] != shown["workout_id"] and not new["saved"] and "Not saved yet" in new["note"]
    assert plans() == []
    kept = call(mcp, "build_workout", key, workout_id=new["workout_id"], save=True)
    keeps_the_one_shown(client, auth, new, kept)


def test_another_request_or_another_person_gets_their_own(client, auth, member, mcp, key):  # noqa: F811
    ana = member()
    shown = call(mcp, "build_workout", key, minutes=40, focus="upper")
    hers = call(mcp, "build_workout", key_for(ANA, SCOPES), minutes=40, focus="upper", save=True)
    assert hers["workout_id"] != shown["workout_id"]
    assert [p["id"] for p in saved(client, ana)] == [hers["workout_id"]] and saved(client, auth) == []
    # left out this time, so it isn't the same request
    other = call(mcp, "build_workout", key, minutes=40, save=True)
    assert other["workout_id"] != shown["workout_id"]
    # and once it's saved, asking again is asking for another
    call(mcp, "build_workout", key, minutes=40, save=True)
    assert len(saved(client, auth)) == 2
