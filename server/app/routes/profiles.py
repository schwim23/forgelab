"""Equipment profiles: the household's home gym, and checklists for training away from it."""

from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..auth import require_user
from ..coach.client import Coach, get_coach, off_reason
from ..coach.describe import describe
from ..db import get_db
from ..models import EquipmentProfile, User
from ..profiles import HOME, apply_profile, cardio_mode, coverage, items_to_kit
from ..schemas import DescribeIn, DescribeOut, ProfileIn, ProfileItems, ProfileOut
from ..services import load_library

router = APIRouter(tags=["profiles"])
SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def _out(db: Session, pid: str, name: str, items: dict | None) -> ProfileOut:
    lib = load_library(db) if pid == HOME else apply_profile(load_library(db), items)
    return ProfileOut(id=pid, name=name, kind="home" if pid == HOME else "travel",
                      items=None if items is None else ProfileItems.model_validate(items),
                      cardio=cardio_mode(None if items is None else items_to_kit(items)),
                      coverage=coverage(lib))


def _home(db: Session) -> ProfileOut:
    row = db.get(EquipmentProfile, HOME)
    return _out(db, HOME, row.name if row else "Home", row.items if row else None)


@router.get("/profiles", response_model=list[ProfileOut],
            summary="Equipment profiles: Home first, then saved travel profiles")
def list_profiles(db: Session = Depends(get_db)) -> list[ProfileOut]:
    rows = db.scalars(select(EquipmentProfile).where(EquipmentProfile.id != HOME).order_by(EquipmentProfile.name))
    return [_home(db)] + [_out(db, r.id, r.name, r.items) for r in rows]


@router.get("/profiles/{profile_id}", response_model=ProfileOut, summary="One equipment profile")
def get_profile(profile_id: str, db: Session = Depends(get_db)) -> ProfileOut:
    if profile_id == HOME:
        return _home(db)
    row = db.get(EquipmentProfile, profile_id)
    if not row:
        raise HTTPException(404, "No such profile")
    return _out(db, row.id, row.name, row.items)


@router.put("/profiles/{profile_id}", response_model=ProfileOut,
            summary="Save a profile from the checklist (create or replace); `home` is the owner's to change")
def put_profile(profile_id: str, body: ProfileIn, db: Session = Depends(get_db),
                user: User = Depends(require_user)) -> ProfileOut:
    if profile_id == HOME and not user.is_owner:
        raise HTTPException(403, "Only the household's owner can change the home gym")
    if not SLUG.match(profile_id):
        raise HTTPException(422, "Profile id: lowercase letters, digits and dashes, up to 40")
    items = body.items.model_dump(mode="json")
    row = db.get(EquipmentProfile, profile_id)
    if row:
        if "trx" not in body.items.model_fields_set:  # an app from before it was on the checklist: it stays as it was
            items["trx"] = bool(row.items.get("trx"))
        row.name, row.items = body.name, items
    else:
        db.add(EquipmentProfile(id=profile_id, name=body.name, items=items, created_by=user.id))
    db.commit()
    return _out(db, profile_id, body.name, items)


@router.delete("/profiles/{profile_id}", status_code=204, summary="Delete a travel profile")
def delete_profile(profile_id: str, db: Session = Depends(get_db)) -> Response:
    if profile_id == HOME:
        raise HTTPException(409, "Home can't be deleted")
    row = db.get(EquipmentProfile, profile_id)
    if row:
        db.delete(row)
        db.commit()
    return Response(status_code=204)


@router.post("/profiles/describe", response_model=DescribeOut,
             summary="Describe a gym in plain words; get a draft checklist to confirm")
def describe_gym(body: DescribeIn, db: Session = Depends(get_db),
                 coach: Coach | None = Depends(get_coach)) -> DescribeOut:
    items, unclear, built_by, fallback = describe(body.text, coach, "" if coach else off_reason())
    dumped = items.model_dump(mode="json")
    return DescribeOut(name=body.name or "Hotel gym", items=items, built_by=built_by,
                       fallback_reason=fallback, unclear=unclear,
                       coverage=coverage(apply_profile(load_library(db), dumped)))
