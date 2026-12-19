"""Database sessions for the tools: one person's rows only (app/db.py), on a login that can only read."""

from __future__ import annotations

from functools import lru_cache

from sqlalchemy import create_engine, select, text
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

from ..db import UserSession
from ..models import User
from .config import get_mcp_settings


@lru_cache
def get_engine() -> Engine:
    url = get_mcp_settings().database_url
    if not url:
        raise RuntimeError("MCP_DATABASE_URL isn't set (server/README.md, \"MCP server\")")
    return create_engine(url, pool_pre_ping=True, pool_size=3, max_overflow=2)


def reader(user_id: int | None = None) -> Session:
    db = sessionmaker(bind=get_engine(), class_=UserSession, expire_on_commit=False)()
    db.info["read_only"] = True
    if user_id is not None:
        db.info["user_id"] = user_id
    return db


def is_active(user_id: int) -> bool:
    """Still in the household: removing someone there stops their access here too."""
    with reader() as db:
        return db.scalar(select(User.id).where(User.id == user_id, User.disabled_at.is_(None))) is not None


def check_read_only() -> None:
    """Refuses to start on a login that can change anything, or see sign-ins."""
    with get_engine().connect() as conn:
        too_much = conn.execute(text("""
            select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'public' and c.relkind in ('r', 'p') and (
                has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
                or has_any_column_privilege(c.oid, 'INSERT, UPDATE')
                or (c.relname in ('auth_identities', 'auth_sessions', 'auth_nonces', 'invites')
                    and has_any_column_privilege(c.oid, 'SELECT')))
            order by 1""")).scalars().all()
    if too_much:
        raise RuntimeError(f"MCP_DATABASE_URL's login can do too much ({', '.join(too_much)}); use make mcp-role's")
