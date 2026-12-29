"""The MCP server: over HTTP as a client sees it, on its own read-only database login."""

import json
from datetime import timedelta

import pytest
from sqlalchemy import text, update
from sqlalchemy.exc import DBAPIError
from starlette.testclient import TestClient

from app import db as app_db
from app.auth import now
from app.config import today
from app.db import NoUser, UserOwned, new_session
from app.mcp_server import data, reader, role, store
from app.mcp_server.server import build_app
from app.models import BodyWeight, OAuthToken, SetLog, Setting, User
from tests.api.test_isolation import MARK, owner_data, rows_of, workout  # noqa: F401

TOOLS = ("get_profile", "list_workouts", "get_week_summary", "get_readiness", "get_coach_notes",
         "list_activities", "get_health_stats")
URL = "https://forge.example"
OWNER, ANA = 1, 2


@pytest.fixture
def settings(mcp_settings):
    return mcp_settings


@pytest.fixture
def mcp(settings):
    with TestClient(build_app(), base_url=URL) as c:
        yield c


def key_for(user_id, scopes=("forgelab:read",), resource=f"{URL}/mcp", client="Claude"):
    """A token as signing in gives one. test_mcp_oauth.py has the signing in."""
    return store.open_grant(user_id, "https://claude.ai/oauth/x", client, list(scopes), resource).access


def rpc(c, method, params=None, key=OWNER, **headers):
    headers = {"Accept": "application/json, text/event-stream", "MCP-Protocol-Version": "2025-06-18", **headers}
    if key:
        headers["Authorization"] = f"Bearer {key_for(key) if isinstance(key, int) else key}"
    return c.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params or {}})


def call(c, tool, key=OWNER, **args):
    r = rpc(c, "tools/call", {"name": tool, "arguments": args}, key)
    assert r.status_code == 200, r.text
    result = r.json()["result"]
    assert not result.get("isError"), result
    return result["structuredContent"]


# ------------------------------------------------------------------ the tools as a client sees them


def test_the_reading_tools_say_so_and_no_tool_takes_a_person(mcp):
    tools = {t["name"]: t for t in rpc(mcp, "tools/list").json()["result"]["tools"]}
    assert set(tools) == {*TOOLS, "create_equipment_profile", "build_workout"}
    for name, t in tools.items():
        if name in TOOLS:
            assert t["annotations"]["readOnlyHint"] is True and t["annotations"]["destructiveHint"] is False
        else:
            assert "readOnlyHint" not in t["annotations"]
        assert t["description"] and t["title"] and t["outputSchema"]
        assert not {p for p in t["inputSchema"].get("properties", {}) if "user" in p or "person" in p}


def test_it_starts_a_conversation(mcp):
    r = rpc(mcp, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "test", "version": "1"}})
    assert r.json()["result"]["serverInfo"]["name"] == "forge-lab"
    assert "mcp-session-id" not in r.headers


# ------------------------------------------------------------------ who may ask


@pytest.mark.parametrize("key", [None, "flma_wrong", "flmcp_old-key", "flabs_wrong"])
def test_no_token_or_a_wrong_one_is_a_401_that_says_where_to_sign_in(mcp, key):
    r = rpc(mcp, "tools/list", key=key)
    said = r.headers["www-authenticate"]
    assert r.status_code == 401 and said.startswith("Bearer") and 'scope="forgelab:read forgelab:write"' in said
    assert f'resource_metadata="{URL}/.well-known/oauth-protected-resource/mcp"' in said


def test_the_phones_session_token_is_no_good_here(mcp, token):
    assert rpc(mcp, "tools/list", key=token).status_code == 401


def test_a_token_is_for_this_address_and_for_reading(mcp):
    assert rpc(mcp, "tools/list", key=key_for(OWNER, resource="https://other.example/mcp")).status_code == 401
    assert rpc(mcp, "tools/list", key=key_for(OWNER, scopes=["offline_access"])).status_code == 403


def test_a_token_runs_out(mcp):
    key = key_for(OWNER)
    assert rpc(mcp, "tools/list", key=key).status_code == 200
    with new_session() as db:
        db.execute(update(OAuthToken).values(expires_at=now()))
        db.commit()
    assert rpc(mcp, "tools/list", key=key).status_code == 401


def test_someone_removed_from_the_household_is_out_at_once(client, auth, mcp, member):
    member()
    key = key_for(ANA)
    assert rpc(mcp, "tools/list", key=key).status_code == 200
    assert client.delete("/household/members/2", headers=auth).status_code < 300
    assert rpc(mcp, "tools/list", key=key).status_code == 401
    with new_session() as db:  # and asking them back doesn't bring the connection back
        db.execute(update(User).where(User.id == 2).values(disabled_at=None))
        db.commit()
    assert rpc(mcp, "tools/list", key=key).status_code == 401


def test_other_hosts_and_origins_are_refused(mcp):
    assert rpc(mcp, "tools/list", Host="evil.example").status_code == 421
    assert rpc(mcp, "tools/list", Origin="https://evil.example").status_code == 403


# ------------------------------------------------------------------ whose data


def test_each_person_sees_only_their_own(client, mcp, owner_data, member):  # noqa: F811
    ana = member()
    workout(client, ana, 15, "hers", prefix="ana")
    client.post("/body-weight", headers=ana, json={"client_id": "a", "date": today().isoformat(), "lb": 140})
    his, hers = ({t: json.dumps(call(mcp, t, key)) for t in TOOLS} for key in (OWNER, ANA))
    for t in TOOLS:
        assert [w for w in (MARK, "205.5", "Mike", "Alpha Fit") if w in hers[t]] == [], t
        assert [w for w in ("hers", "Ana", '"lb": 140') if w in his[t]] == [], t
    assert MARK in his["list_workouts"] and "205.5" in his["get_profile"]
    assert "47.3" in his["get_readiness"] and "47.3" in his["get_week_summary"]
    assert "47.3" not in hers["get_readiness"] and "47.3" not in hers["get_week_summary"]
    assert "OWNERS-WATCH" in his["list_activities"] and "OWNERS-WATCH" not in hers["list_activities"]
    assert "47.3" in his["get_health_stats"] and "47.3" not in hers["get_health_stats"]
    assert "hers" in hers["list_workouts"] and '"lb": 140' in hers["get_profile"]
    for tool, theirs, not_theirs in (("list_workouts", '"weight_lb": 15.0', '"weight_lb": 50.0'),
                                     ("get_week_summary", '"last_lb": 15.0', '"last_lb": 50.0')):
        assert theirs in hers[tool] and not_theirs not in hers[tool] and not_theirs in his[tool]
    assert call(mcp, "get_coach_notes", ANA)["review"] is None


def test_someone_new_gets_the_defaults_and_nothing_is_saved(mcp, member):
    member()
    assert call(mcp, "get_profile", ANA)["goals"] == []
    assert call(mcp, "list_workouts", ANA)["workouts"] == []
    week = call(mcp, "get_week_summary", ANA)
    assert week["this_week"]["workouts"] == 0 and week["streak"]["weeks"] == 0
    with new_session(2) as db:
        assert db.get(Setting, 2) is None


def test_reading_changes_nothing(mcp, owner_data):  # noqa: F811
    for t in TOOLS:
        call(mcp, t)
    assert rows_of(1) == owner_data["rows"]


def test_the_reader_needs_a_person(settings):
    with reader.reader() as db, pytest.raises(NoUser):
        db.query(SetLog).all()


# ------------------------------------------------------------------ the database login


def test_the_login_can_read_only_what_the_tools_need(settings):
    engine = reader.get_engine()
    with app_db.get_engine().connect() as conn:
        tables = set(conn.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars())
    assert {"auth_sessions", "auth_identities", "auth_nonces", "invites",
            "oauth_clients", "oauth_grants", "oauth_tokens"} <= tables - set(role.GRANTS)
    for t in tables:
        with engine.connect() as conn:
            if t in role.GRANTS:
                conn.execute(text(f"select {', '.join(role.GRANTS[t] or ['*'])} from {t} limit 1"))
            else:
                with pytest.raises(DBAPIError, match="permission denied"):
                    conn.execute(text(f"select * from {t} limit 1"))
    with engine.connect() as conn, pytest.raises(DBAPIError, match="permission denied"):
        conn.execute(text("select is_owner from users"))


@pytest.mark.parametrize("change", [
    "insert into body_weights (user_id, client_id, date, lb) values (1, 'x', '2026-01-01', 1)",
    "update settings set max_hr = 1", "delete from set_logs", "truncate set_logs", "create table mine (id int)"])
def test_the_login_cannot_change_anything_even_if_it_asks_to(settings, change):
    for first in ("select 1", "set transaction read write"):  # without the default, the missing grants still stop it
        with reader.get_engine().connect() as conn, pytest.raises(DBAPIError):
            conn.execute(text(first))
            conn.execute(text(change))
    with reader.get_engine().connect() as conn:
        conn.execute(text("set transaction read write"))
        with pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text(change))


def test_it_will_not_start_on_the_apps_own_login_or_on_none(settings):
    reader.check_read_only()
    settings(DATABASE_URL=app_db.get_engine().url.render_as_string(hide_password=False))
    with pytest.raises(RuntimeError, match="too much"):
        reader.check_read_only()
    reader.get_engine().dispose()
    settings(DATABASE_URL="")
    with pytest.raises(RuntimeError, match="MCP_DATABASE_URL"):
        reader.check_read_only()
    settings()


def test_the_sign_in_login_sees_and_changes_only_sign_ins(settings):
    store.check_login()
    with app_db.get_engine().connect() as conn:
        tables = set(conn.execute(text("select tablename from pg_tables where schemaname = 'public'")).scalars())
    for t in tables - set(role.OAUTH_WRITES) - set(role.OAUTH_READS):
        with store.get_engine().connect() as conn, pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text(f"select * from {t} limit 1"))
    for change in ("update users set name = 'x'", "insert into auth_identities (user_id, provider, subject) values (1, 'apple', 'x')",
                   "delete from set_logs", "select is_owner from users", "create table mine (id int)"):
        with store.get_engine().connect() as conn, pytest.raises(DBAPIError, match="permission denied"):
            conn.execute(text(change))
    settings(OAUTH_DATABASE_URL=app_db.get_engine().url.render_as_string(hide_password=False))
    with pytest.raises(RuntimeError, match="too much"):
        store.check_login()


def test_every_personal_table_is_one_the_tools_may_read():
    """A new personal table has to be thought about: add it to GRANTS, or here."""
    assert {m.local_table.name for m in app_db.Base.registry.mappers if issubclass(m.class_, UserOwned)} <= set(role.GRANTS)


# ------------------------------------------------------------------ what they say


def test_profile_matches_the_app(client, auth, mcp, owner_data):  # noqa: F811
    s = client.get("/settings", headers=auth).json()
    gym = client.get("/profiles/home", headers=auth).json()
    p = call(mcp, "get_profile")
    assert p["goals"] == ["get stronger", "burn calories"] and p["program"] == s["program"]
    assert p["rest_day"] == "Sunday" and p["weekend_minutes"] == s["weekend_minutes"]
    assert p["equipment"] == {"name": gym["name"], "items": gym["items"]}
    assert p["body_weight"] == [{"date": today().isoformat(), "lb": 205.5}]


def test_workouts_match_the_app(client, auth, mcp, owner_data):  # noqa: F811
    out = call(mcp, "list_workouts", days=30, limit=2)
    history = client.get("/history?days=30", headers=auth).json()["sessions"]
    assert [w["date"] for w in out["workouts"]] == [h["date"] for h in history[:2]] and out["more"] == 1
    first = out["workouts"][0]
    assert first["total_weight_lb"] == 1500 == history[0]["total_weight_lb"]
    assert first["exercises"] == [{"name": "Goblet squat", "measure": "reps",
                                   "sets": [{"reps": 10, "weight_lb": 50.0, "reps_left": 1}] * 3}]
    assert first["felt"] == {"effort": 7, "energy": 4, "sore": [], "notes": [MARK]}
    assert out["classes"] == [{"date": today().isoformat(), "name": "Alpha Fit", "minutes": None, "notes": MARK}]
    assert len(call(mcp, "list_workouts", days=3)["workouts"]) == 1


@pytest.mark.parametrize("args", [{"days": 0}, {"days": 9999}, {"limit": 31}, {"days": "lots"}])
def test_bad_arguments_come_back_as_an_error_the_model_can_read(mcp, args):
    result = rpc(mcp, "tools/call", {"name": "list_workouts", "arguments": args}).json()["result"]
    assert result["isError"] and next(iter(args)) in result["content"][0]["text"]


def test_a_crash_says_nothing_about_the_inside(mcp, monkeypatch):
    def boom(_db):
        raise RuntimeError("select secret from somewhere")
    monkeypatch.setattr(data, "profile", boom)
    r = rpc(mcp, "tools/call", {"name": "get_profile", "arguments": {}})
    assert r.json()["result"]["isError"] and "secret" not in r.text


def test_a_past_week_next_to_the_one_before(client, auth, mcp):
    monday = today() - timedelta(days=today().weekday())
    back = (today() - monday).days
    for days, weight in ((back + 21, 40), (back + 14, 40), (back + 12, 45), (back + 7, 50)):
        workout(client, auth, weight, "x", days)
    client.post("/outside", headers=auth, json={
        "date": (monday - timedelta(days=5)).isoformat(), "kind": "alpha_fit", "minutes": 60})
    start = monday - timedelta(days=7)
    w = call(mcp, "get_week_summary", week_of=(start + timedelta(days=3)).isoformat())
    assert (w["week_start"], w["complete"]) == (start.isoformat(), True)
    this, prev = w["this_week"], w["previous_week"]
    assert (this["workouts"], this["classes"], this["sets"], this["total_weight_lb"]) == (1, 1, 3, 1500)
    assert (prev["workouts"], prev["classes"], prev["total_weight_lb"]) == (2, 0, 2550)
    assert this["average_effort"] == 7 and this["training_load"] == (this["minutes"] - 60) * 7
    assert w["streak"] == {"weeks": 3, "active_days_this_week": 2}
    assert w["progress"]["lifts"] == [{"exercise": "Goblet squat", "status": "up", "first_lb": 40, "last_lb": 50}]
    now_ = call(mcp, "get_week_summary")  # nothing yet this week: the streak still stands
    assert now_["this_week"]["workouts"] == 0 and now_["streak"]["weeks"] == 3 and not now_["complete"]


def test_the_streak():
    monday = today() - timedelta(days=today().weekday())
    weeks = {monday - timedelta(days=7 * i) for i in (0, 1, 2, 4)}
    assert data._streak(weeks, monday, going=True) == 3
    assert data._streak(weeks - {monday}, monday, going=True) == 2
    assert data._streak(weeks - {monday}, monday, going=False) == 0
    assert data._streak(set(), monday, going=True) == 0


def test_coach_notes_are_the_latest_weekly_review(client, auth, mcp, owner_data):  # noqa: F811
    review = owner_data["weekly"]
    notes = call(mcp, "get_coach_notes")["review"]
    assert notes["headline"] == review["headline"] and notes["period_end"] == review["period_end"]
    assert notes["written_by"] == "rules" and notes["suggestions"][0]["exercise"] == "Goblet squat"
    assert notes["suggestions"][0]["status"] == "valid"


def test_the_body_weight_list_stops_at_ten(mcp):
    with new_session(1) as db:
        db.add_all(BodyWeight(client_id=str(i), date=today() - timedelta(days=i), lb=200 + i) for i in range(12))
        db.commit()
    assert [w["lb"] for w in call(mcp, "get_profile")["body_weight"]] == [200 + i for i in range(10)]


# ------------------------------------------------------------------ readiness and heart trends


def test_readiness_and_trends(mcp, client, auth, member):
    member()
    days = [{"metric": m, "date": (today() - timedelta(days=b)).isoformat(), "value": v if b < 7 else n}
            for b in range(42) for m, v, n in (("hrv", 40, 50), ("resting_hr", 60, 55))]
    assert client.post("/heart/days", headers=auth, json={"days": days}).status_code == 200
    r = call(mcp, "get_readiness", days=30)
    assert r["readiness"]["band"] == "low" and r["readiness"]["reason"].startswith("HRV is 20% below your normal")
    assert r["trends"]["step"] == "day" and [len(m["points"]) for m in r["trends"]["metrics"]] == [30, 30, 0]
    assert call(mcp, "get_readiness")["trends"]["step"] == "week"
    week = {h["metric"]: h for h in call(mcp, "get_week_summary")["heart"]}
    assert set(week) == {"hrv", "resting_hr"} and week["hrv"]["unit"] == "ms"
    built = call(mcp, "build_workout", key_for(OWNER, scopes=("forgelab:read", "forgelab:write")), minutes=45)
    assert built["intensity"] == "easier" and built["warnings"][0].startswith("Readiness is low.")
    asked = call(mcp, "build_workout", key_for(OWNER, scopes=("forgelab:read", "forgelab:write")), minutes=45,
                 run_type="intervals")
    assert "the intervals you asked for" in asked["warnings"][0]
    assert any(m["pace"] == "hard" for s in asked["sections"] for m in s["moves"])
    hers = call(mcp, "get_readiness", ANA)
    assert hers["readiness"]["band"] is None and all(m["points"] == [] for m in hers["trends"]["metrics"])
    assert call(mcp, "get_week_summary", ANA)["heart"] == []
