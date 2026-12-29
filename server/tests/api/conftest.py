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
              "coach_reviews", "heart_days", "activities", "equipment_profiles", "invites", "auth_sessions", "auth_identities", "auth_nonces",
              "oauth_tokens", "oauth_grants", "oauth_clients", "users")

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

    @pytest.fixture(scope="session")
    def mcp_logins():
        """The MCP server's three database logins, as (reading, signing in, saving) URLs. Gone again afterwards."""
        import secrets

        from app.mcp_server import role

        engine, password, urls = app_db.get_engine(), secrets.token_hex(16), []
        for make in (role.make_role, role.make_oauth_role, role.make_write_role):
            make(engine, password)
            name = make(engine, password)  # again: it has to be safe to repeat
            urls.append(engine.url.set(username=name, password=password).render_as_string(hide_password=False))
        yield urls
        with engine.begin() as conn:
            for kind in ("mcp", "oauth", "write"):
                conn.execute(text(f'drop owned by "{role.role_name(engine, kind)}"'))
                conn.execute(text(f'drop role "{role.role_name(engine, kind)}"'))

    @pytest.fixture
    def mcp_settings(mcp_logins, monkeypatch):
        """The MCP server's settings, as it would be on the internet. Call it to change one."""
        import base64

        from cryptography.hazmat.primitives import serialization
        from cryptography.hazmat.primitives.asymmetric import ec

        from app.mcp_server import clients, config, reader, store, workout, writer

        pem = ec.generate_private_key(ec.SECP256R1()).private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
        engines = []

        def fresh():
            for get in (reader.get_engine, store.get_engine, writer.get_engine):
                if get.cache_info().currsize:
                    engines.append(get())
                get.cache_clear()
            config.get_mcp_settings.cache_clear()
            clients._documents.clear()
            workout.drafts, workout.allowance = workout.Drafts(), workout.Allowance()

        def use(**env):
            for k, v in env.items():
                monkeypatch.setenv(f"MCP_{k}", v)
            fresh()

        use(DATABASE_URL=mcp_logins[0], OAUTH_DATABASE_URL=mcp_logins[1], WRITE_DATABASE_URL=mcp_logins[2],
            PUBLIC_URL="https://forge.example",
            APPLE_SERVICES_ID="com.example.web", APPLE_TEAM_ID="TEAM123456", APPLE_KEY_ID="KEY1234567",
            APPLE_KEY=base64.b64encode(pem).decode())
        yield use
        fresh()
        for e in engines:
            e.dispose()
