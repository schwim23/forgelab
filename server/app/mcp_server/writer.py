"""The only way the tools save anything: a login that can add a plan, and add or replace an equipment profile
(role.py). It can't read any training, so everything else a tool does stays on the reader's."""

from __future__ import annotations

from functools import lru_cache

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..db import UserSession
from .config import get_mcp_settings
from .role import WRITE_READS, WRITES


@lru_cache
def get_engine() -> Engine:
    url = get_mcp_settings().write_database_url
    if not url:
        raise RuntimeError("MCP_WRITE_DATABASE_URL isn't set (server/README.md, \"MCP server\")")
    # hide_parameters: what someone saves stays out of any error.
    return create_engine(url, pool_pre_ping=True, pool_size=2, max_overflow=2, hide_parameters=True)


def writer(user_id: int) -> Session:
    db = sessionmaker(bind=get_engine(), class_=UserSession, expire_on_commit=False)()
    db.info["user_id"] = user_id
    return db


def check_login() -> None:
    """Refuses to start on a login that can delete, see training, or change more than it has to."""
    with get_engine().connect() as conn:
        too_much = conn.execute(text("""
            select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'public' and c.relkind in ('r', 'p') and (
                has_table_privilege(c.oid, 'UPDATE, DELETE, TRUNCATE')
                or (not c.relname = any(:writes) and has_any_column_privilege(c.oid, 'INSERT, UPDATE'))
                or (c.relname = 'plans' and (has_any_column_privilege(c.oid, 'UPDATE')
                                             or has_column_privilege(c.oid, 'plan_json', 'SELECT')))
                or (not c.relname = any(:reads) and has_any_column_privilege(c.oid, 'SELECT')))
            order by 1"""), {"writes": list(WRITES), "reads": list(WRITE_READS)}).scalars().all()
    if too_much:
        raise RuntimeError(f"MCP_WRITE_DATABASE_URL's login can do too much ({', '.join(too_much)}); "
                           "use make mcp-role's")
