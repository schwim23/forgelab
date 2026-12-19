"""Signing in with Apple. These routes work without a token; signing in answers with one, shown only then."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..schemas import AppleIn, DevIn, NonceOut, Providers, SignInBase, SignInOut
from ..signin import apple as apple_id
from ..signin.door import enter
from .account import me_out

router = APIRouter(prefix="/auth", tags=["sign in"])


@router.get("/providers", response_model=Providers, summary="Whether Sign in with Apple is on")
def providers() -> Providers:
    s = get_settings()
    return Providers(apple=bool(s.apple_bundle_id), dev=s.auth_dev_login)


@router.post("/nonce", response_model=NonceOut, status_code=201, summary="A single-use nonce for Apple, good for 10 minutes")
def nonce(db: Session = Depends(get_db)) -> NonceOut:
    return NonceOut(nonce=apple_id.make_nonce(db))


def _enter(db: Session, provider: str, subject: str, body: SignInBase) -> SignInOut:
    user, token = enter(db, provider, subject, invite_code=body.invite_code, name=body.name, device=body.device)
    return SignInOut(token=token, me=me_out(db, user))


@router.post("/apple", response_model=SignInOut, summary="Sign in with Apple")
def apple(body: AppleIn, db: Session = Depends(get_db)) -> SignInOut:
    """The token must be signed by Apple, for this app's bundle id, and hold the SHA-256 of a nonce
    from POST /auth/nonce."""
    bundle_id = get_settings().apple_bundle_id
    if not bundle_id:
        raise HTTPException(404, "Sign in with Apple is off on this server")
    subject = apple_id.subject(body.identity_token, bundle_id, body.nonce)
    apple_id.spend_nonce(db, body.nonce)
    return _enter(db, "apple", subject, body)


@router.post("/dev", response_model=SignInOut, summary="Test login, only with AUTH_DEV_LOGIN=true")
def dev(body: DevIn, db: Session = Depends(get_db)) -> SignInOut:
    """Nothing is proved, so it's off by default. New people still need an invite."""
    if not get_settings().auth_dev_login:
        raise HTTPException(404, "Test login is off on this server")
    return _enter(db, "dev", body.login, body)
