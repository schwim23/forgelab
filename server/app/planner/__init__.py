"""Session planner: pure functions, no database access."""

from .builder import BuildResult, PlanError, build_plan, estimate_plan, shorten, swap_options_for
from .limits import Limits
from .person import GOALS, Person
from .recovery import Recommendation, recommend
from .structure import describe
from .types import (
    DayRecord, Exercise, History, Library, PaceZones, Part, Plan, PlanOptions, SetRecord, Step, Structure,
)

__all__ = [
    "GOALS", "Person", "BuildResult", "DayRecord", "Exercise", "History", "Library", "Limits", "PaceZones", "Part", "Plan",
    "PlanError", "PlanOptions", "Recommendation", "SetRecord", "Step", "Structure", "build_plan",
    "describe", "estimate_plan", "recommend", "shorten", "swap_options_for",
]
