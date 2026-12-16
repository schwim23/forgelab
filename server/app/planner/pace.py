"""Pace zones and treadmill run segments.

Every run speed sits inside one of your zones and starts at the zone's low end; the
countdown is distance divided by speed (0.5 mi at 7.5 mph is 4:00).
"""

from __future__ import annotations

from .types import PaceZones, Step

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
        "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
        "seventeen", "eighteen", "nineteen"]
TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]


def say_int(n: int) -> str:
    if n < 20:
        return ONES[n]
    if n < 100:
        t, o = divmod(n, 10)
        return TENS[t] + (f" {ONES[o]}" if o else "")
    return str(n)


def say_speed(mph: float) -> str:
    """7.5 -> 'seven point five', 10.0 -> 'ten'."""
    whole = int(mph)
    tenth = round((mph - whole) * 10)
    return say_int(whole) + (f" point {ONES[tenth]}" if tenth else "")


def say_distance(mi: float) -> str:
    named = {0.25: "a quarter mile", 0.5: "half a mile", 0.75: "three quarters of a mile",
             1.0: "one mile"}
    return named.get(round(mi, 2), f"{mi:g} miles")


def target_speed(zones: PaceZones, zone: str) -> float:
    """Start at the low end of the zone."""
    return round(zones.range(zone)[0], 1)


def in_zone(zones: PaceZones, zone: str, mph: float) -> bool:
    lo, hi = zones.range(zone)
    return lo - 1e-9 <= mph <= hi + 1e-9


def run_seconds(distance_mi: float, mph: float) -> int:
    return round(distance_mi / mph * 3600)


def distance_run(zones: PaceZones, zone: str, distance_mi: float, name: str | None = None) -> Step:
    mph = target_speed(zones, zone)
    return Step(
        type="run",
        name=name or f"Run {distance_mi:g} mi",
        cue=f"Run: {say_distance(distance_mi)} at {say_speed(mph)}",
        seconds=run_seconds(distance_mi, mph),
        distance_mi=distance_mi,
        zone=zone,
        target_mph=mph,
    )


def timed_run(zones: PaceZones, zone: str, seconds: int, name: str, cue: str | None = None) -> Step:
    mph = target_speed(zones, zone)
    return Step(
        type="run",
        name=name,
        cue=cue or f"{name}: {say_speed(mph)} for {_say_seconds(seconds)}",
        seconds=int(seconds),
        distance_mi=round(mph * seconds / 3600, 3),
        zone=zone,
        target_mph=mph,
    )


def _say_seconds(s: int) -> str:
    if s % 60 == 0:
        m = s // 60
        return "one minute" if m == 1 else f"{say_int(m)} minutes"
    return f"{say_int(s)} seconds"
