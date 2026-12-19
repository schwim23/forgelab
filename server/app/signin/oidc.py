"""Checking an ID token from Apple or Google: signed by them, for this app, fresh, and for the
sign-in this server started (the nonce)."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Callable
from dataclasses import dataclass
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


def make_nonce(db: Session) -> str:
    """A single-use random value the provider must put in the token, so an old token can't be replayed."""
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


@dataclass(frozen=True)
class Provider:
    """One identity provider. `nonce_claim` is what it puts in the token for our nonce."""

    name: str
    jwks_url: str
    issuers: tuple[str, ...]
    nonce_claim: Callable[[str], str]

    def signing_key(self, token: str) -> Any:
        return _keys(self.jwks_url).get_signing_key_from_jwt(token).key

    def subject(self, token: str, audience: str, nonce: str) -> str:
        """Who the token says this is. 401 if anything about it is off, 503 if the keys can't be had."""
        try:
            claims = jwt.decode(
                token, self.signing_key(token), algorithms=["RS256"], audience=audience,
                issuer=list(self.issuers), leeway=60, options={"require": ["exp", "iat", "iss", "aud", "sub"]})
        except jwt.PyJWKClientConnectionError as exc:
            raise HTTPException(503, f"Can't reach {self.name} to check the sign-in. Try again soon.") from exc
        except jwt.PyJWTError as exc:
            raise HTTPException(401, f"{self.name} sign-in didn't check out. Try again.") from exc
        claimed = claims.get("nonce")
        if not isinstance(claimed, str) or not hmac.compare_digest(claimed.encode(), self.nonce_claim(nonce).encode()):
            raise HTTPException(401, f"{self.name} sign-in didn't check out. Try again.")
        if not claims["sub"]:
            raise HTTPException(401, f"{self.name} sign-in didn't check out. Try again.")
        return claims["sub"]


@lru_cache
def _keys(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, lifespan=3600, timeout=10)


# The app gives Apple the nonce's SHA-256, and Apple puts that in the token.
APPLE = Provider("Apple", "https://appleid.apple.com/auth/keys", ("https://appleid.apple.com",), sha256_hex)

# Google puts the nonce in the token as it was given.
GOOGLE = Provider("Google", "https://www.googleapis.com/oauth2/v3/certs",
                  ("https://accounts.google.com", "accounts.google.com"), lambda nonce: nonce)
