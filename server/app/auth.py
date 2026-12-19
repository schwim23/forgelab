"""Who's asking. Bearer tokens are random, shown once, and stored only as a SHA-256 hash.

Signing in (Apple, phone, Google) gives a session token. Device tokens, made by hand on the server
before sign-in existed, still work and belong to the owner.
"""

from __future__ import annotations

import hashlib
import secrets
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import AuthSession, DeviceToken, User

bearer = HTTPBearer(auto_error=False)
IDLE_DAYS = 180  # a session not used for this long has to sign in again
SEEN_EVERY = timedelta(hours=1)


def now() -> datetime:
    return datetime.now(timezone.utc)


def new_token(prefix: str = "flab_") -> str:
    return prefix + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


@dataclass
class SignedIn:
    user: User
    session: AuthSession | None  # None: a device token


def _find(db: Session, token: str) -> SignedIn | None:
    hashed = hash_token(token)
    row = db.execute(
        select(AuthSession, User).join(User, AuthSession.user_id == User.id)
        .where(AuthSession.token_hash == hashed, AuthSession.revoked_at.is_(None),
               AuthSession.last_used_at > now() - timedelta(days=IDLE_DAYS), User.disabled_at.is_(None))
    ).first()
    if row:
        session, user = row
        if session.last_used_at < now() - SEEN_EVERY:
            session.last_used_at = now()
            db.commit()
        return SignedIn(user, session)
    user = db.scalar(
        select(User).join(DeviceToken, DeviceToken.user_id == User.id)
        .where(DeviceToken.token_hash == hashed, DeviceToken.revoked_at.is_(None), User.disabled_at.is_(None)))
    return SignedIn(user, None) if user else None


def maybe_signed_in(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer), db: Session = Depends(get_db),
) -> SignedIn | None:
    """Who's asking, if anyone. For the sign-in routes, which work without a token."""
    return _find(db, creds.credentials) if creds and creds.credentials else None


def require_signed_in(
    who: SignedIn | None = Depends(maybe_signed_in), db: Session = Depends(get_db),
) -> SignedIn:
    """A signed-in person, and from here on this request's database session is theirs alone."""
    if who is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not signed in",
                            headers={"WWW-Authenticate": "Bearer"})
    db.info["user_id"] = who.user.id
    return who


def require_user(who: SignedIn = Depends(require_signed_in)) -> User:
    return who.user


def require_owner(user: User = Depends(require_user)) -> User:
    if not user.is_owner:
        raise HTTPException(403, "Only the household's owner can do that")
    return user


def open_session(db: Session, user: User, device: str) -> str:
    """Signs `user` in: returns the token, which is never stored. The caller commits."""
    token = new_token("flabs_")
    db.add(AuthSession(user_id=user.id, token_hash=hash_token(token), device=device[:64]))
    return token
