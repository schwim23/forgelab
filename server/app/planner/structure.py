"""A session with the structure someone asked for: which run and how far, which blocks to have or leave out, which lifts,
how long (docs/DESIGN.md, "A structure you ask for").

What was asked goes first, and everything left open follows the usual rules. After the build, `unmet` compares the plan
with what was asked: whatever isn't in it is said, with the reason. `describe` says what a plan is from the plan alone.
"""

from __future__ import annotations

import random
import re
from dataclasses import replace
from datetime import date

from . import builder as b
from . import edges, limits, pace, slots, variety
from .person import Person
from .progression import next_target
from .recovery import LEG_HEAVY_FOCI, class_tomorrow, legs_ready
from .types import Exercise, History, Library, Part, Plan, PlanOptions, Step, Structure

MIN_MINUTES, MAX_MINUTES = 5, 120
# Under 20 minutes the warm-up and cool-down are shorter (seconds of each, by length), and under 6 there are none: the
# time goes to the work. 20 and over, the person's budgets for the nearest usual length.
SHORT_S, NO_EDGES_S = 1200, 360
SHORT_EDGES = ((600, (90, 60)), (900, (120, 90)), (SHORT_S, (150, 120)))  # under this many seconds, (warm-up, cool-down)
MIN_MILES, MAX_MILES = 0.25, 15
# After the focus's own lifts (builder.STRENGTH_SLOTS), when there's time for more.
MORE_SLOTS = {"upper": ["vertical_push", "horizontal_push"], "lower": ["glute", "hinge"],
              "full": ["hinge", "vertical_pull"], "core": []}
LIFTS_FOR = ((480, 1), (960, 2), (1500, 3), (2100, 4))  # under this many seconds, this many lifts; else 5
MIN_LIFT_S = 225      # two sets of a lift with short rests
MIN_CIRCUIT_S = 300
LONGEST_WALK_S = 240  # a cool-down walk isn't there to fill the time
WORDS = {"dumbbell": "powerblock", "db": "powerblock", "rdl": "romanian deadlift",
         "ohp": "overhead press", "pullup": "pull up", "pushup": "push up", "chinup": "chin up",
         "suspension": "trx", "strap": "trx"}


# --------------------------------------------------------------------------- the lifts they named


def _words(text: str) -> set[str]:
    words = re.sub(r"[^a-z0-9/]+", " ", text.lower()).split()
    words = [w[:-1] if len(w) > 2 and w.endswith("s") and not w.endswith("ss") else w for w in words]  # RDLs
    return set(" ".join(WORDS.get(w, w) for w in words).split())


def find_move(asked: str, lib: Library, focus: str) -> tuple[Exercise | None, str]:
    """The move they mean, by id or name ("bench press", "RDL"), or why not."""
    want = _words(asked)
    moves = [e for e in lib.exercises.values() if e.slot not in ("warmup", "stretch", "burst")]
    found = [e for e in moves if asked.strip().lower() in (e.id, e.name.lower())] or [
        e for e in moves if want and want <= _words(e.name)]
    if not found or not any(e.active for e in found):
        return None, "it isn't one of the app's moves"
    found = [e for e in found if e.active]
    here = [e for e in found if lib.usable(e)]
    if not here:
        return None, "it needs equipment that isn't there"
    allowed = [e for e in here if e.id not in lib.banned]
    if not allowed:
        return None, "it's banned or resting in their settings"
    usual = b.STRENGTH_SLOTS[focus]
    return min(allowed, key=lambda e: (e.id not in lib.prefer, e.id not in lib.favorites, e.slot not in usual,
                                       not e.compound, "trx" in e.kit and "trx" not in want, len(_words(e.name)), e.id)), ""


def _is_main(e: Exercise) -> bool:
    return e.measure == "reps" and e.slot not in ("core", "carry")


# --------------------------------------------------------------------------- build


def build_structured(opts: PlanOptions, lib: Library, history: History, person: Person, on: date,
                     seed: int) -> b.BuildResult:
    s, rng = opts.structure, random.Random(seed)
    lim = s.limits or limits.Limits()
    lib = limits.restrict(lib, lim)
    easy_does_it = replace(person, zones=pace.at_speeds(  # the warm-up's jog
        pace.no_faster(person.zones, s.run_mph) if s.run_mph else person.zones, None, s.walk_mph))
    person = replace(person, zones=pace.at_speeds(person.zones, s.run_mph, s.walk_mph))
    zones = person.zones
    if not MIN_MINUTES <= s.minutes <= MAX_MINUTES:
        raise b.PlanError(f"a session is {MIN_MINUTES} to {MAX_MINUTES} minutes")
    if s.run_mi is not None and not MIN_MILES <= s.run_mi <= MAX_MILES:
        raise b.PlanError(f"a run is {MIN_MILES:g} to {MAX_MILES} miles")
    target = s.minutes * 60
    base = {k: v * 60 for k, v in person.style.budgets[opts.minutes].items()}
    place, no_bike = limits.cardio_place(lim, opts.cardio, lib.kit, s.run not in (None, "none") or bool(s.run_mi))
    ride = place == "bike" and (lim.cardio == "bike" or lim.seated)
    on_foot = limits.on_foot(lim, place)
    opts = replace(opts, cardio=place, run=opts.run and place != "none")
    treadmill = place == "treadmill"
    why: dict[str, str] = {}  # what couldn't be done -> the reason
    no_room = f"there's no room for it in {s.minutes} minutes"
    warnings: list[str] = []

    # the lifts they named
    lifts: list[tuple[str, Exercise]] = []
    for asked in s.lifts:
        ex, reason = find_move(asked, lib, opts.focus)
        if ex is None or ex.id in opts.skip:
            if limits.find_moves(asked, lib) and reason.startswith("it's banned") and lim:
                reason = "it goes against their limits, or it's banned or resting in their settings"
            why[f"lift:{asked}"] = reason or "it's on the list to skip"
        elif ex.id not in {e.id for _, e in lifts}:
            lifts.append((asked, ex))
    mains = [e for _, e in lifts if _is_main(e)]
    others = [e for _, e in lifts if not _is_main(e)]  # planks and carries: in the rests or the circuit
    if not legs_ready(history, on) and (opts.focus in LEG_HEAVY_FOCI or any(
            e.slot in b.LOWER_BODY_SLOTS for e in mains)):
        warnings.append("Legs were trained less than 48 hours ago; the planner would not pick a leg-heavy day today.")

    # which run
    kind = s.run or ("steady" if s.run_mi else None)
    running = opts.run and kind != "none"
    if kind == "intervals" and class_tomorrow(history, on):
        why["run"] = f"{person.class_name('alpha_fit')} is tomorrow, so no intervals today; it's a steady run instead"
        kind = "steady"
    if kind not in (None, "none") and (place == "none" or on_foot and kind != "walk" or kind == "walk" and not treadmill):
        why["run"] = why["miles"] = (
            no_bike or ("it's a day without running" if on_foot and kind != "walk" else None)
            or ("their limits leave out cardio there" if place == "none" else "there's no treadmill to walk on, or it's a day "
                "for the bike"))
        kind, running = "none", False
    if on_foot:
        running = False  # no runs between the circuit's moves, and the finisher is a walk
    if kind == "steady" and opts.cardio == "bodyweight":
        why["run"] = why["miles"] = "there's no treadmill or bike there"
        kind, running = "none", False
    zone = "walk" if kind == "walk" else "moderate" if opts.intensity == "harder" else "easy"
    mph = pace.target_speed(zones, zone)

    # which blocks
    named = frozenset(e.slot for e in mains)
    # What they asked for is taken as it is; only what's left open takes turns with the last sessions.
    slots_for_mains = list(s.areas) or variety.take_turns(opts.focus, b.STRENGTH_SLOTS[opts.focus], lib, history, on,
                                                          opts.skip, named)
    # Under 20 minutes a run they asked for isn't crowded out by a strength block nobody asked for.
    strength = s.strength if s.strength is not None else bool(
        mains or s.areas or ((s.circuit is False or s.minutes >= 45) and slots_for_mains
                             and not (target < SHORT_S and kind in ("steady", "intervals", "walk"))))
    if strength and not (mains or slots_for_mains):
        why["strength"], strength = "a core day has no main lifts unless you name some", False
    circuit = s.circuit is not False
    own_run = kind in ("steady", "intervals", "walk")
    # With only running left out, the finisher they'd have had is a walk.
    walks = on_foot and treadmill and s.run != "none" and s.incline is not False
    finisher = s.finisher if s.finisher is not None else bool(not own_run and (running or walks) and base["finisher"])
    walk_s = fin_s = 0
    if s.incline:
        if treadmill:
            walk_s, finisher = max(300, base["finisher"]), bool(s.finisher)  # it is the finisher, unless they want none
        else:
            why["incline"] = "there's no treadmill there"
    if finisher and not walk_s:
        fin_s = max(240 if s.finisher else 120, base["finisher"])

    # the run's time, and what has to fit beside it
    per_round = [pace.cardio(zones, opts.cardio, "hard", 60, "Hard"), pace.cardio(zones, opts.cardio, "walk", 60, "Walk")]
    round_mi = sum(pace.target_speed(zones, z) for z in ("hard", "walk")) / 60
    if kind in ("steady", "walk"):
        run_s = pace.run_seconds(s.run_mi, mph) if s.run_mi else max(600, min(1800, int(target * 0.35) // 60 * 60))
    elif kind == "intervals":
        run_s = 120 * max(1, round(s.run_mi / round_mi) if s.run_mi else max(4, int(target * 0.25) // 120))
    else:
        run_s = 0
    warm, cool = base["warmup"], base["cooldown"]
    if target < SHORT_S:
        warm, cool = (0, 0) if target < NO_EDGES_S else next(e for under, e in SHORT_EDGES if target < under)
    edged = bool(warm)
    edge_floor = edges.MIN_EDGE_S if target >= SHORT_S else edges.SHORT_EDGE_S
    beside = (MIN_LIFT_S * max(1, len(mains)) if strength else 0) + (MIN_CIRCUIT_S if s.circuit else 0) + walk_s + (
        fin_s if s.finisher else 0)
    if run_s > target - warm - cool - beside:
        warm, cool = min(warm, edges.MIN_EDGE_S), min(cool, edges.MIN_EDGE_S + 60)
    room = target - warm - cool - beside
    if run_s > room:
        full = run_s
        if kind in ("steady", "walk") and treadmill and s.run_mi:
            miles = max(0.0, room / 3600 * mph // 0.25 * 0.25)
            run_s = pace.run_seconds(miles, mph)
            needs = -(-(full + warm + cool + beside) // 300) * 5
            fits = f"has room for {_miles(miles)} beside the rest" if miles else "has no room for it beside the rest"
            why["miles"] = (f"at {mph:g} mph that takes {round(full / 60)} minutes, and {s.minutes} minutes {fits}. "
                            f"It would take about {needs} minutes")
        else:
            run_s = max(0, room // 120 * 120)
            why["miles"] = no_room
        if run_s < 120:
            why["run"], run_s, kind, own_run = why["miles"], 0, "none", False
    elif own_run and s.run_mi and not treadmill:
        why["miles"] = (f"there's no treadmill there to run it on, so it's the same time instead: {round(run_s / 60)} minutes"
                        + (" on the bike" if opts.cardio == "bike" else ""))

    left = target - warm - cool - run_s - walk_s - fin_s
    if finisher and s.finisher is None and left < 600:
        left, fin_s = left + fin_s, 0
    # under this, one or the other
    enough = (1200 if own_run else 840) + 240 * max(0, len(mains) - 2) if strength else MIN_CIRCUIT_S
    if circuit and not s.circuit and kind != "circuit" and left < enough and (strength or run_s):
        circuit = False
    circuit_s = 0 if not circuit else left if not strength else max(MIN_CIRCUIT_S, int(left * 0.4))
    dist = (0.5 if s.run_mi >= 1 else 0.25) if s.run_mi and kind == "circuit" else opts.run_distance_mi
    rounds = max(1, round(s.run_mi / dist)) if s.run_mi and kind == "circuit" and treadmill else None
    if rounds and circuit and strength:  # time for all of its runs
        leg_s = pace.run_seconds(dist, pace.target_speed(zones, b.CIRCUIT_ZONE[opts.focus]))
        circuit_s = min(left - MIN_LIFT_S * max(1, len(mains)), rounds * (leg_s + b.RUN_TRANSITION_S + 150))
    strength_s = left - circuit_s if strength else 0

    # the moves: theirs first, then the usual picks for what's still open
    in_plan = {e.id for _, e in lifts}
    if strength:
        want = next((n for under, n in LIFTS_FOR if strength_s < under), 5)
        open_ = [x for x in slots_for_mains if x not in {e.slot for e in mains}] + (
            list(s.areas) * 2 or [x for x in MORE_SLOTS[opts.focus] if not circuit])
        for slot in open_:
            if len(mains) >= want:
                break
            if ex := slots.pick_strength(slot, lib, history, on, rng, in_plan, opts.skip):
                mains.append(ex)
                in_plan.add(ex.id)
    pairs: list[Exercise | None] = []
    patterns = {e.pattern for e in mains}
    named_mains = mains if strength else []
    for _ in named_mains:
        core = next((e for e in others if e.slot == "core"), None)
        if core:
            others.remove(core)
        pairs.append(core or slots.pick_pair(lib, history, on, rng, in_plan, opts.skip, patterns))
        if pairs[-1]:
            in_plan.add(pairs[-1].id)
            patterns.add(pairs[-1].pattern)
    moves: list[Exercise] = []
    named_in_circuit = 0
    if circuit:
        moves = [*others] if strength else [*mains, *others]
        named_in_circuit = len(moves)  # theirs, never dropped to make it fit
        done = {e.slot for e in [*named_mains, *moves]}
        usual = (variety.around(b.CIRCUIT_SLOTS[opts.focus], b.STRENGTH_SLOTS[opts.focus], [e.slot for e in named_mains])
                 if strength else b.short_circuit(opts.focus, lib, history, on, opts.skip, named))
        must = [x for x in b.MUST_COVER.get(opts.focus, []) if x not in usual]
        for n, slot in enumerate(order := [*must, *usual], 1):
            if len(moves) >= max(4, len(others)) or (slot in done and slot != "core"):
                continue
            ex = slots.pick_circuit(slot, lib, history, on, rng, in_plan, opts.skip, [e.station for e in moves], patterns,
                                    [x for x in order[n:] if x not in done or x == "core"])
            if ex:
                moves.append(ex)
                in_plan.add(ex.id)
                patterns.add(ex.pattern)

    # the parts, with the last lift left out until they fit
    # Runs between the circuit's moves take minutes each: under 20 minutes, only if they asked for that.
    legs = running and (kind == "circuit" or (kind is None and target >= SHORT_S))
    if kind == "circuit" and not circuit:
        why["run"] = why["miles"] = "those runs go inside the circuit, and there isn't one"
    max_sets = 4 if opts.intensity == "easier" else 5
    while True:
        parts: list[Part] = []
        doing = [*named_mains, *moves]
        if named_mains:
            parts.append(b._strength(named_mains, pairs[:len(named_mains)], strength_s, opts.intensity, person, lib, rng))
        if moves:
            part = b._circuit(moves, replace(opts, run=legs, run_distance_mi=dist), circuit_s, lib, zones, person, rng)
            if rounds:
                part.rounds = rounds
                part.steps = [x for x in part.steps if x.type != "rest"]
            parts.append(part)
        if run_s:
            if kind in ("steady", "walk"):
                miles = round(run_s * mph / 3600, 2)
                step = (pace.distance_run(zones, zone, miles) if treadmill
                        else pace.cardio(zones, opts.cardio, zone, run_s, "Run"))
                parts.append(Part(kind="run", minutes=0, steps=[step]))
            else:
                parts.append(Part(kind="run", minutes=0, rounds=run_s // 120, steps=per_round))
        if walk_s:
            walk = pace.incline_walk(zones, walk_s, person.incline_pct or 5)
            parts.append(Part(kind="run" if s.finisher is False else "finisher", minutes=0, steps=[walk]))
        elif fin_s and (fin := _finisher(opts, s, own_run or not running, fin_s, person, history, on)):
            parts.append(fin)
        if not parts:
            raise b.PlanError("That leaves out everything but the warm-up and cool-down. Keep the lifting, the circuit or a run."
                              + (" With their limits, no move is left for the rest." if lim else ""))
        if edged:
            warmup = edges.warmup(opts.focus, warm, lib, easy_does_it, history, on, rng, opts.skip, opts.cardio, running,
                                  doing, s.incline is not False, not on_foot and s.run not in ("none", "walk"), ride)
            cooldown, spare = edges.cooldown(opts.focus, cool, lib, person, history, on, rng, opts.skip, opts.cardio,
                                             running, [*doing, *(p for p in pairs if p)], ride)
            parts = [p for p in (warmup, *parts, cooldown) if p.steps]
        b.fit(parts, target, lib, rest_cap=b._rest_cap(opts, person), max_sets=max_sets,
              max_rounds=rounds or b.MAX_CIRCUIT_ROUNDS, edge_floor=edge_floor)
        over = sum(b.estimate_part(p, lib) for p in parts) > target + b.TOLERANCE_S
        one_round = next((p.rounds == 1 for p in parts if p.kind == "circuit"), False)
        if over and len(named_mains) < 2 and one_round and len(moves) > max(2, named_in_circuit):
            moves.pop()  # a circuit too long for the time even once through: the last move picked goes
            continue
        if not over or len(named_mains) < 2:
            break
        gone = named_mains.pop()
        why.update({f"lift:{asked}": no_room for asked, e in lifts if e.id == gone.id})
    if edged:
        edges.fill(cooldown, spare, lib)
        if cooldown.steps and cooldown.steps[0].type == "run" and (cooldown.steps[0].seconds or 0) > LONGEST_WALK_S:
            pace.set_seconds(cooldown.steps[0], LONGEST_WALK_S)

    if lim:
        if not named_mains:
            why.setdefault("strength", "their limits leave no lift for it")
        if not moves:
            why.setdefault("circuit", "their limits leave no moves for it")
    if no_bike:
        why["bike"] = no_bike + (", so there's walking instead" if treadmill else "")
    for step in (x for p in parts for x in p.steps if x.mode == "bike"):  # nobody walks on a bike
        step.name = {"Bike: incline walk": "Bike: easy", "Bike: cool-down walk": "Bike: cool-down"}.get(step.name, step.name)
    plan = b.dress(opts, parts, lib, history, on, rng, in_plan)
    if bad := limits.broken(plan, lib, lim):  # it's all left out above; this is so a slip can't reach anyone
        raise b.PlanError(f"That workout had something their limits leave out ({', '.join(sorted(set(bad)))}), so it wasn't "
                          "built. Try again with a different focus or length.")
    return b.BuildResult(plan=plan, seed=seed, warnings=warnings, couldnt=unmet(s, plan, why, dict(lifts)))


def _finisher(opts: PlanOptions, s: Structure, walking: bool, seconds: int, person: Person, history: History,
              on: date) -> Part | None:
    """The usual finisher; a walk when the session has its run already or wants none."""
    zones, can_walk = person.zones, opts.cardio == "treadmill" and s.incline is not False
    if walking:
        if not can_walk:
            return None
        return Part(kind="finisher", minutes=0, steps=[pace.incline_walk(zones, seconds, person.incline_pct or 5)])
    fin = b._finisher(opts, seconds, zones, person, history, on)
    if fin and s.incline is False and fin.steps[0].name == "Incline walk":
        fin.steps = [pace.cardio(zones, opts.cardio, "easy", seconds, "Easy run")]
    return fin


# --------------------------------------------------------------------------- what's in a plan


def _miles(n: float) -> str:
    return f"{n:g} mile" + ("" if n == 1 else "s")


def main_runs(plan: Plan) -> list[tuple[Part, Step]]:
    """Every run outside the warm-up and cool-down. Walks aren't runs."""
    return [(p, s) for p in plan.parts if p.kind not in ("warmup", "cooldown") for s in p.steps
            if s.type == "run" and s.zone != "walk"]


def run_miles(plan: Plan) -> float:
    """Miles of running outside the warm-up and cool-down, the walks between intervals left out."""
    return round(sum(p.rounds * (s.distance_mi or 0) for p, s in main_runs(plan)), 2)


def _block_miles(plan: Plan) -> float:
    return sum(p.rounds * (s.distance_mi or 0) for p in plan.parts if p.kind not in ("warmup", "cooldown") for s in p.steps
               if s.type == "run" and not s.incline_pct)


def unmet(s: Structure, plan: Plan, why: dict[str, str], lifts: dict[str, Exercise]) -> list[str]:
    """What was asked for and isn't in the plan, read off the plan itself."""
    out: list[str] = []
    kinds = {p.kind for p in plan.parts}
    runs = main_runs(plan)
    short = f"there's no room for it in {s.minutes} minutes"
    miles = _miles(s.run_mi) if s.run_mi else ""

    def say(what: str, key: str) -> None:
        out.append(f"{what}: {why.get(key, short)}.")

    asked = s.run or ("steady" if s.run_mi else None)
    in_order = {"walk": any(p.kind == "run" and x.type == "run" and x.zone == "walk" and not x.incline_pct and p.rounds == 1
                            for p in plan.parts for x in p.steps), "steady": len(runs) == 1 and runs[0][0].rounds == 1,
                "intervals": any(p.kind == "run" and p.rounds > 1 for p, _ in runs),
                "circuit": any(p.kind == "circuit" for p, _ in runs), "none": not runs, None: True}[asked]
    if not in_order:
        what = {"walk": "A walk", "steady": "A steady run", "intervals": "Intervals", "circuit": "Runs in the circuit", "none": "No running"}
        say(what[asked] + (f" of {miles}" if miles else ""), "run")
    elif miles and abs(_block_miles(plan) - s.run_mi) > max(0.05 * s.run_mi, 0.02 if asked in ("steady", "walk") else 0.13):
        if "miles" not in why:
            why["miles"] = f"it comes to {_block_miles(plan):.2f} in {s.minutes} minutes"
        say(f"{miles}", "miles")
    for want, kind, name in ((s.strength, "strength", "strength block"), (s.circuit, "circuit", "circuit"),
                             (s.finisher, "finisher", "finisher")):
        if want is not None and want != (kind in kinds):
            if want and kind == "finisher":
                why.setdefault(kind, "there's nothing to finish with that fits the rest of what you asked")
            say(f"A {name}" if want else f"No {name}", kind)
    on_belt = [x for p in plan.parts for x in p.steps if x.type == "run" and x.mode is None]
    for mph, walking, name in ((s.run_mph, False, "Running"), (s.walk_mph, True, "Walking")):
        if mph and not any((x.zone == "walk") == walking and abs((x.target_mph or 0) - mph) < 0.05 for x in on_belt
                           if walking or x in [r for _, r in runs]):
            out.append(f"{name} at {mph:g} mph: there's no {'walk' if walking else 'run'} on a treadmill in this one.")
    if "bike" in why:
        out.append(f"Cardio on the bike: {why['bike']}.")
    inclined = any(x.incline_pct for p in plan.parts if p.kind not in ("warmup", "cooldown") for x in p.steps)
    if s.incline is not None and s.incline != (inclined or not s.incline and any(
            x.incline_pct for p in plan.parts for x in p.steps)):
        say("An incline walk" if s.incline else "No incline walk", "incline")
    there = {x.exercise_id for p in plan.parts if p.kind not in ("warmup", "cooldown") for x in p.steps}
    for name in s.lifts:
        if name not in lifts:
            if f"lift:{name}" in why:
                say(name, f"lift:{name}")
        elif lifts[name].id not in there:
            why.setdefault(f"lift:{name}", short)
            say(name, f"lift:{name}")
    if abs(plan.minutes - s.minutes) > 2:
        out.append(f"{s.minutes} minutes: what you asked for comes to about {plan.minutes}.")
    return out


FOCUS = {"upper": "Upper body", "lower": "Lower body", "full": "Full body", "core": "Core"}


def _clock(seconds: int) -> str:
    return f"{round(seconds / 60)} min" if seconds >= 120 else f"{seconds} s"


def _step(s: Step, sets: bool) -> str:
    if s.type == "run":
        text = s.name[0].lower() + s.name[1:]
        if s.target_mph and not (s.distance_mi and s.name.startswith("Run ")):
            text += f" {_clock(s.seconds or 0)}"
        if s.target_mph:
            text += f" at {s.target_mph:g} mph"
        else:
            text += f" {_clock(s.seconds or 0)}"
        return text + (f", {s.incline_pct}% incline" if s.incline_pct else "")
    if s.reps_low:
        much = f"{s.reps_low}-{s.reps_high}" if s.reps_high != s.reps_low else f"{s.reps_low}"
    else:
        much = _clock(s.seconds or 0)
    return f"{s.name} {s.sets or 1} x {much}" if sets else f"{s.name} {much}"


def describe(plan: Plan) -> str:
    """The plan in a few plain sentences, from what's in it and nothing else."""
    out = [f"{FOCUS.get(plan.focus, plan.focus.title())}, {plan.minutes} minutes."]
    for part in plan.parts:
        work = [s for s in part.steps if s.type != "rest"]
        if part.kind == "strength":
            groups = b.strength_groups(part)
            core = [pair.name for _, pair, _ in groups if pair]
            out.append("Strength: " + ", ".join(_step(main, True) for main, _, _ in groups)
                       + (f", with {', '.join(core)} in the rests." if core else "."))
        elif part.kind in ("circuit", "finisher", "run"):
            if part.kind == "run" and len(work) == 1 and part.rounds == 1 and not work[0].incline_pct:
                s = work[0]
                time = f"{round((s.seconds or 0) / 60)} minutes"
                walk = s.zone == "walk" and not s.mode
                out.append(f"{'One walk' if walk else 'One steady run'}: {_miles(s.distance_mi)} at {s.target_mph:g} mph, about {time}." if s.distance_mi
                           else f"One steady ride on the bike: {time}.")
                continue
            name = {"circuit": "Circuit", "finisher": "Finisher", "run": "Walk" if work[0].incline_pct or len(work) == 1 else "Intervals"}
            rounds = f", {part.rounds} rounds" if part.rounds > 1 else ""
            out.append(f"{name[part.kind]}{rounds}: " + ", ".join(_step(s, False) for s in work)
                       + (f", {_miles(round(part.rounds * sum(s.distance_mi or 0 for s in work), 1))} with the walks"
                          if name[part.kind] == "Intervals" and work[0].distance_mi else "") + ".")
    kinds = {p.kind for p in plan.parts}
    if missing := [k for k in ("strength block", "circuit", "finisher") if k.split()[0] not in kinds]:
        out.append("No " + (" or ".join([", ".join(missing[:-1]), missing[-1]]) if len(missing) > 1 else missing[0]) + ".")
    miles = run_miles(plan)
    if not main_runs(plan):
        out.append("No running beyond the warm-up." if any(
            s.type == "run" and s.zone != "walk" for p in plan.parts for s in p.steps) else "No running.")
    elif miles and not any(p.kind == "run" and p.rounds == 1 for p, _ in main_runs(plan)):
        out.append(f"{_miles(miles)} of running in all.")
    edge = {p.kind: p.minutes for p in plan.parts}
    if edge.keys() >= {"warmup", "cooldown"}:
        out.append(f"Warm-up {edge['warmup']} minutes, cool-down {edge['cooldown']}.")
    elif not edge.keys() & {"warmup", "cooldown"}:
        out.append("No warm-up or cool-down" + (": it's too short for them." if plan.minutes < 8 else "."))
    else:
        out.append(f"Warm-up {edge['warmup']} minutes, no cool-down." if "warmup" in edge
                   else f"No warm-up, cool-down {edge['cooldown']} minutes.")
    return " ".join(out)
