from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import OutsideSession
from ..schemas import OutsideIn, OutsideOut

router = APIRouter(tags=["outside"])


@router.post("/outside", response_model=OutsideOut, status_code=201,
             summary="Log Alpha Fit or a Peloton class so the rotation counts it")
def log_outside(body: OutsideIn, db: Session = Depends(get_db)) -> OutsideOut:
    """A future date is fine: logging Saturday's Alpha Fit class on Thursday keeps Friday free
    of intervals."""
    row = OutsideSession(**body.model_dump())
    db.add(row)
    db.commit()
    return OutsideOut(id=row.id, **body.model_dump())
