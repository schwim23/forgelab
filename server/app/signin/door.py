"""The door. Apple (or, in tests, the dev login) has proved an identity; this finds whose it is.

- Known identity: that person signs in.
- New identity with an invite code: a new member, and the code is spent. A code made on the server with
  `python -m app.owner_code` makes it the owner's instead.
- Anything else stays outside. The household is invite-only.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import hash_token, now, open_session
from ..models import AuthIdentity, AuthSession, Invite, OAuthGrant, User

INVITE_DAYS = 7
OWNER_CODE_DAYS = 1
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no I, O, 0 or 1 to mix up


def new_code() -> str:
    """Ten letters and digits, about 50 bits: "K7QMB-X2RTN"."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(10))
    return f"{raw[:5]}-{raw[5:]}"


def hash_code(code: str) -> str:
    return hash_token("".join(c for c in code.upper() if c.isalnum()))


def make_invite(db: Session, owner: User, name: str | None, for_owner: bool = False) -> tuple[Invite, str]:
    code = new_code()
    invite = Invite(code_hash=hash_code(code), name=name, created_by=owner.id, for_owner=for_owner,
                    expires_at=now() + timedelta(days=OWNER_CODE_DAYS if for_owner else INVITE_DAYS))
    db.add(invite)
    db.commit()
    db.refresh(invite)
    return invite, code


def open_invite(db: Session, code: str | None, at: datetime | None = None, lock: bool = False) -> Invite | None:
    """The invite behind a code, if it can still be used."""
    if not code or not code.strip():
        return None
    q = select(Invite).where(Invite.code_hash == hash_code(code), Invite.used_at.is_(None),
                             Invite.revoked_at.is_(None), Invite.expires_at > (at or now()))
    return db.scalar(q.with_for_update() if lock else q)


def identity(db: Session, provider: str, subject: str) -> AuthIdentity | None:
    return db.scalar(select(AuthIdentity).where(AuthIdentity.provider == provider,
                                                AuthIdentity.subject == subject))


def lock_user(db: Session, user_id: int) -> User | None:
    """The person as they are now, held until commit: signing in and being removed take turns."""
    return db.scalar(select(User).where(User.id == user_id).with_for_update()
                     .execution_options(populate_existing=True))


def sign_out_everywhere(db: Session, user_id: int) -> None:
    """Their phones, and any AI client they connected."""
    for kind in (AuthSession, OAuthGrant):
        db.execute(update(kind).where(kind.user_id == user_id, kind.revoked_at.is_(None)).values(revoked_at=now()))


def enter(db: Session, provider: str, subject: str, *, invite_code: str | None = None, name: str | None = None,
          device: str = "") -> tuple[User, str]:
    """Signs the proved identity in, or raises 403 (or 409 for a clash). Commits only on success, so a
    sign-in refused for want of an invite can be sent again with one."""
    found = identity(db, provider, subject)
    user = lock_user(db, found.user_id) if found else None
    if user is None or user.disabled_at:
        invite = open_invite(db, invite_code, lock=True)
        if invite is None:
            raise HTTPException(403, "That invite code isn't right, was used already, or has run out"
                                if invite_code and invite_code.strip()
                                else "Forge Lab is invite-only: ask the household's owner for a code")
        if user is None:
            if invite.for_owner:
                user = lock_user(db, invite.created_by)
            else:
                user = User(name=(invite.name or name or "").strip()[:80] or "Member")
                db.add(user)
                db.flush()
            db.add(AuthIdentity(user_id=user.id, provider=provider, subject=subject))
        elif invite.for_owner:
            raise HTTPException(403, "That code is for the owner, and this sign-in is a removed member's")
        else:
            user.disabled_at = None  # invited back, to the same data, but not on their old phones
            sign_out_everywhere(db, user.id)
        invite.used_at, invite.used_by = now(), user.id
    token = open_session(db, user, device)
    try:
        db.commit()
    except IntegrityError as exc:  # the same new identity, twice at once
        db.rollback()
        raise HTTPException(409, "Try signing in again") from exc
    return user, token
