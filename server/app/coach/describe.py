"""Quick setup for a travel profile: describe the gym in plain words, get a checklist back.

The coach maps the description to the fixed checklist (the catalog's generic kit); the server
validates it like any checklist (dumbbell range sanity, known items only). Without the coach,
or if its answer fails the checks, a keyword reader does the same job, less cleverly. Either
way the result is a draft: the app shows the checklist and saves it with PUT /profiles/{id}.
"""

from __future__ import annotations

import re

from pydantic import ValidationError

from ..schemas import ProfileItems
from .client import Coach, CoachUnavailable

SYSTEM = """You turn a short description of a gym or hotel room into an equipment checklist for
Forge Lab, a training app. Only mark what the description says or clearly implies (a "cable
crossover" or "functional trainer" is a cable machine; "Peloton" or "spin bike" is a bike; a
"multi-gym" with a pulldown is a cable machine). Dumbbells: give the lightest and heaviest
weight per dumbbell in pounds and the step between pairs (2.5, 5 or 10); if no range is given
but dumbbells are mentioned, use 5 to 50 by 5. Convert kg to lb. Use 0 for all three dumbbell
numbers when there are none. Put anything mentioned that doesn't fit the checklist (kettlebells,
rowing machine ...) in `unclear`. `trx` is any suspension straps (TRX, suspension trainer); resistance bands aren't."""

SCHEMA = {
    "type": "object",
    "properties": {
        "dumbbells_min_lb": {"type": "number"},
        "dumbbells_max_lb": {"type": "number"},
        "dumbbells_step_lb": {"type": "number"},
        "cable": {"type": "boolean"},
        "smith": {"type": "boolean"},
        "treadmill": {"type": "boolean"},
        "bike": {"type": "boolean"},
        "bench": {"type": "string", "enum": ["none", "flat", "adjustable"]},
        "bands": {"type": "boolean"},
        "trx": {"type": "boolean"},
        "unclear": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["dumbbells_min_lb", "dumbbells_max_lb", "dumbbells_step_lb", "cable", "smith",
                 "treadmill", "bike", "bench", "bands", "trx", "unclear"],
    "additionalProperties": False,
}

STEPS = (2.5, 5.0, 10.0)


def from_answer(a: dict) -> ProfileItems:
    """The model's flat answer as a checked checklist (raises ValidationError if it isn't sane)."""
    hi = float(a.get("dumbbells_max_lb") or 0)
    dumbbells = None
    if hi > 0:
        lo = float(a.get("dumbbells_min_lb") or 5)
        step = min(STEPS, key=lambda s: abs(s - float(a.get("dumbbells_step_lb") or 5)))
        dumbbells = {"min_lb": max(1.0, lo), "max_lb": hi, "step_lb": step}
    return ProfileItems.model_validate({
        "dumbbells": dumbbells, "cable": bool(a.get("cable")), "smith": bool(a.get("smith")),
        "treadmill": bool(a.get("treadmill")), "bike": bool(a.get("bike")),
        "bench": a.get("bench", "none"), "bands": bool(a.get("bands")), "trx": bool(a.get("trx")),
    })


_NUM = r"(\d+(?:\.\d+)?)"


def read_keywords(text: str) -> tuple[ProfileItems, list[str]]:
    """The no-AI reader: keywords and a dumbbell range like "5-50", "up to 50 lb", "to 25 kg"."""
    t = text.lower()
    has = lambda *words: any(re.search(rf"\b{w}", t) for w in words)  # noqa: E731
    dumbbells = None
    if has("dumbbell", "db\\b", "dbs\\b"):
        kg = bool(re.search(r"\bkgs?\b|kilo", t))
        rng = re.search(rf"{_NUM}\s*(?:-|to|–)\s*{_NUM}", t)
        upto = re.search(rf"(?:up to|max(?:imum)?|to)\s*{_NUM}", t)
        lo, hi = (float(rng.group(1)), float(rng.group(2))) if rng else (None, float(upto.group(1)) if upto else 50.0)
        if kg:
            to_lb = lambda x: round(x * 2.2046 / 2.5) * 2.5  # noqa: E731
            lo, hi = (to_lb(lo) if lo is not None else None), (to_lb(hi) if rng or upto else hi)
        lo = 5.0 if lo is None else lo
        step_m = re.search(rf"(?:by|in|every|steps? of)\s*{_NUM}", t)
        step = min(STEPS, key=lambda s: abs(s - float(step_m.group(1)))) if step_m else 5.0
        if 1 <= lo <= hi <= 150:
            dumbbells = {"min_lb": max(lo, 1.0), "max_lb": max(hi, 5.0), "step_lb": step}
        else:
            dumbbells = {"min_lb": 5, "max_lb": 50, "step_lb": 5}
    bench = "adjustable" if has("adjustable", "incline") else ("flat" if has("bench") else "none")
    items = ProfileItems(
        dumbbells=dumbbells,
        cable=has("cable", "pulley", "functional trainer", "crossover", "lat pulldown", "pulldown"),
        smith=has("smith"), treadmill=has("treadmill"),
        bike=has("bike", "peloton", "spin", "cycle"), bench=bench,
        bands=has("band", "tube", "tubing"), trx=has("trx", "suspension"),
    )
    unclear = [w for w in ("kettlebell", "rower", "rowing", "elliptical", "barbell",
                           "pull-up bar", "pullup bar", "stairmaster", "medicine ball") if w in t]
    return items, unclear


def describe(text: str, coach: Coach | None, off_reason: str = "") -> tuple[ProfileItems, list[str], str, str | None]:
    """(items, unclear, built_by, fallback_reason)."""
    if coach is not None:
        try:
            a = coach.ask(SYSTEM, {"description": text}, SCHEMA, max_tokens=1500)
            unclear = [str(u)[:80] for u in (a.get("unclear") or [])][:10]
            return from_answer(a), unclear, "ai", None
        except CoachUnavailable as exc:
            reason = exc.reason
        except (ValidationError, TypeError, ValueError):
            reason = "answer failed the checklist checks"
    else:
        reason = off_reason or "coach is off"
    items, unclear = read_keywords(text)
    return items, unclear, "rules", reason
