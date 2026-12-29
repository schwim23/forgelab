"""Migrations 0005 to 0014 on a database like the one on Prometheus: everything goes to the owner, nothing is lost."""

import os

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError

from app.auth import hash_token
from app.config import get_settings

P, S = "00000000-0000-0000-0000-0000000000a1", "00000000-0000-0000-0000-0000000000b1"
# An old database, written the old way: before users, with two of most things.
OLD = [
    "insert into exercises (id, name, slot, station, equipment, unilateral, rep_range, load_increment_lb, cues,"
    " measure, tags, active) values ('a', 'A', 'squat', 's', '[]', false, '[8, 12]', 5, '[]', 'reps', '[]', true),"
    " ('b', 'B', 'row', 's', '[]', false, '[8, 12]', 5, '[]', 'reps', '[]', true)",
    "insert into exercise_prefs (exercise_id, state) values ('a', 'favorite'), ('b', 'banned')",
    "insert into settings (id, pace_zones, max_hr, rest_weekday, units) values (1, '{\"easy\": [6, 7]}', 183, 6, 'imperial')",
    f"insert into plans (id, plan_date, focus, minutes, options, plan_json, seed) values ('{P}', '2026-12-01', 'upper', 30, '{{}}', '{{}}', 1)",
    f"insert into sessions (id, plan_id, started_at, status, sore, notes) values ('{S}', '{P}', now(), 'finished', '[]', '[]')",
    f"insert into set_logs (session_id, client_id, exercise_id, set_no, reps, weight_lb, logged_at) values"
    f" ('{S}', 'c1', 'a', 1, 10, 50, now()), ('{S}', 'c2', 'a', 2, 9, 50, now())",
    f"insert into run_segments (session_id, client_id, zone, distance_mi, seconds) values ('{S}', 'r1', 'easy', 0.5, 300)",
    f"insert into hr_summaries (session_id, avg_hr, zone_seconds) values ('{S}', 130, '[]')",
    "insert into outside_sessions (date, kind) values ('2026-12-02', 'alpha_fit'), ('2026-12-03', 'peloton')",
    "insert into body_weights (client_id, date, lb) values ('w1', '2026-12-01', 205), ('w2', '2026-12-08', 204)",
    f"insert into coach_reviews (kind, session_id, period_start, period_end, built_by, body, suggestions) values"
    f" ('session', '{S}', '2026-11-01', '2026-12-01', 'rules', '{{}}', '[]'),"
    f" ('weekly', null, '2026-11-25', '2026-12-01', 'rules', '{{}}', '[]')",
    f"insert into device_tokens (name, token_hash) values ('iphone', '{hash_token('flab_phone')}')",
    "insert into equipment_profiles (id, name, items) values ('hotel', 'Hotel', '{}')",
]
TABLES = ("exercises", "exercise_prefs", "settings", "plans", "sessions", "set_logs", "run_segments", "hr_summaries",
          "outside_sessions", "body_weights", "coach_reviews", "equipment_profiles")  # device_tokens goes, on purpose
SHARED = ("exercises", "equipment_profiles")


@pytest.fixture
def old(monkeypatch):
    """A database of its own at revision 0004, with OLD in it."""
    url = make_url(os.environ["DATABASE_URL"])
    new = url.set(database=f"{url.database}_migration")
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'drop database if exists "{new.database}"'))
        c.execute(text(f'create database "{new.database}"'))
    monkeypatch.setenv("DATABASE_URL", new.render_as_string(hide_password=False))
    get_settings.cache_clear()
    config = Config(os.path.join(os.path.dirname(__file__), "..", "..", "alembic.ini"))
    command.upgrade(config, "0004")
    engine = create_engine(new)
    with engine.begin() as c:
        for q in OLD:
            c.execute(text(q.replace(":", "\\:")))
    yield engine, config
    engine.dispose()
    with admin.connect() as c:
        c.execute(text(f'drop database "{new.database}"'))
    admin.dispose()
    monkeypatch.undo()
    get_settings.cache_clear()


def counts(engine):
    with engine.connect() as c:
        return {t: c.scalar(text(f"select count(*) from {t}")) for t in TABLES}


NEW_SETTINGS = ("goals", "program", "weekday_minutes", "weekend_minutes", "incline_pct", "full_body_class",
                "cardio_class", "equipment_profile")


def content(engine):
    """Every old table's rows, without the columns the migrations add or drop. A pace zone that was never
    saved came from the code, so only the saved ones are compared here."""
    drop = " - 'user_id' - 'id'" + "".join(f" - '{c}'" for c in NEW_SETTINGS)
    with engine.connect() as c:
        out = {t: c.scalar(text(f"select jsonb_agg(to_jsonb(x){drop} order by (to_jsonb(x){drop})\\:\\:text)"
                                f" from {t} x")) for t in TABLES}
    for row in out["settings"]:
        row["pace_zones"] = {z: v for z, v in row["pace_zones"].items() if z == "easy"}
    for row in out["equipment_profiles"]:
        assert row.pop("notes", None) is None and row.pop("created_by", None) is None
    return out


def test_every_row_goes_to_the_owner_and_none_is_lost(old):
    engine, config = old
    before, rows = counts(engine), content(engine)
    assert all(before.values())
    command.upgrade(config, "head")
    with engine.begin() as c:  # the one new row: the home gym, as a saved profile
        assert c.scalar(text("select items->'dumbbells'->>'max_lb' from equipment_profiles where id = 'home'")) == "70"
        assert c.scalar(text("select equipment_profile from settings where user_id = 1")) == "home"
        c.execute(text("delete from equipment_profiles where id = 'home'"))
    assert counts(engine) == before
    assert content(engine) == rows
    with engine.connect() as c:
        assert c.execute(text("select id, name, is_owner from users")).all() == [(1, "Mike", True)]
        for t in set(TABLES) - set(SHARED):
            assert c.scalar(text(f"select count(*) from {t} where user_id = 1")) == before[t], t
            assert c.scalar(text("select is_nullable from information_schema.columns "
                                 "where table_name = :t and column_name = 'user_id'"), {"t": t}) == "NO", t
        for t in SHARED:
            assert not c.scalar(text("select count(*) from information_schema.columns "
                                     "where table_name = :t and column_name = 'user_id'"), {"t": t})


def test_old_tokens_go_and_apple_sign_ins_stay(old):
    """Signing in with the hand-made token, by phone and with Google ends; a session from Apple doesn't."""
    engine, config = old
    command.upgrade(config, "0009")
    with engine.begin() as c:
        assert c.scalar(text("select u.name from device_tokens d join users u on u.id = d.user_id "
                             "where d.token_hash = :h"), {"h": hash_token("flab_phone")}) == "Mike"
        c.execute(text("insert into auth_identities (user_id, provider, subject) values "
                       "(1, 'apple', '001.mike'), (1, 'phone', '+19085550123'), (1, 'google', '1')"))
        c.execute(text("insert into auth_sessions (user_id, token_hash) values (1, :h)"), {"h": hash_token("flabs_new")})
    command.upgrade(config, "head")
    with engine.connect() as c:
        assert c.scalar(text("select to_regclass('device_tokens')")) is None
        assert c.scalar(text("select to_regclass('phone_codes')")) is None
        assert c.scalars(text("select provider from auth_identities")).all() == ["apple"]
        assert c.scalar(text("select count(*) from auth_sessions where revoked_at is null")) == 1
    command.downgrade(config, "0009")
    with engine.connect() as c:
        assert c.scalar(text("select count(*) from device_tokens")) == 0  # the old tokens don't come back


def test_the_owner_keeps_the_numbers_the_code_had(old):
    """Everything that was built in, plus their own changes to it."""
    engine, config = old
    with engine.begin() as c:
        c.execute(text("update settings set pace_zones = '{\"easy\"\\: [6, 7], \"hard\"\\: [8, 9]}', rest_weekday = null"))
    command.upgrade(config, "head")
    with engine.connect() as c:
        s = c.execute(text("select * from settings")).mappings().one()
    assert s["pace_zones"] == {"walk": [3.5, 3.5], "easy": [6, 7], "moderate": [7.2, 7.6], "hard": [8, 9],
                               "sprint": [10.0, 11.0]}
    assert s["max_hr"] == 183 and s["rest_weekday"] is None and s["units"] == "imperial"
    assert s["goals"] == ["strength", "calorie_burn"]
    assert (s["program"]["starts"], s["program"]["ends"]) == ("2026-12-21", "2027-03-14")
    assert (s["weekday_minutes"], s["weekend_minutes"], s["incline_pct"]) == (45, 60, 8)
    assert (s["full_body_class"], s["cardio_class"]) == ("Alpha Fit", "Peloton")


def test_an_owner_who_never_opened_settings_gets_them_too(old):
    engine, config = old
    with engine.begin() as c:
        c.execute(text("delete from settings"))
    command.upgrade(config, "head")
    with engine.begin() as c:
        c.execute(text("insert into users (name) values ('Ana')"))
        c.execute(text("insert into settings (user_id, pace_zones, units) values (2, '{}', 'imperial')"))
        owner, ana = c.execute(text("select * from settings order by user_id")).mappings().all()
    assert owner["pace_zones"]["moderate"] == [7.2, 7.6] and owner["rest_weekday"] == 6
    assert ana["goals"] == [] and ana["program"] is None and ana["full_body_class"] == "Group class"


def test_only_one_owner(old):
    engine, config = old
    command.upgrade(config, "head")
    with pytest.raises(IntegrityError), engine.begin() as c:
        c.execute(text("insert into users (name, is_owner) values ('Second', true)"))


def test_it_goes_back_while_there_is_one_user_and_refuses_after(old):
    engine, config = old
    before, rows = counts(engine), content(engine)
    command.upgrade(config, "head")
    command.downgrade(config, "0004")
    assert counts(engine) == before and content(engine) == rows
    with engine.connect() as c:
        assert c.scalar(text("select id from settings")) == 1
    command.upgrade(config, "head")
    with engine.begin() as c:
        c.execute(text("insert into users (name) values ('Ana')"))
    with pytest.raises(RuntimeError, match="more than one user"):
        command.downgrade(config, "0004")
    assert counts(engine) == {**before, "equipment_profiles": before["equipment_profiles"] + 1}  # the home gym


def test_activities_leave_the_heart_days_as_they_were_and_go_back(old):
    """0014: the same rows before, after and back again; only the new numbers go."""
    engine, config = old
    command.upgrade(config, "0013")
    add = "insert into heart_days (user_id, metric, date, value) values (1, '{}', '2026-12-01', 50)"
    with engine.begin() as c:
        c.execute(text(add.format("hrv")))
    with engine.begin() as c, pytest.raises(IntegrityError):
        c.execute(text(add.format("steps")))
    before = content(engine)
    command.upgrade(config, "0014")
    with engine.begin() as c:
        c.execute(text(add.format("steps")))
    command.downgrade(config, "0013")
    assert content(engine) == before
    with engine.connect() as c:
        assert c.execute(text("select metric, value from heart_days")).all() == [("hrv", 50)]


def test_models_match_the_migrations():
    """Nothing in models.py is missing from the migrations, or the other way round."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.db import Base, get_engine

    with get_engine().connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []
