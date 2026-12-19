"""Travel mode through the API: profiles, plans, quick setup, and home progression kept apart."""

from datetime import date, timedelta

import pytest

from app.coach.client import CoachUnavailable, get_coach
from app.config import today
from app.main import app

HOTEL = {"name": "Hotel gym", "items": {
    "dumbbells": {"min_lb": 5, "max_lb": 50, "step_lb": 5}, "cable": True, "treadmill": True,
    "bench": "flat"}}
ROOM = {"name": "Room only", "items": {}}


class FakeCoach:
    model = "fake-model"

    def __init__(self, answer):
        self.answer = answer

    def ask(self, system, payload, schema, max_tokens=4000):
        if isinstance(self.answer, Exception):
            raise self.answer
        return self.answer


@pytest.fixture
def use_coach():
    def _use(answer):
        app.dependency_overrides[get_coach] = lambda: FakeCoach(answer)
    yield _use
    app.dependency_overrides.pop(get_coach, None)


def ids(plan):
    return {s["exercise_id"] for p in plan["plan"]["parts"] for s in p["steps"] if s.get("exercise_id")}


def test_profiles_crud_and_coverage(client, auth):
    assert client.put("/profiles/hotel", headers=auth, json=HOTEL).status_code == 200
    assert client.put("/profiles/room", headers=auth, json=ROOM).status_code == 200
    ps = client.get("/profiles", headers=auth).json()
    assert [p["id"] for p in ps] == ["home", "hotel", "room"]
    home, hotel, room = ps
    assert home["kind"] == "home" and home["items"]["gear"] and home["cardio"] == "treadmill"
    assert hotel["cardio"] == "treadmill" and room["cardio"] == "bodyweight"
    assert all(n > 0 for n in room["coverage"].values())
    assert client.delete("/profiles/home", headers=auth).status_code == 409
    assert client.put("/profiles/Bad Id", headers=auth, json=ROOM).status_code == 422
    bad = {"name": "x", "items": {"dumbbells": {"min_lb": 40, "max_lb": 20}}}
    assert client.put("/profiles/x", headers=auth, json=bad).status_code == 422
    assert client.delete("/profiles/room", headers=auth).status_code == 204
    assert client.get("/profiles/room", headers=auth).status_code == 404


def test_travel_plan_uses_only_that_equipment(client, auth, db):
    from app.services import load_library

    client.put("/profiles/room", headers=auth, json=ROOM)
    for minutes in (20, 30, 45):
        p = client.post("/plans", headers=auth, json={"focus": "full", "minutes": minutes,
                                                       "profile": "room"}).json()
        lib = load_library(db, "room")
        assert all(not lib.get(i).kit for i in ids(p)), ids(p)
        runs = [s for part in p["plan"]["parts"] for s in part["steps"] if s["type"] == "run"]
        assert runs and {s["mode"] for s in runs} == {"bodyweight"}
        assert abs(p["plan"]["minutes"] - minutes) <= 2
    assert client.post("/plans", headers=auth, json={"focus": "full", "minutes": 30,
                                                     "profile": "nowhere"}).status_code == 422


def _log(client, auth, day, profile, weight, focus="lower"):
    plan = client.post("/plans", headers=auth, json={"focus": focus, "minutes": 45, "profile": profile,
                                                     "date": day.isoformat()}).json()
    sess = client.post("/sessions", headers=auth, json={
        "plan_id": plan["id"], "started_at": f"{day.isoformat()}T12:00:00-05:00"}).json()
    client.post(f"/sessions/{sess['id']}/events", headers=auth, json={"events": [
        {"type": "set", "client_id": f"{sess['id']}{i}", "exercise_id": "goblet_squat", "set_no": i,
         "reps": 12, "weight_lb": weight, "rir": 2} for i in (1, 2, 3)]})
    return client.post(f"/sessions/{sess['id']}/finish", headers=auth, json={}).json()


def test_travel_sets_do_not_move_home_progression(client, auth):
    client.put("/profiles/hotel", headers=auth, json=HOTEL)
    _log(client, auth, today() - timedelta(days=6), "home", 50)
    fin = _log(client, auth, today() - timedelta(days=3), "hotel", 25)
    nxt = {n["exercise_id"]: n["weight_lb"] for n in fin["next_weights"]}
    assert nxt["goblet_squat"] == 30                       # the hotel's own next weight
    assert fin["new_bests"] == []                          # 25 at a hotel is no home best
    from app.services import load_history, load_library  # noqa: F401
    from app.db import new_session

    with new_session(1) as db:
        home = load_history(db, today(), "home")
        hotel = load_history(db, today(), "hotel", load_library(db, "hotel"))
        assert [max(s.weight_lb for s in r[1]) for r in home.sets["goblet_squat"]] == [50]
        assert [max(s.weight_lb for s in r[1]) for r in hotel.sets["goblet_squat"]] == [25]
        # both sessions count toward the week (recovery, variety)
        assert sum(1 for d in home.days if d.kind == "own") == 2


def test_new_hotel_borrows_home_dumbbell_weights_capped(client, auth, db):
    from app.services import load_history, load_library

    client.put("/profiles/small", headers=auth, json={"name": "Small", "items": {
        "dumbbells": {"min_lb": 5, "max_lb": 40, "step_lb": 5}}})
    _log(client, auth, today() - timedelta(days=4), "home", 60)
    lib = load_library(db, "small")
    hist = load_history(db, today(), "small", lib)
    from app.planner.progression import next_target

    t = next_target(lib.get("goblet_squat"), hist.sets["goblet_squat"], lib.powerblock)
    assert t.weight_lb == 40 and t.at_max


def test_travel_lower_day_counts_for_the_48_hour_rule(client, auth):
    client.put("/profiles/room", headers=auth, json=ROOM)
    day = today() - timedelta(days=1)
    plan = client.post("/plans", headers=auth, json={"focus": "lower", "minutes": 30, "profile": "room",
                                                     "date": day.isoformat()}).json()
    sess = client.post("/sessions", headers=auth, json={
        "plan_id": plan["id"], "started_at": f"{day.isoformat()}T12:00:00-05:00"}).json()
    client.post(f"/sessions/{sess['id']}/finish", headers=auth, json={})
    rec = client.get("/recommendation", headers=auth).json()
    assert rec["legs_ready"] is False and rec["focus"] not in ("lower", "full")


def test_describe_without_ai_uses_the_keyword_reader(client, auth):
    r = client.post("/profiles/describe", headers=auth, json={
        "text": "Marriott gym: dumbbells 5-50, two treadmills, a bike, flat bench, kettlebells"}).json()
    assert r["built_by"] == "rules" and "COACH_ENABLED" in r["fallback_reason"]
    assert r["items"]["dumbbells"]["max_lb"] == 50 and r["items"]["treadmill"] and r["items"]["bike"]
    assert "kettlebell" in r["unclear"]
    assert r["coverage"]["squat"] > 0


def test_describe_with_ai_is_checked(client, auth, use_coach):
    use_coach({"dumbbells_min_lb": 5, "dumbbells_max_lb": 60, "dumbbells_step_lb": 5, "cable": True,
               "smith": False, "treadmill": True, "bike": False, "bench": "adjustable", "bands": False,
               "unclear": ["rowing machine"]})
    r = client.post("/profiles/describe", headers=auth, json={"text": "nice gym", "name": "Hilton"}).json()
    assert r["built_by"] == "ai" and r["items"]["bench"] == "adjustable" and r["name"] == "Hilton"
    # an impossible answer falls back to the keyword reader
    use_coach({"dumbbells_min_lb": 5, "dumbbells_max_lb": 900, "dumbbells_step_lb": 5, "cable": False,
               "smith": False, "treadmill": False, "bike": False, "bench": "none", "bands": False,
               "unclear": []})
    r = client.post("/profiles/describe", headers=auth, json={"text": "treadmill and dumbbells"}).json()
    assert r["built_by"] == "rules" and r["fallback_reason"] == "answer failed the checklist checks"
    assert r["items"]["treadmill"]
    use_coach(CoachUnavailable("timeout"))
    assert client.post("/profiles/describe", headers=auth,
                       json={"text": "bands"}).json()["fallback_reason"] == "timeout"


def test_coach_day_on_a_travel_profile_drops_moves_it_cannot_do(client, auth, use_coach):
    client.put("/profiles/room", headers=auth, json=ROOM)
    use_coach({"focus": "upper", "intensity": "standard", "strength": [],
               "circuit": ["cable_fly", "push_up", "prone_y_t_raise"], "reason": "Room day."})
    p = client.post("/coach/day", headers=auth, json={"minutes": 20, "profile": "room"}).json()
    assert p["built_by"] == "ai"
    why = {d["exercise_id"]: d["why"] for d in p["coach"]["dropped"]}
    assert "equipment" in why["cable_fly"]
    assert "cable_fly" not in ids(p)


def test_the_home_gym_is_a_saved_profile_both_people_train_with(client, auth, member, db):
    """It's data: the owner's plans and a new member's use it with no workouts logged, and changing it changes them."""
    from app.services import load_library

    lauren = member("Lauren")
    want = {"focus": "upper", "minutes": 45, "profile": "home"}
    for who in (auth, lauren):
        assert client.get("/settings", headers=who).json()["equipment_profile"] == "home"
        assert client.get("/settings", headers=who).json()["powerblock"]["max_lb"] == 70
        items = client.get("/profiles/home", headers=who).json()["items"]
        assert all(any(g in x for x in items["gear"]) for g in (
            "Landice L890", "PowerBlock", "Inspire FT2", "lat bar", "Flat bench", "Adjustable bench", "Peloton"))
        assert items["cable"] and items["smith"] and items["treadmill"] and items["bike"] and items["bench"] == "adjustable"
        plan = client.post("/plans", headers=who, json=want)
        assert plan.status_code in (200, 201)
        equipment = {e for i in ids(plan.json()) for e in load_library(db).get(i).equipment}
        assert equipment & {"PowerBlock", "FT2 cable", "FT2 Smith bar", "FT2 lat bar"}
        assert any(s["type"] == "run" for p in plan.json()["plan"]["parts"] for s in p["steps"])

    smaller = {"name": "Home", "items": {"dumbbells": {"min_lb": 5, "max_lb": 30}, "bike": True}}
    assert client.put("/profiles/home", headers=lauren, json=smaller).status_code == 403
    assert client.put("/profiles/home", headers=auth, json=smaller).json()["kind"] == "home"
    for who in (auth, lauren):
        assert client.get("/settings", headers=who).json()["powerblock"]["max_lb"] == 30
        plan = client.post("/plans", headers=who, json=want).json()
        assert all(load_library(db).get(i).kit <= {"dumbbells"} for i in ids(plan))


def test_steps_of_uneven_dumbbells(client, auth):
    def put(**d):
        return client.put("/profiles/x", headers=auth, json={"name": "X", "items": {"dumbbells": d}})
    ok = put(min_lb=5, max_lb=20, steps_lb=[20, 5, 12, 12])
    assert ok.status_code == 200 and ok.json()["items"]["dumbbells"]["steps_lb"] == [5, 12, 20]
    assert put(min_lb=5, max_lb=20, steps_lb=[5, 12, 25]).status_code == 422
    assert put(min_lb=5, max_lb=20, steps_lb=[]).status_code == 422
