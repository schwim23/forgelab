"""Pace zones and treadmill run segments.

Every run speed sits inside one of your zones and starts at the zone's low end; the
countdown is distance divided by speed (0.5 mi at 7.5 mph is 4:00).
"""

from __future__ import annotations

from dataclasses import replace

from .types import ZONES, PaceZones, Step

ONES = ["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
        "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
        "seventeen", "eighteen", "nineteen"]
COOL_WALK_MPH = 3.0  # a cool-down walk is slower than a brisk one; someone who walks slower keeps their own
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
        name=name or f"{'Walk' if zone == 'walk' else 'Run'} {distance_mi:g} mi",
        cue=f"{'Walk' if zone == 'walk' else 'Run'}: {say_distance(distance_mi)} at {say_speed(mph)}",
        seconds=run_seconds(distance_mi, mph),
        distance_mi=distance_mi,
        zone=zone,
        target_mph=mph,
    )


def timed_run(zones: PaceZones, zone: str, seconds: int, name: str, cue: str | None = None,
              mph: float | None = None) -> Step:
    mph = mph or target_speed(zones, zone)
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


def set_seconds(step: Step, seconds: int) -> None:
    step.seconds = int(seconds)
    if step.target_mph:
        step.distance_mi = round(step.target_mph * seconds / 3600, 3)


def incline_walk(zones: PaceZones, seconds: int, incline_pct: int) -> Step:
    step = timed_run(zones, "walk", seconds, "Incline walk",
                     f"Incline walk at {say_speed(target_speed(zones, 'walk'))}, {say_int(incline_pct)} percent grade")
    step.incline_pct = incline_pct
    return step


def cool_walk(zones: PaceZones, mode: str, seconds: int) -> Step:
    """The easy walk that starts a cool-down."""
    if mode != "treadmill":
        return cardio(zones, mode, "walk", seconds, "Cool-down walk")
    return timed_run(zones, "walk", seconds, "Cool-down walk", "Easy walk to bring the heart rate down",
                     zones.cool or min(COOL_WALK_MPH, target_speed(zones, "walk")))


def at_speeds(zones: PaceZones, run_mph: float | None, walk_mph: float | None) -> PaceZones:
    """Their zones with every run, and every walk, at exactly the speed they asked for."""
    if run_mph:
        zones = replace(zones, **{z: (run_mph, run_mph) for z in ZONES if z != "walk"})
    return replace(zones, walk=(walk_mph, walk_mph), cool=walk_mph) if walk_mph else zones


def no_faster(zones: PaceZones, mph: float) -> PaceZones:
    """For a warm-up: their own zones, but never past the speed they asked to run at."""
    return replace(zones, **{z: (min(low, mph), min(high, mph)) for z in ZONES if z != "walk"
                             for low, high in [zones.range(z)]})


def edge_mode(mode: str, away: bool) -> str:
    """How a warm-up or cool-down moves: never on the home gym's bike. A hotel's bike is fine."""
    return "bodyweight" if mode == "bike" and not away else mode


# --------------------------------------------------------------------------- travel cardio

BIKE_EFFORT = {"walk": "very easy", "easy": "easy", "moderate": "steady, a bit breathless",
               "hard": "hard", "sprint": "all out"}
BODYWEIGHT_CARDIO = {"walk": "March in place", "easy": "Easy jumping jacks",
                     "moderate": "High knees and jumping jacks", "hard": "Fast high knees",
                     "sprint": "Burpees"}


def cardio(zones: PaceZones, mode: str, zone: str, seconds: int, name: str,
           cue: str | None = None) -> Step:
    """A timed cardio block: a treadmill run at home, else a bike or bodyweight interval in the
    same zone and time, so the session keeps its cardio structure on any profile."""
    if mode == "treadmill":
        return timed_run(zones, zone, seconds, name, cue)
    if mode == "bike":
        label = "Bike" if name.lower().startswith(("walk", "run", "easy jog", "hard", "sprint")) \
            else f"Bike: {name.lower()}"
        return Step(type="run", name=label, mode="bike", zone=zone, seconds=int(seconds),
                    cue=f"Bike, {BIKE_EFFORT[zone]}, for {_say_seconds(int(seconds))}")
    move = BODYWEIGHT_CARDIO[zone]
    return Step(type="run", name=move, mode="bodyweight", zone=zone, seconds=int(seconds),
                cue=f"{move} for {_say_seconds(int(seconds))}")


def cardio_distance(zones: PaceZones, mode: str, zone: str, distance_mi: float) -> Step:
    """A circuit run: by distance on the treadmill, else the same time on a bike or the floor."""
    if mode == "treadmill":
        return distance_run(zones, zone, distance_mi)
    return cardio(zones, mode, zone, run_seconds(distance_mi, target_speed(zones, zone)), "Run")
