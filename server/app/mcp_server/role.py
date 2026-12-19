"""Makes the read-only database login for the MCP server, or brings it up to date. Run with the app's login:

    docker compose run --rm api python -m app.mcp_server.role

It's named after the database (forgelab_mcp), takes its password from MCP_DB_PASSWORD, and can read what's
in GRANTS and nothing else. A new table is out of reach until it's added here.
"""

from __future__ import annotations

import os
import sys

from psycopg import sql
from sqlalchemy.engine import Engine

from ..db import get_engine

# Table -> the columns it may read; None is all of them.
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
}


def role_name(engine: Engine) -> str:
    return f"{engine.url.database}_mcp"


def make_role(engine: Engine, password: str) -> str:
    name = role_name(engine)
    role, database = sql.Identifier(name), sql.Identifier(engine.url.database)
    with engine.begin() as conn:
        cur = conn.connection.cursor()
        if not cur.execute("select 1 from pg_roles where rolname = %s", (name,)).fetchone():
            cur.execute(sql.SQL("create role {}").format(role))
        cur.execute(sql.SQL(
            "alter role {} with login nosuperuser nocreatedb nocreaterole noinherit noreplication nobypassrls "
            "connection limit 10 password {}").format(role, sql.Literal(password)))
        cur.execute(sql.SQL("alter role {} set default_transaction_read_only = on").format(role))
        cur.execute(sql.SQL("alter role {} set statement_timeout = '10s'").format(role))
        cur.execute(sql.SQL("revoke all on all tables in schema public from {}").format(role))
        cur.execute(sql.SQL("grant connect on database {} to {}").format(database, role))
        cur.execute(sql.SQL("grant usage on schema public to {}").format(role))
        for table, columns in GRANTS.items():
            what = sql.SQL("select")
            if columns:
                what = sql.SQL("select ({})").format(sql.SQL(", ").join(map(sql.Identifier, columns)))
            cur.execute(sql.SQL("grant {} on {} to {}").format(what, sql.Identifier(table), role))
    return name


def main() -> int:
    password = os.environ.get("MCP_DB_PASSWORD", "")
    if len(password) < 16:
        print("Set MCP_DB_PASSWORD in server/.env first, 16 characters or more (openssl rand -hex 24).", file=sys.stderr)
        return 1
    print(f"{make_role(get_engine(), password)} can read {len(GRANTS)} tables and change nothing.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
