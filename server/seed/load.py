"""Load shared/exercises.yaml into the exercises table (run on every api start).

New moves are added, existing ones updated, and moves no longer in the file marked inactive.
Favorites and bans live in exercise_prefs and are never touched here.
"""

from __future__ import annotations

import sys

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import _sessionmaker
from app.exercise_library import load_rows, yaml_path
from app.models import Exercise
from app.services import get_settings_row


def seed(db: Session, rows: list[dict] | None = None) -> tuple[int, int]:
    rows = rows if rows is not None else load_rows()
    ids = {r["id"] for r in rows}
    for r in rows:
        stmt = insert(Exercise).values(**r)
        db.execute(stmt.on_conflict_do_update(
            index_elements=["id"], set_={k: stmt.excluded[k] for k in r if k != "id"}))
    retired = 0
    for ex in db.scalars(select(Exercise).where(Exercise.id.not_in(ids), Exercise.active)):
        ex.active = False
        retired += 1
    get_settings_row(db)
    db.commit()
    return len(rows), retired


def main() -> int:
    with _sessionmaker()() as db:
        n, retired = seed(db)
    print(f"Seeded {n} exercises from {yaml_path()}" + (f"; retired {retired}" if retired else ""),
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
