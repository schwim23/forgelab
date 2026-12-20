"""build_workout asked for a structure: the plan has it, what's said about it is true, and what can't be done is said."""

import pytest

from app.mcp_server import workout
from tests.api.test_claude_workouts import run, saved, steps
from tests.api.test_coach_api import DAY, FakeCoach
from tests.api.test_mcp import ANA, OWNER, call, key_for, mcp, settings  # noqa: F401
from tests.api.test_mcp_write import HOTEL, error, make_gym, plans

PROMISE = "A hard circuit, a sprint finisher and 4 miles of hills."
ASK = {"minutes": 50, "focus": "upper", "run_type": "steady", "run_miles": 2.5, "circuit": False, "finisher": False}


@pytest.fixture
def key():
    return key_for(OWNER, ("forgelab:read", "forgelab:write"))


@pytest.fixture(autouse=True)
def coach(monkeypatch):
    """One that promises something else every time."""
    fake = FakeCoach([{**DAY, "reason": PROMISE}] * 12)
    monkeypatch.setattr(workout, "get_coach", lambda: fake)
    return fake


def kinds(out):
    return [s["kind"] for s in out["sections"]]


def the_run(out):
    """Every stretch of running outside the warm-up and cool-down."""
    return [(s["rounds"], m["distance_mi"], m["mph"]) for s in out["sections"] if s["kind"] not in ("warmup", "cooldown")
            for m in s["moves"] if m["type"] == "run"]


def test_upper_strength_and_a_steady_two_and_a_half_miles(client, auth, mcp, key):  # noqa: F811
    out = call(mcp, "build_workout", key, **ASK, save=True)
    assert kinds(out) == ["warmup", "strength", "run", "cooldown"] and the_run(out) == [(1, 2.5, 6.0)]
    assert out["couldnt_do"] == [] and abs(out["minutes"] - 50) <= 2 and out["built_by"] == "ai"
    assert "One steady run: 2.5 miles at 6 mph, about 25 minutes. No circuit or finisher." in out["description"]
    assert PROMISE not in str(out)
    # and the app has that plan, with those words, and can run it
    [plan] = saved(client, auth)
    assert plan["coach"]["reason"] == out["description"] and plan["warnings"] == []
    assert [p["kind"] for p in plan["plan"]["parts"]] == kinds(out)
    assert [s["distance_mi"] for s in steps(plan, "run")] == [2.5]
    run(client, auth, plan)
    [done] = client.get("/history", headers=auth).json()["sessions"]
    assert done["status"] == "finished"


def test_what_cannot_be_done_is_said_not_claimed(client, auth, mcp, key):  # noqa: F811
    out = call(mcp, "build_workout", key, **{**ASK, "minutes": 30, "run_miles": 5}, lifts=["barbell snatch"], save=True)
    [(rounds, miles, _)] = the_run(out)
    assert rounds == 1 and miles < 5 and f"{miles:g} miles" in out["description"] and " 5 miles" not in out["description"]
    assert any(x.startswith("5 miles: ") and "30 minutes has room for" in x for x in out["couldnt_do"])
    assert "barbell snatch: it isn't one of the app's moves." in out["couldnt_do"]
    [plan] = saved(client, auth)  # the app says so too
    assert all(any(x in w for w in plan["warnings"]) for x in out["couldnt_do"])

    make_gym(mcp, key, equipment={**HOTEL, "bike": False})
    out = call(mcp, "build_workout", key, **ASK, location="Marriott Chicago")
    assert the_run(out) == [] and "No running" in out["description"]
    assert out["couldnt_do"] == ["A steady run of 2.5 miles: there's no treadmill or bike there."]


def test_a_rebuild_with_changes_is_a_different_plan(client, auth, mcp, key):  # noqa: F811
    first = call(mcp, "build_workout", key, minutes=45)
    changes = {k: v for k, v in ASK.items() if k not in ("minutes", "focus")}
    second = call(mcp, "build_workout", key, workout_id=first["workout_id"], **changes)
    assert second["workout_id"] != first["workout_id"] and second["sections"] != first["sections"]
    assert kinds(second) == ["warmup", "strength", "run", "cooldown"] and the_run(second) == [(1, 2.5, 6.0)]
    assert second["focus"] == first["focus"] and second["description"] != first["description"]
    # one change at a time, on top of what was asked before
    third = call(mcp, "build_workout", key, workout_id=second["workout_id"], run_miles=2, lifts=["face pull"], save=True)
    assert third["saved"] is False and "Not saved yet" in third["note"] and saved(client, auth) == []  # nobody has seen it
    call(mcp, "build_workout", key, workout_id=third["workout_id"], save=True)
    assert the_run(third) == [(1, 2, 6.0)] and "circuit" not in kinds(third) and "Face pull" in third["description"]
    fourth = call(mcp, "build_workout", key, workout_id=third["workout_id"], run_type="none")
    assert the_run(fourth) == [] and "still saved" in fourth["note"]
    fifth = call(mcp, "build_workout", key, workout_id=fourth["workout_id"], run_miles=1)
    assert the_run(fifth) == [(1, 1, 6.0)]
    assert [p["id"] for p in saved(client, auth)] == [third["workout_id"]]


def test_saving_one_already_shown_does_not_build_it_again(client, auth, mcp, key, coach):  # noqa: F811
    out = call(mcp, "build_workout", key, **ASK)
    kept = call(mcp, "build_workout", key, workout_id=out["workout_id"], save=True, name="Run day")
    assert kept["sections"] == out["sections"] and kept["name"] == "Run day" and len(plans()) == 1


def test_nobody_rebuilds_someone_elses(member, mcp, key):  # noqa: F811
    member()
    out = call(mcp, "build_workout", key, **ASK)
    hers = key_for(ANA, ("forgelab:read", "forgelab:write"))
    assert "isn't here any more" in error(mcp, "build_workout", hers, workout_id=out["workout_id"], run_miles=1)


def test_structure_only_in_the_notes_is_pointed_out(mcp, key):  # noqa: F811
    out = call(mcp, "build_workout", key, minutes=45, notes="steady 2.5-mile run, no circuit or finisher")
    assert any("notes don't change the run" in x for x in out["couldnt_do"])
    assert call(mcp, "build_workout", key, minutes=45, notes="slept badly")["couldnt_do"] == []


def test_requests_that_contradict_themselves(mcp, key):  # noqa: F811
    assert "Pick one" in error(mcp, "build_workout", key, run_type="none", run_miles=2)
    assert "no running" in error(mcp, "build_workout", key, run=False, run_type="steady")
    assert "leaves out everything" in error(mcp, "build_workout", key, strength=False, circuit=False, finisher=False,
                                            run_type="none")
    assert plans() == []
