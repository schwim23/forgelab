"""Planner inputs (plain dataclasses) and the plan JSON (Pydantic, shared with the API).

Nothing here touches the database: the API turns rows into these objects, and the planner
only ever sees these objects. That keeps every rule a pure, testable function.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from .limits import Limits

Focus = Literal["upper", "lower", "full", "core"]
Intensity = Literal["easier", "standard", "harder"]
PlanFocus = Literal["upper", "lower", "full", "core", "quick", "stretch"]  # the last two: short.py
PartKind = Literal["warmup", "strength", "circuit", "run", "finisher", "cooldown", "bursts", "stretch"]
RunKind = Literal["steady", "intervals", "circuit", "walk", "none"]  # circuit: short runs between its moves
StepType = Literal["lift", "run", "hold", "rest", "stretch"]
Zone = Literal["walk", "easy", "moderate", "hard", "sprint"]

ShortStyle = Literal["strength", "bursts", "circuit", "primer", "cooldown", "reset"]

FOCI: tuple[str, ...] = ("upper", "lower", "full", "core")
ZONES: tuple[str, ...] = ("walk", "easy", "moderate", "hard", "sprint")

SLOTS: tuple[str, ...] = (
    "horizontal_push", "vertical_pull", "row", "vertical_push", "accessory",
    "squat", "hinge", "single_leg", "glute", "core", "carry", "warmup", "stretch", "burst",
)
STATIONS: tuple[str, ...] = ("treadmill", "FT2", "PowerBlock", "bench", "TRX", "floor")
# What a move can touch (exercises.yaml "equipment").
EQUIPMENT: tuple[str, ...] = (
    "PowerBlock", "FT2 cable", "FT2 Smith bar", "FT2 lat bar", "flat bench", "adjustable bench",
    "treadmill", "bands", "TRX",
)
# Generic kit a profile can have; bodyweight needs nothing.
KIT: tuple[str, ...] = ("dumbbells", "cable", "smith", "bench", "adjustable_bench", "treadmill",
                        "bike", "bands", "trx")
# The kit each equipment tag needs: any dumbbells stand in for the PowerBlocks, a
# cable machine with a bar for the FT2's pulleys and lat bar.
EQUIPMENT_KIT: dict[str, str] = {
    "PowerBlock": "dumbbells", "FT2 cable": "cable", "FT2 lat bar": "cable", "FT2 Smith bar": "smith",
    "flat bench": "bench", "adjustable bench": "adjustable_bench", "treadmill": "treadmill",
    "bands": "bands", "TRX": "trx",
}
# Never taken for granted: a gym nobody has described has everything but these.
OPT_IN_KIT = frozenset({"trx"})
# How timed cardio is done: treadmill runs at home; a bike or bodyweight intervals elsewhere.
CARDIO_MODES: tuple[str, ...] = ("treadmill", "bike", "bodyweight")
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
    mode: Literal["bike", "bodyweight"] | None = Field(
        None, description="Run steps only: null is the treadmill; bike or bodyweight intervals "
                          "on travel profiles without one (no speed or distance then)")
    incline_pct: int | None = Field(None, description="Treadmill steps done on a grade, such as an incline walk")
    side: Literal["left", "right"] | None = Field(
        None, description="Short sessions give each side its own step; elsewhere a one-sided move is one step")


class Part(BaseModel):
    kind: PartKind
    minutes: int
    rounds: int = 1
    steps: list[Step]


class Plan(BaseModel):
    focus: PlanFocus
    minutes: int
    parts: list[Part]
    exact: bool = Field(False, description="Run every step by the clock: their seconds add up to `minutes` exactly")
    style: ShortStyle | None = Field(None, description="Short sessions only: which of the three kinds this is")
    why: str | None = Field(None, description="Short sessions only: why this style, when the planner picked it")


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
        """Dumbbell move: PowerBlocks at home, the profile's dumbbells when traveling."""
        return "PowerBlock" in self.equipment

    @property
    def kit(self) -> frozenset[str]:
        """Generic kit the move needs; empty for bodyweight. Equipment this version doesn't know is kit nobody has."""
        return frozenset(EQUIPMENT_KIT.get(e, e) for e in self.equipment)


@dataclass(frozen=True)
class PowerBlockLimits:
    """Weights the dumbbells can make (per hand) and the heaviest one."""

    max_lb: float = 50.0
    steps_lb: tuple[float, ...] = (5, 10, 15, 20, 25, 30, 35, 40, 45, 50)  # a common rack, until a profile says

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
    # the profile's kit (None = not known, so everything but OPT_IN_KIT); moves needing more are left out
    kit: frozenset[str] | None = None
    away: bool = False  # a travel profile: `travel` moves allowed, PowerBlock named Dumbbell

    def usable(self, e: Exercise) -> bool:
        if "travel" in e.tags and not self.away:
            return False
        return self.has_kit(e)

    def has_kit(self, e: Exercise) -> bool:
        if self.kit is None:
            return not e.kit & OPT_IN_KIT
        have = self.kit | ({"bench"} if "adjustable_bench" in self.kit else set())
        return e.kit <= have

    def get(self, exercise_id: str | None) -> Exercise | None:
        return self.exercises.get(exercise_id) if exercise_id else None

    def pool(self, slot: str) -> list[Exercise]:
        """Active, unbanned moves for a slot, in a stable order."""
        return sorted(
            (e for e in self.exercises.values()
             if e.slot == slot and e.active and e.id not in self.banned and self.usable(e)),
            key=lambda e: e.id,
        )


@dataclass(frozen=True)
class PaceZones:
    """Treadmill speeds in mph, (low, high) per zone. These are where a new person starts: gentle,
    and theirs to change in their settings."""

    walk: tuple[float, float] = (3.0, 3.4)
    easy: tuple[float, float] = (4.2, 5.0)
    moderate: tuple[float, float] = (5.2, 5.8)
    hard: tuple[float, float] = (6.4, 7.0)
    sprint: tuple[float, float] = (7.5, 8.5)
    cool: float | None = None  # the cool-down walk, when they gave the speed for walking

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
    can be in the future (a booked class), which the day-before rule reads. `opener` is how the
    session's warm-up started (builder.OPENERS), so the next one can differ. `alpha_fit` is the
    stored kind for a hard full-body class and `peloton` for a cardio class, whatever the
    person calls theirs (Person.class_names).
    """

    day: date
    kind: str  # own | alpha_fit | peloton
    focus: str | None = None
    moves: dict[str, str] = field(default_factory=dict)
    zones: frozenset[str] = frozenset()
    opener: str | None = None
    regions: frozenset[str] | None = None  # what its moves trained (variety.REGION); None: go by the focus


@dataclass(frozen=True)
class History:
    days: tuple[DayRecord, ...] = ()
    # exercise id -> chronological list of (day, sets done that day)
    sets: dict[str, tuple[tuple[date, tuple[SetRecord, ...]], ...]] = field(default_factory=dict)

    def before_or_on(self, on: date) -> list[DayRecord]:
        return [d for d in self.days if d.day <= on]

    def last_of(self, focus: str, on: date) -> DayRecord | None:
        """Their own latest session with this focus."""
        return next((d for d in reversed(self.before_or_on(on)) if d.kind == "own" and d.focus == focus), None)


@dataclass(frozen=True)
class Structure:
    """A session shaped on request (structure.py). None, or nothing listed, leaves that to the usual rules."""

    minutes: int
    run: RunKind | None = None
    run_mi: float | None = None
    strength: bool | None = None
    circuit: bool | None = None
    finisher: bool | None = None
    incline: bool | None = None  # an incline walk
    areas: tuple[str, ...] = ()  # slots for the main lifts
    lifts: tuple[str, ...] = ()  # names or ids
    run_mph: float | None = None   # exactly this for every run, and for every walk
    walk_mph: float | None = None
    limits: Limits | None = None   # what's left out, whatever else is asked (limits.py)


@dataclass(frozen=True)
class PlanOptions:
    focus: str
    minutes: int
    run: bool = True
    run_distance_mi: float | None = None
    intensity: str = "standard"
    skip: frozenset[str] = frozenset()
    cardio: str = "treadmill"          # treadmill | bike | bodyweight
    structure: Structure | None = None  # `minutes` above is then the nearest usual length
