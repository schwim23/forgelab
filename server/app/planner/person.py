"""Who a plan is for: what differs between people in the same gym.

Everything here comes from the person's own settings. The defaults are the ones a new person
starts with; nobody's own numbers belong in this file.

Goals set how a session's time is shared out. Any mix of the three can be picked; each mix has
its own `Style`. With no goals picked yet, the balanced one is used.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date

from .types import PaceZones

GOALS: tuple[str, ...] = ("strength", "endurance", "calorie_burn")
GOAL_NAMES = {"strength": "get stronger", "endurance": "build endurance", "calorie_burn": "burn calories"}
# What a class done elsewhere is called. The keys are the stored kinds (older phones send them):
# a full-body class that works the legs, and a cardio class.
CLASS_NAMES = {"alpha_fit": "Group class", "peloton": "Cardio"}


def _budget(warmup: int, strength: int, circuit: int, finisher: int, cooldown: int) -> dict[str, int]:
    return {"warmup": warmup, "strength": strength, "circuit": circuit, "finisher": finisher,
            "cooldown": cooldown}


@dataclass(frozen=True)
class Style:
    """How sessions are built for a mix of goals. The recovery, variety, equipment, pace and
    progression rules are the same for everyone."""

    # minutes -> minutes per part
    budgets: dict[int, dict[str, int]]
    # rest after each main lift, longest first: (with a lower-body lift, without)
    rests: tuple[tuple[int, int, int], tuple[int, int, int]] = ((120, 90, 60), (90, 75, 60))
    circuit_rest: int = 120                 # the longest rest between circuit rounds
    run_mi: dict[str, float] = field(
        default_factory=lambda: {"upper": 0.5, "lower": 0.25, "full": 0.25, "core": 0.5})
    steady: frozenset[str] = frozenset()    # focuses whose finisher is a steady run, not intervals
    # which focus comes first when several are equally due
    order: tuple[str, ...] = ("upper", "lower", "full", "core")
    review: tuple[str, ...] = ()            # what the plain-rules review also adds up: miles, kcal


_SHORT = {20: _budget(3, 0, 13, 0, 4), 30: _budget(4, 0, 20, 0, 6)}
_FAR = {"upper": 0.5, "lower": 0.5, "full": 0.5, "core": 0.5}
_NEAR = {"upper": 0.25, "lower": 0.25, "full": 0.25, "core": 0.25}

BALANCED = Style({**_SHORT, 45: _budget(5, 18, 14, 2, 6), 60: _budget(6, 30, 12, 6, 6)})

STYLES: dict[frozenset[str], Style] = {
    frozenset(): BALANCED,
    frozenset({"strength", "calorie_burn"}): BALANCED,
    # More of the hour on the main lifts with longer rests; short runs, nothing after.
    frozenset({"strength"}): Style(
        {**_SHORT, 45: _budget(5, 24, 10, 0, 6), 60: _budget(6, 36, 12, 0, 6)},
        rests=((150, 120, 90), (120, 90, 75)), run_mi=_NEAR),
    # A longer steady run at the end; two or three lifts kept for the muscle runners lose.
    frozenset({"endurance"}): Style(
        {20: _budget(3, 0, 9, 4, 4), 30: _budget(4, 0, 13, 7, 6),
         45: _budget(5, 10, 12, 12, 6), 60: _budget(6, 16, 14, 18, 6)},
        run_mi=_FAR, steady=frozenset({"upper", "lower", "full", "core"}),
        order=("core", "full", "upper", "lower"), review=("miles",)),
    # Little standing about: more rounds, short rests, intervals to finish.
    frozenset({"calorie_burn"}): Style(
        {**_SHORT, 45: _budget(5, 10, 18, 6, 6), 60: _budget(6, 16, 22, 10, 6)},
        rests=((90, 75, 60), (75, 60, 45)), circuit_rest=60,
        order=("full", "core", "upper", "lower"), review=("kcal",)),
    frozenset({"strength", "endurance"}): Style(
        {20: _budget(3, 0, 13, 0, 4), 30: _budget(4, 0, 15, 5, 6),
         45: _budget(5, 16, 10, 8, 6), 60: _budget(6, 26, 10, 12, 6)},
        run_mi=_FAR, steady=frozenset({"upper", "lower", "core"}),
        order=("full", "upper", "lower", "core"), review=("miles",)),
    frozenset({"endurance", "calorie_burn"}): Style(
        {20: _budget(3, 0, 9, 4, 4), 30: _budget(4, 0, 14, 6, 6),
         45: _budget(5, 9, 15, 10, 6), 60: _budget(6, 14, 18, 16, 6)},
        rests=((90, 75, 60), (75, 60, 45)), circuit_rest=60,
        run_mi=_FAR, steady=frozenset({"core", "lower"}),
        order=("full", "core", "upper", "lower"), review=("miles", "kcal")),
    frozenset(GOALS): Style(
        {20: _budget(3, 0, 13, 0, 4), 30: _budget(4, 0, 15, 5, 6),
         45: _budget(5, 14, 12, 8, 6), 60: _budget(6, 22, 14, 12, 6)},
        rests=((90, 75, 60), (75, 60, 45)), circuit_rest=60,
        run_mi={**_FAR, "lower": 0.25}, steady=frozenset({"core", "lower"}),
        order=("full", "core", "upper", "lower"), review=("miles", "kcal")),
}


@dataclass(frozen=True)
class Person:
    zones: PaceZones = PaceZones()
    goals: frozenset[str] = frozenset()
    incline_pct: int = 4                    # treadmill grade for a walking finisher
    rest_weekday: int | None = None         # 0 = Monday
    weekday_minutes: int = 45
    weekend_minutes: int = 45
    class_names: dict[str, str] = field(default_factory=lambda: dict(CLASS_NAMES))
    max_hr: int | None = None
    program: dict | None = None             # name, starts, ends, notes: their own words and dates

    @property
    def style(self) -> Style:
        return STYLES[self.goals]

    def class_name(self, kind: str) -> str:
        return self.class_names.get(kind) or CLASS_NAMES[kind]

    def for_coach(self, on: date) -> dict:
        """What the AI coach is told about the person: their goals and settings, not their name."""
        out = {"goals": [GOAL_NAMES[g] for g in GOALS if g in self.goals],
               "treadmill_mph": self.zones.as_dict(), "max_heart_rate": self.max_hr}
        program = self.program
        if program and (not program.get("ends") or on <= date.fromisoformat(program["ends"])):
            out["program"] = {k: v for k, v in program.items() if v}
        return out
