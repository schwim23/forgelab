"""Signing in with a phone number and a 6-digit code.

A code lasts 10 minutes and 5 tries, and is stored only as a salted scrypt hash. Asking for one
always gets the same answer, whether or not the number is in the household, but a text only goes to
a member's number, to someone with a good invite code, or to a member adding their number.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import timedelta

from fastapi import HTTPException
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from ..auth import now
from ..models import PhoneCode, User
from .door import identity, open_invite
from .sms import SmsSender

CODE_MINUTES = 10
TRIES = 5
RESEND_SECONDS = 30
CODES_AN_HOUR = 5
WRONG = "That code isn't right, or it has run out"


def normal(phone: str) -> str:
    """"(908) 555-0123" and "+1 908 555 0123" are the same number: "+19085550123"."""
    digits = re.sub(r"\D", "", phone)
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
    """Requests about the same number take turns until commit, so limits can't be raced."""
    db.execute(select(func.pg_advisory_xact_lock(func.hashtext(phone))))


def start(db: Session, sender: SmsSender, phone: str, invite_code: str | None,
          signed_in: bool = False) -> None:
    phone, at = normal(phone), now()
    _one_at_a_time(db, phone)
    db.execute(delete(PhoneCode).where(PhoneCode.created_at < at - timedelta(days=1)))
    recent = db.scalars(select(PhoneCode.created_at).where(
        PhoneCode.phone == phone, PhoneCode.created_at > at - timedelta(hours=1))).all()
    if recent and at - max(recent) < timedelta(seconds=RESEND_SECONDS):
        raise HTTPException(429, f"Wait {RESEND_SECONDS} seconds before asking for another code")
    if len(recent) >= CODES_AN_HOUR:
        raise HTTPException(429, "Too many codes for this number. Try again in an hour.")
    code, salt = f"{secrets.randbelow(10**6):06d}", secrets.token_hex(16)
    db.add(PhoneCode(phone=phone, salt=salt, code_hash=hash_code(code, salt), created_at=at,
                     expires_at=at + timedelta(minutes=CODE_MINUTES)))
    known = identity(db, "phone", phone)
    member = known is not None and db.get(User, known.user_id).disabled_at is None
    welcome = member or signed_in or open_invite(db, invite_code) is not None
    db.commit()
    if welcome:
        sender.send(phone, f"{code} is your Forge Lab code. It works for {CODE_MINUTES} minutes.")


def verify(db: Session, phone: str, code: str) -> str:
    """The number, if the code is right. Every wrong try counts, and is saved before the answer goes
    out. A right code is spent in the caller's transaction, so it survives a missing invite."""
    phone, at = normal(phone), now()
    _one_at_a_time(db, phone)
    row = db.scalar(select(PhoneCode).where(PhoneCode.phone == phone).order_by(PhoneCode.id.desc()).limit(1))
    if row is None or row.used_at or row.expires_at <= at:
        raise HTTPException(401, WRONG)
    if row.tries >= TRIES:
        raise HTTPException(401, "Too many tries. Ask for a new code.")
    if not hmac.compare_digest(hash_code(code, row.salt), row.code_hash):
        row.tries += 1
        db.commit()
        raise HTTPException(401, WRONG if row.tries < TRIES else "Too many tries. Ask for a new code.")
    row.used_at = at
    return phone
