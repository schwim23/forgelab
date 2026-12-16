"""Bearer device tokens. Tokens are random, shown once, and stored only as a SHA-256 hash."""

from __future__ import annotations

import hashlib
import secrets

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import get_db
from .models import DeviceToken

bearer = HTTPBearer(auto_error=False)


def new_token() -> str:
    return "flab_" + secrets.token_urlsafe(32)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def require_token(
    creds: HTTPAuthorizationCredentials | None = Depends(bearer),
    db: Session = Depends(get_db),
) -> DeviceToken:
    unauthorized = HTTPException(
        status.HTTP_401_UNAUTHORIZED, "Missing or unknown device token",
        headers={"WWW-Authenticate": "Bearer"},
    )
    if creds is None or not creds.credentials:
        raise unauthorized
    row = db.scalar(select(DeviceToken).where(
        DeviceToken.token_hash == hash_token(creds.credentials), DeviceToken.revoked_at.is_(None),
    ))
    if row is None:
        raise unauthorized
    return row
