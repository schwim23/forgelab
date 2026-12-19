"""The door. A provider (Apple, phone, Google) has proved an identity; this finds whose it is.

- Known identity: that person signs in.
- New identity, signed in already and asked to link: it's added to that person.
- New identity with an invite code: a new member, and the code is spent.
- Anything else stays outside. The household is invite-only.
"""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..auth import SignedIn, hash_token, now, open_session
from ..models import AuthIdentity, AuthSession, Invite, User

INVITE_DAYS = 7
ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # no I, O, 0 or 1 to mix up


def new_code() -> str:
    """Ten letters and digits, about 50 bits: "K7QMB-X2RTN"."""
    raw = "".join(secrets.choice(ALPHABET) for _ in range(10))
    return f"{raw[:5]}-{raw[5:]}"


def hash_code(code: str) -> str:
    return hash_token("".join(c for c in code.upper() if c.isalnum()))


def make_invite(db: Session, owner: User, name: str | None) -> tuple[Invite, str]:
    code = new_code()
    invite = Invite(code_hash=hash_code(code), name=name, created_by=owner.id,
                    expires_at=now() + timedelta(days=INVITE_DAYS))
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


def sign_out_everywhere(db: Session, user_id: int, keep: AuthSession | None = None) -> None:
    q = update(AuthSession).where(AuthSession.user_id == user_id, AuthSession.revoked_at.is_(None))
    if keep is not None:
        q = q.where(AuthSession.id != keep.id)
    db.execute(q.values(revoked_at=now()))


def _still_signed_in(db: Session, who: SignedIn) -> None:
    """Adding a way to sign in needs a sign-in that's good at this moment, not just when the request came."""
    user = lock_user(db, who.user.id)
    session = who.session and db.scalar(select(AuthSession).where(AuthSession.id == who.session.id)
                                        .execution_options(populate_existing=True))
    if user is None or user.disabled_at or (session and session.revoked_at):
        raise HTTPException(401, "Not signed in")


def enter(db: Session, provider: str, subject: str, *, invite_code: str | None = None, name: str | None = None,
          device: str = "", link_to: SignedIn | None = None) -> tuple[User, str]:
    """Signs the proved identity in, or raises 403 (or 409 for a clash). Commits only on success, so a
    sign-in refused for want of an invite can be sent again with one."""
    found = identity(db, provider, subject)
    if link_to:
        _still_signed_in(db, link_to)
        if found and found.user_id != link_to.user.id:
            raise HTTPException(409, "That sign-in already belongs to someone else in the household")
        user = link_to.user
        if not found:
            db.add(AuthIdentity(user_id=user.id, provider=provider, subject=subject))
        if link_to.session:
            link_to.session.revoked_at = now()  # the new token replaces it on this phone
    else:
        user = lock_user(db, found.user_id) if found else None
        if user is None or user.disabled_at:
            invite = open_invite(db, invite_code, lock=True)
            if invite is None:
                raise HTTPException(403, "That invite code isn't right, was used already, or has run out"
                                    if invite_code and invite_code.strip()
                                    else "Forge Lab is invite-only: ask the household's owner for a code")
            if user is None:
                user = User(name=(invite.name or name or "").strip()[:80] or "Member")
                db.add(user)
                db.flush()
                db.add(AuthIdentity(user_id=user.id, provider=provider, subject=subject))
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
