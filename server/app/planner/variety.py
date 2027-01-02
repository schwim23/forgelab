"""What a person's last sessions were, so the next one trains something else (docs/DESIGN.md, "Variety").

Everything reads the one person's History it's given. What someone asks for by name doesn't come through here: a focus,
a lift or an area they asked for is built as asked (structure.py), and only what they left open is varied.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from datetime import date

from .types import FOCI, DayRecord, History, Library

LAST_SESSIONS = 2  # how many sessions back nothing should repeat

# The part of the body a slot trains. Core and carries are in nearly every session, so they aren't counted.
REGION = {"horizontal_push": "push", "vertical_push": "push", "vertical_pull": "pull", "row": "pull",
          "squat": "legs", "hinge": "legs", "single_leg": "legs", "glute": "legs"}
FOCUS_REGIONS = {"upper": frozenset({"push", "pull"}), "lower": frozenset({"legs"}),
                 "full": frozenset({"push", "pull", "legs"}), "core": frozenset()}
CLASS_FOCUS = {"alpha_fit": "full", "peloton": "core"}  # a full-body class, and a cardio class
# What a main lift's slot can turn into when it was a main lift in the last sessions.
TURNS = {
    "upper": {"horizontal_push": ("vertical_push",), "vertical_pull": ("row",), "row": ("vertical_pull",)},
    "lower": {"squat": ("single_leg",), "hinge": ("glute",), "single_leg": ("glute", "squat")},
    "full": {"horizontal_push": ("vertical_push",), "squat": ("hinge", "single_leg"), "row": ("vertical_pull",)},
    "core": {},
}


def regions(slots: Iterable[str]) -> frozenset[str]:
    return frozenset(REGION[s] for s in slots if s in REGION)


def focus_of(rec: DayRecord) -> str | None:
    """The focus it counts as; None for a short session, which doesn't take a turn."""
    focus = rec.focus if rec.kind == "own" else CLASS_FOCUS.get(rec.kind)
    return focus if focus in FOCI else None


def last_sessions(history: History, on: date, count: int = LAST_SESSIONS) -> list[DayRecord]:
    """Their latest sessions and classes, newest first."""
    done = sorted((d for d in history.before_or_on(on) if focus_of(d)), key=lambda d: d.day)
    return done[::-1][:count]


def last_own(history: History, on: date) -> list[DayRecord]:
    """The latest ones built here, whose moves are known."""
    own = History(days=tuple(d for d in history.days if d.kind == "own"))
    return last_sessions(own, on)


def trained(rec: DayRecord) -> frozenset[str]:
    """What it worked: read off its moves when they're known, else what its focus usually does."""
    return FOCUS_REGIONS[focus_of(rec) or "core"] if rec.regions is None else rec.regions


def fresh_foci(history: History, on: date, candidates: Sequence[str]) -> list[str]:
    """The candidates that repeat least: neither one of the last two sessions nor the muscles of the last one, if there's
    such a one; then with less asked of it, down to all of them."""
    last = last_sessions(history, on)
    if not last:
        return list(candidates)
    before, latest, worked = {focus_of(d) for d in last}, focus_of(last[0]), trained(last[0])
    new = [f for f in candidates if f not in before]
    other = [f for f in candidates if f != latest]
    for group in ([f for f in new if not FOCUS_REGIONS[f] & worked], new,
                  [f for f in other if not FOCUS_REGIONS[f] & worked], other):
        if group:
            return group
    return list(candidates)


def main_moves(rec: DayRecord) -> set[str]:
    """Its main lifts; in a session without a strength block, the circuit's moves did that job."""
    for part in ("strength", "circuit"):
        if found := {i for i, p in rec.moves.items() if p == part}:
            return found
    return set()


def recent_patterns(history: History, on: date, lib: Library) -> frozenset[str]:
    return frozenset(e.pattern for d in last_own(history, on) for i, part in d.moves.items()
                     if part in ("strength", "strength_pair", "circuit") and (e := lib.get(i)) and e.pattern)


def take_turns(focus: str, wanted: Sequence[str], lib: Library, history: History, on: date,
               skip: frozenset[str] = frozenset(), have: Iterable[str] = ()) -> list[str]:
    """The slots for the main lifts: each of `wanted`, or its stand-in where that was a main lift in the last sessions and
    the stand-in wasn't. `have`: slots they asked for themselves, already taken."""
    recent = {e.slot for d in last_own(history, on) for i in main_moves(d) if (e := lib.get(i))}
    out: list[str] = []
    for slot in wanted:
        if slot in have:
            continue
        others = [s for s in TURNS[focus].get(slot, ()) if any(e.compound and e.id not in skip for e in lib.pool(s))]
        open_ = [s for s in (slot, *others) if s not in out and s not in have]
        if open_:
            out.append(next((s for s in open_ if s not in recent), open_[0]))
    return out


def around(slots: Sequence[str], usual: Sequence[str], mains: Sequence[str]) -> list[str]:
    """The circuit's slots next to those main lifts: one that became a main lift changes places with the one it stood in
    for, so the session still trains everything its focus does."""
    left_out = [s for s in usual if s not in mains and s not in slots]
    out = []
    for slot in slots:
        if slot in mains and slot not in usual:
            if left_out:
                out.append(left_out.pop(0))
        else:
            out.append(slot)
    return out
