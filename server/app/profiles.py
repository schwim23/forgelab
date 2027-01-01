"""Equipment profiles: `home`, the household's own gym, and saved travel profiles. A profile is a
checklist of generic kit; the planner only uses moves whose kit the profile has, keeps the same
session structure, and swaps the treadmill for a bike or bodyweight intervals when there isn't one."""

from __future__ import annotations

from dataclasses import replace

from .planner.types import KIT, Library, PowerBlockLimits

HOME = "home"
DUMBBELL_STEPS = (2.5, 5.0, 10.0)


def items_to_kit(items: dict) -> frozenset[str]:
    kit = set()
    if items.get("dumbbells"):
        kit.add("dumbbells")
    for k in ("cable", "smith", "treadmill", "bike", "bands", "trx"):
        if items.get(k):
            kit.add(k)
    bench = items.get("bench", "none")
    if bench in ("flat", "adjustable"):
        kit.add("bench")
    if bench == "adjustable":
        kit.add("adjustable_bench")
    assert kit <= set(KIT)
    return frozenset(kit)


def dumbbell_limits(items: dict) -> PowerBlockLimits:
    """The profile's dumbbells as snapping steps: the weights it lists, or min to max in step_lb increments."""
    d = items.get("dumbbells") or {}
    if d.get("steps_lb"):
        return PowerBlockLimits(max_lb=float(d["max_lb"]), steps_lb=tuple(float(w) for w in d["steps_lb"]))
    lo, hi, step = float(d.get("min_lb", 5)), float(d.get("max_lb", 50)), float(d.get("step_lb", 5))
    n = int(round((hi - lo) / step))
    steps = tuple(round(lo + i * step, 2) for i in range(n + 1))
    if steps[-1] < hi:
        steps += (hi,)
    return PowerBlockLimits(max_lb=hi, steps_lb=steps)


def cardio_mode(kit: frozenset[str] | None) -> str:
    if kit is None or "treadmill" in kit:
        return "treadmill"
    return "bike" if "bike" in kit else "bodyweight"


def apply_profile(lib: Library, items: dict | None, away: bool = True) -> Library:
    """The library as seen from a profile. No items (a home gym nobody has filled in) leaves every move in
    but the ones for suspension straps, which have to be on the list."""
    if items is None:
        return lib
    kit = items_to_kit(items)
    limits = dumbbell_limits(items) if "dumbbells" in kit else lib.powerblock
    return replace(lib, kit=kit, powerblock=limits, away=away)


def coverage(lib: Library) -> dict[str, int]:
    """Usable moves per training slot, so a profile picker can warn about gaps."""
    slots = ("horizontal_push", "vertical_push", "row", "vertical_pull", "accessory", "squat",
             "hinge", "single_leg", "glute", "core", "carry")
    return {s: len(lib.pool(s)) for s in slots}
