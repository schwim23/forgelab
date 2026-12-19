"""Exercise photos: the reviewed mapping, fetching them, and who can see them."""

from pathlib import Path

import httpx
import pytest
import yaml
from starlette.testclient import TestClient

from app import photos
from app.config import get_settings
from app.exercise_library import load_rows
from tests.api.test_mcp import key_for

JPEG = b"\xff\xd8 a photo of "


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.setenv("PHOTOS_DIR", str(tmp_path))
    get_settings.cache_clear()
    yield tmp_path
    monkeypatch.undo()
    get_settings.cache_clear()


@pytest.fixture
def filled(folder):
    for name in photos.photo_map().files:
        (folder / name).parent.mkdir(exist_ok=True)
        (folder / name).write_bytes(JPEG + name.encode())
    return folder


def github(answer=lambda name: JPEG + name.encode()):
    """Stands in for GitHub; `.asked` is every address it was asked for."""
    asked = []

    def handle(request):
        asked.append(str(request.url))
        return httpx.Response(200, content=answer("/".join(request.url.path.split("/")[-2:])))
    http = httpx.Client(transport=httpx.MockTransport(handle))
    http.asked = asked
    return http


@pytest.fixture
def locked(monkeypatch):
    sums = {n: photos._digest(JPEG + n.encode()) for n in photos.photo_map().files}
    monkeypatch.setattr(photos, "checksums", lambda: sums)


# ------------------------------------------------------------------ the mapping


def test_every_move_is_matched_or_listed_as_having_none():
    m, moves = photos.photo_map(), {r["id"] for r in load_rows()}
    assert set(m.photos) | set(m.none) == moves and not set(m.photos) & set(m.none)
    assert all(m.none.values())


def test_the_checksums_go_with_the_mapping():
    assert list(photos.checksums()) == photos.photo_map().files
    assert all(len(d) == 64 for d in photos.checksums().values())


def test_a_changed_match_is_a_new_version():
    m = photos.photo_map()
    changed = photos.PhotoMap(m.commit, {**m.photos, "plank": "Crunches"}, m.none)
    assert changed.version != m.version == photos.PhotoMap(m.commit, dict(m.photos), {}).version


# ------------------------------------------------------------------ who can see them


def test_signed_in_people_get_them(client, auth, member, filled):
    for who in (auth, member()):
        listed = client.get("/exercise-photos", headers=who).json()
        assert listed == {"version": photos.photo_map().version, "exercises": list(photos.photo_map().photos), "ai": []}
        r = client.get("/exercise-photos/goblet_squat/1", headers=who)
        assert (r.status_code, r.content) == (200, JPEG + b"Goblet_Squat/1.jpg")
        assert r.headers["content-type"] == "image/jpeg" and r.headers["cache-control"] == "private, no-store"


def test_nobody_else_does(client, auth, member, filled):
    ana = member()
    assert client.delete("/household/members/2", headers=auth).status_code < 300
    for headers in ({}, {"Authorization": "Bearer flabs_wrong"}, ana):
        for path in ("/exercise-photos", "/exercise-photos/goblet_squat/0", "/exercise-photos/nothing/0"):
            assert client.get(path, headers=headers).status_code == 401


@pytest.mark.parametrize("path, status", [
    ("overhead_carry/0", 404), ("nothing/0", 404), ("Goblet_Squat/0", 404), ("..%2F..%2Fetc/0", 404),
    ("goblet_squat/2", 422), ("goblet_squat/-1", 422), ("goblet_squat/0.jpg", 422)])
def test_only_the_mapped_photos_can_be_asked_for(client, auth, filled, path, status):
    assert client.get(f"/exercise-photos/{path}", headers=auth).status_code == status


def test_before_they_are_fetched_no_move_has_any(client, auth, filled):
    (filled / "Goblet_Squat/1.jpg").unlink()
    assert not {"goblet_squat", "light_goblet_squat"} & set(
        client.get("/exercise-photos", headers=auth).json()["exercises"])
    get_settings().photos_dir = str(filled / "nowhere")
    assert client.get("/exercise-photos", headers=auth).json()["exercises"] == []
    assert client.get("/exercise-photos/plank/0", headers=auth).status_code == 404


def test_the_public_mcp_server_has_no_way_to_them(mcp_settings, filled):
    from app.mcp_server.server import build_app

    with TestClient(build_app(), base_url="https://forge.example") as c:
        for headers in ({}, {"Authorization": f"Bearer {key_for(1)}"}):
            for path in ("/exercise-photos", "/exercise-photos/goblet_squat/0", "/photos/Goblet_Squat/0.jpg"):
                assert c.get(path, headers=headers).status_code == 404


def test_only_the_api_container_has_the_photos():
    services = yaml.safe_load((Path(__file__).parents[2] / "compose.yaml").read_text())["services"]
    assert [name for name, s in services.items() if any("photos" in v for v in s.get("volumes", []))] == ["api"]


# ------------------------------------------------------------------ AI images


@pytest.fixture
def ai(filled):
    """Two moves with no photo have AI images, and one has half a pair."""
    for name in ("cobra/0", "cobra/1", "burpee/0", "burpee/1", "cat_cow/0"):
        path = filled / f"ai/{name}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(JPEG + b"ai " + name.encode())
    return filled


def test_ai_images_are_listed_apart_and_got_the_same_way(client, auth, ai):
    listed = client.get("/exercise-photos", headers=auth).json()
    assert sorted(listed["ai"]) == ["burpee", "cobra"]
    assert listed["exercises"] == list(photos.photo_map().photos)  # an app from before the label never shows them
    r = client.get("/exercise-photos/cobra/1", headers=auth)
    assert (r.status_code, r.content) == (200, JPEG + b"ai cobra/1")
    assert client.get("/exercise-photos/cobra/1").status_code == 401
    assert client.get("/exercise-photos/cat_cow/1", headers=auth).status_code == 404


def test_a_real_photo_wins_over_an_ai_image_and_only_our_moves_have_them(client, auth, ai):
    for name in ("plank", "not_a_move"):
        (ai / f"ai/{name}").mkdir()
        for pose in (0, 1):
            (ai / f"ai/{name}/{pose}.jpg").write_bytes(JPEG + b"ai")
    assert client.get("/exercise-photos/plank/0", headers=auth).content == JPEG + b"Plank/0.jpg"
    assert sorted(client.get("/exercise-photos", headers=auth).json()["ai"]) == ["burpee", "cobra"]
    assert client.get("/exercise-photos/not_a_move/0", headers=auth).status_code == 404


def test_a_new_or_changed_ai_image_is_a_new_version(filled):
    before = photos.version()
    (filled / "ai/cobra").mkdir(parents=True)
    for pose in (0, 1):
        (filled / f"ai/cobra/{pose}.jpg").write_bytes(JPEG)
    added = photos.version()
    (filled / "ai/cobra/1.jpg").write_bytes(JPEG + b"better")
    assert len({before, added, photos.version()}) == 3 and photos.version() == photos.version()


def test_fetching_leaves_ai_images_alone(ai, locked):
    (ai / "Old_Move").mkdir()
    (ai / "Old_Move/0.jpg").write_bytes(JPEG)
    had = {p: p.read_bytes() for p in (ai / "ai").rglob("*") if p.is_file()}
    assert photos.fetch(github(), ai) == (0, 1)
    assert len(had) == 5 and had == {p: p.read_bytes() for p in (ai / "ai").rglob("*") if p.is_file()}
    assert photos.AI not in photos.photo_map().photos.values()


# ------------------------------------------------------------------ fetching them


def test_fetching_gets_each_once_from_the_pinned_commit(folder, locked):
    http, files = github(), photos.photo_map().files
    assert photos.fetch(http, folder) == (len(files), 0)
    assert len(http.asked) == len(files) and all(f"/{photos.photo_map().commit}/" in u for u in http.asked)
    assert photos.with_photos() == list(photos.photo_map().photos)
    (folder / "Plank/0.jpg").write_bytes(b"broken")
    (folder / "Old_Move").mkdir()
    (folder / "Old_Move/0.jpg").write_bytes(JPEG)
    assert photos.fetch(http, folder) == (1, 1)
    assert photos.fetch(http, folder) == (0, 0)


def test_a_photo_that_is_not_the_reviewed_one_is_not_kept(folder, locked):
    with pytest.raises(ValueError, match="reviewed"):
        photos.fetch(github(lambda name: JPEG + b"something else"), folder)
    with pytest.raises(ValueError, match="JPEG"):
        photos.fetch(github(lambda name: b"<html>"), folder)
    assert not [p for p in folder.rglob("*") if p.is_file()]
