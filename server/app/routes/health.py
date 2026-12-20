from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.orm import Session

from ..config import get_settings
from ..db import get_db
from ..schemas import Health

router = APIRouter(tags=["health"])


@router.get("/health", response_model=Health, summary="Liveness, database check, app version")
def health(db: Session = Depends(get_db)) -> Health:
    """The only endpoint that needs no token, so the phone can tell "server down" from "bad token"."""
    try:
        db.execute(text("select 1"))
        db_ok = True
    except Exception:
        db_ok = False
    s = get_settings()
    return Health(status="ok" if db_ok else "degraded", db="ok" if db_ok else "error",
                  version=s.version, build=s.build, commit=s.commit)
