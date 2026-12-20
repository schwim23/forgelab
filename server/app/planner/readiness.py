"""How recovered someone is, from resting heart rate and heart rate variability (HRV).

The last 7 days' average against their own normal: the 30 days with readings before those. A number is
off when it's past a line on the tiring side, HRV lower or resting heart rate higher, and at least 3
of the 7 days are too, so one odd reading never decides. Both off, or one by twice as much, is low.
No data is neutral: the planner changes nothing. docs/DESIGN.md has the why.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, timedelta
from statistics import mean, pstdev

RECENT_DAYS = 7
RECENT_MIN = 3         # days with readings in those 7, and days past the line before it counts
BASELINE_READINGS = 30
BASELINE_WITHIN = 60   # how far before the recent days the baseline may reach
BASELINE_MIN = 10
HISTORY_DAYS = RECENT_DAYS + BASELINE_WITHIN

# What counts as off: a share of the person's normal, or beats a minute.
HRV_DROP = 0.10
RESTING_HR_RISE = 3.0
SPREAD = 0.5           # or this much of their usual day-to-day spread, if that's more

EASIER = "Fewer sets and no intervals today; the weights stay the same."
EASIER_AS_ASKED = "Fewer sets today; the intervals you asked for and the weights stay."

Days = Mapping[date, float]


@dataclass(frozen=True)
class Compared:
    recent: float      # the last 7 days' average
    normal: float      # the baseline average
    line: float        # how far from normal counts as off
    off: bool
    far: bool          # off by twice that
    odd_days: bool = False  # past the line, but only because of a day or two


@dataclass(frozen=True)
class Readiness:
    band: str | None               # good | fair | low; None without enough to go on
    reason: str                    # one line
    hrv: Compared | None = None
    resting_hr: Compared | None = None

    @property
    def low(self) -> bool:
        return self.band == "low"


def _compare(days: Days, on: date, worse: int, smallest_line) -> Compared | None:
    """`worse` is -1 if lower is worse, 1 if higher is."""
    first = on - timedelta(days=RECENT_DAYS - 1)
    recent = [v for d, v in days.items() if first <= d <= on]
    before = sorted((d for d in days if first - timedelta(days=BASELINE_WITHIN) <= d < first), reverse=True)
    baseline = [days[d] for d in before[:BASELINE_READINGS]]
    if len(recent) < RECENT_MIN or len(baseline) < BASELINE_MIN:
        return None
    normal, now = mean(baseline), mean(recent)
    line = max(smallest_line(normal), SPREAD * pstdev(baseline))

    def past(times: int) -> bool:
        return ((now - normal) * worse > times * line
                and sum((v - normal) * worse > line for v in recent) >= RECENT_MIN)

    return Compared(now, normal, line, past(1), past(2), (now - normal) * worse > line and not past(1))


def _why_not(series: list[Days], on: date, first_ever: date | None) -> str:
    """The history is too short, or it's long enough and there's nothing recent."""
    if first_ever is None:
        return "No heart data from Apple Health yet."
    first = on - timedelta(days=RECENT_DAYS - 1)
    if any(sum(d < first for d in days) >= BASELINE_MIN for days in series):
        return "Too few readings in the last 7 days. Wear your Watch, also at night."
    if first_ever < first - timedelta(days=BASELINE_WITHIN):
        return "Too few readings in the last two months to know your normal."
    return "Not enough data yet: it takes about two and a half weeks of readings."


def assess(hrv: Days, resting_hr: Days, on: date, first_ever: date | None = None) -> Readiness:
    """`hrv` in ms and `resting_hr` in beats a minute, one value a day. Days after `on` are ignored.
    `first_ever` is the first day with any reading, if that's before what's passed."""
    hrv = {d: v for d, v in hrv.items() if d <= on}
    resting_hr = {d: v for d, v in resting_hr.items() if d <= on}
    first_ever = min([*hrv, *resting_hr, *([first_ever] if first_ever else [])], default=None)
    h = _compare(hrv, on, -1, lambda normal: HRV_DROP * normal)
    r = _compare(resting_hr, on, 1, lambda _: RESTING_HR_RISE)
    if h is None and r is None:
        return Readiness(None, _why_not([hrv, resting_hr], on, first_ever))
    found = [c for c in (h, r) if c]
    off = sum(c.off for c in found)
    band = "low" if off == 2 or any(c.far for c in found) else "fair" if off else "good"
    return Readiness(band, _reason(h, r, band), h, r)


def _reason(h: Compared | None, r: Compared | None, band: str) -> str:
    said = []
    if h and (h.off or band == "good"):
        share = round(abs(h.recent - h.normal) / h.normal * 100)
        numbers = f"({h.recent:.0f} against {h.normal:.0f} ms)"
        said.append(f"HRV is {share}% below your normal {numbers}" if h.off
                    else f"HRV is down on a day or two only {numbers}" if h.odd_days
                    else f"HRV is normal for you {numbers}" if h.recent < h.normal + h.line
                    else f"HRV is {share}% above your normal {numbers}")
    if r and (r.off or band == "good"):
        numbers = f"({r.recent:.0f} against {r.normal:.0f})"
        said.append(f"resting heart rate is {r.recent - r.normal:.0f} bpm above your normal {numbers}" if r.off
                    else f"resting heart rate is up on a day or two only {numbers}" if r.odd_days
                    else f"resting heart rate is normal for you {numbers}" if r.recent > r.normal - r.line
                    else f"resting heart rate is {r.normal - r.recent:.0f} bpm below your normal {numbers}")
    text = " and ".join(said)
    return f"{text[0].upper()}{text[1:]}."
