"""Double progression, per move.

Each move has a rep range. Work at one weight until every working set reaches the top of
the range with about 2 reps in reserve; then the next session adds the move's increment
(5 lb lower body, 2.5 to 5 lb upper body). Otherwise the weight stays and you chase reps.
Each move keeps its own history, so a Smith bench and a PowerBlock bench progress apart.

PowerBlock moves (weights per dumbbell) only suggest weights the handles can make, and
never more than the dumbbells' max. At the max, the weight stays and you keep adding reps.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .types import Exercise, PowerBlockLimits, SetRecord

MIN_RIR_TO_PROGRESS = 2


@dataclass(frozen=True)
class Target:
    weight_lb: float | None
    reps_low: int
    reps_high: int
    progressed: bool = False
    at_max: bool = False


def _round_to(value: float, step: float) -> float:
    return round(round(value / step) * step, 2) if step else value


def snap_powerblock(weight: float, limits: PowerBlockLimits, up: bool = False) -> float:
    """The nearest weight the dumbbells make (the next one up when `up`), capped at max."""
    steps = limits.usable
    if up:
        above = [w for w in steps if w >= weight - 1e-9]
        return above[0] if above else steps[-1]
    return min(steps, key=lambda w: (abs(w - weight), -w))


def topped_out(ex: Exercise, sets: tuple[SetRecord, ...]) -> bool:
    """Every set at the working weight hit the top of the range with reserve to spare.

    A set logged without a reserve figure ("Ten at fifty") counts as having reserve, since
    you would have said "felt hard" otherwise.
    """
    weights = [s.weight_lb for s in sets if s.weight_lb is not None]
    if not weights:
        return False
    work = max(weights)
    working = [s for s in sets if s.weight_lb == work]
    return all(
        s.reps >= ex.rep_high and (s.rir is None or s.rir >= MIN_RIR_TO_PROGRESS) for s in working
    )


def next_target(ex: Exercise, records: tuple[tuple[date, tuple[SetRecord, ...]], ...] | list,
                powerblock: PowerBlockLimits | None = None) -> Target:
    if not ex.weighted or not records:
        return Target(None, ex.rep_low, ex.rep_high)
    _, sets = records[-1]
    weights = [s.weight_lb for s in sets if s.weight_lb is not None]
    if not weights:
        return Target(None, ex.rep_low, ex.rep_high)
    work = max(weights)
    if ex.uses_powerblock:
        limits = powerblock or PowerBlockLimits()
        current = snap_powerblock(work, limits)
        top = limits.usable[-1]
        if topped_out(ex, sets) and current < top:
            nxt = snap_powerblock(current + ex.load_increment_lb, limits, up=True)
            return Target(nxt, ex.rep_low, ex.rep_high, progressed=True, at_max=nxt >= top)
        return Target(current, ex.rep_low, ex.rep_high, at_max=current >= top)
    if topped_out(ex, sets):
        return Target(_round_to(work + ex.load_increment_lb, 2.5), ex.rep_low, ex.rep_high, True)
    return Target(work, ex.rep_low, ex.rep_high)
