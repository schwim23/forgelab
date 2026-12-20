"""What was built in for the owner is now in their settings, and nobody else gets any of it."""

import json
import re
from datetime import timedelta
from pathlib import Path

import pytest

from app.coach.client import get_coach
from app.config import today
from app.main import app
from tests.api.test_isolation import workout
from tests.helpers import migration_0008

M = migration_0008()
PROGRAM = json.loads(M.OWNER["program"])
ALL = ["strength", "endurance", "calorie_burn"]
# Words that are only ever the owner's.
WORDS = ("Alpha Fit", "Peloton", "Mike", "March", "2027-03-14", "2026-12-21", "three point five", "eight percent",
         "seven point two", "10 to 15 lb")
SPEEDS = {v for zone in M.PACE_ZONES.values() for v in zone}


class Spy:
    """The coach, mocked: keeps what it was sent and answers nothing much."""
    model = "spy"

    def __init__(self):
        self.seen = []

    def ask(self, system, payload, schema, max_tokens=4000):
        self.seen.append((system, payload))
        if "intensity" in schema["properties"]:
            s = payload["rules_suggestion"]
            return {"focus": s["focus"], "intensity": s["intensity"], "strength": [], "circuit": [], "reason": "ok"}
        return {"headline": "ok", "improving": [], "stalled": [], "change": [], "suggestions": []}


@pytest.fixture
def spy():
    s = Spy()
    app.dependency_overrides[get_coach] = lambda: s
    yield s
    app.dependency_overrides.pop(get_coach, None)


def put(client, who, **body):
    r = client.put("/settings", headers=who, json=body)
    assert r.status_code == 200, r.text
    return r.json()


def none_of_his(what):
    text = json.dumps(what, default=str)
    text = text.replace("March in place", "")  # a warm-up move, not the month his program starts
    assert [w for w in WORDS if w in text] == []


def test_the_owner_has_what_was_built_in(client, auth):
    s = client.get("/settings", headers=auth).json()
    assert s["pace_zones"] == M.PACE_ZONES
    assert s["goals"] == ["strength", "calorie_burn"] and s["goals_set"]
    assert s["program"] == PROGRAM and PROGRAM["ends"] == "2027-03-14"
    assert (s["rest_weekday"], s["weekday_minutes"], s["weekend_minutes"], s["incline_pct"]) == (6, 45, 60, 8)
    assert (s["full_body_class"], s["cardio_class"], s["equipment_profile"]) == ("Alpha Fit", "Peloton", "home")


def test_a_new_person_starts_from_general_settings(client, member):
    s = client.get("/settings", headers=member()).json()
    none_of_his(s)
    assert s["goals"] == [] and not s["goals_set"] and s["program"] is None
    assert s["max_hr"] is None and s["rest_weekday"] is None and s["body_weight_lb"] is None
    assert s["weekday_minutes"] == s["weekend_minutes"] == 45
    assert (s["full_body_class"], s["cardio_class"]) == ("Group class", "Cardio")
    assert not {v for z in s["pace_zones"].values() for v in z} & SPEEDS - {7.0}  # the top of one, the top of another


@pytest.mark.parametrize("goals", [None, ALL])
def test_a_new_person_gets_nothing_of_the_owners(client, auth, member, spy, goals):
    """Settings, recommendation, plans and their spoken lines, coach prompts, reviews and export."""
    workout(client, auth, 55, "his", prefix="mike")
    put(client, auth, max_hr=183, body_weight_lb=204.5)
    spy.seen.clear()
    ana = member()
    if goals:
        put(client, ana, goals=goals)
    day = today().isoformat()
    for kind in ("alpha_fit", "peloton"):
        client.post("/outside", headers=ana, json={"date": day, "kind": kind})
    client.post("/outside", headers=ana, json={"date": (today() + timedelta(days=1)).isoformat(), "kind": "alpha_fit"})
    seen = [client.get("/settings", headers=ana).json(), client.get("/recommendation", headers=ana).json(),
            client.get("/export/workouts.csv", headers=ana).text]
    speeds = set()
    for focus in ("upper", "lower", "full", "core"):
        for intensity in ("easier", "standard", "harder"):
            p = client.post("/plans", headers=ana, json={"focus": focus, "minutes": 60, "intensity": intensity}).json()
            seen.append(p)
            speeds |= {s["target_mph"] for part in p["plan"]["parts"] for s in part["steps"] if s["target_mph"]}
    assert speeds and not speeds & SPEEDS
    workout(client, ana, 15, "hers", prefix="ana")
    seen.append(client.post("/coach/day", headers=ana, json={"minutes": 45}).json())
    seen.append(client.post("/coach/reviews/weekly", headers=ana).json())
    assert len(spy.seen) == 3  # her session review, her day, her week
    for system, payload in spy.seen:
        none_of_his(system)
        none_of_his({k: v for k, v in payload.items() if k != "catalog"})
        assert payload["person"]["goals"] == (["get stronger", "build endurance", "burn calories"] if goals else [])
        assert "program" not in payload["person"] and payload["person"]["max_heart_rate"] is None
        assert "204.5" not in json.dumps(payload) and "183" not in json.dumps(payload["person"])
    none_of_his(seen)


def test_different_goals_change_the_plan_and_the_prompt(client, auth, member, spy):
    ana = member()
    put(client, ana, goals=ALL)
    ask = {"focus": "upper", "minutes": 60, "seed": 5}

    def parts(who):
        return {p["kind"]: p["minutes"] for p in client.post("/plans", headers=who, json=ask).json()["plan"]["parts"]}
    his, hers = parts(auth), parts(ana)
    assert his["strength"] > hers["strength"] and hers["finisher"] > his["finisher"]
    put(client, ana, goals=["endurance"])
    endurance = parts(ana)
    assert endurance["finisher"] > hers["finisher"] and endurance["strength"] < hers["strength"]
    assert parts(auth) == his  # hers are hers

    for who in (auth, ana):
        client.post("/coach/day", headers=who, json={"minutes": 45})
        client.post("/coach/reviews/weekly", headers=who)
    people = [payload["person"] for _, payload in spy.seen]
    assert [p["goals"] for p in people] == [["get stronger", "burn calories"]] * 2 + [["build endurance"]] * 2
    assert all(p["program"]["name"] == "12 weeks to March" for p in people[:2])
    assert people[0]["treadmill_mph"] == M.PACE_ZONES != people[2]["treadmill_mph"]


def test_the_plain_rules_review_follows_the_goals(client, auth, member):
    ana = member()
    put(client, ana, goals=ALL)
    reviews = {}
    for name, who in (("his", auth), ("hers", ana)):
        workout(client, who, 20, name, prefix=name)
        reviews[name] = client.post("/coach/reviews/weekly", headers=who).json()
    assert any("miles run" in x for x in reviews["hers"]["improving"])
    assert not any("miles run" in x for x in reviews["his"]["improving"])


def test_settings_can_all_be_changed(client, auth, member):
    ana = member()
    client.put("/profiles/hotel", headers=auth, json={"name": "Hotel", "items": {"bench": "flat"}})
    new = {"goals": ["calorie_burn", "endurance"], "program": {"name": "Spring 10K", "ends": "2099-05-01"},
           "weekday_minutes": 30, "weekend_minutes": 60, "incline_pct": 6, "full_body_class": "Bootcamp",
           "cardio_class": "Spin", "equipment_profile": "hotel", "body_weight_lb": 140.5, "max_hr": 178, "rest_weekday": 2}
    s = put(client, ana, **new)
    assert s["goals"] == ["endurance", "calorie_burn"] and s["goals_set"]
    assert s["program"] == {"name": "Spring 10K", "starts": None, "ends": "2099-05-01", "notes": ""}
    assert {k: s[k] for k in new if k not in ("goals", "program")} == {k: v for k, v in new.items() if k not in ("goals", "program")}
    assert [w["lb"] for w in client.get("/body-weight", headers=ana).json()] == [140.5]
    assert client.get("/body-weight", headers=auth).json() == []
    assert client.get("/settings", headers=auth).json()["equipment_profile"] == "home"
    # left alone, cleared, and a profile that's gone
    s = put(client, ana, program=None, goals=None, full_body_class=None)
    assert s["program"] is None and s["goals"] == ["endurance", "calorie_burn"] and s["full_body_class"] == "Bootcamp"
    client.delete("/profiles/hotel", headers=auth)
    assert client.get("/settings", headers=ana).json()["equipment_profile"] == "home"


@pytest.mark.parametrize("bad", [
    {"goals": []}, {"goals": ["get rich"]}, {"weekday_minutes": 50}, {"incline_pct": 40}, {"full_body_class": " "},
    {"full_body_class": "a\nb"}, {"equipment_profile": "nowhere"}, {"body_weight_lb": 5}, {"program": {"name": ""}},
    {"program": {"name": "x", "starts": "2027-02-01", "ends": "2027-01-01"}}])
def test_settings_that_make_no_sense(client, auth, bad):
    before = client.get("/settings", headers=auth).json()
    assert client.put("/settings", headers=auth, json=bad).status_code == 422
    assert client.get("/settings", headers=auth).json() == before


def test_a_finished_program_is_not_told_to_the_coach(client, auth, spy):
    put(client, auth, program={"name": "Last year", "ends": "2025-12-31"})
    client.post("/coach/reviews/weekly", headers=auth)
    assert "program" not in spy.seen[0][1]["person"]


def test_none_of_the_owners_numbers_are_in_the_source():
    """Code, prompts and seed data. Migrations and tests may name them; app ids aren't personal."""
    root = Path(__file__).parents[2]
    files = [p for d in ("app", "seed", "shared") for p in (root / d).rglob("*") if p.suffix in (".py", ".yaml", ".yml")]
    assert len(files) > 25 and any(p.name == "exercises.yaml" for p in files)
    pairs = [rf"{lo:g}(\.0)?\s*(,|to|-|–)\s*{hi:g}(\.0)?(?![\d.])" for lo, hi in M.PACE_ZONES.values()]
    his = re.compile("|".join([r"alpha fit", r"\bmike\b", r"schwimmer", r"12[- ]week", r"to march", r"2027-03", r"2026-12",
                               r"three point five", r"eight percent", r"landice", r"l890", r"inspire", r"sport exp",
                               r"\b20[345](\.\d)?\s*lb", *pairs]), re.I)
    found = [f"{p.relative_to(root)}:{n}: {line.strip()}" for p in files
             for n, line in enumerate(p.read_text().splitlines(), 1) if his.search(line)]
    assert found == []
