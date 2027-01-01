"""create_equipment_profile: shows what it would save, and saves exactly that once they've said yes."""

from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import unicodedata
from typing import Literal

from mcp.server.mcpserver.exceptions import ToolError
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from ..models import EquipmentProfile
from ..profiles import HOME, apply_profile, cardio_mode, coverage, items_to_kit
from ..schemas import DumbbellRange, ProfileItems
from ..services import load_library
from .reader import reader
from .writer import writer

# A code only fits what was shown, to whom, by this process: after a restart they see the preview again.
_SECRET = secrets.token_bytes(32)


class Dumbbells(DumbbellRange):
    model_config = ConfigDict(extra="forbid")


class Checklist(ProfileItems):
    """What's there. The planner uses the checklist, `trx` for TRX or other suspension straps included; anything that
    isn't on it (kettlebells, a rower, a barbell) goes in `gear`, which is kept for reading. Bodyweight moves are always possible."""

    model_config = ConfigDict(extra="forbid")  # a guessed field is an error, not quietly lost
    dumbbells: Dumbbells | None = None


class Place(BaseModel):
    id: str
    name: str
    equipment: ProfileItems
    notes: str | None


class Result(BaseModel):
    status: Literal["preview", "saved"] = Field(description="preview: nothing has been saved yet")
    profile: Place = Field(description="Exactly what is, or would be, saved")
    replaces: Place | None = Field(description="Their profile that this overwrites, as it was")
    cardio: Literal["treadmill", "bike", "bodyweight"] = Field(description="How the running parts are done there")
    cannot_train: list[str] = Field(description="Kinds of moves nothing there allows; workouts go without them")
    confirm: str | None = Field(description="On a preview: the code to pass once they've said yes")


def _id_for(name: str, taken: set[str]) -> str:
    """The same id the app would give it (ProfileSlug in Travel.swift)."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).lower()
    slug = re.sub(r"[^a-z0-9]+", "-", plain).strip("-")[:36].strip("-") or "gym"
    return next(c for c in (slug, *(f"{slug}-{n}" for n in range(2, 1000))) if c not in taken)


def _place(row: EquipmentProfile) -> Place:
    return Place(id=row.id, name=row.name, equipment=ProfileItems.model_validate(row.items), notes=row.notes)


def _code(user_id: int, new: Place, old: EquipmentProfile | None) -> str:
    shown = json.dumps([user_id, new.model_dump(mode="json"), old and old.updated_at.isoformat()], sort_keys=True)
    return hmac.new(_SECRET, shown.encode(), hashlib.sha256).hexdigest()[:20]


def _may_replace(user_id: int, old: EquipmentProfile | None, overwrite: bool) -> None:
    if old is None or old.id == HOME:
        raise ToolError("That's the home gym, which can only be changed in the app. Use another name.")
    if old.created_by != user_id:
        raise ToolError(f"There's already a profile called {old.name}, and it isn't one this person is known to have "
                        "made, so it can't be replaced from here. Use another name, or change it in the app.")
    if not overwrite:
        raise ToolError(f"They already have a profile called {old.name}. Nothing was changed. Use another name or, "
                        "if they want to replace it, call again with overwrite.")


def create(user_id: int, name: str, equipment: ProfileItems, notes: str, overwrite: bool,
           confirm: str | None) -> Result:
    name = " ".join(name.split())
    if not name:
        raise ToolError("The place needs a name.")
    items = equipment.model_dump(mode="json")
    with reader(user_id) as db:
        rows = db.scalars(select(EquipmentProfile).order_by(EquipmentProfile.id)).all()
        old = next((r for r in rows if name.casefold() in (r.name.casefold(), r.id)), None)
        if old or name.casefold() == HOME:
            _may_replace(user_id, old, overwrite)
        new = Place(id=old.id if old else _id_for(name, {HOME, *(r.id for r in rows)}), name=name, equipment=ProfileItems.model_validate(items),
                    notes=notes.strip() or None)
        gaps = [s.replace("_", " ") for s, n in coverage(apply_profile(load_library(db), items)).items() if not n]
    result = Result(status="preview", profile=new, replaces=_place(old) if old else None,
                    cardio=cardio_mode(items_to_kit(items)), cannot_train=gaps, confirm=_code(user_id, new, old))
    if confirm is None:
        return result
    if not hmac.compare_digest(confirm.encode(), result.confirm.encode()):
        raise ToolError("Nothing was saved: that code isn't for these details, or the preview is out of date. Call "
                        "again without `confirm`, and show them the new preview.")
    _save(user_id, new, old)
    return result.model_copy(update={"status": "saved", "confirm": None})


def _save(user_id: int, new: Place, old: EquipmentProfile | None) -> None:
    changed = ToolError("Nothing was saved: that profile was changed a moment ago. Start again with a new preview.")
    items = new.equipment.model_dump(mode="json")
    with writer(user_id) as db:
        if old is None:
            db.add(EquipmentProfile(id=new.id, name=new.name, items=items, notes=new.notes, created_by=user_id))
        else:
            row = db.scalar(select(EquipmentProfile).where(
                EquipmentProfile.id == new.id, EquipmentProfile.created_by == user_id,
                EquipmentProfile.updated_at == old.updated_at).with_for_update())
            if row is None:
                raise changed
            row.name, row.items, row.notes = new.name, items, new.notes
        try:
            db.commit()
        except IntegrityError as exc:
            raise changed from exc
