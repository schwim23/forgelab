"""Warm-ups and cool-downs of the 20 to 60 minute sessions (docs/DESIGN.md, "Warm-ups and cool-downs"), and the shorter
ones of a session asked for under 20 minutes (structure.py): fewer moves, one stretch.

Warm-up: the treadmill (an opener that changes every time), dynamic moves for the day's focus, then a light set of the
first lift. Cool-down: an easy walk, then held stretches for the muscles the session trained, about a minute each.

Moving stretches run on a clock long enough for their reps (TIMED_REPS). Anything closer to strength work, the ramp set
included, has reps and no clock: it's done when you say so. The phone leaves time to change between moves and sides,
and the estimates count it.

Nothing comes back from the last session with the same focus while there's another choice; after that, what was done
longest ago comes first. At home nothing here uses the bike.
"""

from __future__ import annotations

import random
from collections import Counter
from collections.abc import Iterable
from datetime import date

from . import pace, slots
from .person import Person
from .progression import next_target, snap_powerblock
from .types import Exercise, History, Library, Part, Plan, Step

MIN_EDGE_S = 180            # warm-up and cool-down shrink to 3 minutes but never go
SHORT_EDGE_S = 60           # in a session under 20 minutes, to 1
SECONDS_PER_REP = 3
# Warm-up moves done by the clock, and how long one good rep of each takes. The others are by reps, at your own pace.
TIMED_REPS = {
    "all_fours_hip_circle": 4, "all_fours_spine_rotation": 4, "arm_circles": 2, "cat_cow": 5, "easy_skip": 1,
    "hip_hinge_drill": 4, "inchworm": 8, "leg_swing": 2, "side_leg_swing": 2, "standing_spine_turn": 3,
    "wall_knee_drive": 2, "worlds_greatest_stretch": 6,
}
STRETCH_HOLD_S = 30         # a side; a stretch of both sides at once is one hold of twice that, a minute a muscle
# Getting into the next move, and changing sides. The phone runs these as steps of their own (ios Card.swift).
STRETCH_TRANSITION_S = 10
SIDE_SWITCH_S = 5
RAMP_LOAD = 0.5             # of the working weight
RAMP_REPS = 8
KEEP_WALK_S = 75            # what's left of a long cool-down walk after more stretches take its time
OPENERS = ("jog", "incline", "build")

COOLDOWN_REGIONS = ("quads", "hamstrings", "chest", "back", "glutes", "calves", "shoulders", "core")
# What a slot works, for the cool-down after it.
SLOT_REGIONS = {
    "horizontal_push": ("chest", "shoulders"), "vertical_push": ("shoulders",), "accessory": ("shoulders",),
    "row": ("back",), "vertical_pull": ("back",), "squat": ("quads", "glutes"), "single_leg": ("quads", "glutes"),
    "hinge": ("hamstrings", "glutes"), "glute": ("glutes",), "core": ("core",), "carry": ("back", "shoulders"),
    "burst": ("quads", "calves"),
}
CARDIO_REGIONS = ("calves", "quads", "hamstrings", "glutes")
# Always stretched when there's time for them; the rest of the trained muscles take turns.
FOCUS_REGIONS = {"upper": ("chest", "back", "shoulders"), "lower": ("quads", "hamstrings", "glutes"),
                 "full": ("chest", "back", "quads"), "core": ("core",)}


def lighter(ex: Exercise, weight: float | None, share: float, lib: Library) -> float | None:
    if weight is None:
        return None
    if ex.uses_powerblock:
        return snap_powerblock(weight * share, lib.powerblock)
    return max(5.0, round(weight * share / 5) * 5.0)


def move_seconds(ex: Exercise) -> int | None:
    """How long a warm-up move's reps take, a side when it has sides; None for one done at your own pace."""
    per_rep = TIMED_REPS.get(ex.id)
    return -(-ex.rep_high * per_rep // 5) * 5 if per_rep else None


def stretch_seconds(step: Step, lib: Library) -> int:
    """A warm-up or cool-down move with both its sides, the change to it and the one between its sides."""
    ex = lib.get(step.exercise_id)
    sides = 2 if ex and ex.unilateral else 1
    work = step.seconds or (step.reps_high or 10) * SECONDS_PER_REP
    return work * sides + STRETCH_TRANSITION_S + (SIDE_SWITCH_S if sides == 2 and step.seconds else 0)


def ramp_set(ex: Exercise, weight: float | None, lib: Library, seconds: int | None, reps: int | None = None) -> Step:
    """A light set of the first lift, done as part of the warm-up. Only a short session puts it on the clock."""
    return Step(type="stretch", exercise_id=ex.id, name=f"Light ramp set: {ex.name}", seconds=seconds,
                reps_low=reps, reps_high=reps, weight_lb=lighter(ex, weight, RAMP_LOAD, lib),
                cue="Light and smooth, about half your working weight" if ex.weighted
                else "Slow and easy, to find the movement")


# --------------------------------------------------------------------------- warm-up


def opener_of(plan: Plan) -> str | None:
    """Which of OPENERS a plan's warm-up starts with."""
    runs = [s for p in plan.parts if p.kind == "warmup" for s in p.steps if s.type == "run"]
    if plan.exact or not runs:
        return None
    if any(s.incline_pct for s in runs):
        return "incline"
    return "build" if any(s.zone == "moderate" for s in runs) else "jog"


def _opener(seconds: int, person: Person, mode: str, rng: random.Random, last: str | None, runs: bool,
            incline: bool, jog: bool = True) -> list[Step]:
    zones = person.zones
    if not jog and mode != "bike":  # walking only: the bike has no jog to leave out
        climb = mode == "treadmill" and person.incline_pct and incline and seconds >= 120
        if climb and rng.choice([k for k in ("walk", "incline") if k != last]) == "incline":
            return [pace.cardio(zones, mode, "walk", 60, "Walk"),
                    pace.incline_walk(zones, seconds - 60, person.incline_pct)]
        return [pace.cardio(zones, mode, "walk", seconds, "Walk")]
    walk_s = 60 if seconds >= 120 else seconds // 2
    rest = seconds - walk_s
    kinds = ["jog"]
    if mode == "treadmill" and person.incline_pct and incline:
        kinds.append("incline")
    if runs and rest >= 90:
        kinds.append("build")
    kind = rng.choice([k for k in kinds if k != last] or kinds)
    walk = pace.cardio(zones, mode, "walk", walk_s, "Walk",
                       f"Walk to warm up, {pace.say_speed(pace.target_speed(zones, 'walk'))}"
                       if mode == "treadmill" else None)
    if kind == "incline":
        return [walk, pace.incline_walk(zones, rest, person.incline_pct)]
    if kind == "build":
        return [walk, pace.cardio(zones, mode, "easy", rest - 30, "Easy jog"),
                pace.cardio(zones, mode, "moderate", 30, "Build up")]
    return [walk, pace.cardio(zones, mode, "easy", rest, "Easy jog")]


def _warmup_moves(focus: str, count: int, lib: Library, history: History, on: date, rng: random.Random,
                  skip: frozenset[str], cardio_day: bool, doing: Iterable[Exercise]) -> list[Exercise]:
    last = history.last_of(focus, on)
    avoid = frozenset(last.moves) if last else frozenset()
    names = {e.name.lower() for e in doing}  # no "Light face pull" before face pulls
    open_ = [e for e in lib.pool("warmup") if e.id not in skip and e.name.lower().removeprefix("light ") not in names]
    pool = [e for e in open_ if focus in e.tags]
    picked: list[Exercise] = []

    def group(e: Exercise) -> str:
        return next((t for t in e.tags if t.startswith("primer/")), e.station)

    def take(candidates: list[Exercise], n: int) -> None:
        for _ in range(min(n, count - len(picked))):
            left = [e for e in candidates if e not in picked]
            left = [e for e in left if e.id not in avoid] or left
            # not two kinds of squat while there's something for the hips
            left = [e for e in left if group(e) not in {group(p) for p in picked}] or left
            picked.extend(slots.rotate(left, 1, lib, history, on, rng))

    if focus == "upper":  # the shoulder blades, on the cable
        take([e for e in pool if e.station == "FT2"], 1)
    if cardio_day:
        take([e for e in open_ if "cardio" in e.tags], 1)
    # one cable move at most: changing attachments takes longer than the move
    take([e for e in pool if e.station != "FT2"], count)
    return sorted(picked, key=lambda e: e.station != "floor")


def warmup(focus: str, budget_s: int, lib: Library, person: Person, history: History, on: date, rng: random.Random,
           skip: frozenset[str], mode: str, runs: bool, doing: list[Exercise],
           incline: bool = True, jog: bool = True, ride: bool = False) -> Part:
    """`doing` is the session's moves in order; the first lift in it gets the ramp set. `jog`: false leaves only walking.
    `ride`: they asked for the bike, so it's used here too, at home as well. With `mode` none there are only moves."""
    count = 4 if budget_s >= 360 else 3 if budget_s >= 300 else 2 if budget_s >= 150 else 1
    count += 2 if mode == "none" else 0
    cardio_day = runs and (focus == "core" or focus in person.style.steady)
    steps = [
        Step(type="stretch", exercise_id=ex.id, name=ex.name, cue=ex.cues[1] if len(ex.cues) > 1 else None,
             reps_low=ex.rep_low, reps_high=ex.rep_high,
             seconds=move_seconds(ex))
        for ex in _warmup_moves(focus, count, lib, history, on, rng, skip, cardio_day, doing)
    ]
    first = next((e for e in doing if e.slot != "core" and e.measure == "reps"), None)
    if first:
        weight = next_target(first, history.sets.get(first.id, ()), lib.powerblock).weight_lb
        steps.append(ramp_set(first, weight, lib, None, 5 if first.unilateral else RAMP_REPS))
    moves_s = sum(stretch_seconds(s, lib) for s in steps)
    if mode == "none":
        return Part(kind="warmup", minutes=0, steps=steps)
    last = history.last_of(focus, on)
    opener = _opener(max(60, budget_s - moves_s), person, mode if ride else pace.edge_mode(mode, lib.away), rng,
                     last.opener if last else None, runs, incline, jog)
    return Part(kind="warmup", minutes=0, steps=[*opener, *steps])


# --------------------------------------------------------------------------- cool-down


def _muscles(focus: str, worked: Counter, history: History, on: date, pools: dict[str, list[Exercise]]) -> list[str]:
    """Every muscle, the ones to stretch today first."""
    def stretched(region: str) -> date:
        return max((d for e in pools[region] if (d := slots.last_used(history, on, e.id))), default=date.min)

    return sorted(COOLDOWN_REGIONS, key=lambda r: (r not in FOCUS_REGIONS[focus], not worked[r], stretched(r),
                                                   -worked[r], COOLDOWN_REGIONS.index(r)))


def _hold(ex: Exercise) -> Step:
    """A minute of one stretch, in one go: 30 seconds a side, or 60. Never the same one twice in a row."""
    return Step(type="stretch", exercise_id=ex.id, name=ex.name, cue=". ".join(ex.cues[1:]) or None,
                seconds=STRETCH_HOLD_S * (1 if ex.unilateral else 2))


def cooldown(focus: str, budget_s: int, lib: Library, person: Person, history: History, on: date, rng: random.Random,
             skip: frozenset[str], mode: str, runs: bool, doing: list[Exercise],
             ride: bool = False) -> tuple[Part, list[Step]]:
    """The cool-down, and stretches for the other muscles trained, for `fill` when there's time left over."""
    worked = Counter(r for e in doing for r in SLOT_REGIONS.get(e.slot, ()))
    if runs:
        worked.update(CARDIO_REGIONS)
    last = history.last_of(focus, on)
    avoid = frozenset(last.moves) if last else frozenset()
    pools = {r: [e for e in lib.pool("stretch") if f"cooldown/{r}" in e.tags and e.id not in skip]
             for r in COOLDOWN_REGIONS}
    count = (4 if budget_s >= 360 else 2 if budget_s >= 150 else 1) + (mode == "none")
    chosen = [(region, found[0]) for region in _muscles(focus, worked, history, on, pools)
              if (found := slots.rotate(pools[region], 1, lib, history, on, rng, avoid))]
    spare = [_hold(ex) for region, ex in chosen[count:] if worked[region]]
    chosen = sorted(chosen[:count], key=lambda c: COOLDOWN_REGIONS.index(c[0]))
    steps = [_hold(ex) for _, ex in chosen]
    if mode == "none":
        return Part(kind="cooldown", minutes=0, steps=steps), []
    least = 60 if budget_s >= 150 else 30
    walk = pace.cool_walk(person.zones, mode if ride else pace.edge_mode(mode, lib.away),
                          max(least, budget_s - sum(stretch_seconds(s, lib) for s in steps)))
    return Part(kind="cooldown", minutes=0, steps=[walk, *steps]), spare


def fill(part: Part, spare: list[Step], lib: Library) -> None:
    """Fitting gives leftover time to the cool-down walk; another stretch is worth more than a long one."""
    walk = part.steps[0]
    for hold in spare:
        left = (walk.seconds or 0) - stretch_seconds(hold, lib)
        if left < KEEP_WALK_S:
            return
        pace.set_seconds(walk, left)
        part.steps.append(hold)


# --------------------------------------------------------------------------- fitting


def droppable(part: Part, lib: Library) -> list[Step]:
    """What goes next when an edge has to be shorter: the last warm-up move (the ramp set stays), or the last muscle.
    Never the only one."""
    steps = [s for s in part.steps if s.type == "stretch"
             and (part.kind != "warmup" or (lib.get(s.exercise_id) and lib.get(s.exercise_id).slot == "warmup"))]
    ids = list(dict.fromkeys(s.exercise_id for s in steps))
    return [s for s in steps if s.exercise_id == ids[-1]] if len(ids) > 1 else []
