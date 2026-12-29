"""Workouts from every app in Apple Health, and the daily numbers beside the heart ones: the API and the MCP tools."""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.config import today
from app.db import new_session
from app.heart import load_readiness, weeks_until
from tests.api.test_isolation import workout
from tests.api.test_mcp import ANA, call, mcp, rpc, settings  # noqa: F401

NOW = datetime.now(timezone.utc).replace(microsecond=0)


def act(back=1.0, minutes=30, kind="running", source="Strava", id=None, **more):
    """One that started `back` days ago."""
    start = NOW - timedelta(days=back)
    return {"id": id or str(uuid.uuid4()), "type": kind, "source": source, "started_at": start.isoformat(),
            "ended_at": (start + timedelta(minutes=minutes)).isoformat(), "seconds": minutes * 60} | more


def send(client, who, *added, deleted=()):
    r = client.post("/activities", headers=who, json={"added": list(added), "deleted": list(deleted)})
    assert r.status_code == 200, r.text
    return r.json()


def listed(client, who, **query):
    r = client.get("/activities", headers=who, params=query)
    assert r.status_code == 200, r.text
    return r.json()["activities"]


def days(client, who, metric, *values):
    """Today's value first, then going back."""
    r = client.post("/heart/days", headers=who, json={"days": [
        {"metric": metric, "date": (today() - timedelta(days=i)).isoformat(), "value": v} for i, v in enumerate(values)]})
    assert r.status_code == 200, r.text
    return r.json()


def stats(client, who, metric, **query):
    r = client.get("/heart/daily", headers=who, params={"metric": metric, **query}).json()
    assert [m["metric"] for m in r["metrics"]] == [metric]
    return r["step"], r["metrics"][0]


@pytest.fixture
def session(client, auth):
    """A Forge Lab session of 40 minutes, yesterday."""
    out = workout(client, auth, 50, "note")
    with new_session() as db:
        db.execute(text("update sessions set started_at = :s, ended_at = :e"),
                   {"s": NOW - timedelta(days=1), "e": NOW - timedelta(days=1) + timedelta(minutes=40)})
        db.commit()
    return out["session"]


# ------------------------------------------------------------------ saving


def test_sending_one_again_replaces_it_and_deleting_takes_it_out(client, auth):
    run = act(distance_mi=3.126, kcal=310.4, avg_hr=148.6, max_hr=171)
    assert send(client, auth, run) == send(client, auth, run) == {"saved": 1, "removed": 0, "skipped": 0}
    [a] = listed(client, auth)
    assert (a["id"], a["type"], a["source"], a["minutes"]) == (run["id"], "running", "Strava", 30)
    assert (a["distance_mi"], a["kcal"], a["avg_hr"], a["max_hr"], a["session_id"]) == (3.13, 310, 149, 171, None)
    send(client, auth, run | {"distance_mi": 4})
    assert [a["distance_mi"] for a in listed(client, auth)] == [4]
    assert send(client, auth, deleted=[run["id"], str(uuid.uuid4())])["removed"] == 1
    assert listed(client, auth) == []


def test_a_new_phone_gives_the_same_workout_a_new_id(client, auth):
    send(client, auth, act(id=str(uuid.uuid4())))
    again = act()
    send(client, auth, again)
    assert [a["id"] for a in listed(client, auth)] == [again["id"]]
    send(client, auth, act(source="Peloton"))  # another app's, at the same time, stays
    assert len(listed(client, auth)) == 2


def test_one_bad_reading_does_not_hold_up_the_rest(client, auth):
    odd = act(1, distance_mi=-2, kcal=1e9, avg_hr=0, max_hr=900, source=" My\nWatch " + "x" * 200, kind="Tai Chi!")
    odd["seconds"] = 1e7
    assert send(client, auth, odd, act(2, minutes=0), act(-3), act(20, minutes=60 * 24 * 8), act(3)) == {
        "saved": 2, "removed": 0, "skipped": 3}
    a = listed(client, auth)[0]
    assert [a[k] for k in ("distance_mi", "kcal", "avg_hr", "max_hr")] == [None] * 4
    assert a["type"] == "tai_chi" and a["source"].startswith("My Watch x") and len(a["source"]) == 80 and a["minutes"] == 30


def test_a_time_without_a_zone_is_refused(client, auth):
    bad = act() | {"started_at": "2026-12-01T10:00:00"}
    assert client.post("/activities", headers=auth, json={"added": [bad]}).status_code == 422


# ------------------------------------------------------------------ listing


def test_pages_go_back_without_missing_or_repeating_one(client, auth, session):
    send(client, auth, *[act(b + 0.5) for b in range(7)])
    seen, before, pages = [], None, 0
    while True:
        r = client.get("/activities", headers=auth, params={"limit": 3} | ({"before": before} if before else {})).json()
        seen += [a["id"] for a in r["activities"]]
        pages += 1
        if not r["more"]:
            break
        before = r["activities"][-1]["started_at"]
    assert pages == 3 and len(seen) == len(set(seen)) == 8 and seen[1] == session


def test_a_forge_lab_session_shows_once(client, auth, session):
    ours = {"kind": "functional_strength_training", "source": "Forge Lab", "own": True}
    send(client, auth, act(1, 41, avg_hr=99, kcal=1, **ours), act(1, 39, **ours),  # the Watch's and the phone's copies
         act(1, 30, "walking", "Apple Watch"))  # another app at the same time is its own
    found = listed(client, auth)
    assert sorted(a["type"] for a in found) == ["functional_strength_training", "walking"]
    s = next(a for a in found if a["session_id"])
    assert s["id"] == s["session_id"] == session and s["focus"] == "lower" and s["source"] == "Forge Lab"
    assert (s["minutes"], s["avg_hr"], s["max_hr"], s["kcal"], s["distance_mi"]) == (40, 131, 171, 321, 0.5)


def test_the_copy_fills_in_what_the_session_does_not_know(client, auth, session):
    with new_session() as db:
        db.execute(text("delete from hr_summaries"))
        db.commit()
    assert listed(client, auth)[0]["avg_hr"] is None
    send(client, auth, act(1, 40, "functional_strength_training", "Forge Lab", own=True, avg_hr=120, max_hr=150, kcal=200))
    [s] = listed(client, auth)
    assert (s["session_id"], s["avg_hr"], s["max_hr"], s["kcal"]) == (session, 120, 150, 200)


def test_a_copy_of_a_session_that_is_gone_still_shows(client, auth, session):
    copy = act(1, 40, "functional_strength_training", "Forge Lab", own=True)
    send(client, auth, copy, act(5, 40, "functional_strength_training", "Forge Lab", own=True))
    assert len(listed(client, auth)) == 2
    assert client.delete(f"/sessions/{session}", headers=auth).status_code in (200, 204)
    assert listed(client, auth)[0]["id"] == copy["id"] and listed(client, auth)[0]["session_id"] is None


# ------------------------------------------------------------------ daily numbers


def test_totals_averages_and_the_highest_by_day_and_week(client, auth):
    for metric, low, high in (("steps", 4000, 8000), ("avg_hr", 70, 80), ("max_hr", 150, 180)):
        days(client, auth, metric, low, *[low, high] * 10)
    step, steps = stats(client, auth, "steps", days=21)
    assert step == "day" and steps["how"] == "total" and steps["unit"] == "steps" and len(steps["points"]) == 21
    assert steps["points"][-1] == {"date": today().isoformat(), "value": 4000}
    step, top = stats(client, auth, "max_hr", days=365)
    assert step == "week" and top["how"] == "highest" and top["points"][1]["value"] == 180
    assert stats(client, auth, "avg_hr", days=365)[1]["how"] == "average"
    assert 70 < stats(client, auth, "avg_hr", days=365)[1]["points"][1]["value"] < 80


def test_an_unfinished_day_does_not_pull_the_week_down(client, auth):
    days(client, auth, "steps", 10, *[7000] * 14)
    assert {p["value"] for p in stats(client, auth, "steps")[1]["points"]} == {7000}
    assert stats(client, auth, "steps", days=1)[1]["points"][0]["value"] == 10


def test_impossible_days_are_left_out(client, auth):
    assert days(client, auth, "respiratory_rate", 14.5, 500)["skipped"] == 1
    assert client.post("/heart/days", headers=auth, json={"days": [
        {"metric": "sleep", "date": today().isoformat(), "value": 8}]}).status_code == 422


def test_the_new_numbers_stay_out_of_readiness_the_coach_and_the_old_trends(client, auth):
    before = client.get("/heart/readiness", headers=auth).json()
    for metric, v in (("steps", 9000), ("avg_hr", 80), ("max_hr", 190), ("weight_lb", 200)):
        days(client, auth, metric, *[v] * 40)
    assert client.get("/heart/readiness", headers=auth).json() == before
    assert [m["metric"] for m in client.get("/heart/trends", headers=auth).json()["metrics"]] == ["resting_hr", "hrv", "vo2_max"]
    with new_session(1) as db:
        assert weeks_until(db, today()) == {} and load_readiness(db).band is None


# ------------------------------------------------------------------ the MCP tools


def test_mcp_activities_by_date_and_type(client, auth, session, mcp, member):  # noqa: F811
    member()
    send(client, auth, act(2, 30, distance_mi=3), act(3, 60, distance_mi=6), act(4, 45, "cycling", "Peloton"), act(60))
    out = call(mcp, "list_activities")
    assert [(t["type"], t["count"], t["minutes"], t["distance_mi"]) for t in out["totals"]][0] == ("running", 2, 90, 9)
    assert len(out["activities"]) == 4 and out["more"] == 0 and out["activities"][0]["session_id"] == session
    out = call(mcp, "list_activities", type="running", limit=1)
    assert len(out["activities"]) == 1 and out["more"] == 1 and out["totals"][0]["count"] == 2
    day = call(mcp, "list_activities", start=out["activities"][0]["date"], end=out["activities"][0]["date"])
    assert [a["id"] for a in day["activities"]] == [out["activities"][0]["id"]]  # both ends included
    long_ago = call(mcp, "list_activities", start="2020-01-01")
    assert len(long_ago["activities"]) == 5
    assert call(mcp, "list_activities", ANA, start="2020-01-01")["activities"] == []


def test_mcp_health_numbers(client, auth, mcp, member):  # noqa: F811
    member()
    days(client, auth, "steps", *[8000] * 40)
    days(client, auth, "hrv", *[50] * 40)
    out = call(mcp, "get_health_stats")
    assert len(out["metrics"]) == 11 and out["step"] == "day"
    assert {m["metric"]: len(m["points"]) for m in out["metrics"] if m["points"]} == {"hrv": 30, "steps": 30}
    out = call(mcp, "get_health_stats", metrics=["steps"], start=(today() - timedelta(days=9)).isoformat(),
               end=(today() - timedelta(days=5)).isoformat())
    assert [m["metric"] for m in out["metrics"]] == ["steps"] and len(out["metrics"][0]["points"]) == 5
    assert call(mcp, "get_health_stats", step="week")["step"] == "week"
    assert all(m["points"] == [] for m in call(mcp, "get_health_stats", ANA)["metrics"])
    r = rpc(mcp, "tools/call", {"name": "get_health_stats", "arguments": {"start": "2026-02-02", "end": "2026-02-01"}})
    assert r.json()["result"]["isError"] and "start is after end" in r.text
