import csv
import io
import time
import uuid
from datetime import date, timedelta

import pytest
from sqlalchemy import select

from app.config import today
from app.models import Exercise, SetLog
from tests.helpers import library


# --------------------------------------------------------------------------- auth, health


def test_health_needs_no_token(client):
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok" and r.json()["db"] == "ok"
    assert r.json()["version"]


@pytest.mark.parametrize("sha, build, want", [
    ("abc1234", "78", ("0.1.0+abc1234", 78, "abc1234")), ("abc1234+", "78", ("0.1.0+abc1234+", 78, "abc1234+")),
    ("", "", ("0.1.0", None, None))])  # built without make
def test_health_says_which_commit_it_runs(client, monkeypatch, sha, build, want):
    monkeypatch.setenv("GIT_SHA", sha)
    monkeypatch.setenv("GIT_BUILD", build)
    body = client.get("/health").json()
    assert (body["version"], body["build"], body["commit"]) == want


def test_unknown_or_missing_token_gets_401(client, token):
    for path in ("/settings", "/recommendation", "/history", "/export/workouts.csv"):
        assert client.get(path).status_code == 401
        assert client.get(path, headers={"Authorization": "Bearer nope"}).status_code == 401
    r = client.post("/plans", json={"focus": "upper", "minutes": 30},
                    headers={"Authorization": "Bearer flabs_unknown"})
    assert r.status_code == 401 and r.headers["www-authenticate"] == "Bearer"


def test_docs_and_openapi_are_not_served(client):
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == 404


# --------------------------------------------------------------------------- settings


def test_settings_defaults_and_update(client, auth):
    s = client.get("/settings", headers=auth).json()
    assert s["pace_zones"]["moderate"] == [7.2, 7.6]
    assert s["rest_weekday"] == 6 and s["units"] == "imperial"
    assert {"FT2 cable", "FT2 Smith bar", "PowerBlock", "treadmill"} <= set(s["equipment"])
    assert s["powerblock"]["max_lb"] == 70 and s["powerblock"]["steps_lb"][-1] == 70
    r = client.put("/settings", headers=auth, json={
        "max_hr": 182, "pace_zones": {"moderate": [7.3, 7.7]},
        "favorites": ["goblet_squat"], "banned": ["walking_lunge"]})
    assert r.status_code == 200
    s = r.json()
    assert s["max_hr"] == 182 and s["pace_zones"]["moderate"] == [7.3, 7.7]
    assert s["pace_zones"]["hard"] == [8.3, 8.8]
    assert s["favorites"] == ["goblet_squat"] and s["banned"] == ["walking_lunge"]
    # moving a move from favorite to banned
    s = client.put("/settings", headers=auth, json={"banned": ["goblet_squat"]}).json()
    assert s["favorites"] == [] and s["banned"] == ["goblet_squat"]


def test_settings_rejects_bad_input(client, auth):
    assert client.put("/settings", headers=auth, json={"banned": ["nope"]}).status_code == 422
    assert client.put("/settings", headers=auth,
                      json={"pace_zones": {"moderate": [8, 7]}}).status_code == 422
    assert client.put("/settings", headers=auth, json={"rest_weekday": 9}).status_code == 422


# --------------------------------------------------------------------------- plans


def test_upper_30_plan_comes_back_fast(client, auth):
    t = time.perf_counter()
    r = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 30})
    elapsed = time.perf_counter() - t
    assert r.status_code == 201
    assert elapsed < 1.0, elapsed
    body = r.json()
    plan = body["plan"]
    assert plan["focus"] == "upper" and abs(plan["minutes"] - 30) <= 2
    assert [p["kind"] for p in plan["parts"]] == ["warmup", "circuit", "cooldown"]
    step = plan["parts"][1]["steps"][0]
    assert set(step) == {"type", "exercise_id", "name", "cue", "sets", "reps_low", "reps_high",
                         "weight_lb", "seconds", "distance_mi", "zone", "target_mph", "swap_options",
                         "mode", "side", "incline_pct"}
    assert step["mode"] is None  # only bike or bodyweight cardio on travel profiles sets it
    run = next(s for s in plan["parts"][1]["steps"] if s["type"] == "run")
    assert run["zone"] == "moderate" and run["distance_mi"] == 0.5
    assert client.get(f"/plans/{body['id']}", headers=auth).json()["plan"] == plan


def test_same_day_same_options_same_plan(client, auth):
    body = {"focus": "full", "minutes": 60, "date": "2026-12-19"}
    a = client.post("/plans", headers=auth, json=body).json()
    b = client.post("/plans", headers=auth, json=body).json()
    assert a["plan"] == b["plan"] and a["seed"] == b["seed"] and a["id"] != b["id"]
    c = client.post("/plans", headers=auth, json={**body, "seed": a["seed"] + 1}).json()
    assert c["plan"] != a["plan"]


def test_plan_validation(client, auth):
    assert client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 50}).status_code == 422
    assert client.post("/plans", headers=auth, json={"focus": "arms", "minutes": 30}).status_code == 422
    assert client.post("/plans", headers=auth,
                       json={"focus": "upper", "minutes": 30, "skip": ["nope"]}).status_code == 422


def test_banned_moves_stay_out_of_plans(client, auth):
    # ban every horizontal push but one: the circuit's push slot must use it
    pushes = [e.id for e in library().exercises.values()
              if e.slot == "horizontal_push" and e.id != "ft2_cable_chest_press"]
    client.put("/settings", headers=auth, json={"banned": pushes})
    plan = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 30}).json()["plan"]
    assert plan["parts"][1]["steps"][0]["exercise_id"] == "ft2_cable_chest_press"
    ids = {s["exercise_id"] for part in plan["parts"] for s in part["steps"] if s.get("exercise_id")}
    assert not ids & set(pushes)


def test_swap_returns_two_moves_from_the_same_slot(client, auth, db):
    body = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 45}).json()
    plan = body["plan"]
    item = "1.0"  # first main lift of the strength block
    original = plan["parts"][1]["steps"][0]
    r = client.post(f"/plans/{body['id']}/swap", headers=auth, json={"item_id": item})
    assert r.status_code == 200
    options = r.json()["options"]
    assert len(options) == 2
    slot = db.get(Exercise, original["exercise_id"]).slot
    in_plan = {s["exercise_id"] for p in plan["parts"] for s in p["steps"] if s["exercise_id"]}
    for o in options:
        assert db.get(Exercise, o["exercise_id"]).slot == slot
        assert o["exercise_id"] not in in_plan
        assert o["sets"] == original["sets"]
    assert client.post(f"/plans/{body['id']}/swap", headers=auth,
                       json={"item_id": "0.0"}).status_code == 422  # a treadmill walk
    assert client.post(f"/plans/{uuid.uuid4()}/swap", headers=auth,
                       json={"item_id": "1.0"}).status_code == 404


# --------------------------------------------------------------------------- sessions


def _start(client, auth, focus="upper", minutes=45, on=None):
    body = {"focus": focus, "minutes": minutes}
    if on:
        body["date"] = on.isoformat()
    plan = client.post("/plans", headers=auth, json=body).json()
    start = {"plan_id": plan["id"]}
    if on:
        start["started_at"] = f"{on.isoformat()}T12:00:00-05:00"
    sess = client.post("/sessions", headers=auth, json=start).json()
    return plan, sess


def test_events_are_idempotent(client, auth, db):
    plan, sess = _start(client, auth)
    main = plan["plan"]["parts"][1]["steps"][0]["exercise_id"]
    events = [
        {"type": "set", "client_id": "a1", "exercise_id": main, "set_no": 1, "reps": 10, "weight_lb": 50},
        {"type": "set", "client_id": "a2", "exercise_id": main, "set_no": 2, "reps": 9, "weight_lb": 50, "rir": 1},
        {"type": "run", "client_id": "r1", "zone": "moderate", "distance_mi": 0.5,
         "target_mph": 7.2, "actual_mph": 7.8, "seconds": 231},
        {"type": "note", "client_id": "n1", "text": "shoulder feels tight"},
        {"type": "skip", "client_id": "k1", "item_id": "2.1"},
    ]
    url = f"/sessions/{sess['id']}/events"
    assert client.post(url, headers=auth, json={"events": events}).json() == {"accepted": 5, "duplicates": 0}
    assert client.post(url, headers=auth, json={"events": events}).json() == {"accepted": 0, "duplicates": 5}
    assert len(db.scalars(select(SetLog)).all()) == 2
    bad = [{"type": "set", "client_id": "x", "exercise_id": "nope", "set_no": 1, "reps": 5}]
    assert client.post(url, headers=auth, json={"events": bad}).status_code == 422
    assert client.post(f"/sessions/{uuid.uuid4()}/events", headers=auth,
                       json={"events": []}).status_code == 404


def test_session_started_offline_keeps_its_id(client, auth):
    plan = client.post("/plans", headers=auth, json={"focus": "core", "minutes": 30}).json()
    sid = str(uuid.uuid4())
    a = client.post("/sessions", headers=auth, json={"plan_id": plan["id"], "id": sid})
    b = client.post("/sessions", headers=auth, json={"plan_id": plan["id"], "id": sid})
    assert a.status_code == b.status_code == 201
    assert a.json()["id"] == b.json()["id"] == sid


def test_finish_returns_bests_and_next_weights(client, auth):
    _, first = _start(client, auth, on=today() - timedelta(days=3))
    client.post(f"/sessions/{first['id']}/events", headers=auth, json={"events": [
        {"type": "set", "client_id": "f1", "exercise_id": "goblet_squat", "set_no": 1, "reps": 10,
         "weight_lb": 45}]})
    client.post(f"/sessions/{first['id']}/finish", headers=auth, json={})

    _, sess = _start(client, auth, "lower")
    sets = [{"type": "set", "client_id": f"s{i}", "exercise_id": "goblet_squat", "set_no": i,
             "reps": 12, "weight_lb": 50, "rir": 2} for i in (1, 2, 3)]
    client.post(f"/sessions/{sess['id']}/events", headers=auth, json={"events": sets})
    r = client.post(f"/sessions/{sess['id']}/finish", headers=auth, json={
        "effort_rpe": 7, "energy": 4, "sore": ["quads"],
        "hr": {"avg_hr": 131, "max_hr": 168, "kcal_active": 342, "zone_seconds": [300, 600, 900, 400, 60]},
    })
    assert r.status_code == 200
    out = r.json()
    assert out["new_bests"] == [{"exercise_id": "goblet_squat", "name": "Goblet squat",
                                 "weight_lb": 50.0, "reps": 12, "previous_best_lb": 45.0}]
    nxt = {n["exercise_id"]: n for n in out["next_weights"]}
    assert nxt["goblet_squat"]["weight_lb"] == 55 and nxt["goblet_squat"]["progressed"]
    # finishing again is safe and gives the same answer
    assert client.post(f"/sessions/{sess['id']}/finish", headers=auth, json={}).json() == out


def test_progression_feeds_the_next_plan(client, auth):
    plan, sess = _start(client, auth, "upper", 45, on=today() - timedelta(days=12))
    main = plan["plan"]["parts"][1]["steps"][0]
    sets = [{"type": "set", "client_id": f"p{i}", "exercise_id": main["exercise_id"], "set_no": i,
             "reps": main["reps_high"], "weight_lb": 60, "rir": 2} for i in (1, 2, 3)]
    client.post(f"/sessions/{sess['id']}/events", headers=auth, json={"events": sets})
    client.post(f"/sessions/{sess['id']}/finish", headers=auth, json={})
    nxt = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 45}).json()["plan"]
    assert main["exercise_id"] not in {s["exercise_id"] for s in nxt["parts"][1]["steps"]}  # not two sessions running
    for back, focus in ((8, "lower"), (4, "core")):
        _, other = _start(client, auth, focus, 45, on=today() - timedelta(days=back))
        client.post(f"/sessions/{other['id']}/finish", headers=auth, json={})
    assert _comes_back(client, auth, main["exercise_id"])["weight_lb"] > 60  # heavier when it does come back


def _comes_back(client, auth, move):
    """That main lift, in one of today's possible upper plans."""
    for seed in range(60):
        plan = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 60, "seed": seed}).json()
        found = [s for p in plan["plan"]["parts"] if p["kind"] in ("strength", "circuit") for s in p["steps"]
                 if s["exercise_id"] == move]
        if found:
            return found[0]
    raise AssertionError(f"{move} never came back")


def test_second_upper_session_changes_every_move(client, auth):
    """M5's check: the second Upper session uses different main lifts and circuit moves, read from the first
    session as it was logged."""
    plan, sess = _start(client, auth, "upper", 45, on=today() - timedelta(days=3))
    parts = {p["kind"]: p for p in plan["plan"]["parts"]}
    main = parts["strength"]["steps"][0]
    circuit = {s["exercise_id"] for s in parts["circuit"]["steps"] if s["type"] != "run" and s.get("exercise_id")}
    assert circuit
    events = [{"type": "set", "client_id": f"m{i}", "exercise_id": main["exercise_id"], "set_no": i,
               "reps": main["reps_high"], "weight_lb": 50, "rir": 2} for i in range(1, main["sets"] + 1)]
    events += [{"type": "set", "client_id": f"c-{ex}", "exercise_id": ex, "set_no": 1, "reps": 10}
               for ex in sorted(circuit)]
    client.post(f"/sessions/{sess['id']}/events", headers=auth, json={"events": events})
    client.post(f"/sessions/{sess['id']}/finish", headers=auth, json={})

    again = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 45}).json()["plan"]
    parts2 = {p["kind"]: p for p in again["parts"]}
    circuit2 = {s["exercise_id"] for s in parts2["circuit"]["steps"] if s["type"] != "run" and s.get("exercise_id")}
    assert circuit2 and not circuit & circuit2  # fresh circuit moves within 7 days
    assert main["exercise_id"] not in {s["exercise_id"] for s in parts2["strength"]["steps"]}  # another main lift too


def test_recap_needs_a_finished_session(client, auth):
    _, sess = _start(client, auth)
    assert client.post(f"/sessions/{sess['id']}/recap", headers=auth).status_code == 409


# --------------------------------------------------------------------------- outside, recommendation


def test_alpha_fit_yesterday_moves_the_recommendation_off_legs(client, auth):
    on = date(2026, 12, 19)  # a Saturday
    client.post("/outside", headers=auth, json={"date": "2026-12-18", "kind": "alpha_fit", "minutes": 50})
    rec = client.get("/recommendation", headers=auth, params={"date": on.isoformat()}).json()
    assert rec["focus"] in ("upper", "core") and not rec["legs_ready"]
    r = client.post("/plans", headers=auth, json={"focus": "lower", "minutes": 45, "date": on.isoformat()})
    assert r.json()["warnings"]


def test_booked_alpha_fit_means_no_intervals_today(client, auth):
    client.post("/outside", headers=auth, json={"date": "2026-12-19", "kind": "alpha_fit"})
    plan = client.post("/plans", headers=auth, json={
        "focus": "full", "minutes": 60, "intensity": "harder", "date": "2026-12-18"}).json()
    zones = {s["zone"] for p in plan["plan"]["parts"] for s in p["steps"] if s["type"] == "run"}
    assert not zones & {"hard", "sprint"}


def test_outside_validation(client, auth):
    assert client.post("/outside", headers=auth, json={"date": "2026-12-18", "kind": "yoga"}).status_code == 422


# --------------------------------------------------------------------------- history, export


def test_history_and_csv_export(client, auth):
    plan, sess = _start(client, auth, "upper", 30)
    main = plan["plan"]["parts"][1]["steps"][0]["exercise_id"]
    client.post(f"/sessions/{sess['id']}/events", headers=auth, json={"events": [
        {"type": "set", "client_id": "h1", "exercise_id": main, "set_no": 1, "reps": 10, "weight_lb": 40},
        {"type": "run", "client_id": "h2", "zone": "moderate", "distance_mi": 0.5, "seconds": 240},
        {"type": "note", "client_id": "h3", "text": "good one"}]})
    client.post(f"/sessions/{sess['id']}/finish", headers=auth, json={
        "effort_rpe": 6, "energy": 3, "hr": {"avg_hr": 128, "kcal_active": 250.4,
                                              "zone_seconds": [0, 0, 0, 0, 0]}})
    client.post("/outside", headers=auth, json={"date": today().isoformat(), "kind": "peloton", "minutes": 30})
    # a plan that was never started does not show up
    client.post("/plans", headers=auth, json={"focus": "core", "minutes": 30})

    h = client.get("/history", headers=auth).json()
    assert len(h["sessions"]) == 1
    s = h["sessions"][0]
    assert s["sets"] == 1 and s["total_weight_lb"] == 400 and s["run_mi"] == 0.5 and s["avg_hr"] == 128
    assert h["outside"][0]["kind"] == "peloton"
    assert h["moves"][0]["exercise_id"] == main and h["moves"][0]["best_weight_lb"] == 40

    r = client.get("/export/workouts.csv", headers=auth)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert list(rows[0]) == ["date", "type", "focus", "minutes", "run_miles", "avg_hr", "calories",
                             "effort", "energy", "notes"]
    types = sorted(row["type"] for row in rows)
    assert types == ["Forge Lab", "Peloton"]
    own = next(row for row in rows if row["type"] == "Forge Lab")
    assert own["focus"] == "Upper" and own["run_miles"] == "0.5" and own["calories"] == "250"
    assert own["notes"] == "good one"


def test_seed_retires_moves_removed_from_the_yaml(db):
    from app.exercise_library import load_rows
    from seed.load import seed

    rows = [r for r in load_rows() if r["id"] != "arnold_press"]
    _, retired = seed(db, rows)
    assert retired == 1
    assert db.get(Exercise, "arnold_press").active is False
    seed(db)
    assert db.get(Exercise, "arnold_press").active is True


def test_history_is_newest_first_within_a_day_too(client, auth):
    day = (today() - timedelta(days=1)).isoformat()
    made = []
    for hour in (9, 12, 15):
        plan = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 30}).json()["id"]
        s = client.post("/sessions", headers=auth, json={"plan_id": plan, "started_at": f"{day}T{hour:02}:00:00-05:00"}).json()
        client.post(f"/sessions/{s['id']}/finish", headers=auth, json={})
        made.append(s["id"])
    assert [s["id"] for s in client.get("/history", headers=auth).json()["sessions"]] == made[::-1]
