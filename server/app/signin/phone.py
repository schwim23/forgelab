"""Signing in with a phone number and a 6-digit code.

A code lasts 10 minutes and 5 tries (15 a day for a number), and is stored only as a salted scrypt hash. Asking for one
always gets the same answer, whether or not the number is in the household, but a text only goes to
a member's number, to someone with a good invite code, or to a member adding their number.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import re
import secrets
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..auth import hash_token, now
from ..models import PhoneCode, User
from .door import identity, open_invite

log = logging.getLogger("forgelab.phone")

CODE_MINUTES = 10
TRIES = 5
TRIES_A_DAY = 15  # for one number, over all its codes: about 0.5% a year for someone guessing daily
RESEND_SECONDS = 30
CODES_AN_HOUR = 5
WRONG = "That code isn't right, or it has run out"


def normal(phone: str) -> str:
    """"(908) 555-0123" and "+1 908 555 0123" are the same number: "+19085550123"."""
    digits = re.sub(r"[^0-9]", "", phone)
    if not phone.strip().startswith("+"):
        digits = f"1{digits}" if len(digits) == 10 else digits
        if not (len(digits) == 11 and digits.startswith("1")):
            raise HTTPException(422, "Type a US number, or start with + and the country code")
    if not 8 <= len(digits) <= 15:
        raise HTTPException(422, "That doesn't look like a phone number")
    return f"+{digits}"


def hash_code(code: str, salt: str) -> str:
    return hashlib.scrypt(code.encode(), salt=bytes.fromhex(salt), n=2**14, r=8, p=1, dklen=32).hex()


def _one_at_a_time(db: Session, phone: str) -> None:
    """One request about a number at a time, until commit, so limits can't be raced. A second one is
    turned away, not kept waiting, so a flood can't tie up the database's connections."""
    if not db.scalar(select(func.pg_try_advisory_xact_lock(func.hashtext(phone)))):
        raise HTTPException(429, "Try again in a moment")


def start(db: Session, phone: str, invite_code: str | None, signed_in: bool = False) -> tuple[str, str, str | None]:
    """Makes a code. Returns the number, the id to send back with the code, and the text to send (None
    for someone who shouldn't get one)."""
    phone, at = normal(phone), now()
    _one_at_a_time(db, phone)
    db.execute(delete(PhoneCode).where(PhoneCode.created_at < at - timedelta(days=1)))
    recent = db.scalars(select(PhoneCode.created_at).where(
        PhoneCode.phone == phone, PhoneCode.created_at > at - timedelta(hours=1))).all()
    if recent and at - max(recent) < timedelta(seconds=RESEND_SECONDS):
        raise HTTPException(429, f"Wait {RESEND_SECONDS} seconds before asking for another code")
    if len(recent) >= CODES_AN_HOUR:
        raise HTTPException(429, "Too many codes for this number. Try again in an hour.")
    code, salt, request_id = f"{secrets.randbelow(10**6):06d}", secrets.token_hex(16), secrets.token_urlsafe(24)
    db.add(PhoneCode(phone=phone, request_hash=hash_token(request_id), salt=salt, code_hash=hash_code(code, salt),
                     created_at=at, expires_at=at + timedelta(minutes=CODE_MINUTES)))
    known = identity(db, "phone", phone)
    member = known is not None and db.get(User, known.user_id).disabled_at is None
    welcome = member or signed_in or open_invite(db, invite_code) is not None
    db.commit()
    text = f"{code} is your Forge Lab code. It works for {CODE_MINUTES} minutes."
    return phone, request_id, text if welcome else None


def verify(db: Session, phone: str, request_id: str, code: str) -> str:
    """The number, if the code is right for that request: nobody else's request can use up its tries.
    Every wrong try counts, and is saved before the answer goes out. A right code is spent in the
    caller's transaction, so it survives a missing invite."""
    phone, at = normal(phone), now()
    _one_at_a_time(db, phone)
    wrong_today = db.scalar(select(func.coalesce(func.sum(PhoneCode.tries), 0)).where(
        PhoneCode.phone == phone, PhoneCode.created_at > at - timedelta(days=1)))
    if wrong_today >= TRIES_A_DAY:
        log.warning("Phone sign-in: the number ending %s is locked for a day", phone[-4:])
        raise HTTPException(429, "Too many wrong codes for this number today. Sign in another way, or tomorrow.")
    row = db.scalar(select(PhoneCode).where(PhoneCode.phone == phone,
                                            PhoneCode.request_hash == hash_token(request_id)))
    if row is None or row.used_at or row.expires_at <= at:
        raise HTTPException(401, WRONG)
    if row.tries >= TRIES:
        raise HTTPException(401, "Too many tries. Ask for a new code.")
    if not hmac.compare_digest(hash_code(code, row.salt), row.code_hash):
        row.tries += 1
        db.commit()
        log.warning("Phone sign-in: wrong code for the number ending %s (try %s)", phone[-4:], row.tries)
        raise HTTPException(401, WRONG if row.tries < TRIES else "Too many tries. Ask for a new code.")
    row.used_at = at
    return phone
