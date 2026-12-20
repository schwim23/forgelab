"""Deleting a workout: everything of it goes, nothing counts it any more, and only your own can be deleted."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.config import today
from app.db import new_session
from app.main import app
from app.mcp_server import data
from app.models import CoachReview, HrSummary, PlanRow, RunSegment, SessionRow, SetLog
from app.services import load_history, stretch_for_now
from tests.api.test_isolation import rows_of, workout


def delete(client, who, session):
    return client.delete(f"/sessions/{session}", headers=who)


def count(model, user=1):
    with new_session(user) as db:
        return db.scalar(select(func.count()).select_from(model))


@pytest.fixture
def two(client, auth):
    """A lighter and a heavier workout, both in the last seven days."""
    return [workout(client, auth, 50, "first", back=3), workout(client, auth, 60, "second", back=1)]


def test_all_of_it_goes_and_nothing_else(client, auth, two):
    keep, gone = two
    before = {m: count(m) for m in (SetLog, RunSegment, HrSummary, CoachReview, SessionRow, PlanRow)}
    assert min(before.values()) >= 2
    assert delete(client, auth, gone["session"]).status_code == 204
    after = {m: count(m) for m in before}
    assert {m: before[m] - after[m] for m in before} == {
        SetLog: 3, RunSegment: 1, HrSummary: 1, CoachReview: 1, SessionRow: 1, PlanRow: 1}
    assert delete(client, auth, gone["session"]).status_code == 404  # the phone sending it again
    assert client.get(f"/plans/{keep['plan']['id']}", headers=auth).status_code == 200
    assert client.post(f"/sessions/{keep['session']}/recap", headers=auth).json()["kind"] == "session"


def test_nothing_counts_it_any_more(client, auth, two):
    _, gone = two
    with new_session(1) as db:
        week = data.week_summary(db, today())
        assert week.this_week.workouts + week.previous_week.workouts == 2
    delete(client, auth, gone["session"])
    h = client.get("/history", headers=auth).json()
    assert len(h["sessions"]) == 1 and h["moves"][0]["best_weight_lb"] == 50
    assert client.get("/export/workouts.csv", headers=auth).text.count("second") == 0
    reviews = client.get("/coach/reviews?kind=session", headers=auth).json()
    assert [r["session_id"] for r in reviews] == [two[0]["session"]]
    with new_session(1) as db:
        week = data.week_summary(db, today())
        assert week.this_week.workouts + week.previous_week.workouts == 1
        assert week.this_week.sets + week.previous_week.sets == 3
        assert len(data.workouts(db, 30, 10).workouts) == 1
        history = load_history(db, today())
        assert len([d for d in history.days if d.kind == "own"]) == 1 and len(history.sets["goblet_squat"]) == 1


def test_the_streak_forgets_it(client, auth):
    first = workout(client, auth, 50, "x", back=7)
    workout(client, auth, 50, "y", back=0)

    def streak():
        with new_session(1) as db:
            return data.week_summary(db, today()).streak.weeks
    assert streak() == 2
    delete(client, auth, first["session"])
    assert streak() == 1


def test_the_weekly_review_is_written_again_without_it_and_without_a_paid_call(client, auth, two):
    from app.coach.client import get_coach

    class Paid:
        model, calls = "paid", 0

        def ask(self, *_args, **_kw):
            Paid.calls += 1
            return {"headline": "Two great sessions", "improving": ["Goblet squat 50 to 60"], "stalled": [], "change": [],
                    "suggestions": [{"kind": "easier_week", "exercise_id": "", "replacement_id": "", "why": "tired"}]}

    app.dependency_overrides[get_coach] = Paid
    try:
        weekly = client.post("/coach/reviews/weekly", headers=auth).json()
        old = client.post(f"/coach/reviews/weekly?date={today() - timedelta(days=20)}", headers=auth).json()
        client.post(f"/coach/reviews/{weekly['id']}/suggestions/0/accept", headers=auth)
        asked = Paid.calls
        assert weekly["built_by"] == "ai" and asked == 2
        delete(client, auth, two[1]["session"])
        assert Paid.calls == asked
    finally:
        app.dependency_overrides.pop(get_coach)
    now = {r["id"]: r for r in client.get("/coach/reviews?kind=weekly", headers=auth).json()}
    assert now[old["id"]] == old  # another week's
    again = now[weekly["id"]]
    assert again["headline"].startswith("1 session;") and again["improving"] == []
    assert (again["built_by"], again["fallback_reason"]) == ("rules", "a workout in it was deleted")
    assert [(s["kind"], s["status"]) for s in again["suggestions"]] == [("easier_week", "accepted")]


def test_only_your_own(client, auth, member, two):
    ana = member()
    hers = workout(client, ana, 15, "hers", prefix="ana")
    owners, anas = rows_of(1), rows_of(2)
    for session in (two[0]["session"], two[1]["session"], str(uuid.uuid4())):
        assert delete(client, ana, session).status_code == 404
    assert delete(client, auth, hers["session"]).status_code == 404
    assert delete(client, {}, hers["session"]).status_code == 401
    assert (rows_of(1), rows_of(2)) == (owners, anas)
    assert delete(client, ana, hers["session"]).status_code == 204
    assert rows_of(1) == owners and client.get("/history", headers=ana).json()["sessions"] == []


def test_one_thrown_away_after_a_minute_leaves_no_trace(client, auth):
    plan = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 30}).json()
    session = client.post("/sessions", headers=auth, json={"plan_id": plan["id"]}).json()["id"]
    with new_session(1) as db:
        assert stretch_for_now(db) == "reset"
    assert delete(client, auth, session).status_code == 204
    assert count(SessionRow) == count(PlanRow) == 0
    with new_session(1) as db:
        assert stretch_for_now(db) == "reset"  # not a primer for a plan nobody's doing
    # what the phone may still have queued for it is a 404, which it drops
    event = {"type": "note", "client_id": "late", "text": "x"}
    assert client.post(f"/sessions/{session}/events", headers=auth, json={"events": [event]}).status_code == 404
    assert client.post("/sessions", headers=auth, json={"plan_id": plan["id"], "id": session}).status_code == 404


def test_a_plan_done_twice_stays_for_the_other_one(client, auth, two):
    plan = two[0]["plan"]["id"]
    again = client.post("/sessions", headers=auth, json={"plan_id": plan}).json()["id"]
    assert delete(client, auth, again).status_code == 204
    assert client.get(f"/plans/{plan}", headers=auth).status_code == 200
    assert count(SessionRow) == 2


def test_a_review_still_being_written_does_not_bring_it_back(client, auth, two):
    from app.routes.sessions import write_session_review

    gone = uuid.UUID(two[1]["session"])
    delete(client, auth, gone)
    write_session_review(1, gone, None)
    assert count(CoachReview) == 1
