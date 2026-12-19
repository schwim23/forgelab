"""Migration 0005 on a database like the one on Prometheus: everything goes to the owner, nothing is lost."""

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
          "outside_sessions", "body_weights", "coach_reviews", "device_tokens", "equipment_profiles")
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


def content(engine):
    """Every old table's rows, without the columns the migration adds or drops."""
    with engine.connect() as c:
        return {t: c.scalar(text(f"select jsonb_agg(to_jsonb(x) - 'user_id' - 'id' order by (to_jsonb(x) - 'user_id' - 'id')\\:\\:text)"
                                 f" from {t} x")) for t in TABLES}


def test_every_row_goes_to_the_owner_and_none_is_lost(old):
    engine, config = old
    before, rows = counts(engine), content(engine)
    assert all(before.values())
    command.upgrade(config, "head")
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
        # the phone's token from before still signs in, as the owner
        assert c.scalar(text("select u.name from device_tokens d join users u on u.id = d.user_id "
                             "where d.token_hash = :h"), {"h": hash_token("flab_phone")}) == "Mike"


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
    assert counts(engine) == before


def test_models_match_the_migrations():
    """Nothing in models.py is missing from the migrations, or the other way round."""
    from alembic.autogenerate import compare_metadata
    from alembic.migration import MigrationContext

    from app.db import Base, get_engine

    with get_engine().connect() as c:
        assert compare_metadata(MigrationContext.configure(c), Base.metadata) == []
