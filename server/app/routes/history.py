import csv
import io
from collections import defaultdict
from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import local_date, today
from ..db import get_db
from ..models import HrSummary, OutsideSession, RunSegment, SessionRow, SetLog
from ..schemas import HistoryOut, HistorySession, MoveDay, MoveHistory, OutsideOut, SetOut
from ..services import counted_sessions, load_library

router = APIRouter(tags=["history"])

CSV_COLUMNS = ["date", "type", "focus", "minutes", "run_miles", "avg_hr", "calories",
               "effort", "energy", "notes"]
FOCUS_NAMES = {"upper": "Upper", "lower": "Lower", "full": "Full body", "core": "Core and conditioning"}
OUTSIDE_NAMES = {"alpha_fit": "Alpha Fit", "peloton": "Peloton"}


def _summaries(db: Session, days: int) -> list[HistorySession]:
    since = today() - timedelta(days=days)
    sessions = counted_sessions(db, since)
    ids = [s.id for s, _ in sessions]
    sets = defaultdict(lambda: [0, 0.0])
    runs = defaultdict(float)
    hrs = {}
    if ids:
        for log in db.scalars(select(SetLog).where(SetLog.session_id.in_(ids))):
            sets[log.session_id][0] += 1
            sets[log.session_id][1] += log.reps * (log.weight_lb or 0)
        for seg in db.scalars(select(RunSegment).where(RunSegment.session_id.in_(ids))):
            runs[seg.session_id] += seg.distance_mi
        hrs = {h.session_id: h for h in db.scalars(select(HrSummary).where(HrSummary.session_id.in_(ids)))}
    out = []
    for s, p in sessions:
        hr = hrs.get(s.id)
        minutes = round((s.ended_at - s.started_at).total_seconds() / 60) if s.ended_at else None
        out.append(HistorySession(
            id=s.id, date=local_date(s.started_at), focus=p.focus, plan_minutes=p.minutes,
            minutes=minutes, status=s.status, sets=sets[s.id][0],
            total_weight_lb=round(sets[s.id][1], 1), run_mi=round(runs[s.id], 2),
            avg_hr=hr.avg_hr if hr else None, kcal_active=hr.kcal_active if hr else None,
            effort_rpe=s.effort_rpe, energy=s.energy,
        ))
    return out


@router.get("/history", response_model=HistoryOut,
            summary="Recent sessions and per-move weight history")
def history(days: int = Query(90, ge=1, le=3650), db: Session = Depends(get_db)) -> HistoryOut:
    sessions = sorted(_summaries(db, days), key=lambda h: h.date, reverse=True)
    since = today() - timedelta(days=days)
    outside = [OutsideOut(id=o.id, date=o.date, kind=o.kind, minutes=o.minutes, notes=o.notes)
               for o in db.scalars(select(OutsideSession).where(OutsideSession.date >= since)
                                   .order_by(OutsideSession.date.desc()))]
    lib = load_library(db)
    per_move: dict[str, dict] = defaultdict(dict)
    rows = db.execute(
        select(SetLog, SessionRow.started_at).join(SessionRow, SetLog.session_id == SessionRow.id)
        .where(SessionRow.id.in_([h.id for h in sessions]))
        .order_by(SessionRow.started_at, SetLog.set_no, SetLog.id)).all()
    for log, started in rows:
        per_move[log.exercise_id].setdefault((started, log.session_id), []).append(log)
    moves = []
    for ex_id, by_session in per_move.items():
        ex = lib.get(ex_id)
        days_out = [MoveDay(date=local_date(k[0]),
                            sets=[SetOut(reps=x.reps, weight_lb=x.weight_lb, rir=x.rir) for x in logs])
                    for k, logs in sorted(by_session.items(), key=lambda kv: kv[0][0], reverse=True)]
        weights = [x.weight_lb for logs in by_session.values() for x in logs if x.weight_lb is not None]
        moves.append(MoveHistory(exercise_id=ex_id, name=ex.name if ex else ex_id,
                                 last_date=days_out[0].date, best_weight_lb=max(weights) if weights else None,
                                 days=days_out))
    moves.sort(key=lambda m: (m.last_date, m.name), reverse=True)
    return HistoryOut(sessions=sessions, outside=outside, moves=moves)


@router.get("/export/workouts.csv", summary="One row per session, the workout log's columns",
            response_class=Response, responses={200: {"content": {"text/csv": {}}}})
def export_csv(days: int = Query(3650, ge=1, le=3650), db: Session = Depends(get_db)) -> Response:
    rows = []
    notes_by_session = {s.id: "; ".join(n["text"] for n in (s.notes or []) if n.get("type") == "note")
                        for s in db.scalars(select(SessionRow))}
    for h in _summaries(db, days):
        rows.append({
            "date": h.date.isoformat(), "type": "Forge Lab", "focus": FOCUS_NAMES.get(h.focus, h.focus),
            "minutes": h.minutes if h.minutes is not None else h.plan_minutes,
            "run_miles": f"{h.run_mi:g}" if h.run_mi else "",
            "avg_hr": h.avg_hr or "", "calories": round(h.kcal_active) if h.kcal_active else "",
            "effort": h.effort_rpe or "", "energy": h.energy or "",
            "notes": notes_by_session.get(h.id, ""),
        })
    since = today() - timedelta(days=days)
    for o in db.scalars(select(OutsideSession).where(OutsideSession.date >= since,
                                                    OutsideSession.date <= today())):
        rows.append({"date": o.date.isoformat(), "type": OUTSIDE_NAMES[o.kind], "focus": "",
                     "minutes": o.minutes or "", "run_miles": "", "avg_hr": "", "calories": "",
                     "effort": "", "energy": "", "notes": o.notes or ""})
    rows.sort(key=lambda r: r["date"])
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": 'attachment; filename="workouts.csv"'})
