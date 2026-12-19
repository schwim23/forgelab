"""The database, and whose data a session may touch.

Every table that holds someone's own data is a `UserOwned` model. A session works for one user
(`session.info["user_id"]`, set by auth.require_user), and then:

- every ORM select, update and delete on those tables is limited to that user's rows, so a route
  can't forget to, and someone else's id simply isn't found (a 404);
- new rows are stamped with that user;
- touching those tables with no user set is an error, never everyone's rows.

It can't see inside raw SQL: text(), and insert(Model).values(...), which has to name the user. Don't
use text() on these tables in the app.
"""

from __future__ import annotations

from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import ForeignKey, create_engine, event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import (
    DeclarativeBase, Mapped, ORMExecuteState, Session, mapped_column, sessionmaker, with_loader_criteria,
)
from sqlalchemy.sql import visitors

from .config import get_settings


class Base(DeclarativeBase):
    pass


class UserOwned:
    """One person's data. See the top of this file."""

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)


class NoUser(RuntimeError):
    """Code tried to touch personal data without saying whose."""


class UserSession(Session):
    """A session that works for one user."""


def current_user_id(db: Session) -> int:
    uid = db.info.get("user_id")
    if uid is None:
        raise NoUser("no user set on this session")
    return uid


@lru_cache
def _owned_tables() -> frozenset[str]:
    return frozenset(m.local_table.name for m in Base.registry.mappers if issubclass(m.class_, UserOwned))


@event.listens_for(UserSession, "do_orm_execute")
def _only_their_rows(state: ORMExecuteState) -> None:
    if not (state.is_select or state.is_update or state.is_delete):
        return
    uid = state.session.info.get("user_id")
    owned, through_models = set(), set()
    for el in visitors.iterate(state.statement):
        if el.__visit_name__ == "table":
            owned.add(el.name)
        if mapper := el._annotations.get("parentmapper"):
            through_models.add(mapper.local_table.name)
    owned &= _owned_tables()
    if uid is None:
        if owned:
            raise NoUser(f"no user set on this session for {', '.join(sorted(owned))}")
        return
    # The filter below works on models, not on bare tables.
    if bare := owned - through_models:
        raise NoUser(f"use the model, not the table, for {', '.join(sorted(bare))}")
    state.statement = state.statement.options(
        with_loader_criteria(UserOwned, lambda cls: cls.user_id == uid, include_aliases=True))


@event.listens_for(UserSession, "before_flush")
def _stamp_new_rows(session: Session, _context, _instances) -> None:
    for row in session.new:
        if isinstance(row, UserOwned):
            uid = current_user_id(session)
            if row.user_id is None:
                row.user_id = uid
            elif row.user_id != uid:
                raise NoUser(f"a row for user {row.user_id} in user {uid}'s session")
    for row in session.dirty:
        if isinstance(row, UserOwned) and row.user_id != session.info.get("user_id"):
            raise NoUser(f"a row given to user {row.user_id}")


@lru_cache
def get_engine() -> Engine:
    return create_engine(get_settings().database_url, pool_pre_ping=True)


@lru_cache
def _sessionmaker() -> sessionmaker[UserSession]:
    return sessionmaker(bind=get_engine(), class_=UserSession, expire_on_commit=False)


def get_db() -> Iterator[Session]:
    db = _sessionmaker()()
    try:
        yield db
    finally:
        db.close()


def new_session(user_id: int | None = None) -> Session:
    """A session for work outside a request (background tasks, the weekly review loop)."""
    db = _sessionmaker()()
    if user_id is not None:
        db.info["user_id"] = user_id
    return db
