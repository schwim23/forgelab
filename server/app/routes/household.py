"""The household, for its owner: who's in it, and one-time invite codes."""

from collections import defaultdict

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from ..auth import now, require_owner
from ..db import get_db
from ..models import AuthIdentity, Invite, User
from ..schemas import HouseholdOut, InviteCreate, InviteMade, InviteOut, Member
from ..signin.door import lock_user, make_invite, sign_out_everywhere

router = APIRouter(prefix="/household", tags=["household"])


@router.get("", response_model=HouseholdOut, summary="Members and open invites (owner only)")
def household(_: User = Depends(require_owner), db: Session = Depends(get_db)) -> HouseholdOut:
    """Names and how they sign in, never anyone's workouts."""
    providers = defaultdict(list)
    for uid, provider in db.execute(select(AuthIdentity.user_id, AuthIdentity.provider).order_by(AuthIdentity.id)):
        if provider not in providers[uid]:
            providers[uid].append(provider)
    users = db.scalars(select(User).where(User.disabled_at.is_(None)).order_by(User.id))
    invites = db.scalars(select(Invite).where(Invite.used_at.is_(None), Invite.revoked_at.is_(None), Invite.for_owner.is_(False),
                                              Invite.expires_at > now()).order_by(Invite.id.desc()))
    return HouseholdOut(
        members=[Member(id=u.id, name=u.name, is_owner=u.is_owner, joined=u.created_at, providers=providers[u.id])
                 for u in users],
        invites=[InviteOut(id=i.id, name=i.name, created_at=i.created_at, expires_at=i.expires_at) for i in invites])


@router.post("/invites", response_model=InviteMade, status_code=201,
             summary="A one-time invite code, shown once, good for 7 days (owner only)")
def invite(body: InviteCreate, owner: User = Depends(require_owner), db: Session = Depends(get_db)) -> InviteMade:
    row, code = make_invite(db, owner, body.name)
    return InviteMade(id=row.id, name=row.name, created_at=row.created_at, expires_at=row.expires_at, code=code)


@router.delete("/invites/{invite_id}", status_code=204, summary="Cancel an unused invite (owner only)")
def cancel_invite(invite_id: int, _: User = Depends(require_owner), db: Session = Depends(get_db)) -> Response:
    done = db.execute(update(Invite).where(Invite.id == invite_id, Invite.used_at.is_(None))
                      .values(revoked_at=now()).returning(Invite.id)).first()
    db.commit()
    if not done:
        raise HTTPException(404, "No such invite, or someone has used it")
    return Response(status_code=204)


@router.delete("/members/{user_id}", status_code=204,
               summary="Remove a member: signed out everywhere, data kept (owner only)")
def remove_member(user_id: int, owner: User = Depends(require_owner), db: Session = Depends(get_db)) -> Response:
    if user_id == owner.id:
        raise HTTPException(409, "The owner can't be removed")
    user = lock_user(db, user_id)
    if not user or user.disabled_at:
        raise HTTPException(404, "No such member")
    user.disabled_at = now()
    sign_out_everywhere(db, user.id)
    db.commit()
    return Response(status_code=204)
