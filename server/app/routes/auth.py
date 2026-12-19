"""Signing in. These routes work without a token; each answers with one, shown only then."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy.orm import Session

from ..auth import SignedIn, maybe_signed_in
from ..config import get_settings
from ..db import get_db
from ..schemas import (
    AppleIn, DevIn, GoogleIn, NonceOut, PhoneStart, PhoneStarted, PhoneVerify, Providers, SignInBase, SignInOut,
)
from ..signin import phone as phones
from ..signin.door import enter
from ..signin.oidc import APPLE, GOOGLE, make_nonce, spend_nonce
from ..signin.sms import SmsSender, get_sender
from .account import me_out

router = APIRouter(prefix="/auth", tags=["sign in"])


@router.get("/providers", response_model=Providers, summary="Which ways to sign in this server has")
def providers() -> Providers:
    s = get_settings()
    return Providers(apple=bool(s.apple_bundle_id), google_client_id=s.google_client_id or None,
                     phone=get_sender() is not None, phone_codes_in_log=s.sms_sender == "fake",
                     dev=s.auth_dev_login)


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


@router.post("/google", response_model=SignInOut, summary="Sign in with Google")
def google(body: GoogleIn, db: Session = Depends(get_db),
           who: SignedIn | None = Depends(maybe_signed_in)) -> SignInOut:
    """Off unless GOOGLE_CLIENT_ID is set. The token must be signed by Google, for that client, and
    hold a nonce from POST /auth/nonce."""
    client_id = get_settings().google_client_id
    if not client_id:
        raise HTTPException(404, "Google sign-in is off on this server")
    subject = GOOGLE.subject(body.id_token, client_id, body.nonce)
    spend_nonce(db, body.nonce)
    return _enter(db, "google", subject, body, who)


def _sender() -> SmsSender:
    sender = get_sender()
    if sender is None:
        raise HTTPException(404, "Signing in by phone is off on this server")
    return sender


@router.post("/phone/start", response_model=PhoneStarted, status_code=202,
             summary="Text a 6-digit code to a phone")
def phone_start(body: PhoneStart, tasks: BackgroundTasks, sender: SmsSender = Depends(_sender),
                db: Session = Depends(get_db), who: SignedIn | None = Depends(maybe_signed_in)) -> PhoneStarted:
    """Always the same answer. A text goes out only to a member's number, with a good invite code, or
    to someone signed in who is adding their number."""
    phone, request_id, text = phones.start(db, body.phone, body.invite_code, signed_in=who is not None)
    if text:  # after the answer, so how long it takes says nothing
        tasks.add_task(sender.send, phone, text)
    return PhoneStarted(request_id=request_id, expires_in=phones.CODE_MINUTES * 60)


@router.post("/phone/verify", response_model=SignInOut, summary="Sign in with the code from the text")
def phone_verify(body: PhoneVerify, _: SmsSender = Depends(_sender), db: Session = Depends(get_db),
                 who: SignedIn | None = Depends(maybe_signed_in)) -> SignInOut:
    return _enter(db, "phone", phones.verify(db, body.phone, body.request_id, body.code), body, who)


@router.post("/dev", response_model=SignInOut, summary="Test login, only with AUTH_DEV_LOGIN=true")
def dev(body: DevIn, db: Session = Depends(get_db),
        who: SignedIn | None = Depends(maybe_signed_in)) -> SignInOut:
    """Nothing is proved, so it's off by default. New people still need an invite."""
    if not get_settings().auth_dev_login:
        raise HTTPException(404, "Test login is off on this server")
    return _enter(db, "dev", body.login, body, who)
