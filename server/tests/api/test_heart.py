"""Heart data from Apple Health: saving it, readiness in the plan, trends, the weekly review and MCP."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.config import today
from app.db import new_session
from app.heart import save_days, trend_lines, weeks_until
from app.main import app
from app.models import HeartDay
from app.routes.coach import get_coach
from app.schemas import PlanRequest

PLAN = {"focus": "upper", "minutes": 60}


def send(client, who, *days):
    r = client.post("/heart/days", headers=who, json={"days": [
        {"metric": m, "date": (today() - timedelta(days=back)).isoformat(), "value": v} for m, back, v in days]})
    assert r.status_code == 200, r.text
    return r.json()


def history(client, who, hrv=50, hr=55):
    """Five weeks at 50 ms and 55 bpm, then this week's."""
    send(client, who, *[(m, b, v) for b in range(7, 42) for m, v in (("hrv", 50), ("resting_hr", 55))],
         *[(m, b, v) for b in range(7) for m, v in (("hrv", hrv), ("resting_hr", hr))])


@pytest.fixture
def tired(client, auth):
    history(client, auth, hrv=40, hr=60)


def sets(plan):
    return max(s["sets"] or 0 for p in plan["plan"]["parts"] if p["kind"] == "strength" for s in p["steps"])


def points(client, who, metric, days=None):
    url = "/heart/trends" + (f"?days={days}" if days else "")
    return next(m for m in client.get(url, headers=who).json()["metrics"] if m["metric"] == metric)["points"]


# ------------------------------------------------------------------ saving


def test_sending_a_batch_again_changes_nothing(client, auth):
    batch = [("hrv", b, 40 + b) for b in range(20)]
    assert send(client, auth, *batch) == send(client, auth, *batch) == {"saved": 20, "removed": 0, "skipped": 0}
    with new_session(1) as db:
        assert db.scalar(select(func.count(HeartDay.id))) == 20


def test_a_day_sent_again_is_replaced_and_null_takes_it_out(client, auth):
    send(client, auth, ("hrv", 1, 40), ("hrv", 0, 41))
    assert send(client, auth, ("hrv", 1, 44), ("hrv", 0, None), ("hrv", 5, None)) == {"saved": 1, "removed": 1, "skipped": 0}
    assert [p["value"] for p in points(client, auth, "hrv", 30)] == [44]
    assert send(client, auth, ("hrv", 2, 40), ("hrv", 2, 45))["saved"] == 1  # twice in one batch: the last
    assert [p["value"] for p in points(client, auth, "hrv", 30)] == [45, 44]


def test_impossible_values_are_left_out_without_holding_up_the_rest(client, auth):
    out = send(client, auth, ("resting_hr", 1, 900), ("vo2_max", 1, 0), ("hrv", -5, 50), ("resting_hr", 2, 55))
    assert out == {"saved": 1, "removed": 0, "skipped": 3}


@pytest.mark.parametrize("day", [{"metric": "sleep", "date": "2026-12-01", "value": 1}, {"metric": "hrv", "value": 1},
                                 {"metric": "hrv", "date": "1950-01-01", "value": 50}])
def test_what_isnt_a_day_of_heart_data_is_refused(client, auth, day):
    assert client.post("/heart/days", headers=auth, json={"days": [day]}).status_code == 422


def test_a_batch_has_a_size(client, auth):
    day = {"metric": "hrv", "date": today().isoformat(), "value": 50}
    assert client.post("/heart/days", headers=auth, json={"days": [day] * 1001}).status_code == 422
    assert client.post("/heart/days", headers=auth, json={"days": []}).status_code == 422


# ------------------------------------------------------------------ readiness in the plan


def test_no_data_changes_nothing(client, auth):
    rec = client.get("/recommendation", headers=auth).json()
    assert rec["readiness"] == {"band": None, "reason": "No heart data from Apple Health yet.", "hrv": None, "resting_hr": None}
    before = client.post("/plans", headers=auth, json=PLAN).json()
    history(client, auth)  # a normal week
    after = client.post("/plans", headers=auth, json=PLAN).json()
    assert after["plan"] == before["plan"] and after["seed"] == before["seed"]
    assert not any("eadiness" in w for w in after["warnings"])


def test_a_low_day_has_fewer_sets_no_intervals_and_says_why(client, auth, member, tired):
    ana = member()
    normal = client.post("/plans", headers=ana, json=PLAN).json()
    low = client.post("/plans", headers=auth, json=PLAN).json()
    assert low["warnings"][0].startswith("Readiness is low. HRV is 20% below your normal (40 against 50 ms) and")
    assert "Fewer sets and no intervals" in low["warnings"][0]
    assert sets(low) < sets(normal)
    assert not any(s["zone"] in ("hard", "sprint") for p in low["plan"]["parts"] for s in p["steps"])
    rec = client.get("/recommendation", headers=auth).json()
    assert rec["readiness"]["band"] == "low" and rec["readiness"]["hrv"] == {"recent": 40, "normal": 50, "off": True}
    assert rec["intensity"] == "standard"  # the planner makes it easier, so it can be turned off
    assert client.get("/heart/readiness", headers=auth).json() == rec["readiness"]
    # and hers is hers
    assert client.get("/recommendation", headers=ana).json()["readiness"]["band"] is None
    assert not any("eadiness" in w for w in normal["warnings"])


def test_you_can_overrule_it(client, auth, tired):
    plan = client.post("/plans", headers=auth, json=PLAN | {"use_readiness": False}).json()
    assert not any("eadiness" in w for w in plan["warnings"]) and sets(plan) == 4
    harder = client.post("/plans", headers=auth, json=PLAN | {"intensity": "harder"}).json()
    assert not any("eadiness" in w for w in harder["warnings"])
    day = client.post("/coach/day", headers=auth, json={"minutes": 60, "focus": "upper", "use_readiness": False}).json()
    assert not any("eadiness" in w for w in day["warnings"])


def test_a_fair_day_is_a_normal_session(client, auth):
    history(client, auth, hrv=44)
    assert client.get("/heart/readiness", headers=auth).json()["band"] == "fair"
    assert sets(client.post("/plans", headers=auth, json=PLAN).json()) == 4


def test_tomorrows_plan_uses_readiness_as_it_is_now(client, auth, tired):
    body = PLAN | {"date": (today() + timedelta(days=6)).isoformat()}
    assert "Readiness is low" in client.post("/plans", headers=auth, json=body).json()["warnings"][0]


class Spy:
    model = "spy"
    seen: list = []
    answer: dict = {}

    def ask(self, system, payload, schema, max_tokens=4000):
        Spy.seen.append(payload)
        return Spy.answer


@pytest.fixture
def spy():
    Spy.seen = []
    app.dependency_overrides[get_coach] = Spy
    yield Spy
    app.dependency_overrides.pop(get_coach)


def test_the_coach_is_told_the_band_only_and_cant_go_harder_on_a_low_day(client, auth, tired, spy):
    spy.answer = {"focus": "upper", "intensity": "harder", "strength": [], "circuit": [], "reason": "Go."}
    plan = client.post("/coach/day", headers=auth, json={"minutes": 60, "focus": "upper"}).json()
    assert spy.seen[0]["readiness"] == "low" and "heart" not in spy.seen[0]
    assert "capped intensity at standard (low readiness)" in plan["coach"]["rule_notes"]
    assert "Readiness is low" in plan["warnings"][0]


# ------------------------------------------------------------------ trends and the weekly review


def test_trends_are_by_day_then_by_week(client, auth):
    send(client, auth, *[("hrv", b, 50 + b % 2) for b in range(200)])
    assert len(points(client, auth, "hrv", 30)) == 30
    weekly = client.get("/heart/trends", headers=auth).json()
    assert weekly["step"] == "week" and weekly["since"] is None
    found = points(client, auth, "hrv")
    assert 29 <= len(found) <= 30 and all(50 <= p["value"] <= 51 for p in found)
    assert found == sorted(found, key=lambda p: p["date"])


def test_the_weekly_review_has_the_trends_and_the_session_review_doesnt(client, auth, spy):
    send(client, auth, *[("vo2_max", b, 42.6 if b < 7 else 41.7) for b in range(0, 56, 3)],
         *[("resting_hr", b, 54) for b in range(56)])
    spy.answer = {"headline": "ok", "improving": [], "stalled": [], "change": [], "suggestions": []}
    review = client.post("/coach/reviews/weekly", headers=auth).json()
    assert review["heart"] == ["VO2 max 42.6, up 0.9 in 7 weeks", "Resting heart rate 54 bpm, steady for 7 weeks"]
    assert spy.seen[0]["heart"]["vo2_max"][-1] == 42.6 and "hrv" not in spy.seen[0]["heart"]
    plan = client.post("/plans", headers=auth, json=PLAN).json()["id"]
    sid = client.post("/sessions", headers=auth, json={"plan_id": plan}).json()["id"]
    client.post(f"/sessions/{sid}/finish", headers=auth, json={"effort_rpe": 7})
    client.post(f"/sessions/{sid}/recap", headers=auth)
    assert len(spy.seen) >= 2 and all("heart" not in p for p in spy.seen[1:])


def test_a_weekly_review_without_heart_data_says_nothing_about_it(client, auth, spy):
    spy.answer = {"headline": "ok", "improving": [], "stalled": [], "change": [], "suggestions": []}
    assert client.post("/coach/reviews/weekly", headers=auth).json()["heart"] == []
    assert "heart" not in spy.seen[0]


def test_trend_lines_read_well():
    assert trend_lines({}) == []
    assert trend_lines({"hrv": [None, 50, None, 44]}) == ["HRV 44 ms, down 6 in 2 weeks"]
    assert trend_lines({"hrv": [None, 50]}) == ["HRV 50 ms"]
    assert trend_lines({"resting_hr": [55, 54]}) == ["Resting heart rate 54 bpm, steady for 1 week"]


def test_weeks_end_on_the_reviews_last_day(client, auth):
    send(client, auth, ("hrv", 0, 60), ("hrv", 6, 50), ("hrv", 7, 30))
    with new_session(1) as db:
        assert weeks_until(db, today(), 2) == {"hrv": [30, 55]}
        assert weeks_until(db, today() - timedelta(days=1), 2) == {"hrv": [None, 40]}


def test_old_apps_that_dont_say_still_get_it():
    assert PlanRequest(**PLAN).use_readiness is True


def test_save_days_needs_a_person():
    from app.db import NoUser

    with new_session() as db, pytest.raises(NoUser):
        save_days(db, [("hrv", today(), 50)])
