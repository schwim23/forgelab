"""Fill movement slots from the exercise pools.

Variety rules:
- A circuit move (anything outside the strength block's main lifts) does not come back
  within 7 days unless its pool has run out; then the least recently used move is chosen.
- A strength-block main lift is held for 2 weeks in its slot, then rotates to another
  move in the same slot.
- A circuit uses at most two stations plus the treadmill (floor moves are free).
- Favorites come up more often; banned and skipped moves never appear.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from datetime import date

from .types import FREE_STATIONS, Exercise, History, Library

FRESH_DAYS = 7
HOLD_DAYS = 14
MAX_CIRCUIT_STATIONS = 2
FAVORITE_BIAS = 0.6


def last_used(history: History, on: date, exercise_id: str) -> date | None:
    days = [d.day for d in history.before_or_on(on) if exercise_id in d.moves]
    return max(days) if days else None


def is_fresh(history: History, on: date, exercise_id: str) -> bool:
    last = last_used(history, on, exercise_id)
    return last is None or (on - last).days >= FRESH_DAYS


def stations_ok(stations: list[str] | set[str], extra: str) -> bool:
    counted = {s for s in stations if s not in FREE_STATIONS}
    if extra not in FREE_STATIONS:
        counted.add(extra)
    return len(counted) <= MAX_CIRCUIT_STATIONS


def leaves_room(lib: Library, stations: list[str], extra: str, later: Sequence[str]) -> bool:
    """Whether every later slot would still have a move at a circuit's two stations, after one at `extra`."""
    have = {s for s in (*stations, extra) if s not in FREE_STATIONS}
    if len(have) > MAX_CIRCUIT_STATIONS:
        return False
    pools = [{e.station for e in lib.pool(slot)} for slot in later]
    others = set().union(*pools) - FREE_STATIONS if len(have) < MAX_CIRCUIT_STATIONS else set()
    return any(all(not pool or pool & (have | FREE_STATIONS | more) for pool in pools)
               for more in (set(), *({s} for s in others)))


def eligible(lib: Library, slot: str, exclude: set[str], skip: frozenset[str]) -> list[Exercise]:
    return [e for e in lib.pool(slot) if e.id not in exclude and e.id not in skip]


def choose(
    candidates: list[Exercise], rng: random.Random, history: History, on: date,
    favorites: frozenset[str], prefer_station: str | None = None,
    avoid_patterns: set[str] | frozenset[str] = frozenset(),
    prefer: frozenset[str] = frozenset(),
) -> Exercise | None:
    """Fresh moves first; if none, the least recently used. Within that group, a pattern not
    already in the session (same muscles, a different move); then a move the AI coach asked
    for, if any is still in the group; then favorites get a nudge."""
    if not candidates:
        return None
    fresh = [c for c in candidates if is_fresh(history, on, c.id)]
    if fresh:
        group = fresh
    else:
        oldest = min(last_used(history, on, c.id) for c in candidates)
        group = [c for c in candidates if last_used(history, on, c.id) == oldest]
    if avoid_patterns:
        varied = [c for c in group if c.pattern not in avoid_patterns]
        group = varied or group
    asked = [c for c in group if c.id in prefer]
    if asked:
        return rng.choice(asked)
    if prefer_station:
        preferred = [c for c in group if c.station == prefer_station]
        group = preferred or group
    favs = [c for c in group if c.id in favorites]
    if favs and rng.random() < FAVORITE_BIAS:
        group = favs
    return rng.choice(group)


def strength_streak(history: History, on: date, slot: str, lib: Library) -> tuple[str, date] | None:
    """The move currently held as the slot's main lift and the day its streak began."""
    records = sorted(
        ((d.day, ex_id) for d in history.before_or_on(on) for ex_id, part in d.moves.items()
         if part == "strength" and (lib.get(ex_id) and lib.get(ex_id).slot == slot)),
        reverse=True,
    )
    if not records:
        return None
    current = records[0][1]
    start = records[0][0]
    for day, ex_id in records[1:]:
        if ex_id != current:
            break
        start = day
    return current, start


def pick_strength(
    slot: str, lib: Library, history: History, on: date, rng: random.Random,
    exclude: set[str], skip: frozenset[str],
) -> Exercise | None:
    everything = eligible(lib, slot, exclude, skip)
    # Main lifts are compound moves; isolation moves (flies, curls ...) only if nothing else.
    candidates = [c for c in everything if c.compound] or everything
    if not candidates:
        return None
    streak = strength_streak(history, on, slot, lib)
    if streak:
        held_id, start = streak
        held = next((c for c in candidates if c.id == held_id), None)
        if held and (on - start).days < HOLD_DAYS:
            return held
        others = [c for c in candidates if c.id != held_id]
        candidates = others or candidates
    return choose(candidates, rng, history, on, lib.favorites, prefer=lib.prefer)


def pick_circuit(
    slot: str, lib: Library, history: History, on: date, rng: random.Random,
    exclude: set[str], skip: frozenset[str], stations: list[str],
    patterns: set[str] | frozenset[str] = frozenset(), later: Sequence[str] = (),
) -> Exercise | None:
    """`later`: the slots still to fill. The straps train most of them but not all (no carries), so a circuit that
    uses them looks ahead, or it could end up needing a third station."""
    candidates = eligible(lib, slot, exclude, skip)
    fitting = [c for c in candidates if stations_ok(stations, c.station)]
    if later:
        fitting = [c for c in fitting if "TRX" not in (c.station, *stations)
                   or leaves_room(lib, stations, c.station, later)] or fitting
    return choose(fitting or candidates, rng, history, on, lib.favorites, avoid_patterns=patterns,
                  prefer=lib.prefer)


def pick_pair(
    lib: Library, history: History, on: date, rng: random.Random,
    exclude: set[str], skip: frozenset[str], patterns: set[str] | frozenset[str] = frozenset(),
) -> Exercise | None:
    """Core move done during a strength rest: rotates like a circuit move, floor preferred."""
    return choose(eligible(lib, "core", exclude, skip), rng, history, on, lib.favorites,
                  prefer_station="floor", avoid_patterns=patterns, prefer=lib.prefer)


def rotate(
    candidates: list[Exercise], count: int, lib: Library, history: History, on: date, rng: random.Random,
    avoid: frozenset[str] = frozenset(),
) -> list[Exercise]:
    """Warm-up moves or stretches: never one in `avoid` (last time's) while there's another, then the ones done
    longest ago, with a nudge for favorites."""
    far = date.min
    order = {e.id: (e.id in avoid, last_used(history, on, e.id) or far,
                    0 if e.id in lib.favorites and rng.random() < FAVORITE_BIAS else 1, rng.random())
             for e in candidates}
    return sorted(candidates, key=lambda e: order[e.id])[:count]


def swap_candidates(
    ex: Exercise, lib: Library, history: History, on: date, rng: random.Random,
    in_plan: set[str], skip: frozenset[str], circuit_stations: list[str] | None = None,
    count: int = 2,
) -> list[Exercise]:
    """Other moves from the same slot, fresh first, fitting the circuit's stations."""
    candidates = eligible(lib, ex.slot, in_plan | {ex.id}, skip)
    if circuit_stations is None and ex.compound:
        # a strength-block lift swaps for another compound move
        candidates = [c for c in candidates if c.compound] or candidates
    if circuit_stations is not None:
        fitting = [c for c in candidates if stations_ok(circuit_stations, c.station)]
        candidates = fitting or candidates
    shuffled = candidates[:]
    rng.shuffle(shuffled)
    far = date.min

    def key(c: Exercise) -> tuple[int, date]:
        return (0 if is_fresh(history, on, c.id) else 1, last_used(history, on, c.id) or far)

    return sorted(shuffled, key=key)[:count]
