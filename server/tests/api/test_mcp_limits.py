"""build_workout with limits: they hold in what's shown, what's saved and the swaps later, and only for that person."""

import pytest

from app.coach.client import CoachUnavailable
from app.mcp_server import workout
from app.planner.limits import IMPACT, SEATED
from tests.api.test_claude_workouts import saved, steps
from tests.api.test_coach_api import DAY, FakeCoach
from tests.api.test_mcp import ANA, OWNER, call, key_for, mcp, rpc, settings  # noqa: F401
from tests.api.test_mcp_write import error, plans

NOTHING = {"no_running": False, "no_impact": False, "seated_only": False, "upper_body_only": False, "cardio": "any",
           "avoid": [], "not_done": []}
SCOPES = ("forgelab:read", "forgelab:write")


@pytest.fixture
def key():
    return key_for(OWNER, SCOPES)


@pytest.fixture
def hers(member):
    member()
    return key_for(ANA, SCOPES)


@pytest.fixture
def coach(monkeypatch):
    """Answers with the next of `answers`; the last one stays."""
    def use(*answers):
        fake = FakeCoach(answers)
        monkeypatch.setattr(workout, "get_coach", lambda: fake)
        return fake
    return use


@pytest.fixture(autouse=True)
def usual(coach):
    return coach(DAY)


def moves(out):
    return [m for s in out["sections"] for m in s["moves"]]


def jogs(out):
    """Anything faster than a walk, wherever it is."""
    return [m["name"] for m in moves(out) if m["type"] == "run" and m["pace"] != "walk" and not m["name"].startswith("Bike")]


def test_remove_the_jogging(client, auth, mcp, key):  # noqa: F811
    for args in ({"no_running": True}, {"run_type": "none"}, {"run": False}, {"limits": "Remove the jogging"},
                 {"notes": "no jogging today"}):
        for focus in ("upper", "full", "core"):
            out = call(mcp, "build_workout", key, minutes=60, focus=focus, **args)
            assert jogs(out) == [] and out["couldnt_do"] == [], (args, focus, jogs(out), out["couldnt_do"])
            assert "No running." in out["description"]
    assert out["kept_out"] == ["No running or jogging, warm-up and cool-down included"]
    # and from one they've seen, a run asked for included
    first = call(mcp, "build_workout", key, minutes=45, run_type="steady", run_miles=2)
    assert jogs(first)
    second = call(mcp, "build_workout", key, workout_id=first["workout_id"], no_running=True)
    assert jogs(second) == [] and second["couldnt_do"] == []


def test_exact_speeds(mcp, key):  # noqa: F811
    out = call(mcp, "build_workout", key, minutes=50, focus="upper", run_type="intervals", run_mph=5.7, walk_mph=3.1)
    [part] = [s for s in out["sections"] if s["kind"] == "run"]
    assert [m["mph"] for m in part["moves"]] == [5.7, 3.1] and out["couldnt_do"] == []
    assert {m["mph"] for m in moves(out) if m["pace"] == "walk"} == {3.1}
    out = call(mcp, "build_workout", key, minutes=50, focus="upper", run_type="walk", run_miles=1, walk_mph=2.4,
               no_running=True)
    [part] = [s for s in out["sections"] if s["kind"] == "run"]
    assert [(m["mph"], m["distance_mi"]) for m in part["moves"]] == [(2.4, 1)] and jogs(out) == []
    out = call(mcp, "build_workout", key, minutes=45, notes="run at 5.5 mph")
    assert any("run_mph" in c for c in out["couldnt_do"])


def test_limits_in_their_own_words_go_to_the_coach_and_hold(client, auth, mcp, key, coach):  # noqa: F811
    text = "my wrist is acting up when it bends back"
    out_ids = ["powerblock_bench_press", "warmup_push_up", "cat_cow", "plank", "cobra", "made_up"]
    fake = coach({**DAY, "limits": {**NOTHING, "avoid": out_ids, "not_done": ["I can't change the grip on the rows."]}})
    for focus in ("upper", "core"):
        out = call(mcp, "build_workout", key, minutes=60, focus=focus, limits=text, save=True)
        asked = fake.calls[-1]
        assert asked["limits_in_their_words"] == text and {"cat_cow", "cobra"} <= {m["id"] for m in asked["also_used"]}
        assert out["couldnt_do"] == ["I can't change the grip on the rows."] and "Plank" in out["kept_out"][0]
        plan = next(p for p in saved(client, auth) if p["id"] == out["workout_id"])
        there = {i for s in steps(plan) for i in (s["exercise_id"], *(o["exercise_id"] for o in s["swap_options"]))}
        assert not there & set(out_ids)
        # the phone's later swaps keep to them too
        for pi, part in enumerate(plan["plan"]["parts"]):
            for si, s in enumerate(part["steps"]):
                if part["kind"] in ("strength", "circuit") and s["type"] in ("lift", "hold"):
                    r = client.post(f"/plans/{plan['id']}/swap", headers=auth, json={"item_id": f"{pi}.{si}"}).json()
                    assert not {o["exercise_id"] for o in r["options"]} & set(out_ids)
    # the words themselves aren't kept
    assert all(text not in str(p.options) + str(p.coach) + str(p.plan_json) for p in plans())


def test_what_the_coach_read_holds_through_changes(mcp, key, coach):  # noqa: F811
    coach({**DAY, "limits": {**NOTHING, "no_impact": True, "avoid": ["plank", "side_plank"]}}, {**DAY, "limits": NOTHING}, DAY)
    first = call(mcp, "build_workout", key, minutes=45, limits="something the rules can't read at all")
    again = call(mcp, "build_workout", key, workout_id=first["workout_id"], minutes=60, limits="no lunges")
    assert "Side plank" in str(again["kept_out"]) and "No jumping or hopping" in again["kept_out"]
    assert "lunge" in str(again["kept_out"])
    # a client that fills in every field says nothing by it
    filled = call(mcp, "build_workout", key, workout_id=again["workout_id"], minutes=45, limits="", avoid=[], no_running=False,
                  no_impact=False, seated_only=False, upper_body_only=False)
    assert filled["kept_out"] == again["kept_out"]
    assert call(mcp, "build_workout", key, minutes=45)["kept_out"] == []  # a new one starts without


def test_without_the_coach_it_says_what_it_could_not_read(mcp, key, coach):  # noqa: F811
    coach(CoachUnavailable("timeout"))
    out = call(mcp, "build_workout", key, minutes=60, focus="full", limits="I sprained my knee last month")
    assert out["built_by"] == "rules" and jogs(out) == []  # an injury there means nothing that pounds on it
    assert any("couldn't read them (timeout)" in c for c in out["couldnt_do"])
    out = call(mcp, "build_workout", key, minutes=60, focus="full", limits="I sprained my knee last month", no_running=False)
    assert jogs(out) == []  # false is how some clients say nothing
    out = call(mcp, "build_workout", key, minutes=60, limits="no running, no lunges", avoid=["zercher squat"])
    assert "Lunge" in str(out["kept_out"]) or "lunge" in str(out["kept_out"])
    assert any(c.startswith("zercher squat: no move here") for c in out["couldnt_do"])
    assert call(mcp, "build_workout", key, minutes=60, limits="no running, no lunges")["couldnt_do"] == []


def test_seated_upper_body_and_the_bike(mcp, key, coach):  # noqa: F811
    names = {}
    from app.exercise_library import load_rows
    for r in load_rows():
        names.setdefault(r["name"], set()).add(r["id"])
    coach({**DAY, "focus": "lower", "strength": ["goblet_squat"], "circuit": ["jump_squat"]})
    out = call(mcp, "build_workout", key, minutes=45, seated_only=True, focus="lower")
    assert out["focus"] in ("upper", "core") and any(c.startswith("Lower body: ") for c in out["couldnt_do"])
    for m in moves(out):
        if m["type"] not in ("run", "rest"):
            assert names[m["name"].removeprefix("Light ramp set: ")] & SEATED, m["name"]
        assert m["type"] != "run" or m["name"].startswith("Bike")
    out = call(mcp, "build_workout", key, minutes=45, upper_body_only=True)
    assert out["focus"] in ("upper", "core") and out["couldnt_do"] == [] and not [m for m in moves(out) if m["type"] == "run"]
    out = call(mcp, "build_workout", key, minutes=60, focus="full", cardio="bike", no_running=True, no_impact=True)
    rides = [m for m in moves(out) if m["type"] == "run"]
    assert rides and all(m["name"].startswith("Bike") and m["mph"] is None for m in rides) and out["couldnt_do"] == []
    assert not {i for m in moves(out) for i in names.get(m["name"], ())} & IMPACT


def test_a_run_and_no_running_is_asked_about(mcp, key):  # noqa: F811
    assert "Ask them which" in error(mcp, "build_workout", key, no_running=True, run_type="steady")
    assert "Ask them which" in error(mcp, "build_workout", key, limits="no jogging", run_miles=2)
    assert "Pick one" in error(mcp, "build_workout", key, run_type="none", run_mph=5)
    # a run they ask for stands next to an injury: they know
    out = call(mcp, "build_workout", key, minutes=45, limits="sore ankle", run_type="steady", run_mph=4)
    assert jogs(out)


def test_saving_the_same_request_saves_the_one_shown(client, auth, mcp, key):  # noqa: F811
    args = {"minutes": 45, "limits": "no lunges", "no_running": True, "avoid": ["planks"]}
    shown = call(mcp, "build_workout", key, **args)
    kept = call(mcp, "build_workout", key, **args, save=True)
    assert kept["saved"] and kept["workout_id"] == shown["workout_id"] and kept["sections"] == shown["sections"]
    other = call(mcp, "build_workout", key, workout_id=shown["workout_id"], avoid=["overhead"], save=True)
    assert not other["saved"]  # a new limit makes another workout, to be seen first


def test_one_persons_limits_never_touch_anothers(client, auth, mcp, key, hers, coach):  # noqa: F811
    same = {"minutes": 60, "focus": "full"}
    before = call(mcp, "build_workout", hers, **same)
    fake = coach({**DAY, "limits": {**NOTHING, "seated_only": True, "avoid": ["goblet_squat"]}}, DAY)
    mine = call(mcp, "build_workout", key, **same, limits="nothing standing", no_running=True, save=True)
    assert jogs(mine) == [] and mine["kept_out"]
    after = call(mcp, "build_workout", hers, **same)
    assert after["sections"] == before["sections"] and after["kept_out"] == [] and jogs(after)
    assert "limits_in_their_words" not in fake.calls[-1] and "limits_applied" not in fake.calls[-1]
    assert "isn't here any more" in error(mcp, "build_workout", hers, workout_id=mine["workout_id"], minutes=30)
    # the app's own workouts, theirs included, are as they were: nothing is remembered
    plan = client.post("/plans", headers=auth, json={"focus": "full", "minutes": 60}).json()
    assert any(s["type"] == "run" and s["zone"] != "walk" for s in steps(plan))
    assert len(plans(OWNER)) == 2 and plans(2) == []


def test_the_tool_says_how(mcp, key):  # noqa: F811
    tools = {t["name"]: t for t in rpc(mcp, "tools/list", {}, key).json()["result"]["tools"]}
    tool = tools["build_workout"]
    assert {"limits", "no_running", "no_impact", "seated_only", "upper_body_only", "cardio", "avoid", "run_mph",
            "walk_mph"} <= set(tool["inputSchema"]["properties"])
    assert "limits" in tool["description"] and "kept_out" in tool["description"]
