"""An independent checker: given a plan and what the planner knew, list every broken rule."""

from __future__ import annotations

from datetime import date

from app.planner.builder import PART_ORDER, estimate_part, estimate_plan, strength_groups
from app.planner.pace import in_zone
from app.planner.progression import next_target
from app.planner.recovery import LEG_HEAVY_FOCI, class_tomorrow, legs_ready, sprint_allowed
from app.planner.slots import HOLD_DAYS, is_fresh, stations_ok, strength_streak
from app.planner.types import History, Library, PaceZones, Plan, PlanOptions


def violations(plan: Plan, opts: PlanOptions, lib: Library, hist: History, on: date,
               zones: PaceZones, warnings: list[str]) -> list[str]:
    out: list[str] = []
    target = opts.minutes

    # time budget: within 2 minutes, by the plan's own number and by re-estimating the steps
    est = estimate_plan(plan, lib) / 60
    if abs(est - target) > 2 or abs(plan.minutes - target) > 2:
        out.append(f"time: plan {plan.minutes}, estimate {est:.1f}, target {target}")

    # five-part structure, in order; warm-up and cool-down always there and >= 3 minutes
    kinds = [p.kind for p in plan.parts]
    if kinds != [k for k in PART_ORDER if k in kinds]:
        out.append(f"part order {kinds}")
    for edge in ("warmup", "cooldown"):
        part = next((p for p in plan.parts if p.kind == edge), None)
        if part is None or estimate_part(part, lib) < 180:
            out.append(f"{edge} missing or under 3 minutes")
        for s in part.steps if part else []:
            if not (s.seconds or s.reps_low) or not s.cue:
                out.append(f"{edge}: {s.name} has no time or reps, or no cue")
            if s.type == "run" and s.mode is None and not s.target_mph:
                out.append(f"{edge}: {s.name} has no speed")
            if s.type == "stretch" and not s.exercise_id:
                out.append(f"{edge}: {s.name} has no picture")
        held = [s.exercise_id for s in part.steps if s.type == "stretch"] if part else []
        if any(a == b for a, b in zip(held, held[1:])):
            out.append(f"{edge}: the same stretch twice in a row")
    if target == 30 and "strength" in kinds:
        out.append("30-minute plan has a strength block")
    if not opts.run and any(s.type == "run" for p in plan.parts if p.kind in ("circuit", "finisher")
                            for s in p.steps):
        out.append("runs off but the circuit or finisher has a run")

    # every move exists, is active, not banned, not skipped; no move twice
    main_ids: list[str] = []
    other: list[tuple[str, str]] = []  # (exercise id, part kind)
    for part in plan.parts:
        for s in part.steps:
            if not s.exercise_id:
                continue
            ex = lib.get(s.exercise_id)
            if ex is None or not ex.active or ex.id in lib.banned or ex.id in opts.skip:
                out.append(f"ineligible move {s.exercise_id}")
        if part.kind == "strength":
            for main, pair, rest in strength_groups(part):
                main_ids.append(main.exercise_id)
                if pair:
                    other.append((pair.exercise_id, "pair"))
                    if pair.sets != main.sets:
                        out.append("paired move sets differ from its main lift")
                if rest is None:
                    out.append("strength group without rest")
        elif part.kind == "circuit":
            other += [(s.exercise_id, "circuit") for s in part.steps if s.exercise_id]
    worked = main_ids + [i for i, _ in other]
    if len(worked) != len(set(worked)):
        out.append(f"duplicate move in plan {worked}")

    # strength block: held for 2 weeks, then rotated
    for ex_id in main_ids:
        ex = lib.get(ex_id)
        streak = strength_streak(hist, on, ex.slot, lib)
        if not streak:
            continue
        held, start = streak
        held_ok = held not in lib.banned and held not in opts.skip and lib.get(held).active
        if held_ok and (on - start).days < HOLD_DAYS and ex_id != held:
            out.append(f"strength {ex.slot}: dropped {held} before 2 weeks")
        others = [e for e in lib.pool(ex.slot) if e.id != held and e.id not in opts.skip
                  and e.id not in set(worked) - {ex_id}]
        if (on - start).days >= HOLD_DAYS and ex_id == held and others:
            out.append(f"strength {ex.slot}: kept {held} past 2 weeks")

    # circuit stations: at most two plus the treadmill
    circuit = next((p for p in plan.parts if p.kind == "circuit"), None)
    circuit_stations = [lib.get(s.exercise_id).station for s in circuit.steps
                        if s.exercise_id] if circuit else []
    if len({s for s in circuit_stations if s not in ("floor", "treadmill")}) > 2:
        out.append(f"circuit uses stations {circuit_stations}")

    # 7-day rule, unless the pool had nothing fresh that fit
    in_plan = set(worked)
    for ex_id, where in other:
        if is_fresh(hist, on, ex_id):
            continue
        ex = lib.get(ex_id)
        rest_stations = [lib.get(i).station for i, w in other if w == "circuit" and i != ex_id]
        for alt in lib.pool(ex.slot):
            if alt.id in in_plan or alt.id in opts.skip or not is_fresh(hist, on, alt.id):
                continue
            if where == "circuit" and not stations_ok(rest_stations, alt.station):
                continue
            out.append(f"{ex_id} repeated within 7 days while {alt.id} was fresh")
            break

    # runs: speeds inside the zone, at the low end; no intervals before Alpha Fit; sprints weekly
    runs = [(p.kind, s) for p in plan.parts for s in p.steps if s.type == "run"]
    for kind, s in runs:
        if s.mode == "bike" and kind in ("warmup", "cooldown") and not lib.away:
            out.append(f"the bike in the {kind}")
        if s.mode is not None:  # bike or bodyweight intervals: a zone and a time, no speed
            continue
        lo, _hi = zones.range(s.zone)
        if kind == "cooldown":  # an easy 3.0, or slower for someone who walks slower
            if s.zone != "walk" or s.target_mph != min(3.0, round(lo, 1)):
                out.append(f"cool-down walk at {s.target_mph}")
        elif not in_zone(zones, s.zone, s.target_mph) or abs(s.target_mph - round(lo, 1)) > 1e-9:
            out.append(f"run speed {s.target_mph} not at the low end of {s.zone}")
        if s.distance_mi and s.seconds and s.zone and abs(
                s.distance_mi / s.target_mph * 3600 - s.seconds) > 2:
            out.append(f"run countdown {s.seconds}s does not match {s.distance_mi} mi")
    zones_used = {s.zone for _, s in runs}
    if class_tomorrow(hist, on) and zones_used & {"hard", "sprint"}:
        out.append("intervals the day before Alpha Fit")
    if "sprint" in zones_used and not sprint_allowed(hist, on):
        out.append("second sprint session within 7 days")

    # 48 hours between leg-heavy days: never recommended, and warned when asked for
    if opts.focus in LEG_HEAVY_FOCI and not legs_ready(hist, on) and not warnings:
        out.append("leg-heavy plan inside 48 hours without a warning")

    # double progression
    for part in plan.parts:
        for s in part.steps:
            ex = lib.get(s.exercise_id)
            if s.type == "lift" and ex and part.kind in ("strength", "circuit"):
                expected = next_target(ex, hist.sets.get(ex.id, ()), lib.powerblock)
                if s.weight_lb != expected.weight_lb:
                    out.append(f"{ex.id}: weight {s.weight_lb}, progression says {expected.weight_lb}")
                # PowerBlock: a weight the dumbbells can make, never above the max
                if ex.uses_powerblock and s.weight_lb is not None and (
                        s.weight_lb not in lib.powerblock.steps_lb
                        or s.weight_lb > lib.powerblock.max_lb):
                    out.append(f"{ex.id}: {s.weight_lb} lb is not a PowerBlock step <= max")

    # strength block: main lifts are compound moves
    for part in plan.parts:
        if part.kind == "strength":
            for s in part.steps:
                ex = lib.get(s.exercise_id)
                if s.type == "lift" and ex and ex.slot != "core" and not ex.compound:
                    out.append(f"isolation move {ex.id} used as a main lift")

    # upper and full body always pull: a row or a vertical pull somewhere in the session
    if opts.focus in ("upper", "full"):
        pulls = {lib.get(s.exercise_id).slot for p in plan.parts for s in p.steps
                 if s.type == "lift" and lib.get(s.exercise_id)}
        if not pulls & {"row", "vertical_pull"}:
            out.append(f"{opts.focus} plan with no pulling move")
    return out
