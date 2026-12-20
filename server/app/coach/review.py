"""Progress reviews: after each workout (its headline is the M6 two-line recap) and weekly.

The coach reads the logged numbers and writes what's improving, what's stalled and what to
change. Its plan changes come back as structured suggestions of three kinds, and each one is
checked by the planner rules before it can be accepted:

- add_weight: valid only if double progression already says so (every set topped out), and
  the weight shown is the rules' weight, snapped and capped for the PowerBlocks. Accepting it
  changes nothing: progression stays rule-based.
- swap_move: valid only if the rules see the move stalled (3+ sessions at the same weight
  without topping out) and the replacement is an active move from the same slot. Accepting
  rests the stalled move for 14 days and prefers the replacement, under the same rules.
- easier_week: valid unless an easier week ended in the last 21 days. Accepting turns
  "standard" plans into "easier" ones for 7 days (fewer sets, no intervals); weights unchanged.

With the coach off, failing or answering badly, the same facts give a plain rules review.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from datetime import date, timedelta

from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..config import local_date, today
from ..heart import trend_lines, weeks_until
from ..models import BodyWeight, CoachReview, HrSummary, OutsideSession, RunSegment, SetLog
from ..planner.person import Person
from ..planner.progression import next_target, topped_out
from ..planner.types import Exercise, Library, Plan, SetRecord
from ..services import counted_sessions, get_settings_row, load_library, load_person, load_set_history
from .client import Coach, CoachUnavailable

LOOKBACK_DAYS = 42
STALL_SESSIONS = 3
REST_DAYS = 14
EASY_DAYS = 7
EASY_GAP_DAYS = 21
MAX_SUGGESTIONS = 3
MAX_ITEMS = 6
KINDS = ("add_weight", "swap_move", "easier_week")

SYSTEM = """You are the coach in Forge Lab, a home-gym training app, writing a short progress
review from logged workout data: weights, reps, reps in reserve, effort, energy, heart rate,
soreness, notes, body weight and classes done elsewhere. Write to the person, plainly and
briefly. Judge progress against the goals in `person`, and the program there if there is one;
assume no others. `heart`, when it's there, holds weekly averages from Apple Health, oldest first: resting
heart rate (bpm), HRV (hrv, ms) and VO2 max. Use them for fitness and recovery only; never diagnose. `headline` is at most two short sentences (it is shown as the recap).
`improving`, `stalled` and `change` hold at most four short items each, grounded in the
numbers given; say so if there is too little data. `suggestions` holds at most three plan
changes, each one of: add_weight (exercise_id), swap_move (exercise_id of a stalled move, and
replacement_id from the same slot in `catalog`), easier_week (no ids). Use "" for ids that
don't apply. The server checks each suggestion against its training rules and may reject it;
never invent weights, sets or reps."""

SCHEMA = {
    "type": "object",
    "properties": {
        "headline": {"type": "string"},
        "improving": {"type": "array", "items": {"type": "string"}},
        "stalled": {"type": "array", "items": {"type": "string"}},
        "change": {"type": "array", "items": {"type": "string"}},
        "suggestions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "kind": {"type": "string", "enum": list(KINDS)},
                    "exercise_id": {"type": "string"},
                    "replacement_id": {"type": "string"},
                    "why": {"type": "string"},
                },
                "required": ["kind", "exercise_id", "replacement_id", "why"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["headline", "improving", "stalled", "change", "suggestions"],
    "additionalProperties": False,
}


class Suggestion(BaseModel):
    kind: str
    exercise_id: str = ""
    replacement_id: str = ""
    why: str = Field("", max_length=400)


class ReviewBody(BaseModel):
    headline: str = Field(max_length=400)
    improving: list[str] = Field(default_factory=list, max_length=MAX_ITEMS)
    stalled: list[str] = Field(default_factory=list, max_length=6)
    change: list[str] = Field(default_factory=list, max_length=6)
    suggestions: list[Suggestion] = Field(default_factory=list, max_length=6)


# --------------------------------------------------------------------------- rules


def lift_status(ex: Exercise, records) -> str:
    """"up", "stalled" or "steady" for a weighted move, from its sessions oldest first."""
    weights = [max((s.weight_lb for s in sets if s.weight_lb is not None), default=None)
               for _, sets in records]
    weights = [w for w in weights if w is not None]
    if len(weights) >= 2 and weights[-1] > weights[0]:
        return "up"
    last = list(records)[-STALL_SESSIONS:]
    if (len(last) >= STALL_SESSIONS and len(set(weights[-STALL_SESSIONS:])) == 1
            and not any(topped_out(ex, sets) for _, sets in last)):
        return "stalled"
    return "steady"


def check_suggestion(s: Suggestion, lib: Library, sets: dict, easy_until: date | None,
                     on: date) -> dict:
    """The rules' verdict on one suggestion: status "valid" or "rejected", with the reason."""
    out = s.model_dump()
    ex = lib.get(s.exercise_id)

    def verdict(ok: bool, reason: str, **extra) -> dict:
        out.update(status="valid" if ok else "rejected", rule=reason, **extra)
        return out

    if s.kind == "add_weight":
        if not ex or not ex.weighted:
            return verdict(False, "not a weighted move in the catalog")
        t = next_target(ex, sets.get(ex.id, ()), lib.powerblock)
        if t.progressed:
            return verdict(True, f"rules agree: {t.weight_lb:g} lb next time", weight_lb=t.weight_lb)
        if t.at_max:
            return verdict(False, "already at the PowerBlock max: add reps instead")
        return verdict(False, "not every set reached the top of the rep range yet")
    if s.kind == "swap_move":
        if not ex:
            return verdict(False, "not in the catalog")
        if not (ex.weighted and lift_status(ex, sets.get(ex.id, ())) == "stalled"):
            return verdict(False, f"rules don't see it stalled ({STALL_SESSIONS} sessions at the "
                                  "same weight without topping out)")
        rep = lib.get(s.replacement_id)
        if not rep or rep.slot != ex.slot or not rep.active or rep.id in lib.banned or rep.id == ex.id:
            pool = [e for e in lib.pool(ex.slot) if e.id != ex.id and e.compound == ex.compound]
            if not pool:
                return verdict(False, "no other move in that slot")
            rep = pool[0]
            out["replacement_id"] = rep.id
        return verdict(True, f"rest {ex.name} for {REST_DAYS} days; prefer {rep.name}")
    if s.kind == "easier_week":
        if easy_until and (on - easy_until).days < EASY_GAP_DAYS:
            return verdict(False, f"an easier week ended under {EASY_GAP_DAYS} days ago")
        return verdict(True, f"standard plans become easier for {EASY_DAYS} days; weights unchanged")
    return verdict(False, "unknown kind")


def rules_review(facts: dict, lib: Library, person: Person) -> ReviewBody:
    lifts = facts["lifts"]
    up = [l for l in lifts if l["status"] == "up"]
    stalled = [l for l in lifts if l["status"] == "stalled"]
    sessions = facts["sessions"]
    n = len(sessions)
    efforts = [s["effort_rpe"] for s in sessions if s.get("effort_rpe")]
    energies = [s["energy"] for s in sessions if s.get("energy")]
    head = f"{n} session{'s' if n != 1 else ''}"
    if facts["outside"]:
        head += f" plus {len(facts['outside'])} class{'es' if len(facts['outside']) != 1 else ''}"
    head += f"; {len(up)} lift{'s' if len(up) != 1 else ''} up in weight."
    change, suggestions = [], []
    for l in stalled[:2]:
        change.append(f"Swap {l['name']} for another {l['slot'].replace('_', ' ')} move for two weeks.")
        suggestions.append(Suggestion(kind="swap_move", exercise_id=l["id"], why="stalled"))
    tired = (len(efforts) >= 3 and sum(efforts[-3:]) / 3 >= 9) or \
            (len(energies) >= 3 and sum(energies[-3:]) / 3 <= 2)
    if tired:
        change.append("Effort is high and energy low: take an easier week.")
        suggestions.append(Suggestion(kind="easier_week", why="high effort, low energy"))
    bw = facts["body_weight"]
    improving = [f"{l['name']}: {l['first_lb']:g} to {l['last_lb']:g} lb" for l in up[:4]]
    if len(bw) >= 2:
        improving.append(f"Body weight {bw[0]['lb']:g} to {bw[-1]['lb']:g} lb")
    totals = {"miles": sum(s["run_mi"] for s in sessions), "kcal": sum(s["kcal"] or 0 for s in sessions)}
    texts = {"miles": f"{totals['miles']:.1f} miles run", "kcal": f"{totals['kcal']:.0f} active calories burned"}
    extra = [texts[k] for k in person.style.review if totals[k] >= 0.1]
    improving = improving[:MAX_ITEMS - len(extra)] + extra
    return ReviewBody(
        headline=head, improving=improving,
        stalled=[f"{l['name']} at {l['last_lb']:g} lb for {STALL_SESSIONS}+ sessions" for l in stalled[:4]],
        change=change or ["Keep going: the rules add weight as sets top out."],
        suggestions=suggestions,
    )


# --------------------------------------------------------------------------- facts from the db


def gather(db: Session, start: date, end: date, lib: Library) -> dict:
    """What the review reads, as plain JSON: numbers, goals and your own notes, nothing else."""
    person = load_person(db)
    sessions = []
    rows = [(s, p) for s, p in counted_sessions(db, start) if local_date(s.started_at) <= end]
    ids = [s.id for s, _ in rows]
    hr = {h.session_id: h for h in db.scalars(select(HrSummary).where(HrSummary.session_id.in_(ids)))} if ids else {}
    miles: dict = defaultdict(float)
    nsets: dict = defaultdict(int)
    if ids:
        for sid, mi in db.execute(select(RunSegment.session_id, RunSegment.distance_mi)
                                  .where(RunSegment.session_id.in_(ids))):
            miles[sid] += mi
        for (sid,) in db.execute(select(SetLog.session_id).where(SetLog.session_id.in_(ids))):
            nsets[sid] += 1
    for s, p in rows:
        h = hr.get(s.id)
        sessions.append({
            "id": str(s.id), "date": local_date(s.started_at).isoformat(), "focus": p.focus, "minutes": p.minutes,
            "intensity": (p.options or {}).get("intensity"), "built_by": p.built_by,
            "travel": bool((p.options or {}).get("profile")) and (p.options or {}).get("profile") != "home",
            "effort_rpe": s.effort_rpe, "energy": s.energy, "sore": s.sore or [],
            "notes": [n.get("text") for n in (s.notes or []) if n.get("type") == "note"][:5],
            "sets": nsets[s.id], "run_mi": round(miles[s.id], 2),
            "avg_hr": h.avg_hr if h else None, "max_hr": h.max_hr if h else None,
            "kcal": h.kcal_active if h else None,
        })
    sets = load_set_history(db, end)
    lifts = []
    for ex_id, records in sorted(sets.items()):
        ex = lib.get(ex_id)
        recent = [r for r in records if (end - r[0]).days <= LOOKBACK_DAYS]
        if not ex or not ex.weighted or not recent:
            continue
        tops = [max((s.weight_lb for s in st if s.weight_lb is not None), default=None) for _, st in recent]
        tops = [t for t in tops if t is not None]
        if not tops:
            continue
        lifts.append({
            "id": ex.id, "name": ex.name, "slot": ex.slot, "status": lift_status(ex, recent),
            "first_lb": tops[0], "last_lb": tops[-1],
            "sessions": [{"date": d.isoformat(), "reps": [s.reps for s in st],
                          "weight_lb": max((s.weight_lb or 0) for s in st),
                          "rir": [s.rir for s in st]} for d, st in recent[-6:]],
        })
    outside = [{"date": o.date.isoformat(), "kind": person.class_name(o.kind), "minutes": o.minutes}
               for o in db.scalars(select(OutsideSession).where(
                   OutsideSession.date >= start, OutsideSession.date <= end).order_by(OutsideSession.date))]
    body_weight = [{"date": b.date.isoformat(), "lb": b.lb}
                   for b in db.scalars(select(BodyWeight).where(
                       BodyWeight.date >= end - timedelta(days=LOOKBACK_DAYS), BodyWeight.date <= end)
                       .order_by(BodyWeight.date))]
    return {"person": person.for_coach(end), "period": {"start": start.isoformat(), "end": end.isoformat()},
            "sessions": sessions, "lifts": lifts, "outside": outside, "body_weight": body_weight}


def _stored(body: ReviewBody, heart: dict) -> dict:
    """The review as it's kept. The heart lines are always the rules', so their numbers are right."""
    return body.model_dump(exclude={"suggestions"}) | {"heart": trend_lines(heart)}


def _checked(db: Session, body: ReviewBody, lib: Library, end: date) -> list[dict]:
    sets, easy_until = load_set_history(db, end), get_settings_row(db).easy_until
    return [check_suggestion(s, lib, sets, easy_until, end) for s in body.suggestions if s.kind in KINDS][:MAX_SUGGESTIONS]


def recount_weeks(db: Session, day: date) -> None:
    """After a workout on `day` is deleted: the weekly reviews of that week, written again without it. By the plain
    rules, so deleting never costs a call to Claude; what they answered to a suggestion stays. Doesn't commit."""
    lib = load_library(db)
    for row in db.scalars(select(CoachReview).where(CoachReview.kind == "weekly", CoachReview.period_start <= day,
                                                    CoachReview.period_end >= day)):
        body = rules_review(gather(db, row.period_start, row.period_end, lib), lib, load_person(db))
        answered = [s for s in row.suggestions or [] if s.get("status") in ("accepted", "dismissed")]
        seen = {(s["kind"], s.get("exercise_id")) for s in answered}
        row.suggestions = answered + [s for s in _checked(db, body, lib, row.period_end)
                                      if (s["kind"], s.get("exercise_id")) not in seen]
        row.body = _stored(body, weeks_until(db, row.period_end))
        row.built_by, row.model, row.fallback_reason = "rules", None, "a workout in it was deleted"


def write_review(db: Session, kind: str, start: date, end: date, coach: Coach | None,
                 session_id: uuid.UUID | None = None, off_reason: str = "") -> CoachReview:
    lib = load_library(db)
    facts = gather(db, start, end, lib)
    if session_id:
        facts["this_session"] = next((s for s in facts["sessions"] if s["id"] == str(session_id)), None)
    heart = weeks_until(db, end) if kind == "weekly" else {}  # only the weekly review looks at trends
    if heart:
        facts["heart"] = heart
    built_by, model, fallback = "rules", None, off_reason or "coach is off"
    body = None
    if coach is not None:
        try:
            payload = dict(facts, kind=kind, catalog=[
                {"id": e.id, "name": e.name, "slot": e.slot, "compound": e.compound}
                for e in lib.exercises.values() if e.active and e.id not in lib.banned
                and e.slot not in ("warmup", "stretch", "burst")])
            body = ReviewBody.model_validate(coach.ask(SYSTEM, payload, SCHEMA, max_tokens=3000))
            built_by, model, fallback = "ai", getattr(coach, "model", None), None
        except CoachUnavailable as exc:
            fallback = exc.reason
        except ValidationError:
            fallback = "answer didn't match the schema"
    if body is None:
        body = rules_review(facts, lib, load_person(db))

    checked = _checked(db, body, lib, end)
    row = CoachReview(kind=kind, session_id=session_id, period_start=start, period_end=end,
                      built_by=built_by, model=model, fallback_reason=fallback,
                      body=_stored(body, heart), suggestions=checked)
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def apply_suggestion(db: Session, review: CoachReview, index: int, on: date | None = None) -> dict:
    """Re-check with today's data, then apply. Raises ValueError with the rule if not allowed."""
    on = on or today()
    items = list(review.suggestions or [])
    if not 0 <= index < len(items):
        raise LookupError("no such suggestion")
    item = items[index]
    if item.get("status") == "accepted":
        return item
    lib = load_library(db)
    settings = get_settings_row(db)
    now = check_suggestion(Suggestion(**{k: item.get(k, "") for k in ("kind", "exercise_id",
                                                                      "replacement_id", "why")}),
                           lib, load_set_history(db, on), settings.easy_until, on)
    if now["status"] != "valid":
        item.update(status="rejected", rule=now["rule"])
        review.suggestions = items[:index] + [item] + items[index + 1:]
        db.commit()
        raise ValueError(now["rule"])
    if now["kind"] == "swap_move":
        until = (on + timedelta(days=REST_DAYS)).isoformat()
        settings.resting = {**(settings.resting or {}), now["exercise_id"]: until}
        settings.coach_prefer = {**(settings.coach_prefer or {}), now["replacement_id"]: until}
    elif now["kind"] == "easier_week":
        settings.easy_until = on + timedelta(days=EASY_DAYS - 1)
    now["status"] = "accepted"
    review.suggestions = items[:index] + [now] + items[index + 1:]
    db.commit()
    return now


def latest_week(on: date) -> tuple[date, date]:
    """Monday to Sunday of the week that ends on or before `on` (Sunday counts as its own week)."""
    end = on - timedelta(days=(on.weekday() + 1) % 7)
    return end - timedelta(days=6), end
