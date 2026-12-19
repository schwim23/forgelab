"""Checking an ID token from Apple: signed by them, for this app, fresh, and for the sign-in this
server started (the nonce)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import timedelta
from functools import lru_cache
from typing import Any

import jwt
from fastapi import HTTPException
from sqlalchemy import delete
from sqlalchemy.orm import Session

from ..auth import hash_token, now
from ..models import AuthNonce

NONCE_MINUTES = 10
KEYS_URL = "https://appleid.apple.com/auth/keys"
ISSUER = "https://appleid.apple.com"


def make_nonce(db: Session) -> str:
    """A single-use random value Apple must put in the token, so an old token can't be replayed."""
    db.execute(delete(AuthNonce).where(AuthNonce.expires_at < now()))
    nonce = secrets.token_urlsafe(32)
    db.add(AuthNonce(nonce_hash=hash_token(nonce), expires_at=now() + timedelta(minutes=NONCE_MINUTES)))
    db.commit()
    return nonce


def spend_nonce(db: Session, nonce: str) -> None:
    """Part of the caller's transaction: if the sign-in is refused, the nonce isn't spent."""
    gone = db.execute(delete(AuthNonce).where(AuthNonce.nonce_hash == hash_token(nonce), AuthNonce.expires_at > now())
                      .returning(AuthNonce.nonce_hash)).first()
    if gone is None:
        raise HTTPException(401, "That sign-in took too long or was used already. Try again.")


def sha256_hex(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


@lru_cache
def _keys() -> jwt.PyJWKClient:
    return jwt.PyJWKClient(KEYS_URL, cache_keys=True, lifespan=3600, timeout=10)


def signing_key(token: str) -> Any:
    return _keys().get_signing_key_from_jwt(token).key


def subject(token: str, audience: str, nonce: str) -> str:
    """Who the token says this is. 401 if anything about it is off, 503 if Apple's keys can't be had."""
    wrong = HTTPException(401, "Apple sign-in didn't check out. Try again.")
    try:
        claims = jwt.decode(token, signing_key(token), algorithms=["RS256"], audience=audience, issuer=ISSUER,
                            leeway=60, options={"require": ["exp", "iat", "iss", "aud", "sub"]})
    except jwt.PyJWKClientConnectionError as exc:
        raise HTTPException(503, "Can't reach Apple to check the sign-in. Try again soon.") from exc
    except jwt.PyJWTError as exc:
        raise wrong from exc
    # The app gives Apple the nonce's SHA-256, and Apple puts that in the token.
    claimed = claims.get("nonce")
    if not isinstance(claimed, str) or not hmac.compare_digest(claimed.encode(), sha256_hex(nonce).encode()):
        raise wrong
    if not claims["sub"]:
        raise wrong
    return claims["sub"]
