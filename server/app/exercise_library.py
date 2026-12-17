"""Read shared/exercises.yaml. Used by the seeder and by the planner tests (no database)."""

from __future__ import annotations

import os
from pathlib import Path

import yaml

from .planner.types import EQUIPMENT, SLOTS, STATIONS, Exercise, PowerBlockLimits

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "shared" / "exercises.yaml"
MEASURES = ("reps", "seconds", "steps")


def yaml_path() -> Path:
    return Path(os.environ.get("EXERCISES_YAML", DEFAULT_PATH))


def load_rows(path: Path | None = None) -> list[dict]:
    data = yaml.safe_load((path or yaml_path()).read_text())
    rows = []
    seen = set()
    for raw in data["exercises"]:
        row = {
            "id": raw["id"],
            "name": raw["name"],
            "slot": raw["slot"],
            "station": raw["station"],
            "equipment": list(raw.get("equipment") or []),
            "unilateral": bool(raw.get("unilateral", False)),
            "rep_range": [int(raw["rep_range"][0]), int(raw["rep_range"][1])],
            "load_increment_lb": float(raw.get("load_increment_lb", 0)),
            "cues": list(raw.get("cues") or []),
            "measure": raw.get("measure", "reps"),
            "tags": list(raw.get("tags") or []),
            "active": bool(raw.get("active", True)),
            "pattern": str(raw.get("pattern", "")),
            "compound": bool(raw.get("compound", True)),
        }
        problems = []
        if row["id"] in seen:
            problems.append("duplicate id")
        if row["slot"] not in SLOTS:
            problems.append(f"unknown slot {row['slot']}")
        if row["station"] not in STATIONS:
            problems.append(f"unknown station {row['station']}")
        if row["measure"] not in MEASURES:
            problems.append(f"unknown measure {row['measure']}")
        unknown_eq = [e for e in row["equipment"] if e not in EQUIPMENT]
        if unknown_eq:
            problems.append(f"unknown equipment {unknown_eq}")
        if row["slot"] not in ("warmup", "stretch") and not row["pattern"]:
            problems.append("missing pattern")
        if row["rep_range"][0] > row["rep_range"][1]:
            problems.append("rep_range low above high")
        if problems:
            raise ValueError(f"exercises.yaml, {row['id']}: {'; '.join(problems)}")
        seen.add(row["id"])
        rows.append(row)
    return rows


def to_exercise(row: dict) -> Exercise:
    return Exercise(
        id=row["id"], name=row["name"], slot=row["slot"], station=row["station"],
        equipment=tuple(row["equipment"] or ()), unilateral=row["unilateral"],
        rep_low=row["rep_range"][0], rep_high=row["rep_range"][1],
        load_increment_lb=float(row["load_increment_lb"]), cues=tuple(row["cues"] or ()),
        measure=row["measure"], tags=tuple(row["tags"] or ()), active=row["active"],
        pattern=row.get("pattern") or "", compound=row.get("compound", True),
    )


def load_powerblock(path: Path | None = None) -> PowerBlockLimits:
    """The `powerblock:` block of exercises.yaml: max_lb and the weights the handles make."""
    data = yaml.safe_load((path or yaml_path()).read_text()) or {}
    cfg = data.get("powerblock") or {}
    default = PowerBlockLimits()
    max_lb = float(cfg.get("max_lb", default.max_lb))
    steps = tuple(sorted({float(w) for w in cfg.get("steps_lb", default.steps_lb)}))
    if max_lb <= 0 or not steps or steps[0] <= 0:
        raise ValueError("exercises.yaml powerblock: max_lb and steps_lb must be positive")
    if not any(w <= max_lb for w in steps):
        raise ValueError("exercises.yaml powerblock: no step is at or under max_lb")
    return PowerBlockLimits(max_lb=max_lb, steps_lb=steps)
