"""Two people, one server: nobody sees, changes or is coached on anyone else's data.

`ROUTES` names every signed-in route and how it's checked. A new route fails
test_every_route_is_checked_here until it's added.
"""

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text, update

from app.config import today
from app.db import Base, NoUser, UserOwned, new_session
from app.main import app
from app.models import CoachReview, OutsideSession, PlanRow, SessionRow, SetLog, Setting

MARK = "OWNERS-PRIVATE-NOTE"
OTHERS_ID = "someone else's id is a 404"
OWN_LIST = "lists only your own"
OWN_WRITE = "writes only your own"
SHARED = "equipment, the same for everyone"
OWNER = "household owner only (test_household.py)"
ACCOUNT = "your own account (test_household.py)"
NO_DATA = "holds nobody's data"

ROUTES = {
    ("GET", "/settings"): OWN_LIST,
    ("PUT", "/settings"): OWN_WRITE,
    ("GET", "/recommendation"): OWN_LIST,
    ("POST", "/plans"): OWN_WRITE,
    ("POST", "/plans/short"): OWN_WRITE,
    ("GET", "/plans/saved"): OWN_LIST,
    ("GET", "/plans/{plan_id}"): OTHERS_ID,
    ("POST", "/plans/{plan_id}/swap"): OTHERS_ID,
    ("POST", "/sessions"): OTHERS_ID,
    ("POST", "/sessions/{session_id}/events"): OTHERS_ID,
    ("POST", "/sessions/{session_id}/finish"): OTHERS_ID,
    ("POST", "/sessions/{session_id}/recap"): OTHERS_ID,
    ("DELETE", "/sessions/{session_id}"): OTHERS_ID,
    ("POST", "/outside"): OWN_WRITE,
    ("GET", "/history"): OWN_LIST,
    ("GET", "/export/workouts.csv"): OWN_LIST,
    ("POST", "/coach/day"): OWN_WRITE,
    ("GET", "/coach/status"): NO_DATA,
    ("GET", "/coach/reviews"): OWN_LIST,
    ("POST", "/coach/reviews/weekly"): OWN_WRITE,
    ("POST", "/coach/reviews/{review_id}/suggestions/{index}/accept"): OTHERS_ID,
    ("POST", "/coach/reviews/{review_id}/suggestions/{index}/dismiss"): OTHERS_ID,
    ("POST", "/body-weight"): OWN_WRITE,
    ("GET", "/body-weight"): OWN_LIST,
    ("POST", "/heart/days"): OWN_WRITE,
    ("GET", "/heart/readiness"): OWN_LIST,
    ("GET", "/heart/trends"): OWN_LIST,
    ("GET", "/heart/daily"): OWN_LIST,
    ("POST", "/activities"): OWN_WRITE,
    ("GET", "/activities"): OWN_LIST,
    ("GET", "/profiles"): SHARED,
    ("GET", "/profiles/{profile_id}"): SHARED,
    ("PUT", "/profiles/{profile_id}"): SHARED,
    ("DELETE", "/profiles/{profile_id}"): SHARED,
    ("POST", "/profiles/describe"): NO_DATA,
    ("GET", "/exercise-photos"): SHARED,
    ("GET", "/exercise-photos/{exercise_id}/{pose}"): SHARED,
    ("GET", "/me"): ACCOUNT,
    ("PATCH", "/me"): ACCOUNT,
    ("GET", "/me/sessions"): ACCOUNT,
    ("DELETE", "/me/sessions/{session_id}"): ACCOUNT,
    ("POST", "/auth/sign-out"): ACCOUNT,
    ("GET", "/household"): OWNER,
    ("POST", "/household/invites"): OWNER,
    ("DELETE", "/household/invites/{invite_id}"): OWNER,
    ("DELETE", "/household/members/{user_id}"): OWNER,
}
# Open without a token: they hold nobody's data (test_signin.py).
OPEN = {("GET", "/health"), ("GET", "/auth/providers"), ("POST", "/auth/nonce"), ("POST", "/auth/apple"),
        ("POST", "/auth/dev")}
OWNED_TABLES = sorted(m.local_table.name for m in Base.registry.mappers if issubclass(m.class_, UserOwned))


def every_route() -> set[tuple[str, str]]:
    return {(method.upper(), path) for path, ops in app.openapi()["paths"].items() for method in ops}


def rows_of(user_id: int) -> dict[str, str]:
    """Every row a user owns, as text, straight from the tables."""
    with new_session() as db:
        return {t: str(db.execute(text(f"select coalesce(jsonb_agg(to_jsonb(x) order by to_jsonb(x)::text), '[]') "
                                       f"from {t} x where user_id = :u"), {"u": user_id}).scalar())
                for t in OWNED_TABLES}


def workout(client, auth, weight, mark, back=1, reps=10, prefix="c"):
    """A whole logged session, finished, with its review written."""
    on = today() - timedelta(days=back)
    plan = client.post("/plans", headers=auth, json={"focus": "lower", "minutes": 45, "date": on.isoformat()}).json()
    sess = client.post("/sessions", headers=auth, json={
        "plan_id": plan["id"], "started_at": f"{on.isoformat()}T12:00:00Z"}).json()
    events = [{"type": "set", "client_id": f"{prefix}{back}-{i}", "exercise_id": "goblet_squat", "set_no": i + 1,
               "reps": reps, "weight_lb": weight, "rir": 1} for i in range(3)]
    events += [{"type": "run", "client_id": f"{prefix}{back}-r", "zone": "easy", "distance_mi": 0.5, "seconds": 300},
               {"type": "note", "client_id": f"{prefix}{back}-n", "text": mark}]
    r = client.post(f"/sessions/{sess['id']}/events", headers=auth, json={"events": events})
    assert r.json() == {"accepted": 5, "duplicates": 0}
    r = client.post(f"/sessions/{sess['id']}/finish", headers=auth, json={
        "effort_rpe": 7, "energy": 4, "hr": {"avg_hr": 131, "max_hr": 171, "kcal_active": 321, "zone_seconds": [1, 2, 3, 4, 5]}})
    assert r.status_code == 200
    return {"plan": plan, "session": sess["id"], "events": events, "finish": r.json()}


HEALTH_ID = "00000000-0000-0000-0000-0000000000c1"


def run_from(source):
    """A run in Apple Health, always with the same id."""
    day = (today() - timedelta(days=2)).isoformat()
    return {"added": [{"id": HEALTH_ID, "type": "running", "source": source, "started_at": f"{day}T12:00:00Z",
                       "ended_at": f"{day}T12:30:00Z", "seconds": 1800, "distance_mi": 3.1}]}


@pytest.fixture
def owner_data(client, auth):
    """The owner's rows in every personal table."""
    out = [workout(client, auth, 50, MARK, back) for back in (9, 5, 1)]
    client.put("/settings", headers=auth, json={"max_hr": 183, "favorites": ["goblet_squat"], "banned": ["walking_lunge"]})
    client.post("/outside", headers=auth, json={"date": today().isoformat(), "kind": "alpha_fit", "notes": MARK})
    client.post("/body-weight", headers=auth, json={"client_id": "bw", "date": today().isoformat(), "lb": 205.5})
    client.post("/heart/days", headers=auth, json={"days": [
        {"metric": "vo2_max", "date": today().isoformat(), "value": 47.3}]})
    client.post("/activities", headers=auth, json=run_from("OWNERS-WATCH"))
    weekly = client.post("/coach/reviews/weekly", headers=auth).json()
    assert weekly["suggestions"][0]["status"] == "valid"
    before = rows_of(1)
    assert all(v != "[]" for v in before.values()), before
    return {"last": out[-1], "weekly": weekly, "rows": before}


def test_every_route_is_checked_here():
    assert every_route() - OPEN == set(ROUTES)


def test_every_signed_in_route_needs_a_token(client):
    for method, path in ROUTES:
        url = path.replace("{session_id}", "1" if path.startswith("/me") else str(uuid.uuid4()))
        for part in ("plan_id",):
            url = url.replace("{%s}" % part, str(uuid.uuid4()))
        for part in ("review_id", "index", "invite_id", "user_id", "profile_id"):
            url = url.replace("{%s}" % part, "1")
        assert client.request(method, url).status_code == 401, (method, path)


def test_someone_elses_ids_are_404_and_change_nothing(client, auth, member, owner_data):
    ana = member()
    mine = owner_data["last"]
    plan, sess, review = mine["plan"]["id"], mine["session"], owner_data["weekly"]["id"]
    my_plan = client.post("/plans", headers=ana, json={"focus": "upper", "minutes": 30}).json()["id"]
    tries = {
        ("GET", "/plans/{plan_id}"): (f"/plans/{plan}", None),
        ("POST", "/plans/{plan_id}/swap"): (f"/plans/{plan}/swap", {"item_id": "1.0"}),
        ("POST", "/sessions"): ("/sessions", {"plan_id": plan}),
        ("POST", "/sessions/{session_id}/events"): (f"/sessions/{sess}/events", {"events": [
            {"type": "note", "client_id": "x", "text": "hi"}]}),
        ("POST", "/sessions/{session_id}/finish"): (f"/sessions/{sess}/finish", {"effort_rpe": 1}),
        ("POST", "/sessions/{session_id}/recap"): (f"/sessions/{sess}/recap", None),
        ("DELETE", "/sessions/{session_id}"): (f"/sessions/{sess}", None),
        ("POST", "/coach/reviews/{review_id}/suggestions/{index}/accept"): (
            f"/coach/reviews/{review}/suggestions/0/accept", None),
        ("POST", "/coach/reviews/{review_id}/suggestions/{index}/dismiss"): (
            f"/coach/reviews/{review}/suggestions/0/dismiss", None),
    }
    assert set(tries) == {r for r, how in ROUTES.items() if how == OTHERS_ID}
    for (method, _), (url, body) in tries.items():
        r = client.request(method, url, headers=ana, json=body)
        assert r.status_code == 404, (method, url, r.text)
        assert MARK not in r.text
    # her own plan under the owner's session id: still not hers to have
    r = client.post("/sessions", headers=ana, json={"plan_id": my_plan, "id": sess})
    assert r.status_code == 404 and "plan" not in r.json()
    assert rows_of(1) == owner_data["rows"]
    # and the same calls work for the owner
    assert client.get(f"/plans/{plan}", headers=auth).status_code == 200
    assert client.post(f"/sessions/{sess}/recap", headers=auth).status_code == 200


def test_lists_show_only_your_own(client, auth, member, owner_data):
    ana = member()
    urls = [path for (_, path), how in ROUTES.items() if how == OWN_LIST]
    assert len(urls) == 11
    for url in urls:
        assert client.get(url, headers=ana).status_code == 200
    h = client.get("/history", headers=ana).json()
    assert h == {"sessions": [], "outside": [], "moves": []}
    assert client.get("/export/workouts.csv", headers=ana).text.count("\n") == 1  # the header
    assert client.get("/coach/reviews", headers=ana).json() == []
    assert client.get("/body-weight", headers=ana).json() == []
    assert all(m["points"] == [] for m in client.get("/heart/trends", headers=ana).json()["metrics"])
    assert client.get("/heart/readiness", headers=ana).json()["reason"] == "No heart data from Apple Health yet."
    assert all(m["points"] == [] for m in client.get("/heart/daily", headers=ana).json()["metrics"])
    assert client.get("/activities", headers=ana).json() == {"activities": [], "more": False}
    s = client.get("/settings", headers=ana).json()
    assert s["max_hr"] is None and s["favorites"] == [] and s["banned"] == []
    # the owner booked a class today; that says nothing about her day
    assert "Alpha" not in json.dumps(client.get("/recommendation", headers=ana).json())

    # with a workout of her own she sees that one, and the owner still sees only theirs
    workout(client, ana, 15, "ANAS-NOTE", prefix="ana")
    h = client.get("/history", headers=ana).json()
    assert len(h["sessions"]) == 1 and h["moves"][0]["best_weight_lb"] == 15
    csv = client.get("/export/workouts.csv", headers=ana).text
    assert "ANAS-NOTE" in csv and MARK not in csv
    h = client.get("/history", headers=auth).json()
    assert len(h["sessions"]) == 3 and h["moves"][0]["best_weight_lb"] == 50
    csv = client.get("/export/workouts.csv", headers=auth).text
    assert MARK in csv and "ANAS-NOTE" not in csv


def test_everything_she_writes_is_hers(client, auth, member, owner_data):
    ana = member()
    writes = {
        ("PUT", "/settings"): {"max_hr": 175, "favorites": ["walking_lunge"], "banned": ["goblet_squat"]},
        ("POST", "/plans"): {"focus": "lower", "minutes": 45},
        ("POST", "/plans/short"): {"kind": "quick"},
        ("POST", "/outside"): {"date": today().isoformat(), "kind": "peloton"},
        ("POST", "/coach/day"): {"minutes": 30},
        ("POST", "/coach/reviews/weekly"): None,
        ("POST", "/body-weight"): {"client_id": "bw", "date": today().isoformat(), "lb": 140},  # the owner's client id
        ("POST", "/heart/days"): {"days": [{"metric": "vo2_max", "date": today().isoformat(), "value": 38}]},  # his day
        ("POST", "/activities"): run_from("ANAS-WATCH") | {"deleted": [HEALTH_ID, str(uuid.uuid4())]},  # his run's id
    }
    assert set(writes) == {r for r, how in ROUTES.items() if how == OWN_WRITE}
    for (method, url), body in writes.items():
        assert client.request(method, url, headers=ana, json=body).status_code in (200, 201), url
    assert rows_of(1) == owner_data["rows"]
    assert client.post("/activities", headers=ana, json={"deleted": [HEALTH_ID]}).json()["removed"] == 1  # hers
    assert rows_of(1) == owner_data["rows"]
    assert client.get("/body-weight", headers=ana).json()[0]["lb"] == 140
    assert client.get("/body-weight", headers=auth).json()[0]["lb"] == 205.5


def test_the_same_client_ids_on_two_phones_are_two_events(client, auth, member, owner_data):
    """A clash of client ids used to be a "duplicate": her set would have vanished."""
    ana = member()
    out = workout(client, ana, 20, "hers")  # the owner's own client ids, c1-0 ...
    assert client.post(f"/sessions/{out['session']}/events", headers=ana,
                       json={"events": out["events"]}).json() == {"accepted": 0, "duplicates": 5}
    assert rows_of(1) == owner_data["rows"]


def test_weights_and_bests_come_from_your_own_sets(client, auth, member, owner_data):
    ana = member()

    def weights(headers):
        lib_moves = client.post("/plans", headers=headers, json={"focus": "lower", "minutes": 60}).json()
        return [s["weight_lb"] for p in lib_moves["plan"]["parts"] for s in p["steps"] if s["weight_lb"]]

    assert weights(ana) == []                               # no history yet, so no suggestion
    out = workout(client, ana, 20, "hers", prefix="ana")
    assert out["finish"]["new_bests"] == []                  # nothing of hers to beat, whatever the owner lifts
    nxt = {n["exercise_id"]: n["weight_lb"] for n in out["finish"]["next_weights"]}
    assert nxt["goblet_squat"] == 20


def test_the_coach_reads_only_that_persons_data(client, auth, member, owner_data):
    from app.coach.client import get_coach

    class Spy:
        model = "spy"
        seen = []

        def ask(self, system, payload, schema, max_tokens=4000):
            self.seen.append(json.dumps(payload, default=str))
            return {"headline": "ok", "improving": [], "stalled": [], "change": [], "suggestions": []}

    ana = member()
    app.dependency_overrides[get_coach] = Spy
    try:
        workout(client, ana, 15, "ANAS-NOTE", prefix="ana")
        client.post("/coach/reviews/weekly", headers=ana)
        hers = list(Spy.seen)
        Spy.seen.clear()
        client.post("/coach/reviews/weekly", headers=auth)
        his = list(Spy.seen)
    finally:
        app.dependency_overrides.pop(get_coach)
    assert len(hers) == 2 and all("ANAS-NOTE" in p and MARK not in p and "205.5" not in p and "47.3" not in p for p in hers)
    assert len(his) == 1 and MARK in his[0] and "47.3" in his[0] and "ANAS-NOTE" not in his[0]


def test_weekly_reviews_are_one_each(client, auth, member, owner_data):
    from datetime import datetime

    from app.config import local_tz
    from app.main import weekly_review_due, write_weekly

    ana = member("Ana")
    member("Ben")  # has never worked out: nothing to review
    workout(client, ana, 15, "hers", prefix="ana")
    days = (6 - today().weekday()) % 7
    sunday = datetime.combine(today() + timedelta(days=days), datetime.min.time(), tzinfo=local_tz()).replace(hour=19)
    with new_session(1) as db:  # the one the fixture wrote may be for this very week
        for r in db.scalars(select(CoachReview).where(CoachReview.kind == "weekly")):
            db.delete(r)
        db.commit()
    assert weekly_review_due(sunday) == [1, 2]
    write_weekly(sunday)
    assert weekly_review_due(sunday) == []
    for uid in (1, 2):
        with new_session(uid) as db:
            assert len(db.scalars(select(CoachReview).where(CoachReview.kind == "weekly")).all()) == 1


def test_one_failing_weekly_review_does_not_stop_the_next(client, auth, member, owner_data, monkeypatch):
    from datetime import datetime

    from app import main

    workout(client, member(), 15, "hers", prefix="ana")
    real = main.write_review
    monkeypatch.setattr(main, "weekly_review_due", lambda now: [1, 2])

    def flaky(db, *args, **kw):
        if db.info["user_id"] == 1:
            raise RuntimeError("boom")
        return real(db, *args, **kw)

    monkeypatch.setattr(main, "write_review", flaky)
    main.write_weekly(datetime(2026, 12, 20, 19))
    with new_session(2) as db:
        assert db.scalar(select(func.count(CoachReview.id)).where(CoachReview.kind == "weekly")) == 1


# --------------------------------------------------------------------------- the guard itself


def test_personal_tables_cannot_be_read_without_saying_whose(client, owner_data):
    with new_session() as db:
        for q in (select(SetLog), select(SetLog.reps), select(func.max(SetLog.weight_lb)),
                  select(func.count()).select_from(SessionRow),
                  select(PlanRow.id).where(PlanRow.id.in_(select(SessionRow.plan_id))),
                  update(OutsideSession).values(notes="x")):
            with pytest.raises(NoUser):
                db.execute(q)
        with pytest.raises(NoUser):
            db.get(Setting, 1)
        db.add(OutsideSession(date=today(), kind="peloton"))
        with pytest.raises(NoUser):
            db.flush()


def test_every_kind_of_query_is_limited_to_the_user(client, member, owner_data):
    member()
    with new_session(2) as db:
        assert db.scalars(select(SetLog)).all() == []
        assert db.execute(select(SetLog.reps, SessionRow.started_at).join(SessionRow)).all() == []
        assert db.scalar(select(func.max(SetLog.weight_lb))) is None
        assert db.scalar(select(func.count()).select_from(SessionRow)) == 0
        assert db.get(CoachReview, owner_data["weekly"]["id"]) is None
        assert db.execute(update(OutsideSession).values(notes="mine now")).rowcount == 0
        db.rollback()
        db.add(OutsideSession(user_id=1, date=today(), kind="peloton"))
        with pytest.raises(NoUser):
            db.flush()
    assert rows_of(1) == owner_data["rows"]


def test_bare_tables_and_giving_rows_away_are_refused(client, owner_data):
    with new_session(1) as db:
        for q in (select(SetLog.__table__), update(OutsideSession.__table__).values(notes="x")):
            with pytest.raises(NoUser):
                db.execute(q)
        db.scalars(select(OutsideSession)).first().user_id = 2
        with pytest.raises(NoUser):
            db.flush()


def test_the_same_start_sent_twice_at_once_is_one_session(client, auth):
    """The app drops a start that gets a 404, so its own repeat must not look like someone else's."""
    from concurrent.futures import ThreadPoolExecutor

    plan = client.post("/plans", headers=auth, json={"focus": "upper", "minutes": 30}).json()["id"]
    for _ in range(5):
        body = {"plan_id": plan, "id": str(uuid.uuid4())}
        with ThreadPoolExecutor(4) as pool:
            out = list(pool.map(lambda _: client.post("/sessions", headers=auth, json=body), range(4)))
        assert {r.status_code for r in out} == {201} and {r.json()["id"] for r in out} == {body["id"]}
