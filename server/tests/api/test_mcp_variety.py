"""build_workout after real logged workouts: nothing from the last ones comes back unless they ask for it, and one person's
workouts never change another's."""

import pytest

from app.mcp_server import workout
from tests.api.test_claude_workouts import run, saved, steps
from tests.api.test_coach_api import DAY, FakeCoach
from tests.api.test_mcp import ANA, OWNER, call, key_for, mcp, settings  # noqa: F401

SCOPES = ("forgelab:read", "forgelab:write")


@pytest.fixture
def key():
    return key_for(OWNER, SCOPES)


@pytest.fixture(autouse=True)
def rules(monkeypatch):
    monkeypatch.setattr(workout, "get_coach", lambda: None)


def worked(out):
    return {m["name"] for s in out["sections"] if s["kind"] in ("strength", "circuit") for m in s["moves"]
            if m["type"] in ("lift", "hold")}


def mains(out):
    """The main lifts: every other lift in the strength block is a core move for the rests."""
    block = next(s for s in out["sections"] if s["kind"] == "strength")
    first = [True] + [m["type"] == "rest" for m in block["moves"][:-1]]
    return [m["name"] for m, main in zip(block["moves"], first) if main]


def do(client, auth, key, mcp, **ask):  # noqa: F811
    """Build one, save it and do it on the phone."""
    out = call(mcp, "build_workout", key, minutes=45, save=True, **ask)
    run(client, auth, next(p for p in saved(client, auth) if p["id"] == out["workout_id"]))
    return out


def test_the_next_workouts_are_different(client, auth, mcp, key):  # noqa: F811
    first = do(client, auth, key, mcp, focus="upper")
    second = do(client, auth, key, mcp, focus="upper")
    third = call(mcp, "build_workout", key, minutes=45, focus="upper")
    assert not worked(first) & worked(second)
    assert not (worked(first) | worked(second)) & {*mains(third)}
    assert call(mcp, "build_workout", key, minutes=45)["focus"] != "upper"  # left open, it's other muscles


def test_the_coach_is_told_and_cannot_bring_them_back(client, auth, mcp, key, monkeypatch):  # noqa: F811
    first = do(client, auth, key, mcp, focus="upper")
    done = steps(client.get(f"/plans/{first['workout_id']}", headers=auth).json(), "strength")[0]
    fake = FakeCoach([{**DAY, "strength": [done["exercise_id"]], "circuit": []}])
    monkeypatch.setattr(workout, "get_coach", lambda: fake)
    out = call(mcp, "build_workout", key, minutes=45)
    assert out["built_by"] == "ai" and out["focus"] != "upper" and done["name"] not in worked(out)


def test_what_they_ask_for_wins(client, auth, mcp, key):  # noqa: F811
    first = do(client, auth, key, mcp, focus="upper")
    again = mains(first)[0]
    out = call(mcp, "build_workout", key, minutes=45, focus="upper", lifts=[again, "zercher squat"], run_type="steady",
               run_mph=5.5, avoid=["plank"])
    assert out["focus"] == "upper" and again in mains(out)
    assert not worked(first) & (worked(out) - {again})  # what they left open still changes
    assert [m["mph"] for s in out["sections"] if s["kind"] == "run" for m in s["moves"]] == [5.5]
    assert not any("plank" in m.lower() for m in worked(out))
    assert len(out["couldnt_do"]) == 1 and out["couldnt_do"][0].startswith("zercher squat")
    # a main lift's area, by its field
    out = call(mcp, "build_workout", key, minutes=45, focus="upper", strength_areas=["horizontal_push"])
    assert out["couldnt_do"] == [] and not {*mains(out)} & worked(first)


def test_one_persons_workouts_do_not_change_anothers(client, auth, member, mcp, key):  # noqa: F811
    ana = member()
    hers = key_for(ANA, SCOPES)
    asks = [{"minutes": 45}, {"minutes": 45, "focus": "upper"}, {"minutes": 30, "focus": "full"}]
    before = [call(mcp, "build_workout", hers, **a)["sections"] for a in asks]
    rec = client.get("/recommendation", headers=ana).json()
    mine = call(mcp, "build_workout", key, **asks[1])["sections"]
    for _ in range(2):
        do(client, auth, key, mcp, focus="upper")
    assert [call(mcp, "build_workout", hers, **a)["sections"] for a in asks] == before
    assert client.get("/recommendation", headers=ana).json() == rec
    assert call(mcp, "build_workout", key, **asks[1])["sections"] != mine  # the owner's own did change
