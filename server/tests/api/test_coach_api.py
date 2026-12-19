"""Coach endpoints with the Claude API mocked (a fake coach in place of get_coach)."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from app.coach.client import CoachUnavailable, get_coach
from app.config import today
from app.main import app
from app.models import CoachReview, PlanRow, Setting


class FakeCoach:
    model = "fake-model"

    def __init__(self, answers):
        self.answers, self.calls = list(answers), []

    def ask(self, system, payload, schema, max_tokens=4000):
        self.calls.append(payload)
        a = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if isinstance(a, Exception):
            raise a
        return a


@pytest.fixture
def use_coach():
    def _use(*answers):
        fake = FakeCoach(answers)
        app.dependency_overrides[get_coach] = lambda: fake
        return fake
    yield _use
    app.dependency_overrides.pop(get_coach, None)


DAY = {"focus": "upper", "intensity": "standard", "strength": ["powerblock_bench_press"],
       "circuit": ["cable_fly", "renegade_row"], "reason": "Upper is freshest."}


def review(**kw):
    return {"headline": "Good week.", "improving": ["Goblet squat up"], "stalled": [], "change": [],
            "suggestions": [], **kw}


def test_status_says_why_the_coach_is_off(client, auth):
    s = client.get("/coach/status", headers=auth).json()
    assert s["enabled"] is False and s["reason"]


def test_coach_day_builds_with_ai_picks_and_logs_the_path(client, auth, db, use_coach):
    use_coach(DAY)
    r = client.post("/coach/day", headers=auth, json={"minutes": 45, "energy": 4})
    assert r.status_code == 201
    out = r.json()
    assert out["built_by"] == "ai"
    assert out["coach"]["model"] == "fake-model" and "powerblock_bench_press" in out["coach"]["used"]
    row = db.get(PlanRow, out["id"])
    assert row.built_by == "ai" and row.coach["picks"]
    # weights and sets still come from the rules: the plan is a normal plan
    assert abs(out["plan"]["minutes"] - 45) <= 2


def test_coach_day_falls_back_and_says_why(client, auth, db, use_coach):
    use_coach(CoachUnavailable("timeout"))
    out = client.post("/coach/day", headers=auth, json={"minutes": 30}).json()
    assert out["built_by"] == "rules" and out["coach"]["fallback_reason"] == "timeout"
    app.dependency_overrides.pop(get_coach)
    out = client.post("/coach/day", headers=auth, json={"minutes": 30, "focus": "core"}).json()
    assert out["built_by"] == "rules" and out["plan"]["focus"] == "core"
    assert "COACH_ENABLED" in out["coach"]["fallback_reason"]
    # plain POST /plans is logged as rules too
    p = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 30}).json()
    assert p["built_by"] == "rules" and p["coach"] is None


def test_coach_day_rejects_bad_input(client, auth):
    assert client.post("/coach/day", headers=auth, json={"minutes": 50}).status_code == 422
    assert client.post("/coach/day", headers=auth,
                       json={"minutes": 30, "soreness": ["pinky"]}).status_code == 422


def _session_with_sets(client, auth, day, weight, reps=10, rir=1, ex="goblet_squat", effort=7, energy=3):
    plan = client.post("/plans", headers=auth, json={"focus": "lower", "minutes": 45,
                                                     "date": day.isoformat()}).json()
    sess = client.post("/sessions", headers=auth, json={
        "plan_id": plan["id"], "started_at": f"{day.isoformat()}T12:00:00-05:00"}).json()
    client.post(f"/sessions/{sess['id']}/events", headers=auth, json={"events": [
        {"type": "set", "client_id": f"{sess['id']}-{i}", "exercise_id": ex, "set_no": i,
         "reps": reps, "weight_lb": weight, "rir": rir} for i in (1, 2, 3)]})
    return sess, client.post(f"/sessions/{sess['id']}/finish", headers=auth,
                             json={"effort_rpe": effort, "energy": energy})


def test_finishing_writes_a_session_review_and_recap_returns_it(client, auth, db, use_coach):
    fake = use_coach(review(headline="Solid lower day. Squat holding at 50."))
    sess, fin = _session_with_sets(client, auth, today(), 50)
    assert fin.status_code == 200
    rows = db.scalars(select(CoachReview)).all()
    assert len(rows) == 1 and rows[0].kind == "session" and rows[0].built_by == "ai"
    r = client.post(f"/sessions/{sess['id']}/recap", headers=auth).json()
    assert r["headline"].startswith("Solid lower day") and r["model"] == "fake-model"
    facts = fake.calls[0]
    assert facts["this_session"]["effort_rpe"] == 7
    assert facts["lifts"][0]["id"] == "goblet_squat"


def test_recap_asked_for_while_the_review_is_being_written(client, auth, db, use_coach, monkeypatch):
    """The app asks as soon as the finish is saved, while the background task is still writing."""
    import threading
    import time

    from app.db import new_session
    from app.models import SessionRow
    from app.routes import sessions as route

    sess, _ = _session_with_sets(client, auth, today(), 50)
    db.execute(delete(CoachReview))
    db.commit()
    real, calls = route.write_review, []

    def slow(*args, **kwargs):
        calls.append(1)
        time.sleep(0.3)
        return real(*args, **kwargs)

    monkeypatch.setattr(route, "write_review", slow)
    ids, errors = [], []

    def ask():
        try:
            with new_session(1) as own:
                row = route._session_review(own, own.get(SessionRow, uuid.UUID(sess["id"])), None)
                ids.append(row.id)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=ask) for _ in range(3)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors and len(calls) == 1 and len(ids) == 3 and len(set(ids)) == 1


def test_review_failure_never_breaks_finishing(client, auth, db, use_coach):
    use_coach(CoachUnavailable("API error 500"))
    sess, fin = _session_with_sets(client, auth, today(), 50)
    assert fin.status_code == 200
    r = client.post(f"/sessions/{sess['id']}/recap", headers=auth).json()
    assert r["built_by"] == "rules" and r["fallback_reason"] == "API error 500"
    assert r["headline"]


def test_stalled_move_swap_is_checked_then_applied(client, auth, db, use_coach):
    # goblet squat at 50 for three sessions, never topping out (10 reps, range 8-12)
    for back in (9, 5, 1):
        _session_with_sets(client, auth, today() - timedelta(days=back), 50, reps=10)
    use_coach(review(suggestions=[
        {"kind": "swap_move", "exercise_id": "goblet_squat", "replacement_id": "smith_squat", "why": "stuck"},
        {"kind": "add_weight", "exercise_id": "goblet_squat", "replacement_id": "", "why": "go up"},
        {"kind": "easier_week", "exercise_id": "", "replacement_id": "", "why": "tired"},
    ]))
    r = client.post("/coach/reviews/weekly", headers=auth).json()
    assert r["kind"] == "weekly" and r["built_by"] == "ai"
    swap, add, easy = r["suggestions"]
    assert swap["status"] == "valid"
    assert add["status"] == "rejected" and "top of the rep range" in add["rule"]
    assert easy["status"] == "valid"

    r = client.post(f"/coach/reviews/{r['id']}/suggestions/0/accept", headers=auth).json()
    assert r["suggestions"][0]["status"] == "accepted"
    s = db.get(Setting, 1)
    db.refresh(s)
    assert "goblet_squat" in s.resting and s.coach_prefer
    # rested: no plan uses it for the next two weeks
    for _ in range(3):
        p = client.post("/plans", headers=auth, json={"focus": "lower", "minutes": 60}).json()
        assert "goblet_squat" not in {st.get("exercise_id") for part in p["plan"]["parts"]
                                      for st in part["steps"]}
    # a rejected suggestion can't be accepted
    assert client.post(f"/coach/reviews/{r['id']}/suggestions/1/accept", headers=auth).status_code == 409
    # easier week: standard plans come back easier, with a warning
    client.post(f"/coach/reviews/{r['id']}/suggestions/2/accept", headers=auth)
    p = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 45}).json()
    assert any("Easier week" in w for w in p["warnings"])
    assert db.get(PlanRow, p["id"]).options["intensity"] == "easier"
    assert client.post(f"/coach/reviews/{r['id']}/suggestions/9/accept", headers=auth).status_code == 404
    assert client.post(f"/coach/reviews/{r['id']}/suggestions/1/dismiss", headers=auth).json()[
        "suggestions"][1]["status"] == "dismissed"


def test_add_weight_shows_the_rules_weight(client, auth, use_coach):
    _session_with_sets(client, auth, today() - timedelta(days=1), 67.5, reps=12, rir=2)
    use_coach(review(suggestions=[{"kind": "add_weight", "exercise_id": "goblet_squat",
                                   "replacement_id": "", "why": "topped out"}]))
    s = client.post("/coach/reviews/weekly", headers=auth,
                    params={"date": today().isoformat()}).json()["suggestions"][0]
    assert s["status"] == "valid" and s["weight_lb"] == 70   # snapped, capped at the PowerBlock max


def test_rules_review_without_the_coach(client, auth):
    for back in (9, 5, 1):
        _session_with_sets(client, auth, today() - timedelta(days=back), 50, reps=10, effort=9, energy=2)
    r = client.post("/coach/reviews/weekly", headers=auth).json()
    assert r["built_by"] == "rules" and r["headline"]
    kinds = {s["kind"] for s in r["suggestions"]}
    assert "swap_move" in kinds
    listed = client.get("/coach/reviews", headers=auth, params={"kind": "weekly"}).json()
    assert [x["id"] for x in listed] == [r["id"]]


def test_body_weight_log(client, auth, use_coach):
    for i, lb in enumerate((205.0, 204.2, 203.6)):
        body = {"client_id": f"bw{i}", "date": (today() - timedelta(days=10 - i * 4)).isoformat(), "lb": lb}
        assert client.post("/body-weight", headers=auth, json=body).status_code == 201
    client.post("/body-weight", headers=auth, json=body)                 # retry is harmless
    assert [b["lb"] for b in client.get("/body-weight", headers=auth).json()] == [205.0, 204.2, 203.6]
    fake = use_coach(review())
    client.post("/coach/reviews/weekly", headers=auth, params={"date": today().isoformat()})
    assert [b["lb"] for b in fake.calls[0]["body_weight"]] == [205.0, 204.2, 203.6]


def test_weekly_review_runs_once_on_sunday_evening(db):
    from datetime import datetime

    from app.config import local_tz
    from app.main import weekly_review_due, write_weekly

    sunday = datetime(2026, 12, 20, 18, 30, tzinfo=local_tz())
    assert not weekly_review_due(sunday.replace(hour=12))
    assert not weekly_review_due(sunday - timedelta(days=1))
    assert weekly_review_due(sunday)
    write_weekly(sunday)
    assert not weekly_review_due(sunday.replace(hour=21))
    r = db.scalars(select(CoachReview)).one()
    assert (r.kind, str(r.period_start), str(r.period_end)) == ("weekly", "2026-12-14", "2026-12-20")
