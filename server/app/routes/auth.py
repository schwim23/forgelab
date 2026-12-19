"""Signing in. These routes work without a token; each answers with one, shown only then."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from ..auth import SignedIn, maybe_signed_in
from ..config import get_settings
from ..db import get_db
from ..schemas import AppleIn, NonceOut, Providers, SignInBase, SignInOut
from ..signin.door import enter
from ..signin.oidc import APPLE, make_nonce, spend_nonce
from .account import me_out

router = APIRouter(prefix="/auth", tags=["sign in"])


@router.get("/providers", response_model=Providers, summary="Which ways to sign in this server has")
def providers() -> Providers:
    s = get_settings()
    return Providers(apple=bool(s.apple_bundle_id))


@router.post("/nonce", response_model=NonceOut, status_code=201,
             summary="A single-use nonce for Apple or Google, good for 10 minutes")
def nonce(db: Session = Depends(get_db)) -> NonceOut:
    return NonceOut(nonce=make_nonce(db))


def _enter(db: Session, provider: str, subject: str, body: SignInBase, who: SignedIn | None) -> SignInOut:
    if body.link and who is None:
        raise HTTPException(401, "Sign in first to add another way to sign in")
    user, token = enter(db, provider, subject, invite_code=body.invite_code, name=body.name,
                        device=body.device, link_to=who if body.link else None)
    return SignInOut(token=token, me=me_out(db, user))


@router.post("/apple", response_model=SignInOut, summary="Sign in with Apple")
def apple(body: AppleIn, db: Session = Depends(get_db),
          who: SignedIn | None = Depends(maybe_signed_in)) -> SignInOut:
    """The token must be signed by Apple, for this app's bundle id, and hold the SHA-256 of a nonce
    from POST /auth/nonce."""
    bundle_id = get_settings().apple_bundle_id
    if not bundle_id:
        raise HTTPException(404, "Sign in with Apple is off on this server")
    subject = APPLE.subject(body.identity_token, bundle_id, body.nonce)
    spend_nonce(db, body.nonce)
    return _enter(db, "apple", subject, body, who)
