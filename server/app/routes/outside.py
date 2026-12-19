from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from ..db import get_db
from ..models import OutsideSession
from ..schemas import OutsideIn, OutsideOut

router = APIRouter(tags=["outside"])


@router.post("/outside", response_model=OutsideOut, status_code=201,
             summary="Log a class done elsewhere so the rotation counts it")
def log_outside(body: OutsideIn, db: Session = Depends(get_db)) -> OutsideOut:
    """`alpha_fit` is a hard full-body class that works the legs, `peloton` a cardio class; what the
    person calls each is in their settings. A future date is fine: logging Saturday's full-body
    class on Thursday keeps Friday free of intervals."""
    row = OutsideSession(**body.model_dump())
    db.add(row)
    db.commit()
    return OutsideOut(id=row.id, **body.model_dump())
