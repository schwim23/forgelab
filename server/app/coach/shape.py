"""Shaping the day: you say how the day looks, the coach picks a focus and moves from the
catalog, the rules check every pick and build the plan.

The model's answer is only ever a proposal:
- focus must be one of the four, must match the focus you asked for if you named one, and
  can't be leg-heavy inside 48 hours of the last leg day;
- intensity is capped (no "harder" on low energy, low readiness or the day before a full-body class);
- each move id must be in the catalog, active, not banned or resting, usable with the
  equipment you have, and belong to a slot today's focus uses; main-lift picks must be
  compound;
- with no focus named and nothing in the notes, it can't be one that repeats the last sessions while another is due;
- picks go to the planner as preferences: nothing from the last two sessions or 7 days, the
  two-station limit, pattern variety and the time budget all still apply, and sets, reps,
  weights and progression come from the rules as always.
- limits in the person's own words are read by the model into the fixed list in LIMITS_SCHEMA. It
  can only add limits, never take one away, and the planner keeps to them (planner/limits.py).
If the coach is off, fails or answers badly, the same request gets a plain rules plan.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

from ..planner.builder import CIRCUIT_SLOTS, INTENSITIES, MUST_COVER, SHORT_CIRCUIT_SLOTS, STRENGTH_SLOTS
from ..planner.limits import Limits, add_read, restrict, say
from ..planner.person import Person
from ..planner.recovery import LEG_HEAVY_FOCI, Recommendation, class_tomorrow, legs_ready, next_focus
from ..planner.slots import is_fresh
from ..planner.types import FOCI, History, Library, Structure
from ..planner.variety import TURNS, focus_of, fresh_foci, last_sessions, main_moves, take_turns, trained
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
there if there is one; pick and explain with those goals in mind, and assume no others. Don't repeat the last two
sessions (`last_sessions`): choose a focus that trains other muscles than they did, and no move from `recent_moves` while
its slot has another; prefer patterns they didn't have. What the person asks for today comes before that. Respect soreness,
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

# Added only when they gave limits in their own words.
LIMITS_SYSTEM = """

`limits_in_their_words` says what the person can't or won't do today, such as an injury. Turn it into `limits`, and leave
out whatever goes against it, in every part: `also_used` lists the warm-up moves and stretches the server picks from.
- `no_running`: no running or jogging. `no_impact`: no jumping or hopping. `seated_only`: no weight on the feet at all.
  `upper_body_only`: nothing for the legs. `cardio`: bike if cardio should only be on a bike, none for no cardio, else any.
- `avoid`: the id of every move in `catalog` or `also_used` that the limits rule out and those fields don't already.
- `not_done`: anything asked for there that none of this can do, each in one short plain sentence to the person, without
  medical advice. Leave it empty if everything is covered. Speeds, distances and length have their own fields: if they're
  asked for only there, say so in it.
When it isn't clear whether a move is all right with an injury, avoid it. `limits_applied` is already taken care of."""
LIMITS_SCHEMA = {
    "type": "object",
    "properties": {
        "no_running": {"type": "boolean"}, "no_impact": {"type": "boolean"}, "seated_only": {"type": "boolean"},
        "upper_body_only": {"type": "boolean"}, "cardio": {"type": "string", "enum": ["any", "bike", "none"]},
        "avoid": {"type": "array", "items": {"type": "string"}},
        "not_done": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["no_running", "no_impact", "seated_only", "upper_body_only", "cardio", "avoid", "not_done"],
    "additionalProperties": False,
}


class CoachLimits(BaseModel):
    no_running: bool
    no_impact: bool
    seated_only: bool
    upper_body_only: bool
    cardio: Literal["any", "bike", "none"]
    avoid: list[str] = Field(max_length=300)
    not_done: list[str] = Field(max_length=20)


class CoachDay(BaseModel):
    """What the model must return; checked again here whatever the API promised."""

    focus: str
    intensity: str
    strength: list[str] = Field(max_length=MAX_PICKS)
    circuit: list[str] = Field(max_length=MAX_PICKS)
    reason: str = Field(max_length=600)
    limits: CoachLimits | None = None


@dataclass
class DayInput:
    minutes: int
    focus: str = "any"                 # "any" lets the coach (or the rules) choose
    energy: int | None = None          # 1-5
    soreness: tuple[str, ...] = ()
    notes: str = ""
    readiness: str | None = None       # good, fair or low; None if it isn't known or doesn't count today
    structure: Structure | None = None  # the shape they asked for; the planner keeps to it whatever the coach picks
    limits_text: str = ""              # what they can't do, in their own words; `structure.limits` has what's known of it


@dataclass
class DayDecision:
    focus: str
    intensity: str
    built_by: str                      # "ai" or "rules"
    lib: Library                       # with the accepted picks in `prefer`
    coach: dict = field(default_factory=dict)
    limits: Limits = Limits()          # all of them, with what the coach read
    limits_read: bool = False          # whether the coach read their own words
    not_done: list[str] = field(default_factory=list)


def focus_slots(focus: str, minutes: int) -> tuple[set[str], set[str]]:
    """(strength slots, all slots) the planner can fill for this focus and length."""
    main = set(STRENGTH_SLOTS[focus]).union(*TURNS[focus].values())
    strength = main if minutes >= 45 else set()
    circuit = main | set(CIRCUIT_SLOTS[focus]) | set(SHORT_CIRCUIT_SLOTS[focus]) | set(MUST_COVER.get(focus, []))
    return strength, strength | circuit | {"core"}


def _limits(day: DayInput) -> Limits:
    return (day.structure and day.structure.limits) or Limits()


def _sore(day: DayInput) -> set[str]:
    return set().union(*(SORE_CONFLICTS.get(a, set()) for a in day.soreness))


def rules_day(day: DayInput, rec: Recommendation, history: History, on: date, person: Person) -> tuple[str, str, str]:
    """The plain-rules answer: (focus, intensity, why)."""
    sore_block = _sore(day)
    if day.focus != "any":
        focus, why = day.focus, "your pick"
    elif rec.focus not in sore_block:
        focus, why = rec.focus, rec.reason
    else:
        ok = [f for f in FOCI if f not in sore_block
              and (legs_ready(history, on) or f not in LEG_HEAVY_FOCI)]
        focus = next_focus(history, on, person, ok) if ok else "core"
        why = f"{rec.focus} would load what's sore, so {focus} today"
    foci = _limits(day).foci
    if focus not in foci:
        focus = next_focus(history, on, person, [f for f in foci if f not in sore_block] or foci)
        why = f"their limits leave out the legs, so {focus} today"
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
    limits, known = _limits(day), lib
    lib = restrict(lib, limits)
    focus, intensity, why = rules_day(day, rec, history, on, person)
    fallback = DayDecision(focus, intensity, "rules", lib,
                           {"reason": why, "fallback_reason": off_reason or "coach is off"}, limits)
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
        "last_sessions": [{"date": d.day.isoformat(), "focus": focus_of(d), "trained": sorted(trained(d)),
                           "main_moves": sorted(main_moves(d))} for d in last_sessions(history, on)],
        "strength_slots": {f: take_turns(f, STRENGTH_SLOTS[f], lib, history, on) if day.minutes >= 45 else [] for f in FOCI},
        "catalog": catalog_for(lib),
    }
    if day.readiness:
        payload["readiness"] = day.readiness
    if day.structure:
        payload["structure_asked"] = {k: v for k, v in asdict(day.structure).items()
                                      if k != "limits" and v not in (None, ())}
    if limits:
        payload["limits_applied"] = say(limits, known)
    system, schema, room = SYSTEM, SCHEMA, 3000
    if day.limits_text:
        payload["limits_in_their_words"] = day.limits_text
        payload["also_used"] = [{"id": e.id, "name": e.name, "slot": e.slot} for s in ("warmup", "stretch") for e in lib.pool(s)]
        system, room = SYSTEM + LIMITS_SYSTEM, 8000
        schema = {**SCHEMA, "properties": {**SCHEMA["properties"], "limits": LIMITS_SCHEMA},
                  "required": [*SCHEMA["required"], "limits"]}
    try:
        answer = CoachDay.model_validate(coach.ask(system, payload, schema, max_tokens=room))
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
    read = answer.limits if day.limits_text else None
    if read:
        limits = add_read(limits, Limits(
            read.no_running, read.no_impact, read.seated_only, read.upper_body_only,
            None if read.cardio == "any" else read.cardio,
            tuple(sorted({i for i in read.avoid if i in lib.exercises}))), day.structure or Structure(day.minutes))
        lib = restrict(lib, limits)
    # From here on a fallback keeps what was read.
    fallback.limits, fallback.limits_read, fallback.lib = limits, read is not None, lib
    fallback.not_done = [" ".join(x.split())[:200] for x in read.not_done[:5] if x.strip()] if read else []
    if focus not in limits.foci:
        focus = fallback.focus = next_focus(history, on, person, limits.foci)
    ai_focus = answer.focus
    if day.focus != "any" and ai_focus != day.focus:
        notes.append(f"kept your focus ({day.focus}) over the coach's {ai_focus}")
        ai_focus = day.focus
    if ai_focus in LEG_HEAVY_FOCI and not legs_ready(history, on) and day.focus == "any":
        notes.append(f"{ai_focus} is leg-heavy inside 48 hours; rules chose {focus}")
        ai_focus = focus
    if ai_focus not in limits.foci:
        notes.append(f"{ai_focus} works the legs, which the limits leave out; {focus} instead")
        ai_focus = focus
    # Notes can ask for a muscle group, which only the coach can read, so with them its choice stands.
    due = fresh_foci(history, on, [f for f in limits.foci if f not in _sore(day)
                                   and (legs_ready(history, on) or f not in LEG_HEAVY_FOCI)] or [focus])
    if day.focus == "any" and not day.notes.strip() and ai_focus not in (focus, *due):
        notes.append(f"{ai_focus} repeats the last sessions; rules chose {focus}")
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
        limits, fallback.limits_read, fallback.not_done,
    )


def settle(decision: DayDecision, plan_moves: set[str]) -> dict:
    """After the build: which picks made it into the plan, and why the rest didn't."""
    meta = dict(decision.coach)
    if decision.built_by != "ai":
        return meta
    used = [p for p in meta.get("picks", []) if p in plan_moves]
    meta["used"] = used
    meta["dropped"] = meta.get("dropped", []) + [
        {"exercise_id": p, "why": "rules chose otherwise: used in the last 7 days or the last "
                                  "two sessions, station limit, pattern repeat or no room in the time"}
        for p in meta.get("picks", []) if p not in plan_moves]
    return meta
