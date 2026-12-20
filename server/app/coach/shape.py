"""Shaping the day: you say how the day looks, the coach picks a focus and moves from the
catalog, the rules check every pick and build the plan.

The model's answer is only ever a proposal:
- focus must be one of the four, must match the focus you asked for if you named one, and
  can't be leg-heavy inside 48 hours of the last leg day;
- intensity is capped (no "harder" on low energy, low readiness or the day before a full-body class);
- each move id must be in the catalog, active, not banned or resting, usable with the
  equipment you have, and belong to a slot today's focus uses; main-lift picks must be
  compound;
- picks go to the planner as preferences: the 14-day hold on main lifts, the 7-day rule for
  circuit moves, the two-station limit, pattern variety and the time budget all still apply,
  and sets, reps, weights and progression come from the rules as always.
If the coach is off, fails or answers badly, the same request gets a plain rules plan.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import date

from pydantic import BaseModel, Field, ValidationError

from ..planner.builder import CIRCUIT_SLOTS, INTENSITIES, MUST_COVER, SHORT_CIRCUIT_SLOTS, STRENGTH_SLOTS
from ..planner.person import Person
from ..planner.recovery import LEG_HEAVY_FOCI, Recommendation, class_tomorrow, legs_ready
from ..planner.slots import is_fresh
from ..planner.types import FOCI, History, Library, Structure
from .client import Coach, CoachUnavailable

SORE_AREAS = ("legs", "glutes", "lower_back", "upper_back", "chest", "shoulders", "arms", "core")
SORE_CONFLICTS = {
    "legs": {"lower", "full"}, "glutes": {"lower", "full"}, "lower_back": {"lower", "full"},
    "upper_back": {"upper"}, "chest": {"upper"}, "shoulders": {"upper"}, "arms": {"upper"},
    "core": {"core"},
}
MAX_PICKS = 12

SYSTEM = """You are the coach in Forge Lab, a home-gym training app. You shape today's session.
Pick today's focus and moves for the session from the catalog in the input; use only ids that
appear there. Pick moves for the focus you choose: `strength` holds main lifts (compound moves
from the strength slots listed for that focus), `circuit` holds the rest. Vary movement
patterns: same muscles, different moves. Work toward the goals in `person`, and the program
there if there is one; pick and explain with those goals in mind, and assume no others. Prefer moves not in `recent_moves`. Respect soreness,
energy and `readiness` (from their heart data; the server already makes a low day easier). If the person named a focus, keep it. The server checks every pick against its
rules and the equipment, sets the time, sets, reps and weights itself, and may drop picks; do
not suggest weights. Keep `reason` to one or two plain sentences addressed to the person."""

SCHEMA = {
    "type": "object",
    "properties": {
        "focus": {"type": "string", "enum": list(FOCI)},
        "intensity": {"type": "string", "enum": list(INTENSITIES)},
        "strength": {"type": "array", "items": {"type": "string"}},
        "circuit": {"type": "array", "items": {"type": "string"}},
        "reason": {"type": "string"},
    },
    "required": ["focus", "intensity", "strength", "circuit", "reason"],
    "additionalProperties": False,
}


class CoachDay(BaseModel):
    """What the model must return; checked again here whatever the API promised."""

    focus: str
    intensity: str
    strength: list[str] = Field(max_length=MAX_PICKS)
    circuit: list[str] = Field(max_length=MAX_PICKS)
    reason: str = Field(max_length=600)


@dataclass
class DayInput:
    minutes: int
    focus: str = "any"                 # "any" lets the coach (or the rules) choose
    energy: int | None = None          # 1-5
    soreness: tuple[str, ...] = ()
    notes: str = ""
    readiness: str | None = None       # good, fair or low; None if it isn't known or doesn't count today
    structure: Structure | None = None  # the shape they asked for; the planner keeps to it whatever the coach picks


@dataclass
class DayDecision:
    focus: str
    intensity: str
    built_by: str                      # "ai" or "rules"
    lib: Library                       # with the accepted picks in `prefer`
    coach: dict = field(default_factory=dict)


def focus_slots(focus: str, minutes: int) -> tuple[set[str], set[str]]:
    """(strength slots, all slots) the planner can fill for this focus and length."""
    strength = set(STRENGTH_SLOTS[focus]) if minutes >= 45 else set()
    circuit = set(CIRCUIT_SLOTS[focus]) | set(SHORT_CIRCUIT_SLOTS[focus]) | set(MUST_COVER.get(focus, []))
    return strength, strength | circuit | {"core"}


def rules_day(day: DayInput, rec: Recommendation, history: History, on: date) -> tuple[str, str, str]:
    """The plain-rules answer: (focus, intensity, why)."""
    sore_block = set().union(*(SORE_CONFLICTS.get(a, set()) for a in day.soreness)) if day.soreness else set()
    if day.focus != "any":
        focus, why = day.focus, "your pick"
    elif rec.focus not in sore_block:
        focus, why = rec.focus, rec.reason
    else:
        ok = [f for f in FOCI if f not in sore_block
              and (legs_ready(history, on) or f not in LEG_HEAVY_FOCI)]
        focus = ok[0] if ok else "core"
        why = f"{rec.focus} would load what's sore, so {focus} today"
    intensity = "easier" if (day.energy is not None and day.energy <= 2) else rec.intensity
    if intensity not in INTENSITIES:
        intensity = "standard"
    return focus, intensity, why


def catalog_for(lib: Library, focus: str | None = None, minutes: int = 60) -> list[dict]:
    """The moves the coach may choose from: active, not banned or resting, compact."""
    slots = focus_slots(focus, minutes)[1] if focus else None
    return [
        {"id": e.id, "name": e.name, "slot": e.slot, "pattern": e.pattern,
         "equipment": list(e.equipment), "compound": e.compound}
        for e in sorted(lib.exercises.values(), key=lambda e: e.id)
        if e.active and e.id not in lib.banned and e.slot not in ("warmup", "stretch", "burst")
        and lib.usable(e) and (slots is None or e.slot in slots)
    ]


def check_picks(answer: CoachDay, focus: str, minutes: int, lib: Library) -> tuple[list[str], list[dict]]:
    """Accepted ids, and the dropped ones with the rule that dropped each."""
    strength_slots, slots = focus_slots(focus, minutes)
    kept: list[str] = []
    dropped: list[dict] = []
    for part, ids in (("strength", answer.strength), ("circuit", answer.circuit)):
        for ex_id in ids:
            ex = lib.get(ex_id)
            if ex_id in kept:
                continue
            if not ex:
                why = "not in the catalog"
            elif not ex.active or ex_id in lib.banned:
                why = "banned, resting or retired"
            elif not lib.usable(ex):
                why = "needs equipment this profile doesn't have"
            elif ex.slot not in slots:
                why = f"{ex.slot} isn't trained on a {focus} day"
            elif part == "strength" and (ex.slot not in strength_slots or not ex.compound):
                why = "main lifts must be compound moves from the strength slots"
            else:
                kept.append(ex_id)
                continue
            dropped.append({"exercise_id": ex_id, "why": why})
    return kept, dropped


def shape_day(day: DayInput, lib: Library, history: History, on: date, rec: Recommendation,
              person: Person, coach: Coach | None, off_reason: str = "") -> DayDecision:
    focus, intensity, why = rules_day(day, rec, history, on)
    fallback = DayDecision(focus, intensity, "rules", lib,
                           {"reason": why, "fallback_reason": off_reason or "coach is off"})
    if coach is None:
        return fallback

    payload = {
        "person": person.for_coach(on),
        "date": on.isoformat(), "weekday": on.strftime("%A"), "minutes": day.minutes,
        "focus_asked": day.focus, "energy_1_to_5": day.energy, "sore": list(day.soreness),
        "notes": day.notes[:300],
        "rules_suggestion": {"focus": focus, "intensity": intensity, "why": why},
        "legs_ready": legs_ready(history, on), "full_body_class_tomorrow": class_tomorrow(history, on),
        "recent_days": [{"date": d.day.isoformat(), "kind": "workout" if d.kind == "own" else person.class_name(d.kind),
                         "focus": d.focus}
                        for d in history.days if 0 <= (on - d.day).days <= 7],
        "recent_moves": sorted(e.id for e in lib.exercises.values() if not is_fresh(history, on, e.id)),
        "strength_slots": {f: STRENGTH_SLOTS[f] if day.minutes >= 45 else [] for f in FOCI},
        "catalog": catalog_for(lib),
    }
    if day.readiness:
        payload["readiness"] = day.readiness
    if day.structure:
        payload["structure_asked"] = {k: v for k, v in asdict(day.structure).items() if v not in (None, ())}
    try:
        answer = CoachDay.model_validate(coach.ask(SYSTEM, payload, SCHEMA, max_tokens=3000))
    except CoachUnavailable as exc:
        fallback.coach["fallback_reason"] = exc.reason
        return fallback
    except ValidationError:
        fallback.coach["fallback_reason"] = "answer didn't match the schema"
        return fallback
    if answer.focus not in FOCI or answer.intensity not in INTENSITIES:
        fallback.coach["fallback_reason"] = "unknown focus or intensity"
        return fallback

    notes: list[str] = []
    ai_focus = answer.focus
    if day.focus != "any" and ai_focus != day.focus:
        notes.append(f"kept your focus ({day.focus}) over the coach's {ai_focus}")
        ai_focus = day.focus
    if ai_focus in LEG_HEAVY_FOCI and not legs_ready(history, on) and day.focus == "any":
        notes.append(f"{ai_focus} is leg-heavy inside 48 hours; rules chose {focus}")
        ai_focus = focus
    ai_intensity = answer.intensity
    if ai_intensity == "harder" and ((day.energy or 3) <= 2 or class_tomorrow(history, on)):
        notes.append(f"capped intensity at standard (low energy or {person.class_name('alpha_fit')} tomorrow)")
        ai_intensity = "standard"
    if ai_intensity == "harder" and day.readiness == "low":  # the planner then makes standard easier
        notes.append("capped intensity at standard (low readiness)")
        ai_intensity = "standard"
    if day.energy is not None and day.energy <= 2 and ai_intensity != "easier":
        ai_intensity = "easier"
        notes.append("energy 2 or less: easier")

    kept, dropped = check_picks(answer, ai_focus, day.minutes, lib)
    asked = len(answer.strength) + len(answer.circuit)
    unknown = sum(1 for d in dropped if d["why"] == "not in the catalog")
    if asked and unknown * 2 > asked:
        fallback.coach["fallback_reason"] = f"{unknown} of {asked} picks weren't in the catalog"
        return fallback

    return DayDecision(
        ai_focus, ai_intensity, "ai", replace(lib, prefer=lib.prefer | frozenset(kept)),
        {"reason": answer.reason, "model": getattr(coach, "model", ""), "picks": kept,
         "dropped": dropped, "rule_notes": notes},
    )


def settle(decision: DayDecision, plan_moves: set[str]) -> dict:
    """After the build: which picks made it into the plan, and why the rest didn't."""
    meta = dict(decision.coach)
    if decision.built_by != "ai":
        return meta
    used = [p for p in meta.get("picks", []) if p in plan_moves]
    meta["used"] = used
    meta["dropped"] = meta.get("dropped", []) + [
        {"exercise_id": p, "why": "rules chose otherwise: a held main lift, used in the last "
                                  "7 days, station limit, pattern repeat or no room in the time"}
        for p in meta.get("picks", []) if p not in plan_moves]
    return meta
