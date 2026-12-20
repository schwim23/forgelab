"""Who has let which AI client in, and the tokens that prove it. Its own database login, which can't see any
training (role.py). Tokens are random and stored only as hashes.

An access token lasts half an hour. A refresh token works once: using it gives a new pair. If an old one turns
up again later, someone has a copy, so the whole connection is cut.
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import lru_cache

from sqlalchemy import create_engine, delete, exists, func, select, text, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ..auth import hash_token, now
from ..models import AuthIdentity, OAuthClient, OAuthGrant, OAuthToken, User
from .config import get_mcp_settings
from .role import OAUTH_READS, OAUTH_WRITES

ACCESS_MINUTES = 30
REFRESH_DAYS = 30  # a connection not used for this long has to sign in again
# If the answer to a refresh got lost, or two went out at once, the same token may come again this soon.
RETRY_SECONDS = 60
MAX_CLIENTS = 200


@dataclass(frozen=True)
class Pair:
    grant_id: int
    access: str
    refresh: str


@dataclass(frozen=True)
class Found:
    """A token that works, and whose it is."""
    grant_id: int
    user_id: int
    client_id: str
    client_name: str
    scopes: list[str]
    resource: str
    expires_at: datetime


@lru_cache
def get_engine() -> Engine:
    url = get_mcp_settings().oauth_database_url
    if not url:
        raise RuntimeError("MCP_OAUTH_DATABASE_URL isn't set (server/README.md, \"MCP server\")")
    return create_engine(url, pool_pre_ping=True, pool_size=3, max_overflow=2)


def _session() -> Session:
    return Session(get_engine(), expire_on_commit=False)


def check_login() -> None:
    """Refuses to start on a login that can see or change more than sign-ins."""
    with get_engine().connect() as conn:
        too_much = conn.execute(text("""
            select c.relname from pg_class c join pg_namespace n on n.oid = c.relnamespace
            where n.nspname = 'public' and c.relkind in ('r', 'p') and not c.relname = any(:writes) and (
                has_table_privilege(c.oid, 'INSERT, UPDATE, DELETE, TRUNCATE')
                or has_any_column_privilege(c.oid, 'INSERT, UPDATE')
                or (not c.relname = any(:reads) and has_any_column_privilege(c.oid, 'SELECT')))
            order by 1"""), {"writes": list(OAUTH_WRITES), "reads": list(OAUTH_READS)}).scalars().all()
    if too_much:
        raise RuntimeError(f"MCP_OAUTH_DATABASE_URL's login can do too much ({', '.join(too_much)}); "
                           "use make mcp-role's")


# ------------------------------------------------------------------ people


def person(apple_subject: str) -> tuple[int, str] | None:
    """Whose Apple id this is: (user id, name), if they're in the household. Never makes anyone."""
    with _session() as db:
        row = db.execute(select(User.id, User.name).join(AuthIdentity, AuthIdentity.user_id == User.id)
                         .where(AuthIdentity.provider == "apple", AuthIdentity.subject == apple_subject,
                                User.disabled_at.is_(None))).first()
    return (row.id, row.name) if row else None


# ------------------------------------------------------------------ clients that registered themselves


def save_client(client_id: str, name: str, redirect_uris: list[str]) -> bool:
    """False if there are too many. Ones nobody has used for a day are cleared out first."""
    with _session() as db:
        in_use = exists().where(OAuthGrant.client_id == OAuthClient.id, OAuthGrant.revoked_at.is_(None),
                                OAuthGrant.last_used_at > now() - timedelta(days=REFRESH_DAYS))
        db.execute(delete(OAuthClient).where(OAuthClient.created_at < now() - timedelta(days=1), ~in_use))
        room = db.scalar(select(func.count()).select_from(OAuthClient)) < MAX_CLIENTS
        if room:
            db.add(OAuthClient(id=client_id, name=name, redirect_uris=redirect_uris))
        db.commit()
    return room


def load_client(client_id: str) -> OAuthClient | None:
    with _session() as db:
        return db.get(OAuthClient, client_id)


# ------------------------------------------------------------------ tokens


def _new_pair(db: Session, grant_id: int) -> Pair:
    pair = Pair(grant_id, "flma_" + secrets.token_urlsafe(32), "flmr_" + secrets.token_urlsafe(32))
    db.add_all([
        OAuthToken(token_hash=hash_token(pair.access), grant_id=grant_id, kind="access",
                   expires_at=now() + timedelta(minutes=ACCESS_MINUTES)),
        OAuthToken(token_hash=hash_token(pair.refresh), grant_id=grant_id, kind="refresh",
                   expires_at=now() + timedelta(days=REFRESH_DAYS))])
    return pair


def open_grant(user_id: int, client_id: str, client_name: str, scopes: list[str], resource: str) -> Pair:
    with _session() as db:
        grant = OAuthGrant(user_id=user_id, client_id=client_id, client_name=client_name, scopes=scopes,
                           resource=resource)
        db.add(grant)
        db.flush()
        pair = _new_pair(db, grant.id)
        db.commit()
    return pair


def _find(db: Session, token: str, kind: str) -> tuple[OAuthToken, OAuthGrant] | None:
    """The token and its grant, if it's still good: not run out, not revoked, and the person is still a member."""
    row = db.execute(
        select(OAuthToken, OAuthGrant).join(OAuthGrant, OAuthToken.grant_id == OAuthGrant.id)
        .join(User, OAuthGrant.user_id == User.id)
        .where(OAuthToken.token_hash == hash_token(token), OAuthToken.kind == kind, OAuthToken.expires_at > now(),
               OAuthGrant.revoked_at.is_(None), User.disabled_at.is_(None))).first()
    return (row[0], row[1]) if row else None


def _found(token: OAuthToken, grant: OAuthGrant) -> Found:
    return Found(grant.id, grant.user_id, grant.client_id, grant.client_name, grant.scopes, grant.resource, token.expires_at)


def find_access(token: str) -> Found | None:
    with _session() as db:
        row = _find(db, token, "access")
        return _found(*row) if row else None


def _copied(token: OAuthToken) -> bool:
    return token.used_at is not None and token.used_at < now() - timedelta(seconds=RETRY_SECONDS)


def find_refresh(token: str, client_id: str) -> Found | None:
    """None if it's no good. One that was used before cuts the connection."""
    with _session() as db:
        row = _find(db, token, "refresh")
        if row is None or row[1].client_id != client_id:
            return None
        if _copied(row[0]):
            row[1].revoked_at = now()
            db.commit()
            return None
        return _found(*row)


def rotate(token: str) -> Pair | None:
    """Swaps a refresh token for a new pair."""
    with _session() as db:
        grant_id = db.scalar(select(OAuthToken.grant_id).where(OAuthToken.token_hash == hash_token(token)))
        db.execute(select(OAuthGrant.id).where(OAuthGrant.id == grant_id).with_for_update())  # one at a time
        row = _find(db, token, "refresh")
        if row is None or _copied(row[0]):
            return None
        row[0].used_at = row[0].used_at or now()
        row[1].last_used_at = now()
        pair = _new_pair(db, row[1].id)
        db.execute(delete(OAuthToken).where(OAuthToken.expires_at < now() - timedelta(days=1)))
        db.commit()
    return pair


def revoke(grant_id: int) -> None:
    with _session() as db:
        db.execute(update(OAuthGrant).where(OAuthGrant.id == grant_id, OAuthGrant.revoked_at.is_(None))
                   .values(revoked_at=now()))
        db.commit()
