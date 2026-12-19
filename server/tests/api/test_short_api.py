"""Quick 10 and Stretch 5 over the API: building them, the stretch for the moment, and what they leave alone."""

from datetime import datetime, timedelta, timezone

import pytest

from app.config import today


def ask(client, auth, kind, expect=201, **body):
    r = client.post("/plans/short", json={"kind": kind, **body}, headers=auth)
    assert r.status_code == expect, r.text
    return r.json()


def total(out):
    return sum(s["seconds"] for p in out["plan"]["parts"] for s in p["steps"])


def moves(out):
    return {s["exercise_id"] for p in out["plan"]["parts"] for s in p["steps"] if s["exercise_id"]}


def do(client, auth, out, ended=None, finish=True):
    """Starts the plan, and finishes it."""
    ended = ended or datetime.now(timezone.utc)
    s = client.post("/sessions", json={"plan_id": out["id"], "started_at": (ended - timedelta(minutes=5)).isoformat()},
                    headers=auth).json()
    if finish:
        assert client.post(f"/sessions/{s['id']}/finish", json={"ended_at": ended.isoformat()}, headers=auth).status_code == 200
    return s["id"]


def full(client, auth, focus="upper"):
    return client.post("/plans", json={"focus": focus, "minutes": 30}, headers=auth).json()


@pytest.mark.parametrize("kind, style", [("quick", "strength"), ("quick", "bursts"), ("quick", "circuit"),
                                         ("stretch", "primer"), ("stretch", "cooldown"), ("stretch", "reset")])
def test_each_one_is_built_stored_and_exact(client, auth, kind, style):
    out = ask(client, auth, kind, style=style)
    assert total(out) == {"quick": 600, "stretch": 300}[kind]
    assert (out["plan"]["focus"], out["plan"]["style"], out["plan"]["exact"]) == (kind, style, True)
    assert client.get(f"/plans/{out['id']}", headers=auth).json() == out


def test_what_cannot_be_asked_for(client, auth):
    ask(client, auth, "quick", 422, style="reset")
    ask(client, auth, "nap", 422)
    ask(client, auth, "quick", 422, skip=["not_a_move"])
    ask(client, auth, "quick", 422, profile="nowhere")
    assert client.post("/plans/short", json={"kind": "quick"}).status_code == 401
    out = ask(client, auth, "quick", style="strength")
    assert client.post(f"/plans/{out['id']}/swap", json={"item_id": "1.1"}, headers=auth).status_code == 422


def test_the_numbers_are_the_persons_own(client, auth, member):
    ana = member()
    zones = {"walk": [2.5, 3], "easy": [4, 4.5], "moderate": [5, 5.5], "hard": [6, 6.5], "sprint": [7.1, 8]}
    assert client.put("/settings", json={"pace_zones": zones, "max_hr": 180, "goals": ["endurance"]}, headers=ana).status_code == 200
    out = ask(client, ana, "quick", bursts_on="cardio")
    assert out["plan"]["style"] == "bursts"
    runs = [s for s in out["plan"]["parts"][1]["steps"]]
    assert {(s["zone"], s["target_mph"]) for s in runs} == {("easy", 4), ("sprint", 7.1)}
    assert "153 beats" in runs[1]["cue"]


def test_the_stretch_fits_the_moment(client, auth):
    style = lambda: ask(client, auth, "stretch")["plan"]["style"]  # noqa: E731
    assert style() == "reset"
    workout = full(client, auth)
    assert style() == "primer"
    sid = do(client, auth, workout, finish=False)
    client.post(f"/sessions/{sid}/finish", json={}, headers=auth)
    out = ask(client, auth, "stretch")
    assert out["plan"]["style"] == "cooldown" and out["plan"]["why"]
    do(client, auth, out)  # a stretch is not a workout: it changes nothing
    assert style() == "cooldown"
    full(client, auth, "core")
    assert style() == "primer"


def test_a_class_today_gets_a_cooldown_and_someone_elses_day_does_not_count(client, auth, member):
    ana = member()
    client.post("/outside", json={"date": today().isoformat(), "kind": "alpha_fit"}, headers=auth)
    full(client, ana)
    assert ask(client, auth, "stretch")["plan"]["style"] == "cooldown"
    assert ask(client, ana, "stretch")["plan"]["style"] == "primer"


def test_the_next_one_is_different(client, auth, member):
    for kind, style in (("stretch", "reset"), ("stretch", "cooldown"), ("stretch", "primer")):
        first = ask(client, auth, kind, style=style)
        assert moves(ask(client, auth, kind, style=style)) == moves(first)  # only looked at, not done
        do(client, auth, first)
        assert not moves(ask(client, auth, kind, style=style)) & moves(first)
        assert moves(ask(client, member(f"A{style}"), kind, style=style))


def test_sets_from_a_quick_session_count_toward_the_next_weight(client, auth):
    out = ask(client, auth, "quick", style="strength")
    lift = next(s for s in out["plan"]["parts"][1]["steps"] if s["type"] == "lift")
    s = client.post("/sessions", json={"plan_id": out["id"]}, headers=auth).json()
    event = {"type": "set", "client_id": "a", "exercise_id": lift["exercise_id"], "set_no": 1, "reps": 9, "weight_lb": 30}
    assert client.post(f"/sessions/{s['id']}/events", json={"events": [event]}, headers=auth).json()["accepted"] == 1
    done = client.post(f"/sessions/{s['id']}/finish", json={}, headers=auth).json()
    assert [n["weight_lb"] for n in done["next_weights"]] == [30]


def test_a_stretch_is_never_sent_to_the_coach(client, auth):
    from app.coach.client import get_coach
    from app.main import app

    class Coach:
        def __getattr__(self, name):
            raise AssertionError("the coach was asked")

    app.dependency_overrides[get_coach] = Coach
    try:
        sid = do(client, auth, ask(client, auth, "stretch"))
        assert client.post(f"/sessions/{sid}/recap", headers=auth).status_code == 409
    finally:
        app.dependency_overrides.pop(get_coach)
    assert client.get("/coach/reviews", headers=auth).json() == []


def test_they_show_in_history_and_leave_the_recommendation_alone(client, auth):
    before = client.get("/recommendation", headers=auth).json()
    for kind in ("quick", "stretch"):
        do(client, auth, ask(client, auth, kind))
    got = client.get("/history", headers=auth).json()["sessions"]
    assert {(s["focus"], s["plan_minutes"]) for s in got} == {("quick", 10), ("stretch", 5)}
    assert client.get("/recommendation", headers=auth).json() == before
    assert "Quick" in client.get("/export/workouts.csv", headers=auth).text
