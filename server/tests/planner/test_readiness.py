"""The readiness rule: 7 days against your own normal, with no data never a verdict."""

from datetime import date, timedelta

import pytest

from app.planner.readiness import assess

ON = date(2026, 12, 20)


def days(recent, normal, baseline=30, start=7):
    """`recent`: the last values, newest last. Before them `baseline` days at `normal`, from `start` days back."""
    out = {ON - timedelta(days=len(recent) - 1 - i): v for i, v in enumerate(recent)}
    return out | {ON - timedelta(days=start + i): normal for i in range(baseline)}


NORMAL_HRV, NORMAL_HR = days([50] * 7, 50), days([55] * 7, 55)


@pytest.mark.parametrize("hrv,hr,band", [
    ([50] * 7, [55] * 7, "good"),
    ([46] * 7, [57] * 7, "good"),    # a little down and a little up is an ordinary week
    ([44] * 7, [55] * 7, "fair"),    # 12% down
    ([50] * 7, [59] * 7, "fair"),    # 4 up
    ([44] * 7, [59] * 7, "low"),     # both
    ([39] * 7, [55] * 7, "low"),     # 22% down on its own
    ([50] * 7, [62] * 7, "low"),     # 7 up on its own
    ([65] * 7, [50] * 7, "good"),    # better than normal isn't a warning
])
def test_bands(hrv, hr, band):
    assert assess(days(hrv, 50), days(hr, 55), ON).band == band


def test_the_reason_has_the_numbers():
    r = assess(days([41] * 7, 50), days([60] * 7, 55), ON)
    assert r.reason == ("HRV is 18% below your normal (41 against 50 ms) and resting heart rate is 5 bpm above your "
                        "normal (60 against 55).")
    assert assess(days([41] * 7, 50), NORMAL_HR, ON).reason == "HRV is 18% below your normal (41 against 50 ms)."
    assert assess(NORMAL_HRV, NORMAL_HR, ON).reason == (
        "HRV is normal for you (50 against 50 ms) and resting heart rate is normal for you (55 against 55).")


def test_one_odd_reading_never_decides():
    # a single 110 moves the week's average 8 bpm up, and one HRV of 5 moves it 13% down
    r = assess(days([50] * 6 + [5], 50), days([55] * 6 + [110], 55), ON)
    assert r.band == "good" and "on a day or two only" in r.reason
    assert assess(days([50] * 5 + [5, 5], 50), NORMAL_HR, ON).band == "good"   # nor two
    assert assess(days([50] * 4 + [20] * 3, 50), NORMAL_HR, ON).band != "good"  # three do


def test_someone_whose_days_vary_more_gets_a_wider_line():
    swings = {ON - timedelta(days=7 + i): 50 + (20 if i % 2 else -20) for i in range(30)}  # spread 20: the line is 10
    week = {ON - timedelta(days=i): 42 for i in range(7)}
    assert assess(swings | week, {}, ON).band == "good"
    assert assess(days([42] * 7, 50), {}, ON).band == "fair"


def test_the_baseline_is_before_the_week_not_including_it():
    r = assess(days([40] * 7, 50), {}, ON)
    assert r.hrv.normal == 50 and r.hrv.recent == 40


def test_the_baseline_is_the_latest_thirty_readings_within_sixty_days():
    old = {ON - timedelta(days=37 + i): 90 for i in range(30)}
    assert assess(days([50] * 7, 50) | old, {}, ON).hrv.normal == 50
    # a week off in the middle: it reaches further back instead of giving up
    gap = {ON - timedelta(days=20 + i): 50 for i in range(30)}
    assert assess(days([50] * 7, 50, baseline=0) | gap, {}, ON).band == "good"


@pytest.mark.parametrize("recent,baseline,known", [(3, 10, True), (2, 10, False), (3, 9, False), (7, 0, False)])
def test_how_much_is_enough(recent, baseline, known):
    assert (assess(days([50] * recent, 50, baseline), {}, ON).band is not None) is known


def test_one_number_is_enough_and_the_other_need_not_be():
    assert assess({}, days([62] * 7, 55), ON).band == "low"
    assert assess(days([50] * 2, 50, 3), days([55] * 7, 55), ON).band == "good"
    assert assess(days([44] * 7, 50), {}, ON).band == "fair"


def test_no_verdict_says_why():
    assert assess({}, {}, ON).reason == "No heart data from Apple Health yet."
    assert "Not enough data yet" in assess(days([50] * 7, 50, 5), {}, ON).reason
    # years of history, but the Watch has been in a drawer: that isn't "not enough data"
    lately = assess(days([], 50), {}, ON, first_ever=date(2019, 1, 1))
    assert lately.band is None and "last 7 days" in lately.reason
    back = assess(days([50] * 4, 50, 0), {}, ON, first_ever=date(2019, 1, 1))
    assert back.band is None and "two months" in back.reason


def test_days_still_to_come_are_ignored():
    assert assess(NORMAL_HRV | {ON + timedelta(days=1): 1}, {}, ON).hrv.recent == 50
