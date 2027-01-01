"""Ticks something on the home gym's checklist, without changing anything else. Run on the server, by its owner:

    make home-add KIT=trx

Safe to run twice. Only the `home` profile changes; travel profiles don't.
"""

from __future__ import annotations

import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import _sessionmaker
from .models import EquipmentProfile
from .profiles import HOME
from .schemas import ProfileItems

KITS = {"trx": "TRX suspension straps", "bands": "Resistance bands"}  # what to call it in `gear`


def add(db: Session, kit: str) -> bool:
    """False if it was there already."""
    row = db.scalar(select(EquipmentProfile).where(EquipmentProfile.id == HOME).with_for_update())
    if row is None:
        raise LookupError("the home gym has never been filled in, so there's no checklist to add to")
    gear = list(row.items.get("gear") or [])
    if not any(kit in g.lower() for g in gear):
        gear.append(KITS[kit])
    items = {**row.items, kit: True, "gear": gear}
    if items == row.items:
        return False
    ProfileItems.model_validate(items)
    row.items = items
    db.commit()
    return True


def main(args: list[str]) -> int:
    if len(args) != 1 or args[0] not in KITS:
        print(f"which one? {' or '.join(KITS)}", file=sys.stderr)
        return 2
    try:
        with _sessionmaker()() as db:
            added = add(db, args[0])
    except (LookupError, ValueError) as exc:
        print(f"Nothing changed: {exc}", file=sys.stderr)
        return 1
    print(f"The home gym {'now has' if added else 'already had'} {KITS[args[0]]}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
