"""Planner inputs (plain dataclasses) and the plan JSON (Pydantic, shared with the API).

Nothing here touches the database: the API turns rows into these objects, and the planner
only ever sees these objects. That keeps every rule a pure, testable function.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import Literal

from pydantic import BaseModel, Field

Focus = Literal["upper", "lower", "full", "core"]
Intensity = Literal["easier", "standard", "harder"]
PartKind = Literal["warmup", "strength", "circuit", "finisher", "cooldown"]
StepType = Literal["lift", "run", "hold", "rest", "stretch"]
Zone = Literal["walk", "easy", "moderate", "hard", "sprint"]

FOCI: tuple[str, ...] = ("upper", "lower", "full", "core")
ZONES: tuple[str, ...] = ("walk", "easy", "moderate", "hard", "sprint")

SLOTS: tuple[str, ...] = (
    "horizontal_push", "vertical_pull", "row", "vertical_push", "accessory",
    "squat", "hinge", "single_leg", "glute", "core", "carry", "warmup", "stretch",
)
STATIONS: tuple[str, ...] = ("treadmill", "FT2", "PowerBlock", "bench", "floor")
# The home gym: what a move can touch (exercises.yaml "equipment").
EQUIPMENT: tuple[str, ...] = (
    "PowerBlock", "FT2 cable", "FT2 Smith bar", "FT2 lat bar", "flat bench", "adjustable bench",
    "treadmill",
)
# Stations that do not count toward "at most two stations plus the treadmill" in a circuit:
# the treadmill is allowed explicitly, and floor moves happen wherever you are standing.
FREE_STATIONS = frozenset({"treadmill", "floor"})


# --------------------------------------------------------------------------- plan JSON


class SwapOption(BaseModel):
    exercise_id: str
    name: str


class Step(BaseModel):
    type: StepType
    exercise_id: str | None = None
    name: str
    cue: str | None = None
    sets: int | None = None
    reps_low: int | None = None
    reps_high: int | None = None
    weight_lb: float | None = None
    seconds: int | None = None
    distance_mi: float | None = None
    zone: Zone | None = None
    target_mph: float | None = None
    swap_options: list[SwapOption] = Field(default_factory=list)


class Part(BaseModel):
    kind: PartKind
    minutes: int
    rounds: int = 1
    steps: list[Step]


class Plan(BaseModel):
    focus: Focus
    minutes: int
    parts: list[Part]


# --------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class Exercise:
    id: str
    name: str
    slot: str
    station: str
    equipment: tuple[str, ...] = ()
    unilateral: bool = False
    rep_low: int = 8
    rep_high: int = 12
    load_increment_lb: float = 0.0
    cues: tuple[str, ...] = ()
    measure: str = "reps"  # reps | seconds | steps
    tags: tuple[str, ...] = ()
    active: bool = True
    pattern: str = ""
    compound: bool = True

    @property
    def weighted(self) -> bool:
        return self.load_increment_lb > 0

    @property
    def uses_powerblock(self) -> bool:
        return "PowerBlock" in self.equipment


@dataclass(frozen=True)
class PowerBlockLimits:
    """Weights the dumbbells can make (per hand) and the heaviest one."""

    max_lb: float = 70.0
    steps_lb: tuple[float, ...] = (
        5, 7.5, 10, 12.5, 15, 17.5, 20, 22.5, 25, 27.5, 30, 32.5, 35, 37.5, 40, 42.5, 45, 47.5,
        50, 55, 57.5, 60, 65, 67.5, 70,
    )

    @property
    def usable(self) -> tuple[float, ...]:
        return tuple(sorted(w for w in self.steps_lb if w <= self.max_lb))


@dataclass(frozen=True)
class Library:
    exercises: dict[str, Exercise]
    favorites: frozenset[str] = frozenset()
    banned: frozenset[str] = frozenset()
    powerblock: PowerBlockLimits = PowerBlockLimits()
    # moves the AI coach asked for: chosen when the rules would allow them anyway
    prefer: frozenset[str] = frozenset()

    def get(self, exercise_id: str | None) -> Exercise | None:
        return self.exercises.get(exercise_id) if exercise_id else None

    def pool(self, slot: str) -> list[Exercise]:
        """Active, unbanned moves for a slot, in a stable order."""
        return sorted(
            (e for e in self.exercises.values()
             if e.slot == slot and e.active and e.id not in self.banned),
            key=lambda e: e.id,
        )


@dataclass(frozen=True)
class PaceZones:
    """Treadmill speeds in mph, (low, high) per zone."""

    walk: tuple[float, float] = (3.5, 3.5)
    easy: tuple[float, float] = (6.0, 7.0)
    moderate: tuple[float, float] = (7.2, 7.6)
    hard: tuple[float, float] = (8.3, 8.8)
    sprint: tuple[float, float] = (10.0, 11.0)

    def range(self, zone: str) -> tuple[float, float]:
        return getattr(self, zone)

    def as_dict(self) -> dict[str, list[float]]:
        return {z: list(self.range(z)) for z in ZONES}

    @classmethod
    def from_dict(cls, data: dict | None) -> PaceZones:
        if not data:
            return cls()
        return cls(**{z: tuple(float(v) for v in data[z]) for z in ZONES if z in data})


@dataclass(frozen=True)
class SetRecord:
    reps: int
    weight_lb: float | None = None
    rir: int | None = None


@dataclass(frozen=True)
class DayRecord:
    """One thing that happened on a day: your own session, or an outside class.

    `moves` maps exercise id -> the part it was done in ("strength" for main lifts,
    "strength_pair" for core paired during rest, "circuit", ...). `zones` lists the run
    zones used, which is how the sprint rule sees last week's sprints. Outside sessions
    can be in the future (a booked Alpha Fit class), which the day-before rule reads.
    """

    day: date
    kind: str  # own | alpha_fit | peloton
    focus: str | None = None
    moves: dict[str, str] = field(default_factory=dict)
    zones: frozenset[str] = frozenset()


@dataclass(frozen=True)
class History:
    days: tuple[DayRecord, ...] = ()
    # exercise id -> chronological list of (day, sets done that day)
    sets: dict[str, tuple[tuple[date, tuple[SetRecord, ...]], ...]] = field(default_factory=dict)

    def before_or_on(self, on: date) -> list[DayRecord]:
        return [d for d in self.days if d.day <= on]


@dataclass(frozen=True)
class PlanOptions:
    focus: str
    minutes: int
    run: bool = True
    run_distance_mi: float | None = None
    intensity: str = "standard"
    skip: frozenset[str] = frozenset()
