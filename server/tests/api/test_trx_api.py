"""TRX through the API and the MCP server: the checkbox, who it changes, and the step that ticks it for the home gym."""

import pytest
from sqlalchemy import select

from app import home_kit
from app.db import new_session
from app.exercise_library import load_rows
from app.mcp_server import workout
from app.models import EquipmentProfile
from app.photos import photo_map
from tests.api.test_coach_api import DAY, FakeCoach
from tests.api.test_mcp import ANA, OWNER, call, key_for, mcp, rpc, settings  # noqa: F401
from tests.api.test_mcp_write import make_gym

TRX = {r["id"] for r in load_rows() if "TRX" in r["equipment"]}
SCOPES = ("forgelab:read", "forgelab:write")


def profiles():
    with new_session() as db:
        return {r.id: (r.name, r.items, r.notes, r.created_by, r.updated_at) for r in db.scalars(select(EquipmentProfile))}


def ids(plan):
    return {i for p in plan["plan"]["parts"] for s in p["steps"]
            for i in (s.get("exercise_id"), *(o["exercise_id"] for o in s["swap_options"])) if i}


def planned(client, who, profile="home"):
    """Every move in a few days' plans, swaps included."""
    out = set()
    for focus in ("upper", "lower", "full", "core"):
        for day in range(1, 6):
            r = client.post("/plans", headers=who, json={"focus": focus, "minutes": 45, "profile": profile,
                                                          "date": f"2026-12-{day:02}"})
            assert r.status_code in (200, 201), r.text
            out |= ids(r.json())
    return out


def test_the_step_changes_only_the_home_gym(client, auth, member, capsys):
    ana = member("Ana")
    for who, name in ((auth, "hotel"), (ana, "cabin")):
        body = {"name": name, "items": {"dumbbells": {"min_lb": 5, "max_lb": 50}, "bench": "flat"}}
        assert client.put(f"/profiles/{name}", headers=who, json=body).status_code == 200
    before = profiles()
    assert not TRX & planned(client, auth)  # the update alone changes nobody's workouts
    assert home_kit.main(["trx"]) == 0 and "now has" in capsys.readouterr().out
    after = profiles()
    assert {k: v for k, v in after.items() if k != "home"} == {k: v for k, v in before.items() if k != "home"}
    was, now = before["home"][1], after["home"][1]
    assert now == {**was, "trx": True, "gear": [*was["gear"], "TRX suspension straps"]}
    assert home_kit.main(["trx"]) == 0 and "already had" in capsys.readouterr().out and profiles() == after
    assert TRX & planned(client, auth) and not TRX & planned(client, auth, "hotel")
    assert not TRX & planned(client, ana, "cabin")


def test_the_step_says_so_when_it_cannot(capsys):
    with new_session() as db:
        db.delete(db.get(EquipmentProfile, "home"))
        db.commit()
    assert home_kit.main(["trx"]) == 1 and "Nothing changed" in capsys.readouterr().err
    assert home_kit.main(["sauna"]) == 2 and home_kit.main([]) == 2 and profiles() == {}


def test_gear_that_names_it_already_is_left_alone():
    with new_session() as db:
        row = db.get(EquipmentProfile, "home")
        row.items = {**row.items, "gear": ["My TRX Pro"]}
        db.commit()
    assert home_kit.main(["trx"]) == 0
    assert profiles()["home"][1]["gear"] == ["My TRX Pro"] and profiles()["home"][1]["trx"]


def test_an_app_from_before_the_checkbox_does_not_clear_it(client, auth):
    url, old = "/profiles/hotel", {"name": "Hotel", "items": {"bench": "flat"}}
    assert client.put(url, headers=auth, json=old).json()["items"]["trx"] is False
    new = {"name": "Hotel", "items": {"bench": "flat", "trx": True}}
    assert client.put(url, headers=auth, json=new).json()["items"]["trx"] is True
    assert client.put(url, headers=auth, json=old).json()["items"]["trx"] is True
    new["items"]["trx"] = False
    assert client.put(url, headers=auth, json=new).json()["items"]["trx"] is False


def test_describing_a_gym_reads_it(client, auth):
    r = client.post("/profiles/describe", headers=auth, json={"text": "a TRX and a treadmill"}).json()
    assert r["items"]["trx"] and not r["items"]["bands"] and "trx" not in r["unclear"]


def test_from_claude(mcp, monkeypatch, member, client, auth):  # noqa: F811
    monkeypatch.setattr(workout, "get_coach", lambda: FakeCoach([DAY]))
    member()
    key, hers = key_for(OWNER, SCOPES), key_for(ANA, SCOPES)
    tool = next(t for t in rpc(mcp, "tools/list", {}, key).json()["result"]["tools"] if t["name"] == "create_equipment_profile")
    assert "trx" in str(tool["inputSchema"]) and "trx" in tool["description"]
    done = make_gym(mcp, key, name="Garage", equipment={"trx": True, "bench": "flat"})
    assert done["status"] == "saved" and done["profile"]["equipment"]["trx"] is True
    make_gym(mcp, hers, name="Cabin", equipment={"bench": "flat"})

    def built(who, **args):
        out = call(mcp, "build_workout", who, minutes=45, **args)
        return {m["name"] for s in out["sections"] for m in s["moves"]}, out
    for focus in ("upper", "lower", "full", "core"):
        assert any(n.startswith("TRX") for n in built(key, location="Garage", focus=focus)[0]), focus
        assert not any("TRX" in n for n in built(hers, location="Cabin", focus=focus)[0])
        assert not any("TRX" in n for n in built(key, focus=focus)[0])  # home, which nobody has ticked
    names, out = built(key, location="Garage", focus="full", limits="no TRX today")
    assert not any("TRX" in n for n in names) and out["kept_out"]
    assert not any("TRX" in n for n in built(hers, location="Cabin", lifts=["TRX row"])[0])


@pytest.mark.parametrize("move", sorted(TRX))
def test_each_works_without_a_picture(move):
    assert move in photo_map().none and move not in photo_map().photos
