"""Your own account: who you are, how you sign in, and the phones you're signed in on."""

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import SignedIn, now, require_signed_in, require_user
from ..db import get_db
from ..models import AuthIdentity, AuthSession, User
from ..schemas import IdentityOut, MeOut, MeUpdate, PhoneSession

router = APIRouter(tags=["account"])


def me_out(db: Session, user: User) -> MeOut:
    rows = db.scalars(select(AuthIdentity).where(AuthIdentity.user_id == user.id).order_by(AuthIdentity.id))
    return MeOut(id=user.id, name=user.name, is_owner=user.is_owner, identities=[
        IdentityOut(provider=i.provider, label=f"ends in {i.subject[-4:]}" if i.provider == "phone" else None)
        for i in rows])


@router.get("/me", response_model=MeOut, summary="Who you're signed in as")
def me(user: User = Depends(require_user), db: Session = Depends(get_db)) -> MeOut:
    return me_out(db, user)


@router.patch("/me", response_model=MeOut, summary="Change your name")
def rename(body: MeUpdate, user: User = Depends(require_user), db: Session = Depends(get_db)) -> MeOut:
    user.name = body.name
    db.commit()
    return me_out(db, user)


@router.get("/me/sessions", response_model=list[PhoneSession], summary="Phones you're signed in on")
def phones(who: SignedIn = Depends(require_signed_in), db: Session = Depends(get_db)) -> list[PhoneSession]:
    rows = db.scalars(select(AuthSession).where(AuthSession.user_id == who.user.id, AuthSession.revoked_at.is_(None))
                      .order_by(AuthSession.last_used_at.desc()))
    return [PhoneSession(id=s.id, device=s.device, created_at=s.created_at, last_used_at=s.last_used_at,
                         current=who.session is not None and s.id == who.session.id) for s in rows]


@router.delete("/me/sessions/{session_id}", status_code=204, summary="Sign a phone out")
def sign_out_phone(session_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)) -> Response:
    row = db.scalar(select(AuthSession).where(AuthSession.id == session_id, AuthSession.user_id == user.id,
                                              AuthSession.revoked_at.is_(None)))
    if not row:
        raise HTTPException(404, "No such phone")
    row.revoked_at = now()
    db.commit()
    return Response(status_code=204)


@router.post("/auth/sign-out", status_code=204, summary="Sign out: this token stops working")
def sign_out(who: SignedIn = Depends(require_signed_in), db: Session = Depends(get_db)) -> Response:
    """A device token made on the server isn't touched; `make tokens` there manages those."""
    if who.session:
        who.session.revoked_at = now()
        db.commit()
    return Response(status_code=204)
