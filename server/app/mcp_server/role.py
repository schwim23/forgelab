"""Makes the MCP server's three database logins, or brings them up to date. Run with the app's login:

    docker compose run --rm api python -m app.mcp_server.role

They're named after the database. A new table is out of reach of all of them until it's added here.

- forgelab_mcp, for the tools: reads what's in GRANTS and changes nothing. Password: MCP_DB_PASSWORD.
- forgelab_oauth, for signing in: finds whose Apple id it is, and keeps the clients and tokens. It can't see
  any training. Password: MCP_OAUTH_DB_PASSWORD.
- forgelab_write, for saving: adds a plan, and adds or replaces an equipment profile. It deletes nothing and
  can't see any training. Password: MCP_WRITE_DB_PASSWORD.
"""

from __future__ import annotations

import os
import sys

from psycopg import sql
from sqlalchemy.engine import Engine

from ..db import get_engine

# Table -> the columns the tools may read; None is all of them.
GRANTS: dict[str, tuple[str, ...] | None] = {
    "users": ("id", "name", "disabled_at"),
    "settings": None,
    "body_weights": None,
    "equipment_profiles": None,
    "exercises": None,
    "exercise_prefs": None,
    "plans": None,
    "sessions": None,
    "set_logs": None,
    "run_segments": None,
    "hr_summaries": None,
    "outside_sessions": None,
    "coach_reviews": None,
    "heart_days": None,
    "activities": None,
}
OAUTH_READS: dict[str, tuple[str, ...] | None] = {
    "users": ("id", "name", "disabled_at"),
    "auth_identities": ("provider", "subject", "user_id"),
}
OAUTH_WRITES = ("oauth_clients", "oauth_grants", "oauth_tokens")
WRITE_READS: dict[str, tuple[str, ...] | None] = {
    "plans": ("id", "created_at"),  # what comes back from adding one
    "equipment_profiles": None,
}
WRITES = {"plans": "insert", "equipment_profiles": "insert, update (name, items, notes, updated_at)"}
PASSWORDS = ("MCP_DB_PASSWORD", "MCP_OAUTH_DB_PASSWORD", "MCP_WRITE_DB_PASSWORD")


def role_name(engine: Engine, kind: str = "mcp") -> str:
    return f"{engine.url.database}_{kind}"


def _make(engine: Engine, kind: str, password: str, reads: dict[str, tuple[str, ...] | None],
          writes: dict[str, str] | None = None, sequences: tuple[str, ...] = ()) -> str:
    name = role_name(engine, kind)
    role, database = sql.Identifier(name), sql.Identifier(engine.url.database)
    with engine.begin() as conn:
        cur = conn.connection.cursor()
        if not cur.execute("select 1 from pg_roles where rolname = %s", (name,)).fetchone():
            cur.execute(sql.SQL("create role {}").format(role))
        cur.execute(sql.SQL(
            "alter role {} with login nosuperuser nocreatedb nocreaterole noinherit noreplication nobypassrls "
            "connection limit 10 password {}").format(role, sql.Literal(password)))
        cur.execute(sql.SQL("alter role {} set default_transaction_read_only = {}").format(
            role, sql.SQL("off" if writes else "on")))
        cur.execute(sql.SQL("alter role {} set statement_timeout = '10s'").format(role))
        cur.execute(sql.SQL("revoke all on all tables in schema public from {}").format(role))
        cur.execute(sql.SQL("grant connect on database {} to {}").format(database, role))
        cur.execute(sql.SQL("grant usage on schema public to {}").format(role))
        for table, columns in reads.items():
            what = sql.SQL("select")
            if columns:
                what = sql.SQL("select ({})").format(sql.SQL(", ").join(map(sql.Identifier, columns)))
            cur.execute(sql.SQL("grant {} on {} to {}").format(what, sql.Identifier(table), role))
        for table, what in (writes or {}).items():
            cur.execute(sql.SQL("grant {} on {} to {}").format(sql.SQL(what), sql.Identifier(table), role))
        for sequence in sequences:
            cur.execute(sql.SQL("grant usage on sequence {} to {}").format(sql.Identifier(sequence), role))
    return name


def make_role(engine: Engine, password: str) -> str:
    return _make(engine, "mcp", password, GRANTS)


def make_oauth_role(engine: Engine, password: str) -> str:
    return _make(engine, "oauth", password, OAUTH_READS,
                 dict.fromkeys(OAUTH_WRITES, "select, insert, update, delete"), ("oauth_grants_id_seq",))


def make_write_role(engine: Engine, password: str) -> str:
    return _make(engine, "write", password, WRITE_READS, WRITES)


def main() -> int:
    passwords = [os.environ.get(v, "") for v in PASSWORDS]
    if min(map(len, passwords)) < 16:
        print(f"Set {', '.join(PASSWORDS)} in server/.env first, 16 characters or more each "
              "(openssl rand -hex 24).", file=sys.stderr)
        return 1
    print(f"{make_role(get_engine(), passwords[0])} can read {len(GRANTS)} tables and change nothing.")
    print(f"{make_oauth_role(get_engine(), passwords[1])} can keep sign-ins for AI clients, and see no training.")
    print(f"{make_write_role(get_engine(), passwords[2])} can add plans and equipment profiles, and see no training.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
