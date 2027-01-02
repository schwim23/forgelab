"""The five-part session builder.

warm-up -> strength block -> hybrid circuit -> finisher -> cool-down, sized by the
minutes table of the person's goals (person.py). Parts with no time (the strength block at 30 minutes,
the finisher when runs are off) are left out of the plan.

Time is estimated from the steps themselves (`estimate_plan`), then fitted to the target:
when too long, cut in this order: finisher, then circuit rounds, then strength sets, and
only then shrink warm-up and cool-down (never below 3 minutes, never dropped). When too
short, add a circuit round, then rest between rounds, then an easy cool-down walk.

Same options, history, date and seed always give the same plan.
"""

from __future__ import annotations

import hashlib
import random
from dataclasses import dataclass, field
from datetime import date

from . import edges, pace, slots, variety
from .edges import MIN_EDGE_S, SECONDS_PER_REP, STRETCH_HOLD_S, stretch_seconds
from .person import Person
from .progression import next_target
from .recovery import LEG_HEAVY_FOCI, class_tomorrow, legs_ready, sprint_allowed
from .types import (
    CARDIO_MODES, FOCI, Exercise, History, Library, PaceZones, Part, Plan, PlanOptions, Step,
    SwapOption,
)

MINUTES = (20, 30, 45, 60)
PART_ORDER = ("warmup", "strength", "circuit", "run", "finisher", "cooldown")
INTENSITIES = ("easier", "standard", "harder")
RUN_DISTANCES = (0.25, 0.5)

# Strength block main lifts by focus; 45 minutes uses the first two, 60 uses all three. One that was a main lift in the
# last two sessions gives its place to another (variety.take_turns).
STRENGTH_SLOTS = {
    "upper": ["horizontal_push", "vertical_pull", "row"],
    "lower": ["squat", "hinge", "single_leg"],
    "full": ["horizontal_push", "squat", "row"],
    "core": [],
}
STRENGTH_LIFTS = {20: 0, 30: 0, 45: 2, 60: 3}
# Circuit slots when there is a strength block (45 and 60 minutes).
CIRCUIT_SLOTS = {
    "upper": ["vertical_push", "accessory", "core"],
    "lower": ["single_leg", "glute", "core"],
    "full": ["carry", "vertical_push", "core"],
    "core": ["core", "core", "core", "carry"],
}
# At 30 minutes the circuit carries the day's main patterns instead.
SHORT_CIRCUIT_SLOTS = {
    "upper": ["horizontal_push", "vertical_pull", "core"],
    "lower": ["squat", "hinge", "core"],
    "full": ["squat", "horizontal_push", "core"],
    "core": ["core", "core", "core", "carry"],
}
# Patterns every session of a focus must reach: a slot not already in the strength block or
# circuit is added to the circuit just before core, so Upper and Full body always row.
MUST_COVER = {"upper": ["row"], "full": ["row"]}
CIRCUIT_ZONE = {"upper": "moderate", "lower": "moderate", "full": "moderate", "core": "easy"}
LOWER_BODY_SLOTS = frozenset({"squat", "hinge", "single_leg", "glute"})

# Time model, in seconds.
TOLERANCE_S = 60
MAX_CIRCUIT_ROUNDS = 8
MAX_FINISHER_ROUNDS = 4
CIRCUIT_TRANSITION_S = 15   # walking to the next move in a circuit
RUN_TRANSITION_S = 30       # getting on and off the treadmill inside a circuit
STRENGTH_SETUP_S = 45       # loading and setting up each main lift
CARRY_SET_S = 45


@dataclass
class BuildResult:
    plan: Plan
    seed: int
    warnings: list[str] = field(default_factory=list)
    couldnt: list[str] = field(default_factory=list)  # what was asked for and isn't in it, and why (structure.py)


class PlanError(ValueError):
    pass


# --------------------------------------------------------------------------- time model


def work_seconds(step: Step, lib: Library) -> int:
    ex = lib.get(step.exercise_id)
    sides = 2 if ex and ex.unilateral else 1
    if step.type == "lift":
        if ex and ex.measure == "steps":
            return CARRY_SET_S
        return (step.reps_high or 10) * SECONDS_PER_REP * sides
    if step.type == "hold":
        return (step.seconds or STRETCH_HOLD_S) * sides
    return step.seconds or 0


def estimate_step(step: Step, lib: Library, in_circuit: bool = False) -> int:
    if step.type in ("lift", "hold"):
        return (step.sets or 1) * (work_seconds(step, lib) + CIRCUIT_TRANSITION_S)
    if step.type == "stretch":
        return stretch_seconds(step, lib)
    if step.type == "run":
        return (step.seconds or 0) + (RUN_TRANSITION_S if in_circuit else 0)
    return step.seconds or 0  # rest


def strength_groups(part: Part) -> list[tuple[Step, Step | None, Step | None]]:
    """Strength steps come in groups: main lift, optional paired core move, rest.

    The group is done `sets` times: main set, paired set during the rest, rest.
    """
    groups = []
    steps = part.steps
    i = 0
    while i < len(steps):
        main = steps[i]
        i += 1
        pair = rest = None
        if i < len(steps) and steps[i].type != "rest":
            pair = steps[i]
            i += 1
        if i < len(steps) and steps[i].type == "rest":
            rest = steps[i]
            i += 1
        groups.append((main, pair, rest))
    return groups


def estimate_part(part: Part, lib: Library) -> int:
    if part.kind == "strength":
        total = 0
        for main, _pair, rest in strength_groups(part):
            rest_s = rest.seconds if rest and rest.seconds else 0
            total += (main.sets or 1) * (work_seconds(main, lib) + rest_s) + STRENGTH_SETUP_S
        return total
    per_round = sum(estimate_step(s, lib, part.kind == "circuit") for s in part.steps)
    return part.rounds * per_round


def estimate_plan(plan: Plan, lib: Library) -> int:
    return sum(estimate_part(p, lib) for p in plan.parts)


# --------------------------------------------------------------------------- helpers


def default_seed(opts: PlanOptions, on: date) -> int:
    key = "|".join([
        on.isoformat(), opts.focus, str(opts.minutes), str(opts.run),
        str(opts.run_distance_mi), opts.intensity, ",".join(sorted(opts.skip)),
    ] + ([opts.cardio] if opts.cardio != "treadmill" else []) + ([repr(opts.structure)] if opts.structure else []))
    return int(hashlib.sha256(key.encode()).hexdigest()[:12], 16)


def _hold_seconds(ex: Exercise) -> int:
    mid = (ex.rep_low + ex.rep_high) / 2
    return int(round(mid / 5) * 5)


def move_step(ex: Exercise, rng: random.Random, sets: int = 1, cue_prefix: str = "") -> Step:
    cue = rng.choice(ex.cues) if ex.cues else None
    if cue and cue_prefix:
        cue = f"{cue_prefix}{cue[0].lower()}{cue[1:]}"
    if ex.measure == "seconds":
        return Step(type="hold", exercise_id=ex.id, name=ex.name, cue=cue, sets=sets,
                    seconds=_hold_seconds(ex))
    return Step(type="lift", exercise_id=ex.id, name=ex.name, cue=cue, sets=sets,
                reps_low=ex.rep_low, reps_high=ex.rep_high)


def _rest_step(seconds: int, cue: str | None = None) -> Step:
    return Step(type="rest", name="Rest", seconds=int(seconds), cue=cue)


def _round5(x: float) -> int:
    return int(x // 5 * 5)


def _get(parts: list[Part], kind: str) -> Part | None:
    return next((p for p in parts if p.kind == kind), None)


def validate(opts: PlanOptions) -> None:
    if opts.focus not in FOCI:
        raise PlanError(f"focus must be one of {', '.join(FOCI)}")
    if opts.minutes not in MINUTES:
        raise PlanError("minutes must be 20, 30, 45 or 60")
    if opts.cardio not in CARDIO_MODES:
        raise PlanError(f"cardio must be one of {', '.join(CARDIO_MODES)}")
    if opts.intensity not in INTENSITIES:
        raise PlanError(f"intensity must be one of {', '.join(INTENSITIES)}")
    if opts.run_distance_mi is not None and opts.run_distance_mi not in RUN_DISTANCES:
        raise PlanError("run_distance_mi must be 0.25 or 0.5")


# --------------------------------------------------------------------------- parts


def _strength(mains: list[Exercise], pairs: list[Exercise | None], budget_s: int,
              intensity: str, person: Person, lib: Library, rng: random.Random) -> Part:
    max_sets = 3 if intensity == "easier" else 4
    lower = any(m.slot in LOWER_BODY_SLOTS for m in mains)
    rests = person.style.rests[0 if lower else 1]
    configs = [(4, 0), (3, 0), (4, 1), (3, 1), (4, 2), (3, 2), (2, 0), (2, 1), (2, 2)]
    configs = [c for c in configs if c[0] <= max_sets]

    cues_main = [rng.choice(m.cues) if m.cues else None for m in mains]
    cues_pair = [rng.choice(p.cues) if p and p.cues else None for p in pairs]

    part = None
    for sets, ri in configs:
        steps: list[Step] = []
        for m, p, cm, cp in zip(mains, pairs, cues_main, cues_pair):
            main = move_step(m, rng, sets)
            main.cue = cm
            steps.append(main)
            if p:
                pair = move_step(p, rng, sets)
                pair.cue = f"During rest: {cp[0].lower()}{cp[1:]}" if cp else "During rest"
                steps.append(pair)
            steps.append(_rest_step(rests[ri], f"Rest. {p.name} now" if p else "Rest"))
        part = Part(kind="strength", minutes=0, steps=steps)
        if estimate_part(part, lib) <= budget_s:
            break
    assert part is not None
    return part


def _rest_cap(opts: PlanOptions, person: Person) -> int:
    return min(60, person.style.circuit_rest) if opts.intensity == "harder" else person.style.circuit_rest


def _circuit(moves: list[Exercise], opts: PlanOptions, budget_s: int, lib: Library,
             zones: PaceZones, person: Person, rng: random.Random) -> Part:
    steps = [move_step(ex, rng) for ex in moves]
    if opts.run:
        dist = opts.run_distance_mi or person.style.run_mi[opts.focus]
        steps.append(pace.cardio_distance(zones, opts.cardio, CIRCUIT_ZONE[opts.focus], dist))
    part = Part(kind="circuit", minutes=0, rounds=1, steps=steps)
    round_s = max(1, estimate_part(part, lib))
    rounds = max(1, min(5, budget_s // round_s))
    rest_cap = _rest_cap(opts, person)
    rest = min(rest_cap, _round5((budget_s - rounds * round_s) / rounds))
    if rest >= 15:
        steps.append(_rest_step(rest, "Rest, then the next round"))
    part.rounds = rounds
    return part


def _finisher(opts: PlanOptions, budget_s: int, zones: PaceZones, person: Person, history: History,
              on: date) -> Part | None:
    if budget_s <= 0 or not opts.run:
        return None
    if opts.focus in person.style.steady and budget_s >= 240:
        zone = "moderate" if opts.intensity == "harder" else "easy"
        run = pace.cardio(zones, opts.cardio, zone, budget_s, "Steady run")
        return Part(kind="finisher", minutes=0, steps=[run])
    if (class_tomorrow(history, on) or opts.intensity == "easier"
            or opts.focus == "lower" or budget_s < 240):
        walk = (pace.incline_walk(zones, budget_s, person.incline_pct) if opts.cardio == "treadmill"
                else pace.cardio(zones, opts.cardio, "walk", budget_s, "Incline walk"))
        return Part(kind="finisher", minutes=0, steps=[walk])
    if opts.intensity == "harder" and opts.focus in ("full", "core") and sprint_allowed(history, on):
        steps = [pace.cardio(zones, opts.cardio, "sprint", 20, "Sprint"),
                 pace.cardio(zones, opts.cardio, "walk", 70, "Walk")]
        return Part(kind="finisher", minutes=0, rounds=max(1, budget_s // 90), steps=steps)
    steps = [pace.cardio(zones, opts.cardio, "hard", 60, "Hard"),
             pace.cardio(zones, opts.cardio, "walk", 60, "Walk")]
    return Part(kind="finisher", minutes=0, rounds=max(1, budget_s // 120), steps=steps)


# --------------------------------------------------------------------------- fitting


def _shrink_edge(part: Part, lib: Library, floor: int = MIN_EDGE_S) -> bool:
    est = estimate_part(part, lib)
    if est <= floor:
        return False
    drop = edges.droppable(part, lib)
    if drop and est - sum(estimate_step(s, lib) for s in drop) >= floor:
        part.steps = [s for s in part.steps if s not in drop]
        return True
    runs = sorted((s for s in part.steps if s.type == "run"), key=lambda s: -(s.seconds or 0))
    for run in runs:
        cut = min(15, est - floor, (run.seconds or 0) - 30)
        if cut > 0:
            pace.set_seconds(run, (run.seconds or 0) - cut)
            return True
    return False


def cut_once(parts: list[Part], lib: Library, edge_floor: int = MIN_EDGE_S) -> bool:
    """Apply the next cut in order: finisher, circuit rounds, strength sets, then edges, down to `edge_floor`."""
    fin = _get(parts, "finisher")
    if fin:
        if len(fin.steps) == 1 and (fin.steps[0].seconds or 0) > 60:
            pace.set_seconds(fin.steps[0], fin.steps[0].seconds - 60)
        elif fin.rounds > 1:
            fin.rounds -= 1
        else:
            parts.remove(fin)
        return True
    cir = _get(parts, "circuit")
    if cir:
        rest = next((s for s in cir.steps if s.type == "rest"), None)
        if rest:
            rest.seconds = (rest.seconds or 0) - 15
            if rest.seconds < 15:
                cir.steps.remove(rest)
            return True
        if cir.rounds > 1:
            cir.rounds -= 1
            return True
    st = _get(parts, "strength")
    if st:
        groups = strength_groups(st)
        for floor in (2, 1):
            candidates = [g for g in groups if (g[0].sets or 1) > floor]
            if candidates:
                most = max(g[0].sets for g in candidates)
                main, pair, _ = [g for g in candidates if g[0].sets == most][-1]
                main.sets -= 1
                if pair:
                    pair.sets = main.sets
                return True
    for kind in ("warmup", "cooldown"):
        p = _get(parts, kind)
        if p and _shrink_edge(p, lib, edge_floor):
            return True
    return False


def _grow_once(parts: list[Part], lib: Library, target_s: int, rest_cap: int,
               max_sets: int, max_rounds: int = MAX_CIRCUIT_ROUNDS) -> bool:
    """Add time in this order: a circuit round, a strength set, a finisher interval, circuit
    rest, and last an easy cool-down walk. Never past target + tolerance."""
    total = sum(estimate_part(p, lib) for p in parts)
    room = target_s + TOLERANCE_S - total
    need = target_s - total
    cir = _get(parts, "circuit")
    if cir and cir.rounds < max_rounds and estimate_part(cir, lib) // cir.rounds <= room:
        cir.rounds += 1
        return True
    st = _get(parts, "strength")
    if st:
        for main, pair, rest in sorted(strength_groups(st), key=lambda g: g[0].sets or 1):
            add = work_seconds(main, lib) + (rest.seconds if rest and rest.seconds else 0)
            if (main.sets or 1) < max_sets and add <= room:
                main.sets = (main.sets or 1) + 1
                if pair:
                    pair.sets = main.sets
                return True
    fin = _get(parts, "finisher")
    if (fin and len(fin.steps) > 1 and fin.rounds < MAX_FINISHER_ROUNDS
            and estimate_part(fin, lib) // fin.rounds <= room):
        fin.rounds += 1
        return True
    if cir and cir.rounds > 1:  # nobody rests after the only round
        rest = next((s for s in cir.steps if s.type == "rest"), None)
        if (rest is None or (rest.seconds or 0) < rest_cap) and cir.rounds * 15 <= room:
            if rest is None:
                cir.steps.append(_rest_step(15, "Rest, then the next round"))
            else:
                rest.seconds = (rest.seconds or 0) + 15
            return True
    cd = _get(parts, "cooldown")
    walk = next((s for s in cd.steps if s.type == "run"), None) if cd else None
    add = int(min(need, room))
    if walk and add > 0:
        pace.set_seconds(walk, (walk.seconds or 0) + add)
        return True
    return False


def fit(parts: list[Part], target_s: int, lib: Library, rest_cap: int = 120,
        max_sets: int = 4, max_rounds: int = MAX_CIRCUIT_ROUNDS, edge_floor: int = MIN_EDGE_S) -> None:
    while sum(estimate_part(p, lib) for p in parts) > target_s + TOLERANCE_S:
        if not cut_once(parts, lib, edge_floor):
            break
    while sum(estimate_part(p, lib) for p in parts) < target_s - TOLERANCE_S:
        if not _grow_once(parts, lib, target_s, rest_cap, max_sets, max_rounds):
            break


def _finalize(plan: Plan, lib: Library) -> None:
    for p in plan.parts:
        p.minutes = round(estimate_part(p, lib) / 60)
    plan.minutes = round(estimate_plan(plan, lib) / 60)


def shorten(plan: Plan, lib: Library, minutes: int) -> Plan:
    """Cut an existing plan down to `minutes` using the cut order ("Make today shorter")."""
    out = plan.model_copy(deep=True)
    while estimate_plan(out, lib) > minutes * 60 + TOLERANCE_S:
        if not cut_once(out.parts, lib):
            break
    _finalize(out, lib)
    return out


# --------------------------------------------------------------------------- build


def build_plan(opts: PlanOptions, lib: Library, history: History, person: Person,
               on: date, seed: int | None = None) -> BuildResult:
    validate(opts)
    zones = person.zones
    seed = default_seed(opts, on) if seed is None else int(seed)
    if opts.structure:
        from .structure import build_structured  # it builds with this file's pieces
        return build_structured(opts, lib, history, person, on, seed)
    rng = random.Random(seed)
    budget = {k: v * 60 for k, v in person.style.budgets[opts.minutes].items()}
    warnings: list[str] = []

    if opts.focus in LEG_HEAVY_FOCI and not legs_ready(history, on):
        warnings.append("Legs were trained less than 48 hours ago; the planner would not "
                        "pick a leg-heavy day today.")
    if class_tomorrow(history, on) and opts.run:
        warnings.append(f"{person.class_name('alpha_fit')} is tomorrow, so no intervals today.")

    in_plan: set[str] = set()

    # 1. strength block main lifts, not the last two sessions' moves or, where there's another, their slots
    mains: list[Exercise] = []
    usual = STRENGTH_SLOTS[opts.focus][:STRENGTH_LIFTS[opts.minutes]]
    if budget["strength"]:
        for slot in variety.take_turns(opts.focus, usual, lib, history, on, opts.skip):
            ex = slots.pick_strength(slot, lib, history, on, rng, in_plan, opts.skip)
            if ex:
                mains.append(ex)
                in_plan.add(ex.id)

    # 2. circuit moves (fresh within 7 days, two stations plus the treadmill)
    if mains:
        circuit_slots = variety.around(CIRCUIT_SLOTS[opts.focus], usual, [m.slot for m in mains])
    else:
        circuit_slots = short_circuit(opts.focus, lib, history, on, opts.skip)
    covered = {m.slot for m in mains} | set(circuit_slots)
    for slot in MUST_COVER.get(opts.focus, []):
        if slot not in covered:
            at = circuit_slots.index("core") if "core" in circuit_slots else len(circuit_slots)
            circuit_slots.insert(at, slot)
    patterns = {m.pattern for m in mains}
    circuit_moves: list[Exercise] = []
    stations: list[str] = []
    for n, slot in enumerate(circuit_slots, 1):
        ex = slots.pick_circuit(slot, lib, history, on, rng, in_plan, opts.skip, stations, patterns, circuit_slots[n:])
        if ex:
            circuit_moves.append(ex)
            in_plan.add(ex.id)
            stations.append(ex.station)
            patterns.add(ex.pattern)

    # 3. core moves paired with each main lift, done during the rest
    pairs: list[Exercise | None] = []
    for _ in mains:
        ex = slots.pick_pair(lib, history, on, rng, in_plan, opts.skip, patterns)
        pairs.append(ex)
        if ex:
            in_plan.add(ex.id)
            patterns.add(ex.pattern)

    doing = [*mains, *circuit_moves]
    parts: list[Part] = [edges.warmup(opts.focus, budget["warmup"], lib, person, history, on, rng, opts.skip,
                                      opts.cardio, opts.run, doing)]
    if mains:
        parts.append(_strength(mains, pairs, budget["strength"], opts.intensity, person, lib, rng))
    if circuit_moves or opts.run:
        parts.append(_circuit(circuit_moves, opts, budget["circuit"], lib, zones, person, rng))
    fin = _finisher(opts, budget["finisher"], zones, person, history, on)
    if fin:
        parts.append(fin)
    cooldown, spare = edges.cooldown(opts.focus, budget["cooldown"], lib, person, history, on, rng, opts.skip,
                                     opts.cardio, opts.run, [*doing, *(p for p in pairs if p)])
    parts.append(cooldown)

    fit(parts, opts.minutes * 60, lib, rest_cap=_rest_cap(opts, person),
        max_sets=3 if opts.intensity == "easier" else 4)
    edges.fill(cooldown, spare, lib)
    return BuildResult(plan=dress(opts, parts, lib, history, on, rng, in_plan), seed=seed, warnings=warnings)


def short_circuit(focus: str, lib: Library, history: History, on: date, skip: frozenset[str],
                  have: frozenset[str] = frozenset()) -> list[str]:
    """SHORT_CIRCUIT_SLOTS, where the circuit has the main patterns, so those take turns."""
    usual = SHORT_CIRCUIT_SLOTS[focus]
    main = [s for s in usual if s in variety.REGION]
    return variety.take_turns(focus, main, lib, history, on, skip, have) + [s for s in usual if s not in main]


def dress(opts: PlanOptions, parts: list[Part], lib: Library, history: History, on: date, rng: random.Random,
          in_plan: set[str]) -> Plan:
    """The finished plan: weights, swaps, the gym's own names, and minutes."""
    # weights from double progression, and swap options for every move
    for part in parts:
        if part.kind not in ("strength", "circuit"):
            continue
        circuit_ids = [s.exercise_id for s in part.steps if s.exercise_id] if part.kind == "circuit" else []
        for step in part.steps:
            ex = lib.get(step.exercise_id)
            if not ex:
                continue
            if step.type == "lift":
                target = next_target(ex, history.sets.get(ex.id, ()), lib.powerblock)
                step.weight_lb = target.weight_lb
                step.reps_low, step.reps_high = target.reps_low, target.reps_high
            others = None
            if part.kind == "circuit":
                others = [lib.get(i).station for i in circuit_ids if i != ex.id and lib.get(i)]
            options = slots.swap_candidates(ex, lib, history, on, rng, in_plan, opts.skip, others)
            step.swap_options = [SwapOption(exercise_id=o.id, name=o.name) for o in options]

    if lib.away:
        name_for_the_gym(parts)

    plan = Plan(focus=opts.focus, minutes=0, parts=parts)
    _finalize(plan, lib)
    return plan


def name_for_the_gym(parts: list[Part]) -> None:
    """Away from home the PowerBlock moves are plain dumbbell moves, and the FT2 is the cable machine."""
    for part in parts:
        for step in part.steps:
            step.name = step.name.replace("PowerBlock", "Dumbbell").replace("the FT2", "the cable machine")
            for o in step.swap_options:
                o.name = o.name.replace("PowerBlock", "Dumbbell")


def plan_moves(plan: Plan) -> dict[str, str]:
    """exercise id -> part it was planned in ("strength", "strength_pair", "circuit"), and "warmup" or "stretch" for
    what's in the warm-up and cool-down, which is how those rotate. A short session's are "quick" (so they don't count as
    main lifts) and "stretch"."""
    moves: dict[str, str] = {}
    if plan.exact:
        for part in plan.parts:
            label = "quick" if part.kind in ("strength", "circuit", "bursts") else "stretch"
            for s in part.steps:
                if s.exercise_id and s.type != "rest" and moves.get(s.exercise_id) != "quick":
                    moves[s.exercise_id] = label
        return moves
    for part in plan.parts:
        if part.kind == "strength":
            for main, pair, _ in strength_groups(part):
                if main.exercise_id:
                    moves[main.exercise_id] = "strength"
                if pair and pair.exercise_id:
                    moves[pair.exercise_id] = "strength_pair"
        elif part.kind == "circuit":
            for s in part.steps:
                if s.exercise_id:
                    moves[s.exercise_id] = "circuit"
    for part in plan.parts:
        if part.kind in ("warmup", "cooldown"):
            for s in part.steps:
                if s.exercise_id:  # the ramp set's lift is there already
                    moves.setdefault(s.exercise_id, "warmup" if part.kind == "warmup" else "stretch")
    return moves


def find_step(plan: Plan, item_id: str) -> tuple[Part, Step]:
    """Item ids are "<part index>.<step index>", counted from 0 in the plan JSON."""
    try:
        pi, si = (int(x) for x in item_id.split("."))
        part = plan.parts[pi]
        return part, part.steps[si]
    except (ValueError, IndexError) as exc:
        raise PlanError(f"no item {item_id!r} in this plan") from exc


def swap_options_for(plan: Plan, item_id: str, lib: Library, history: History, on: date,
                     seed: int, skip: frozenset[str] = frozenset()) -> list[Exercise]:
    if plan.exact:
        raise PlanError("a short session's swaps are in its plan")
    part, step = find_step(plan, item_id)
    ex = lib.get(step.exercise_id)
    if not ex or step.type not in ("lift", "hold"):
        raise PlanError("only lift and hold items can be swapped")
    in_plan = {s.exercise_id for p in plan.parts for s in p.steps
               if s.exercise_id and p.kind in ("strength", "circuit")}
    others = None
    if part.kind == "circuit":
        others = [lib.get(s.exercise_id).station for s in part.steps
                  if s.exercise_id and s.exercise_id != ex.id and lib.get(s.exercise_id)]
    rng = random.Random(f"{seed}:{item_id}")
    return slots.swap_candidates(ex, lib, history, on, rng, in_plan, skip, others)
