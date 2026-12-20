"""A workout saved from Claude (build_workout): listed for its own person, run like any other, and counted."""

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import select

from app.config import today
from app.db import new_session
from app.exercise_library import load_rows
from app.mcp_server import data
from app.mcp_server.clients import NAMELESS
from app.models import PlanRow
from tests.api.test_mcp import ANA, OWNER, call, key_for, mcp, rpc, settings  # noqa: F401
from tests.api.test_mcp_write import coach, make_gym  # noqa: F401

SCOPES = ("forgelab:read", "forgelab:write")


@pytest.fixture
def key():
    return key_for(OWNER, SCOPES)


def saved(client, who):
    r = client.get("/plans/saved", headers=who)
    assert r.status_code == 200, r.text
    return r.json()


def steps(plan, *kinds):
    return [s for p in plan["plan"]["parts"] if not kinds or p["kind"] in kinds for s in p["steps"]]


def run(client, who, plan):
    """What the phone does: start, log a set of each lift, finish with the Watch's heart rate."""
    session = client.post("/sessions", headers=who, json={"plan_id": plan["id"]}).json()["id"]
    events = [{"type": "set", "client_id": f"{session[:8]}-{i}", "exercise_id": s["exercise_id"], "set_no": 1,
               "reps": s["reps_low"], "weight_lb": s["weight_lb"] or 20} for i, s in
              enumerate(s for s in steps(plan, "strength", "circuit") if s["type"] == "lift")]
    assert events
    r = client.post(f"/sessions/{session}/events", headers=who, json={"events": events})
    assert r.json() == {"accepted": len(events), "duplicates": 0}
    r = client.post(f"/sessions/{session}/finish", headers=who, json={
        "effort_rpe": 7, "hr": {"avg_hr": 130, "max_hr": 160, "kcal_active": 300, "zone_seconds": [1, 2, 3, 4, 5]}})
    assert r.status_code == 200, r.text
    return session, len(events)


def test_from_claude_to_the_phone_to_the_weeks_numbers(client, auth, member, mcp, key, coach):  # noqa: F811
    ana = member()
    out = call(mcp, "build_workout", key, minutes=45, name="  Push   day ")
    assert out["name"] == "Push day" and saved(client, auth) == []  # not saved, not there
    call(mcp, "build_workout", key, workout_id=out["workout_id"], save=True)
    assert saved(client, ana) == []
    [plan] = saved(client, auth)
    assert (plan["id"], plan["name"], plan["profile"], plan["built_by"]) == (out["workout_id"], "Push day", "home", "ai")
    # the same plan they saw, with the app's own warm-up and cool-down
    assert [s["name"] for s in steps(plan)] == [m["name"] for s in out["sections"] for m in s["moves"]]
    assert plan["plan"]["parts"][0]["kind"] == "warmup" and plan["plan"]["parts"][-1]["kind"] == "cooldown"
    assert steps(plan, "warmup")[-1]["name"].startswith("Light ramp set")
    # only moves counted in time have a clock: every lift, and the ramp set, is by reps
    lifts = [s for s in steps(plan) if s["type"] == "lift"] + steps(plan, "warmup")[-1:]
    assert len(lifts) > 2 and all(s["reps_low"] and s["seconds"] is None for s in lifts)
    held = [s["exercise_id"] for s in steps(plan) if s["type"] == "stretch"]
    assert not [a for a, b in zip(held, held[1:]) if a == b]
    assert client.get("/plans/" + plan["id"], headers=ana).status_code == 404
    assert client.post("/sessions", headers=ana, json={"plan_id": plan["id"]}).status_code == 404

    session, sets = run(client, auth, plan)
    assert saved(client, auth) == []  # started, so it isn't waiting any more
    [done] = client.get("/history", headers=auth).json()["sessions"]
    assert (done["id"], done["status"], done["sets"], done["avg_hr"]) == (session, "finished", sets, 130)
    assert client.get("/history", headers=ana).json()["sessions"] == []
    assert client.post(f"/sessions/{session}/recap", headers=auth).json()["session_id"] == session
    assert client.post("/coach/reviews/weekly", headers=auth).json()["headline"].startswith("1 session;")
    for user, workouts in ((OWNER, 1), (ANA, 0)):
        with new_session(user) as db:
            assert data.week_summary(db, today()).this_week.workouts == workouts


def test_each_person_sees_their_own(client, auth, member, mcp, key):  # noqa: F811
    ana = member()
    hers = key_for(ANA, SCOPES)
    call(mcp, "build_workout", key, minutes=30, focus="upper", save=True)
    call(mcp, "build_workout", hers, minutes=30, focus="core", save=True)
    assert [p["name"] for p in saved(client, auth)] == ["Upper body"]
    assert [p["name"] for p in saved(client, ana)] == ["Core and running"]
    [plan] = saved(client, ana)
    run(client, ana, plan)
    assert saved(client, ana) == [] and len(saved(client, auth)) == 1


def test_at_a_hotel_it_uses_the_hotels_equipment(client, auth, mcp, key):  # noqa: F811
    make_gym(mcp, key, equipment={"bike": True, "dumbbells": {"min_lb": 5, "max_lb": 25, "step_lb": 5}})
    call(mcp, "build_workout", key, minutes=45, location="Marriott Chicago", focus="full", save=True)
    [plan] = saved(client, auth)
    assert (plan["name"], plan["profile"]) == ("Full body at Marriott Chicago", "marriott-chicago")
    moves = {r["id"]: r for r in load_rows()}
    for s in steps(plan):
        assert "PowerBlock" not in s["name"] and s["target_mph"] is None
        assert s["mode"] == "bike" if s["type"] == "run" else True
        assert not s["exercise_id"] or set(moves[s["exercise_id"]]["equipment"]) <= {"PowerBlock"}
    # swaps and next weights come from that gym too
    swap = client.post(f"/plans/{plan['id']}/swap", headers=auth, json={"item_id": "1.0"})
    assert swap.status_code == 200 and "FT2" not in swap.text and "Smith" not in swap.text
    session, _ = run(client, auth, plan)
    [done] = client.get("/history", headers=auth).json()["sessions"]
    assert done["id"] == session


def test_plans_made_in_the_app_are_not_in_the_list_and_old_ones_drop_off(client, auth, mcp, key):  # noqa: F811
    client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 30})
    client.post("/coach/day", headers=auth, json={"minutes": 30})
    assert saved(client, auth) == []
    ids = [call(mcp, "build_workout", key, minutes=30, save=True)["workout_id"] for _ in range(2)]
    assert [p["id"] for p in saved(client, auth)] == ids[::-1]
    with new_session(OWNER) as db:
        db.scalar(select(PlanRow).where(PlanRow.id == ids[0])).created_at = datetime.now(timezone.utc) - timedelta(days=15)
        db.commit()
    assert [p["id"] for p in saved(client, auth)] == ids[1:]


def test_thrown_away_it_waits_again_and_deleted_it_is_gone(client, auth, mcp, key):  # noqa: F811
    plan = call(mcp, "build_workout", key, minutes=30, focus="upper", save=True)["workout_id"]
    session = client.post("/sessions", headers=auth, json={"plan_id": plan}).json()["id"]
    assert saved(client, auth) == []
    client.delete(f"/sessions/{session}", headers=auth)
    assert [p["id"] for p in saved(client, auth)] == [plan]
    session, _ = run(client, auth, saved(client, auth)[0])
    client.delete(f"/sessions/{session}", headers=auth)
    assert saved(client, auth) == [] and client.get(f"/plans/{plan}", headers=auth).status_code == 404


# ------------------------------------------------------------------ which AI app saved it


def save_as(c, user, client, **args):
    key = key_for(user, SCOPES, client=client)
    return call(c, "build_workout", key, minutes=30, focus="upper", save=True, **args)["workout_id"]


def test_each_says_which_app_saved_it(client, auth, member, mcp):  # noqa: F811
    ana = member()
    first = save_as(mcp, OWNER, "Claude")
    second = save_as(mcp, OWNER, "ChatGPT")
    hers = save_as(mcp, ANA, "Le Chat")
    assert [(p["id"], p["saved_by"]) for p in saved(client, auth)] == [(second, "ChatGPT"), (first, "Claude")]
    assert [(p["id"], p["saved_by"]) for p in saved(client, ana)] == [(hers, "Le Chat")]
    assert client.get(f"/plans/{second}", headers=auth).json()["saved_by"] == "ChatGPT"
    # thrown away after a false start, it waits again, whichever app it was
    session = client.post("/sessions", headers=auth, json={"plan_id": second}).json()["id"]
    client.delete(f"/sessions/{session}", headers=auth)
    assert [p["id"] for p in saved(client, auth)] == [second, first]
    # the app's own have no such name
    assert client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 30}).json()["saved_by"] is None


def test_it_is_the_app_that_saved_it_not_the_one_that_built_it(client, auth, mcp):  # noqa: F811
    built = call(mcp, "build_workout", key_for(OWNER, SCOPES, client="ChatGPT"), minutes=30)["workout_id"]
    call(mcp, "build_workout", key_for(OWNER, SCOPES, client="Claude"), workout_id=built, save=True)
    assert [p["saved_by"] for p in saved(client, auth)] == ["Claude"]


def test_ones_saved_before_the_name_was_kept_are_claudes(client, auth, mcp):  # noqa: F811
    plan = save_as(mcp, OWNER, "ChatGPT")
    with new_session(OWNER) as db:
        row = db.scalar(select(PlanRow).where(PlanRow.id == plan))
        row.options = {**{k: v for k, v in row.options.items() if k != "saved_by"}, "saved_from": "claude"}
        db.commit()
    assert [(p["id"], p["saved_by"]) for p in saved(client, auth)] == [(plan, "Claude")]
    session = client.post("/sessions", headers=auth, json={"plan_id": plan}).json()["id"]
    client.delete(f"/sessions/{session}", headers=auth)
    assert [p["id"] for p in saved(client, auth)] == [plan]


@pytest.mark.parametrize("registered, shown", [
    ("  My \n\t app  ", "My app"),
    ("Cla\u202eude\u200b", "Cla ude"),  # marks that turn text around, or don't show
    ("x" * 80, "x" * 40),
    ("y" * 39 + " z", "y" * 39),
    ("<b>Bot</b>", "<b>Bot</b>"),  # only ever shown as text
    ("\u200b \n", None), (NAMELESS, None)])
def test_the_name_is_tidied(client, auth, mcp, registered, shown):  # noqa: F811
    save_as(mcp, OWNER, registered)
    assert [p["saved_by"] for p in saved(client, auth)] == [shown]
