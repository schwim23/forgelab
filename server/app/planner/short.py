"""Short sessions: Quick 10 (a ten-minute workout) and Stretch 5 (five minutes of stretching).

They are built to the second. Every step carries its own seconds, each side of a move and each change between
moves is a step of its own, and the phone runs all of them by the clock, so adding the steps up gives exactly
10:00 or 5:00. That's why they don't use builder.py's estimates and fitting. docs/DESIGN.md, "Short sessions", has
the reasons and the sources.

Moves rotate: each pick is the one done longest ago, so two sessions in a row differ wherever there's a choice.
"""

from __future__ import annotations

import hashlib
import random
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import date

from . import pace
from .builder import BuildResult, PlanError, name_for_the_gym
from .person import Person
from .progression import next_target, snap_powerblock
from .recovery import class_tomorrow, legs_ready, sprint_allowed
from .slots import FAVORITE_BIAS, stations_ok
from .types import Exercise, History, Library, Part, Plan, Step, SwapOption

QUICK, STRETCH = "quick", "stretch"
STYLES = {QUICK: ("strength", "bursts", "circuit"), STRETCH: ("primer", "cooldown", "reset")}
MINUTES = {QUICK: 10, STRETCH: 5}

# Quick 10, in seconds: 2:00 + 7:00 + 1:00.
WARMUP_READY, WARMUP_MOVE = 5, 25           # three moves and a ramp set
SET = 35                                    # 8 to 12 reps at about 3 seconds each
SET_CHANGE = 10                             # to the other move of the pair
SET_RESTS = (20, 25, 30, 25)                # before each round; the longest is the move to the second pair
ON, OFF, STATIONS = 40, 20, 7               # the circuit: four moves, then the first three again
BURST, BURST_EASY = 20, 100
BURST_LEAD, BURST_TAIL = 40, 120
COOL_WALK, COOL_READY, COOL_STRETCH = 35, 5, 20

# Stretch 5
READY = 10
MOVE, SIDE, SIDE_SWITCH = 40, 18, 4         # primer and reset: six moves, 40 seconds each
HOLD, HOLD_SWITCH = 30, 5                   # cool-down: four muscles, two 30-second holds each

BURST_MAX_HR = 0.85
REPS = (8, 12)
RAMP_LOAD, CIRCUIT_LOAD = 0.5, 0.8          # of the working weight

# Lower and upper body take turns, so one rests while the other works; the two sets of pairs alternate.
PAIRS = (
    (("squat", "horizontal_push"), ("hinge", "row")),
    (("hinge", "vertical_push"), ("squat", "vertical_pull")),
)
UPPER_PAIRS = (("horizontal_push", "row"), ("vertical_push", "vertical_pull"))  # when the legs need rest
CIRCUIT = (("squat", "hinge", "glute"), ("horizontal_push", "vertical_push"), ("row", "vertical_pull"), ("core",))
UPPER_CIRCUIT = (("horizontal_push",), ("row", "vertical_pull"), ("vertical_push", "accessory"), ("core",))

WARMUP_REGIONS = (("feet",), ("shoulders", "upper_back"), ("legs", "hinge", "hips"))
PRIMER_REGIONS = ("feet", "shoulders", "upper_back", "legs", "hinge", "hips")
RESET_REGIONS = ("neck", "chest", "active", "back", "hips", "active")
COOLDOWN_REGIONS = ("quads", "hamstrings", "chest", "back", "glutes", "calves", "shoulders", "core")
# What a slot works, for the cool-down after it.
SLOT_REGIONS = {
    "horizontal_push": ("chest", "shoulders"), "vertical_push": ("shoulders",), "accessory": ("shoulders",),
    "row": ("back",), "vertical_pull": ("back",), "squat": ("quads", "glutes"), "single_leg": ("quads", "glutes"),
    "hinge": ("hamstrings", "glutes"), "glute": ("glutes",), "core": ("core",), "carry": ("back", "shoulders"),
    "burst": ("quads", "calves"),
}
CARDIO_REGIONS = ("calves", "quads", "hamstrings", "glutes")

QUICK_FOR_GOALS = {
    frozenset(): "circuit",
    frozenset({"strength"}): "strength",
    frozenset({"strength", "endurance"}): "strength",
    frozenset({"strength", "calorie_burn"}): "strength",
    frozenset({"endurance"}): "bursts",
    frozenset({"endurance", "calorie_burn"}): "bursts",
    frozenset({"calorie_burn"}): "circuit",
    frozenset({"strength", "endurance", "calorie_burn"}): "circuit",
}


@dataclass(frozen=True)
class ShortOptions:
    kind: str                               # quick | stretch
    style: str | None = None                # one of STYLES[kind]; None picks one
    bursts_on: str | None = None            # cardio | floor; None takes turns
    skip: frozenset[str] = frozenset()
    cardio: str = "treadmill"               # what the profile has: treadmill | bike | bodyweight
    context: str = "reset"                  # the stretch that suits the moment (services.stretch_for_now)


# --------------------------------------------------------------------------- picking


class Picker:
    """Chooses moves the profile has kit for, the one done longest ago first. Never a banned or skipped one."""

    def __init__(self, lib: Library, skip: frozenset[str], history: History, rng: random.Random):
        self.lib, self.skip, self.history, self.rng = lib, skip, history, rng
        self.taken: set[str] = set()
        self.last: dict[str, int] = {}
        for i, day in enumerate(history.days):
            self.last.update(dict.fromkeys(day.moves, i))

    def _open(self, moves: Iterable[Exercise]) -> list[Exercise]:
        return [e for e in moves if e.id not in self.skip and e.id not in self.taken]

    def tagged(self, tag: str) -> list[Exercise]:
        return self._open(sorted((e for e in self.lib.exercises.values() if tag in e.tags and e.active
                                  and e.id not in self.lib.banned and self.lib.has_kit(e)), key=lambda e: e.id))

    def lifts(self, slots: Iterable[str]) -> list[Exercise]:
        """Both sides at once, so a set fits its time. A home with no equipment borrows the bodyweight moves
        that are otherwise for travel."""
        for lib in (self.lib, replace(self.lib, away=True)):
            if found := self._open(e for s in slots for e in lib.pool(s)
                                   if not e.unilateral and e.measure != "steps" and "burst" not in e.tags):
                return found
        return []

    def rotate(self, moves: list[Exercise]) -> Exercise | None:
        if not moves:
            return None
        oldest = min(self.last.get(e.id, -1) for e in moves)
        group = [e for e in moves if self.last.get(e.id, -1) == oldest]
        favorites = [e for e in group if e.id in self.lib.favorites]
        if favorites and self.rng.random() < FAVORITE_BIAS:
            group = favorites
        return self.rng.choice(group)

    def take(self, moves: list[Exercise]) -> Exercise | None:
        if ex := self.rotate(moves):
            self.taken.add(ex.id)
        return ex


# --------------------------------------------------------------------------- steps


def _ready(ex: Exercise, seconds: int, name: str | None = None) -> Step:
    return Step(type="rest", exercise_id=ex.id, name=name or f"Next: {ex.name}", seconds=seconds,
                cue=ex.cues[0] if ex.cues else None)


def _then(ex: Exercise) -> str | None:
    """What to feel and how to breathe; the setup was said while getting ready."""
    return ". ".join(ex.cues[1:]) or None


def _move(ex: Exercise, seconds: int, side: str | None = None) -> Step:
    return Step(type="stretch", exercise_id=ex.id, name=ex.name, cue=_then(ex), seconds=seconds, side=side)


def _sides(ex: Exercise, seconds: int, switch: int) -> list[Step]:
    return [_move(ex, seconds, "left"),
            Step(type="rest", exercise_id=ex.id, name="Switch sides", seconds=switch),
            _move(ex, seconds, "right")]


def _lighter(ex: Exercise, weight: float | None, share: float, lib: Library) -> float | None:
    if weight is None:
        return None
    if ex.uses_powerblock:
        return snap_powerblock(weight * share, lib.powerblock)
    return max(5.0, round(weight * share / 5) * 5.0)


def _weight(ex: Exercise, lib: Library, history: History) -> float | None:
    return next_target(ex, history.sets.get(ex.id, ()), lib.powerblock).weight_lb


def seconds(plan: Plan) -> int:
    return sum(part.rounds * sum(s.seconds or 0 for s in part.steps) for part in plan.parts)


# --------------------------------------------------------------------------- Quick 10


def _quick_style(person: Person, history: History, on: date) -> tuple[str, str]:
    style = QUICK_FOR_GOALS[person.goals]
    if style == "bursts" and class_tomorrow(history, on):
        return "circuit", f"A circuit: {person.class_name('alpha_fit')} is tomorrow, so no all-out efforts today"
    if style == "bursts" and not sprint_allowed(history, on):
        return "circuit", "A circuit: you've sprinted in the last 7 days"
    name = {"strength": "Strength pairs", "bursts": "Short bursts", "circuit": "A circuit"}[style]
    return style, f"{name} {'suits' if style == 'circuit' else 'suit'} your goals"


def _warmup(p: Picker, ramp: Step, ready: Step) -> Part:
    steps = []
    for regions in WARMUP_REGIONS:
        ex = p.take([e for r in regions for e in p.tagged(f"primer/{r}") if not e.unilateral])
        ex = ex or p.take([e for r in PRIMER_REGIONS for e in p.tagged(f"primer/{r}") if not e.unilateral])
        if not ex:
            raise PlanError("not enough warm-up moves left: unban or stop skipping a few")
        steps += [_ready(ex, WARMUP_READY), _move(ex, WARMUP_MOVE)]
    return Part(kind="warmup", minutes=0, steps=[*steps, ready, ramp])


def _ramp(ex: Exercise, weight: float | None, lib: Library) -> tuple[Step, Step]:
    light = _lighter(ex, weight, RAMP_LOAD, lib)
    ramp = Step(type="stretch", exercise_id=ex.id, name=f"Light ramp set: {ex.name}", seconds=WARMUP_MOVE,
                weight_lb=light, cue="Light and smooth, about half your working weight" if ex.weighted
                else "Slow and easy, to find the movement")
    return ramp, _ready(ex, WARMUP_READY)


def _swaps(p: Picker, moves: list[Exercise]) -> list[SwapOption]:
    ranked = sorted(moves, key=lambda e: (p.last.get(e.id, -1), p.rng.random()))
    return [SwapOption(exercise_id=e.id, name=e.name) for e in ranked if e.id not in p.taken][:2]


def _pairs(p: Picker, lib: Library, history: History, legs: bool) -> list[tuple[str, Exercise]]:
    """The four lifts, in order, each with its slot."""
    last = next((d for d in reversed(history.days) if d.focus == QUICK and "quick" in d.moves.values()), None)
    before = {lib.get(i).slot for i, part in last.moves.items() if part == "quick" and lib.get(i)} if last else set()
    if legs:
        # the pairs that share less with last time
        pairs = min(PAIRS, key=lambda two: len(before & {s for pair in two for s in pair if s not in ("squat", "hinge")}))
    else:
        pairs = UPPER_PAIRS
    out: list[tuple[str, Exercise]] = []
    for pair in pairs:
        first: Exercise | None = None
        for slot in pair:
            moves = [e for e in p.lifts([slot]) if e.measure == "reps"]
            moves = [e for e in moves if e.compound] or moves
            # two attachments on the cable machine can't be changed in ten seconds
            if first and first.station == "FT2":
                moves = [e for e in moves if e.station != "FT2"] or moves
            # ten minutes is no time to find a new weight: moves with one come first
            fresh = [e for e in moves if not last or e.id not in last.moves] or moves
            ex = p.take([e for e in fresh if history.sets.get(e.id)] or fresh)
            if not ex:
                raise PlanError(f"no {slot.replace('_', ' ')} move left here: pick another style, or unban one")
            first = first or ex
            out.append((slot, ex))
    return out


def _strength(p: Picker, lib: Library, history: History, legs: bool) -> tuple[Part, Step, Step]:
    lifts = _pairs(p, lib, history, legs)
    steps = []
    for round_, rest in enumerate(SET_RESTS):
        pair = lifts[:2] if round_ < 2 else lifts[2:]
        for i, (slot, ex) in enumerate(pair):
            steps.append(_ready(ex, rest if i == 0 else SET_CHANGE))
            cue = "Stop with 2 reps left" + (f". {ex.cues[-1]}" if ex.cues else "")
            steps.append(Step(
                type="lift", exercise_id=ex.id, name=ex.name, cue=cue, sets=1, seconds=SET,
                reps_low=REPS[0], reps_high=REPS[1], weight_lb=_weight(ex, lib, history),
                swap_options=_swaps(p, [e for e in p.lifts([slot]) if e.measure == "reps" and e.compound])))
    first = lifts[0][1]
    return Part(kind="strength", minutes=0, steps=steps), *_ramp(first, _weight(first, lib, history), lib)


def _circuit(p: Picker, lib: Library, history: History, legs: bool) -> tuple[Part, Step, Step]:
    moves: list[tuple[tuple[str, ...], Exercise]] = []
    for slots in CIRCUIT if legs else UPPER_CIRCUIT:
        stations = [e.station for _, e in moves]
        found = p.lifts(slots)
        ex = p.take([e for e in found if stations_ok(stations, e.station)] or found)
        if not ex:
            raise PlanError("not enough moves left for a circuit: unban or stop skipping a few")
        moves.append((slots, ex))
    steps = []
    for i in range(STATIONS):
        slots, ex = moves[i % len(moves)]
        steps.append(_ready(ex, OFF))
        steps.append(Step(
            type="hold" if ex.measure == "seconds" else "lift", exercise_id=ex.id, name=ex.name, sets=1, seconds=ON,
            cue=ex.cues[-1] if ex.cues else None,
            weight_lb=_lighter(ex, _weight(ex, lib, history), CIRCUIT_LOAD, lib),
            swap_options=_swaps(p, [e for e in p.lifts(slots)
                                    if stations_ok([m.station for _, m in moves if m is not ex], e.station)])))
    first = moves[0][1]
    return Part(kind="circuit", minutes=0, steps=steps), *_ramp(first, _weight(first, lib, history), lib)


def _effort(person: Person) -> str:
    if person.max_hr:
        return f"Very hard: aim for about {round(person.max_hr * BURST_MAX_HR)} beats a minute by the last one"
    return "Very hard: about 9 out of 10"


def bursts_place(opts: ShortOptions, history: History, lib: Library) -> str:
    if opts.cardio == "bodyweight" or opts.bursts_on == "floor":
        return "floor"
    if opts.bursts_on == "cardio":
        return "cardio"
    last = next((d for d in reversed(history.days) if d.focus == QUICK and "sprint" in d.zones), None)
    on_floor = last and any("burst" in lib.get(i).tags for i in last.moves if lib.get(i))
    return "cardio" if not last or on_floor else "floor"


def _bursts(p: Picker, opts: ShortOptions, person: Person, place: str) -> tuple[Part, Step, Step]:
    zones, effort = person.zones, _effort(person)
    if place == "cardio":
        sprint_mph = pace.target_speed(zones, "sprint")
        warn = (f"Ten seconds before the sprint, set {sprint_mph:g} mph" if opts.cardio == "treadmill"
                else "Ten seconds before the sprint, build up")

        def easy(s: int, cue: str) -> Step:
            return pace.cardio(zones, opts.cardio, "easy", s, "Easy", cue)

        steps = [easy(BURST_LEAD, warn)]
        for i in range(3):
            steps.append(pace.cardio(zones, opts.cardio, "sprint", BURST, f"Sprint {i + 1} of 3", effort))
            steps.append(easy(BURST_EASY, warn) if i < 2 else easy(BURST_TAIL, "Easy now: bring the heart rate down"))
        for s in steps:  # a bike's blocks are all called "Bike" otherwise
            if opts.cardio == "bike":
                s.name = "Bike sprint" if s.zone == "sprint" else "Easy bike"
        ramp = pace.cardio(zones, opts.cardio, "easy", WARMUP_MOVE, "Build up", "Find your easy pace")
        where = "the treadmill" if opts.cardio == "treadmill" else "the bike"
        ready = Step(type="rest", name=f"Next: {where}", seconds=WARMUP_READY, cue="Get on and start easy")
        return Part(kind="bursts", minutes=0, steps=steps), ramp, ready

    moves = [ex for _ in range(3) if (ex := p.take(p.tagged("burst")))]
    if not moves:
        raise PlanError("no floor moves left for the bursts: unban one, or pick another style")
    march = next((e for e in p.tagged("primer/feet") if e.id == "march_in_place"), None)

    def easy(s: int, cue: str) -> Step:
        return Step(type="run", exercise_id=march.id if march else None, name="March in place", mode="bodyweight",
                    zone="walk", seconds=s, cue=cue)

    order = [moves[i % len(moves)] for i in range(3)]
    plural = [f"{ex.name.lower().replace('powerblock', 'dumbbell')}s" for ex in order]
    steps = [easy(BURST_LEAD, f"Get set for {plural[0]}")]
    for i, ex in enumerate(order):
        steps.append(Step(type="run", exercise_id=ex.id, name=ex.name, mode="bodyweight", zone="sprint", seconds=BURST,
                          cue=f"{ex.cues[0]}. {effort}" if ex.cues else effort))
        steps.append(easy(BURST_EASY, f"Keep moving. Next: {plural[i + 1]}") if i < 2
                     else easy(BURST_TAIL, "Easy now: bring the heart rate down"))
    ramp, ready = _ramp(order[0], None, p.lib)
    ramp.cue = "Slow and easy, to find the movement"
    return Part(kind="bursts", minutes=0, steps=steps), ramp, ready


def _quick(p: Picker, opts: ShortOptions, style: str, person: Person, history: History, on: date,
           warnings: list[str]) -> list[Part]:
    legs = legs_ready(history, on) and not class_tomorrow(history, on)
    if style == "bursts":
        if class_tomorrow(history, on):
            warnings.append(f"{person.class_name('alpha_fit')} is tomorrow: a hard one today may leave you flat.")
        if not sprint_allowed(history, on):
            warnings.append("You've sprinted in the last 7 days; the planner would pick something else today.")
        main, ramp, ready = _bursts(p, opts, person, bursts_place(opts, history, p.lib))
    else:
        if not legs:
            warnings.append("Upper body and core today: your legs need the rest.")
        main, ramp, ready = (_strength if style == "strength" else _circuit)(p, p.lib, history, legs)
    warmup = _warmup(p, ramp, ready)
    walk = pace.cardio(person.zones, opts.cardio, "walk", COOL_WALK, "Cool-down walk",
                       "Easy walk to bring the heart rate down" if opts.cardio == "treadmill" else None)
    if opts.cardio == "bodyweight" and "march_in_place" not in p.lib.banned | opts.skip:
        walk.exercise_id = "march_in_place"
    end = p.take(p.tagged("finish"))
    if end:
        cooldown = [walk, _ready(end, COOL_READY), _move(end, COOL_STRETCH)]
    else:  # every one banned: walk the rest
        cooldown = [pace.cardio(person.zones, opts.cardio, "walk", COOL_WALK + COOL_READY + COOL_STRETCH,
                                "Cool-down walk")]
    return [warmup, main, Part(kind="cooldown", minutes=0, steps=cooldown)]


# --------------------------------------------------------------------------- Stretch 5


def worked_today(history: History, lib: Library, on: date) -> Counter:
    """The regions trained on a day, by how many moves worked them."""
    regions: Counter = Counter()
    for d in history.days:
        if d.day != on or d.focus == STRETCH:
            continue
        if d.kind == "alpha_fit":
            regions.update(COOLDOWN_REGIONS)
        if d.kind == "peloton" or d.zones - {"walk"}:
            regions.update(CARDIO_REGIONS)
        for i, part in d.moves.items():
            if part != "stretch" and (ex := lib.get(i)):
                regions.update(SLOT_REGIONS.get(ex.slot, ()))
    return regions


def _cooldown_regions(p: Picker, on: date) -> list[str]:
    """The four muscles worked most today. With fewer, the ones stretched longest ago fill up."""
    worked = worked_today(p.history, p.lib, on)

    def stretched(region: str) -> int:
        return max((p.last.get(e.id, -1) for e in p.tagged(f"cooldown/{region}")), default=-1)

    ranked = sorted(COOLDOWN_REGIONS, key=lambda r: (-worked[r], stretched(r), COOLDOWN_REGIONS.index(r)))
    return sorted(ranked[:4], key=COOLDOWN_REGIONS.index)


def _stretch(p: Picker, style: str, on: date) -> list[Part]:
    regions = {"primer": PRIMER_REGIONS, "reset": RESET_REGIONS}.get(style) or _cooldown_regions(p, on)
    steps: list[Step] = []
    for region in regions:
        ex = p.take(p.tagged(f"{style}/{region}"))
        ex = ex or p.take([e for r in dict.fromkeys((*regions, *COOLDOWN_REGIONS)) for e in p.tagged(f"{style}/{r}")])
        if not ex:
            raise PlanError("not enough stretches left: unban or stop skipping a few")
        steps.append(_ready(ex, READY))
        if style == "cooldown" and not ex.unilateral:
            steps += [_move(ex, HOLD), Step(type="rest", exercise_id=ex.id, name="Ease off", seconds=HOLD_SWITCH,
                                            cue="Come out of it, then once more"), _move(ex, HOLD)]
        elif style == "cooldown":
            steps += _sides(ex, HOLD, HOLD_SWITCH)
        elif ex.unilateral:
            steps += _sides(ex, SIDE, SIDE_SWITCH)
        else:
            steps.append(_move(ex, MOVE))
    return [Part(kind="stretch", minutes=0, steps=steps)]


WHY_STRETCH = {
    "primer": "A primer: moving stretches, to get you ready for the workout you've built",
    "cooldown": "A cool-down: held stretches for what you trained today",
    "reset": "A reset: standing or in a chair, for a break from sitting",
}


# --------------------------------------------------------------------------- build


def build_short(opts: ShortOptions, lib: Library, history: History, person: Person, on: date,
                seed: int | None = None) -> BuildResult:
    if opts.kind not in STYLES:
        raise PlanError(f"kind must be one of {', '.join(STYLES)}")
    if opts.style is not None and opts.style not in STYLES[opts.kind]:
        raise PlanError(f"style must be one of {', '.join(STYLES[opts.kind])}")
    history = replace(history, days=tuple(d for d in history.days if d.kind != "own" or d.day <= on))
    if opts.kind == QUICK:
        default, why = _quick_style(person, history, on)
    else:
        default, why = opts.context, WHY_STRETCH[opts.context]
    style = opts.style or default
    if seed is None:
        key = "|".join([on.isoformat(), opts.kind, style, opts.bursts_on or "", opts.cardio, ",".join(sorted(opts.skip))])
        seed = int(hashlib.sha256(key.encode()).hexdigest()[:12], 16)
    picker = Picker(lib, opts.skip, history, random.Random(seed))
    warnings: list[str] = []
    if opts.kind == QUICK:
        parts = _quick(picker, opts, style, person, history, on, warnings)
    else:
        parts = _stretch(picker, style, on)
    if lib.away:
        name_for_the_gym(parts)
    plan = Plan(focus=opts.kind, minutes=MINUTES[opts.kind], parts=parts, exact=True, style=style,
                why=why if style == default else None)
    for part in parts:
        part.minutes = round(sum(s.seconds or 0 for s in part.steps) / 60)
    if seconds(plan) != plan.minutes * 60:
        raise AssertionError(f"{opts.kind} {style} is {seconds(plan)} s")  # a mistake in the numbers above
    return BuildResult(plan=plan, seed=seed, warnings=warnings)
