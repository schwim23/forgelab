"""The two MCP tools that can save something, and the narrow database login they save through."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import db as app_db
from app.coach.client import CoachUnavailable
from app.config import today
from app.db import new_session
from app.mcp_server import role, workout, writer
from app.models import EquipmentProfile, PlanRow
from tests.api.test_coach_api import DAY, FakeCoach, use_coach  # noqa: F401
from tests.api.test_isolation import rows_of
from tests.api.test_mcp import ANA, OWNER, call, key_for, mcp, rpc, settings  # noqa: F401

HOTEL = {"dumbbells": {"min_lb": 5, "max_lb": 50, "step_lb": 5}, "bench": "flat", "bike": True, "gear": ["Kettlebells"]}


@pytest.fixture
def key():
    return key_for(OWNER, ("forgelab:read", "forgelab:write"))


@pytest.fixture
def hers(member):
    member()
    return key_for(ANA, ("forgelab:read", "forgelab:write"))


@pytest.fixture
def coach(monkeypatch):
    fake = FakeCoach([DAY])
    monkeypatch.setattr(workout, "get_coach", lambda: fake)
    return fake


def error(c, tool, key, **args):
    result = rpc(c, "tools/call", {"name": tool, "arguments": args}, key).json()["result"]
    assert result.get("isError"), result
    return result["content"][0]["text"]


def gyms():
    with new_session() as db:
        return {r.id: (r.name, r.items, r.notes, r.created_by) for r in db.scalars(select(EquipmentProfile))}


def make_gym(c, key, name="Marriott Chicago", equipment=HOTEL, **args):
    args = {"name": name, "equipment": equipment, **args}
    return call(c, "create_equipment_profile", key, **args,
                confirm=call(c, "create_equipment_profile", key, **args)["confirm"])


def plans(user_id=OWNER):
    with new_session(user_id) as db:
        return list(db.scalars(select(PlanRow)))


# ------------------------------------------------------------------ leave to save


@pytest.mark.parametrize("tool, args", [("create_equipment_profile", {"name": "X", "equipment": {}}),
                                        ("build_workout", {"minutes": 30})])
def test_a_connection_made_for_reading_still_only_reads(mcp, tool, args):  # noqa: F811
    before = gyms()
    assert "connect it again" in error(mcp, tool, key_for(OWNER), **args)
    assert gyms() == before and plans() == []
    assert rpc(mcp, "tools/call", {"name": tool, "arguments": args}, None).status_code == 401


# ------------------------------------------------------------------ create_equipment_profile


def test_a_new_gym_is_shown_first_and_saved_as_shown(client, auth, mcp, key):  # noqa: F811
    before = gyms()
    args = {"name": "Marriott  Chicago", "equipment": HOTEL, "notes": "Second floor, opens at 6"}
    seen = call(mcp, "create_equipment_profile", key, **args)
    assert seen["status"] == "preview" and seen["confirm"] and seen["replaces"] is None and gyms() == before
    assert seen["cardio"] == "bike" and seen["profile"]["equipment"]["gear"] == ["Kettlebells"]
    done = call(mcp, "create_equipment_profile", key, **args, confirm=seen["confirm"])
    assert done["status"] == "saved" and done["profile"] == seen["profile"] and done["confirm"] is None
    name, items, notes, by = gyms()["marriott-chicago"]
    assert (name, notes, by) == ("Marriott Chicago", "Second floor, opens at 6", OWNER)
    app_sees = client.get("/profiles/marriott-chicago", headers=auth).json()
    assert app_sees["items"] == items == done["profile"]["equipment"] and app_sees["cardio"] == "bike"


def test_a_yes_is_only_for_what_was_shown_and_to_whom(mcp, key, hers):  # noqa: F811
    before = gyms()
    code = call(mcp, "create_equipment_profile", key, name="Hotel", equipment=HOTEL)["confirm"]
    for k, args in ((key, {"equipment": {**HOTEL, "cable": True}}), (key, {"notes": "more"}), (key, {"name": "Other"}),
                    (key, {"confirm": "yes"}), (key, {"confirm": "é"}), (hers, {})):
        said = error(mcp, "create_equipment_profile", k, **{"name": "Hotel", "equipment": HOTEL, "confirm": code, **args})
        assert "Nothing was saved" in said
    assert gyms() == before


def test_an_existing_gym_is_never_replaced_without_saying_so(mcp, key):  # noqa: F811
    make_gym(mcp, key, notes="old")
    before = gyms()
    for name in ("Marriott Chicago", "marriott chicago", "marriott-chicago"):
        assert "overwrite" in error(mcp, "create_equipment_profile", key, name=name, equipment={})
    seen = call(mcp, "create_equipment_profile", key, name="Marriott Chicago", equipment={}, overwrite=True)
    assert seen["replaces"]["notes"] == "old" and gyms() == before  # still only a preview
    assert "overwrite" in error(mcp, "create_equipment_profile", key, name="Marriott Chicago", equipment={},
                                confirm=seen["confirm"])
    assert gyms() == before
    make_gym(mcp, key, equipment={"cable": True}, overwrite=True)
    after = gyms()
    assert set(after) == set(before) and after["marriott-chicago"][1]["cable"] and after["marriott-chicago"][2] is None


def test_a_yes_to_replacing_is_out_of_date_once_someone_changed_it(client, auth, mcp, key):  # noqa: F811
    make_gym(mcp, key)
    args = {"name": "Marriott Chicago", "equipment": {}, "overwrite": True}
    code = call(mcp, "create_equipment_profile", key, **args)["confirm"]
    client.put("/profiles/marriott-chicago", headers=auth, json={"name": "Marriott Chicago", "items": {"smith": True}})
    assert "out of date" in error(mcp, "create_equipment_profile", key, **args, confirm=code)
    assert gyms()["marriott-chicago"][1]["smith"]


def test_only_your_own_gym_can_be_replaced_and_never_home(client, auth, mcp, key, hers):  # noqa: F811
    make_gym(mcp, key)
    client.put("/profiles/lake-house", headers=auth, json={"name": "Lake house", "items": {}})
    with new_session() as db:  # one from before anyone kept track
        db.add(EquipmentProfile(id="old", name="Old", items={}))
        db.commit()
    before = gyms()
    for name in ("Marriott Chicago", "Lake house", "Old"):
        assert "can't be replaced" in error(mcp, "create_equipment_profile", hers, name=name, equipment={}, overwrite=True)
    assert "can't be replaced" in error(mcp, "create_equipment_profile", key, name="Old", equipment={}, overwrite=True)
    assert "home gym" in error(mcp, "create_equipment_profile", key, name=" home ", equipment={}, overwrite=True)
    assert gyms() == before
    make_gym(mcp, key, "Lake house", overwrite=True)  # made in the app by the same person


def test_names_that_make_the_same_id_stay_apart(mcp, key):  # noqa: F811
    ids = [make_gym(mcp, key, n)["profile"]["id"] for n in ("Café Gym", "Café! Gym", "体育館", "健身房")]
    assert ids == ["cafe-gym", "cafe-gym-2", "gym", "gym-2"]


@pytest.mark.parametrize("bad, says", [
    ({"name": "  "}, "name"), ({"name": "x" * 81}, "name"), ({"equipment": {"kettlebells": True}}, "kettlebells"),
    ({"equipment": {"dumbbells": {"min_lb": 50, "max_lb": 10}}}, "max_lb"), ({"notes": "x" * 1001}, "notes")])
def test_bad_details_are_an_error_the_model_can_read(mcp, key, bad, says):  # noqa: F811
    before = gyms()
    assert says in error(mcp, "create_equipment_profile", key, **{"name": "Gym", "equipment": HOTEL, **bad})
    assert gyms() == before


# ------------------------------------------------------------------ build_workout


def test_the_workout_is_the_one_the_app_would_build(client, auth, mcp, key, coach, use_coach):  # noqa: F811
    out = call(mcp, "build_workout", key, minutes=45, energy=4, sore=["legs"], notes="easy on the knees")
    use_coach(DAY)
    app_out = client.post("/coach/day", headers=auth, json={
        "minutes": 45, "energy": 4, "soreness": ["legs"], "notes": "easy on the knees"}).json()
    assert [m["name"] for s in out["sections"] for m in s["moves"]] == [
        s["name"] for p in app_out["plan"]["parts"] for s in p["steps"]]
    assert (out["built_by"], out["focus"], out["couldnt_do"]) == ("ai", "upper", [])
    assert DAY["reason"] not in str(out)  # written before the plan was, so it may not be true of it
    assert out["date"] == today().isoformat() and out["location"] == "Home" and out["coach_unavailable"] is None
    asked = coach.calls[0]
    assert (asked["minutes"], asked["energy_1_to_5"], asked["sore"], asked["notes"]) == (45, 4, ["legs"], "easy on the knees")


def test_nothing_is_saved_until_asked_and_then_what_was_shown(client, auth, mcp, key, coach):  # noqa: F811
    before = rows_of(OWNER)
    out = call(mcp, "build_workout", key, minutes=45)
    assert out["saved"] is False and out["note"] is None and rows_of(OWNER) == before
    assert call(mcp, "build_workout", key, workout_id=out["workout_id"])["saved"] is False and plans() == []
    for _ in range(2):  # asking twice saves one
        done = call(mcp, "build_workout", key, workout_id=out["workout_id"], save=True)
        assert done["saved"] and done["sections"] == out["sections"] and "on Today" in done["note"]
    assert len(plans()) == 1 and len(coach.calls) == 1
    saved = client.get(f"/plans/{out['workout_id']}", headers=auth).json()
    assert saved["built_by"] == "ai" and saved["coach"]["used"]
    assert [s["name"] for p in saved["plan"]["parts"] for s in p["steps"]] == [
        m["name"] for s in out["sections"] for m in s["moves"]]


def test_build_and_save_in_one_go(mcp, key):  # noqa: F811
    out = call(mcp, "build_workout", key, minutes=30, focus="core", save=True)
    assert out["saved"] and [(str(p.id), p.focus, p.minutes, p.user_id) for p in plans()] == [
        (out["workout_id"], "core", 30, OWNER)]


@pytest.mark.parametrize("minutes", [5, 10, 15, 120])
def test_any_length_from_5_to_120_builds_and_saves(client, auth, mcp, key, minutes):  # noqa: F811
    out = call(mcp, "build_workout", key, minutes=minutes, focus="upper")
    assert abs(out["minutes"] - minutes) <= 2 and out["couldnt_do"] == []
    kinds = [s["kind"] for s in out["sections"]]
    assert ("warmup" in kinds) == (minutes >= 6) and set(kinds) - {"warmup", "cooldown"}
    done = call(mcp, "build_workout", key, workout_id=out["workout_id"], save=True)
    assert done["saved"] and [(str(p.id), p.minutes) for p in plans()] == [(out["workout_id"], minutes)]
    saved = client.get(f"/plans/{out['workout_id']}", headers=auth).json()  # and the app can open it
    assert [p["kind"] for p in saved["plan"]["parts"]] == kinds and abs(saved["plan"]["minutes"] - minutes) <= 2
    assert out["workout_id"] in [p["id"] for p in client.get("/plans/saved", headers=auth).json()]


@pytest.mark.parametrize("minutes", [0, 4, 121])
def test_a_length_out_of_bounds_is_an_error_the_model_can_read(mcp, key, minutes):  # noqa: F811
    said = error(mcp, "build_workout", key, minutes=minutes)
    assert "5" in said and "120" in said or "minutes" in said, said
    assert plans() == []


def test_the_tool_says_its_bounds(mcp, key):  # noqa: F811
    tools = rpc(mcp, "tools/list", key=key).json()["result"]["tools"]
    field = next(t for t in tools if t["name"] == "build_workout")["inputSchema"]["properties"]["minutes"]
    branch = next(b for b in field["anyOf"] if b.get("type") == "integer") if "anyOf" in field else field
    assert (branch["minimum"], branch["maximum"]) == (5, 120)


def test_one_persons_workout_is_not_anothers(mcp, key, hers):  # noqa: F811
    out = call(mcp, "build_workout", key, minutes=30)
    assert "isn't here" in error(mcp, "build_workout", hers, workout_id=out["workout_id"], save=True)
    assert "isn't here" in error(mcp, "build_workout", key, workout_id="made-up", save=True)
    call(mcp, "build_workout", hers, minutes=30, save=True)
    assert plans() == [] and len(plans(ANA)) == 1


def test_a_workout_for_the_hotel_uses_the_hotels_equipment(mcp, key):  # noqa: F811
    make_gym(mcp, key, equipment={"bike": True}, notes="Opens at 6")
    for said in ("Marriott Chicago", "marriott-chicago", "marriott  CHICAGO"):
        out = call(mcp, "build_workout", key, minutes=30, location=said, focus="upper", save=True)
        assert (out["location"], out["location_notes"]) == ("Marriott Chicago", "Opens at 6")
    assert plans()[0].options["profile"] == "marriott-chicago"
    assert not any(m["weight_lb"] for s in out["sections"] for m in s["moves"])
    assert "marriott-chicago" in error(mcp, "build_workout", key, location="Hilton")


def test_the_usual_time_and_place_are_the_persons_own(client, auth, mcp, key):  # noqa: F811
    make_gym(mcp, key)
    r = client.put("/settings", headers=auth, json={"weekday_minutes": 20, "weekend_minutes": 20,
                                                    "equipment_profile": "marriott-chicago"})
    assert r.status_code == 200, r.text
    out = call(mcp, "build_workout", key)
    assert out["minutes"] == 20 and out["location"] == "Marriott Chicago"


def test_without_the_coach_the_rules_build_and_it_says_why(mcp, key, coach, monkeypatch):  # noqa: F811
    coach.answers = [CoachUnavailable("timeout")]
    out = call(mcp, "build_workout", key, minutes=30)
    assert (out["built_by"], out["coach_unavailable"]) == ("rules", "timeout")
    coach.answers = [DAY]
    monkeypatch.setattr(workout, "COACH_A_DAY", 2)
    assert call(mcp, "build_workout", key, minutes=30)["built_by"] == "ai"
    out, asked = call(mcp, "build_workout", key, minutes=30), len(coach.calls)
    assert out["built_by"] == "rules" and "in a day" in out["coach_unavailable"] and asked == 2


def test_kept_workouts_run_out():
    drafts = workout.Drafts()

    def add(user, n, ends=1e12):
        shown = workout.Built.model_construct(workout_id=f"{user}-{n}", saved=False)
        drafts.add(workout.Draft(user, {}, shown, ends))
    add(2, 0)
    for n in range(workout.KEEP_EACH + 1):
        add(1, n)
    assert drafts.get(1, "1-0") is None and drafts.get(1, "1-1") and drafts.get(2, "2-0")
    add(1, 99, ends=0)
    assert drafts.get(1, "1-99") is None


def test_the_log_never_says_what_was_asked_or_answered(mcp, key, caplog):  # noqa: F811
    caplog.set_level("INFO")
    make_gym(mcp, key, "Secret Place", notes="private words")
    error(mcp, "create_equipment_profile", key, name="Secret Place", equipment={})
    error(mcp, "build_workout", key, location="Hidden Place", notes="private words")
    call(mcp, "build_workout", key, location="Secret Place", minutes=30, notes="private words", save=True)
    assert caplog.text.count("forgelab.mcp") and "create_equipment_profile" in caplog.text
    assert not [w for w in ("Secret", "Hidden", "private words") if w in caplog.text]


# ------------------------------------------------------------------ the database login


def test_the_saving_login_does_only_that(settings):  # noqa: F811
    writer.check_login()
    with app_db.get_engine().connect() as conn:
        tables = set(conn.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars())
    for sql in [f"select * from {t}" for t in tables - {"equipment_profiles"}] + [
            f"delete from {t}" for t in tables] + [f"truncate {t}" for t in tables] + [
            f"insert into {t} default values" for t in tables - set(role.WRITES)] + [
            "update plans set minutes = 1", "update equipment_profiles set created_by = 1",
            "update equipment_profiles set id = 'x'", "update settings set max_hr = 1", "create table mine (id int)"]:
        with writer.get_engine().connect() as conn, pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text(sql))


def test_it_will_not_start_on_a_login_that_can_do_more(settings, mcp_logins):  # noqa: F811
    settings(WRITE_DATABASE_URL=app_db.get_engine().url.render_as_string(hide_password=False))
    with pytest.raises(RuntimeError, match="too much"):
        writer.check_login()
    settings(WRITE_DATABASE_URL=mcp_logins[0])  # the reader's: it sees training
    with pytest.raises(RuntimeError, match="too much"):
        writer.check_login()
    settings(WRITE_DATABASE_URL="")
    with pytest.raises(RuntimeError, match="MCP_WRITE_DATABASE_URL"):
        writer.check_login()
