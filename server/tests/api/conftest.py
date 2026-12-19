"""API tests run against a throwaway <db>_test database (make test sets RUN_DB_TESTS=1).

The schema is built with the real Alembic migrations, so the migrations are tested too.
"""

import os

import pytest

if not os.environ.get("RUN_DB_TESTS"):
    collect_ignore_glob = ["test_*.py"]
else:
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    _url = make_url(os.environ["DATABASE_URL"])
    _test_url = _url.set(database=f"{_url.database}_test")
    _admin = create_engine(_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with _admin.connect() as conn:
        if not conn.scalar(text("select 1 from pg_database where datname = :d"),
                           {"d": _test_url.database}):
            conn.execute(text(f'create database "{_test_url.database}"'))
    _admin.dispose()
    os.environ["DATABASE_URL"] = _test_url.render_as_string(hide_password=False)

    from app import db as app_db
    from app.config import get_settings

    get_settings.cache_clear()
    app_db.get_engine.cache_clear()
    app_db._sessionmaker.cache_clear()

    with app_db.get_engine().begin() as conn:
        conn.execute(text("drop schema public cascade; create schema public"))
    command.upgrade(Config(os.path.join(os.path.dirname(__file__), "..", "..", "alembic.ini")), "head")

    TABLES = ("set_logs", "run_segments", "hr_summaries", "sessions", "plans", "exercise_prefs",
              "outside_sessions", "settings", "exercises", "body_weights",
              "coach_reviews", "equipment_profiles", "invites", "auth_sessions", "auth_identities", "auth_nonces", "users")

    @pytest.fixture(autouse=True)
    def clean_db():
        from seed.load import seed
        from tests.helpers import migration_0008, migration_0009

        with app_db.get_engine().begin() as conn:
            conn.execute(text(f"truncate {', '.join(TABLES)} restart identity cascade"))
            conn.execute(text("insert into users (name, is_owner) values ('Mike', true)"))  # as the migration does
            migration_0008().keep_the_owners_settings(conn)
            migration_0009().save_the_home_gym(conn)
        with app_db._sessionmaker()() as db:
            seed(db)
        yield

    @pytest.fixture
    def db():
        """The owner's data."""
        with app_db.new_session(1) as session:
            yield session

    @pytest.fixture
    def member():
        """Signs in as a new member of the household: member("Ana") gives their headers."""
        from app.auth import open_session
        from app.models import User

        def _member(name="Ana"):
            with app_db.new_session() as session:
                user = User(name=name)
                session.add(user)
                session.flush()
                token = open_session(session, user, f"{name}'s iPhone")
                session.commit()
            return {"Authorization": f"Bearer {token}"}
        return _member

    @pytest.fixture
    def client():
        from fastapi.testclient import TestClient

        from app.main import app

        with TestClient(app) as c:
            yield c

    @pytest.fixture
    def token():
        """The owner, signed in."""
        from app.auth import open_session
        from app.models import User

        with app_db.new_session() as session:
            token = open_session(session, session.get(User, 1), "Mike's iPhone")
            session.commit()
        return token

    @pytest.fixture
    def auth(token):
        return {"Authorization": f"Bearer {token}"}
