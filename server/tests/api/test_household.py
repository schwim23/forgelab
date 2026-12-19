"""Invites, members, and your own account."""

import pytest
from fastapi import HTTPException
from sqlalchemy import select, text

from app.auth import open_session
from app.db import new_session
from app.models import AuthSession, Invite, User
from app.signin.door import enter


@pytest.fixture
def invite(client, auth):
    def _invite(name=None):
        r = client.post("/household/invites", headers=auth, json={"name": name})
        assert r.status_code == 201
        return r.json()
    return _invite


def come_in(subject, code=None, **kw):
    """Signs in with a proved test identity, as a provider would."""
    with new_session() as db:
        user, token = enter(db, "dev", subject, invite_code=code, **kw)
        return user.id, {"Authorization": f"Bearer {token}"}


def test_an_invite_lets_one_person_in_once(client, auth, invite):
    made = invite("Ana")
    assert len(made["code"]) == 11 and made["code"][5] == "-"
    uid, ana = come_in("ana", made["code"].lower().replace("-", " "), name="ignored")  # typed any old way
    me = client.get("/me", headers=ana).json()
    assert (me["id"], me["name"], me["is_owner"]) == (uid, "Ana", False)
    assert [i["provider"] for i in me["identities"]] == ["dev"]
    with pytest.raises(HTTPException) as no:
        come_in("ben", made["code"])
    assert no.value.status_code == 403 and "used already" in no.value.detail
    assert come_in("ana")[0] == uid  # next time she needs no code


def test_no_invite_no_entry(client, invite, db):
    for code in (None, "", "   ", "WRONG-CODES"):
        with pytest.raises(HTTPException) as no:
            come_in("stranger", code)
        assert no.value.status_code == 403
    assert len(db.scalars(select(User)).all()) == 1  # and nobody was made


def test_invites_expire_and_can_be_cancelled(client, auth, invite, db):
    old, cancelled = invite("Old"), invite("Cancelled")
    db.execute(text("update invites set expires_at = now() - interval '1 minute' where id = :i"), {"i": old["id"]})
    db.commit()
    assert client.delete(f"/household/invites/{cancelled['id']}", headers=auth).status_code == 204
    for made in (old, cancelled):
        with pytest.raises(HTTPException):
            come_in("ana", made["code"])
    assert client.get("/household", headers=auth).json()["invites"] == []
    assert client.delete("/household/invites/999", headers=auth).status_code == 404


def test_the_code_is_shown_once_and_stored_hashed(client, auth, invite, db):
    made = invite("Ana")
    assert made["code"] not in client.get("/household", headers=auth).text
    row = db.scalar(select(Invite))
    assert len(row.code_hash) == 64 and made["code"].replace("-", "") not in row.code_hash
    days = (row.expires_at - row.created_at).total_seconds() / 86400
    assert 6.9 < days < 7.1


def test_only_the_owner_runs_the_household(client, auth, member, invite):
    ana = member()
    pending = invite("Ben")
    for method, url in (("GET", "/household"), ("POST", "/household/invites"),
                        ("DELETE", f"/household/invites/{pending['id']}"), ("DELETE", "/household/members/1")):
        r = client.request(method, url, headers=ana, json={} if method == "POST" else None)
        assert r.status_code == 403, url
    h = client.get("/household", headers=auth).json()
    assert [(m["name"], m["is_owner"]) for m in h["members"]] == [("Mike", True), ("Ana", False)]
    assert [i["name"] for i in h["invites"]] == ["Ben"]


def test_removing_a_member_signs_them_out_and_keeps_their_data(client, auth, invite):
    uid, ana = come_in("ana", invite("Ana")["code"])
    client.post("/body-weight", headers=ana, json={"client_id": "w", "date": "2026-12-18", "lb": 140})
    assert client.delete(f"/household/members/{uid}", headers=auth).status_code == 204
    assert client.get("/me", headers=ana).status_code == 401
    with pytest.raises(HTTPException) as no:
        come_in("ana")
    assert no.value.status_code == 403
    assert client.delete(f"/household/members/{uid}", headers=auth).status_code == 404  # already gone
    assert client.delete("/household/members/1", headers=auth).status_code == 409  # not the owner
    # invited back, she's the same person with the same data
    again, ana = come_in("ana", invite("Ana")["code"])
    assert again == uid
    assert client.get("/body-weight", headers=ana).json()[0]["lb"] == 140


def test_session_tokens_are_hashed_and_revoked_on_sign_out(client, invite, db):
    _, one = come_in("ana", invite()["code"], device="iPhone")
    _, two = come_in("ana", device="iPad")
    token = one["Authorization"].removeprefix("Bearer ")
    assert token.startswith("flabs_")
    assert all(token not in (s.token_hash, s.device) for s in db.scalars(select(AuthSession)))
    listed = client.get("/me/sessions", headers=one).json()
    assert {(s["device"], s["current"]) for s in listed} == {("iPhone", True), ("iPad", False)}
    assert client.post("/auth/sign-out", headers=one).status_code == 204
    assert client.get("/me", headers=one).status_code == 401
    assert client.get("/me", headers=two).status_code == 200


def test_sign_another_phone_out_but_only_your_own(client, auth, member, invite, db):
    _, one = come_in("ana", invite()["code"], device="iPhone")
    _, two = come_in("ana", device="Lost phone")
    lost = next(s["id"] for s in client.get("/me/sessions", headers=one).json() if not s["current"])
    for other in (auth, member("Ben")):
        assert client.delete(f"/me/sessions/{lost}", headers=other).status_code == 404
    assert client.delete(f"/me/sessions/{lost}", headers=one).status_code == 204
    assert client.get("/me", headers=two).status_code == 401
    assert client.delete(f"/me/sessions/{lost}", headers=one).status_code == 404


def test_a_session_left_unused_runs_out(client, member, db):
    ana = member()
    db.execute(text("update auth_sessions set last_used_at = now() - interval '179 days'"))
    db.commit()
    assert client.get("/me", headers=ana).status_code == 200  # and using it keeps it going
    db.execute(text("update auth_sessions set last_used_at = now() - interval '181 days'"))
    db.commit()
    assert client.get("/me", headers=ana).status_code == 401


def test_the_installed_app_keeps_working_as_the_owner(client, auth):
    """Its device token, made before sign-in existed, is the owner's."""
    me = client.get("/me", headers=auth).json()
    assert me == {"id": 1, "name": "Mike", "is_owner": True, "identities": []}
    assert client.get("/history", headers=auth).status_code == 200
    assert client.post("/auth/sign-out", headers=auth).status_code == 204
    assert client.get("/me", headers=auth).status_code == 200  # the server's `make tokens` manages that one


def test_the_owner_links_a_sign_in_to_their_own_account(client, auth, token, invite):
    from app.auth import _find

    def link(headers_token, subject):
        with new_session() as db:
            return enter(db, "dev", subject, link_to=_find(db, headers_token))

    user, new = link(token, "mikes-apple-id")
    assert user.id == 1
    me = client.get("/me", headers={"Authorization": f"Bearer {new}"}).json()
    assert me["is_owner"] and [i["provider"] for i in me["identities"]] == ["dev"]
    assert come_in("mikes-apple-id")[0] == 1  # from now on it signs in by itself, no invite
    # linking from a signed-in phone replaces its token
    _, newer = link(new, "another")
    assert client.get("/me", headers={"Authorization": f"Bearer {new}"}).status_code == 401
    assert client.get("/me", headers={"Authorization": f"Bearer {newer}"}).status_code == 200
    come_in("ana", invite("Ana")["code"])
    with pytest.raises(HTTPException) as no:
        link(token, "ana")
    assert no.value.status_code == 409


def test_rename(client, member):
    ana = member()
    assert client.patch("/me", headers=ana, json={"name": "  Ana B "}).json()["name"] == "Ana B"
    for bad in ("  ", "A\x00na", "Ana\nBen"):
        assert client.patch("/me", headers=ana, json={"name": bad}).status_code == 422


def test_a_disabled_user_cannot_use_a_session_made_before(client, db):
    user = User(name="Gone")
    db.add(user)
    db.flush()
    token = open_session(db, user, "")
    user.disabled_at = user.created_at
    db.commit()
    assert client.get("/me", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_old_phones_stay_signed_out_when_someone_is_invited_back(client, auth, invite, db):
    """Even a session that slipped in while they were being removed."""
    uid, _ = come_in("ana", invite()["code"])
    client.delete(f"/household/members/{uid}", headers=auth)
    late = open_session(db, db.get(User, uid), "slipped in")
    db.commit()
    come_in("ana", invite()["code"])
    assert client.get("/me", headers={"Authorization": f"Bearer {late}"}).status_code == 401


def test_removing_and_signing_in_take_turns(client, auth, invite):
    """Signing in waits for a removal under way, then is refused."""
    from concurrent.futures import ThreadPoolExecutor

    from app.signin.door import lock_user, sign_out_everywhere

    uid, _ = come_in("ana", invite()["code"])
    with ThreadPoolExecutor(1) as pool, new_session() as removing:
        user = lock_user(removing, uid)
        attempt = pool.submit(come_in, "ana")
        with pytest.raises(TimeoutError):
            attempt.result(timeout=0.5)
        user.disabled_at = user.created_at
        sign_out_everywhere(removing, uid)
        removing.commit()
        with pytest.raises(HTTPException) as no:
            attempt.result(timeout=5)
    assert no.value.status_code == 403


def test_a_phone_signed_out_meanwhile_cannot_link(client, invite):
    from app.auth import _find

    _, ana = come_in("ana", invite()["code"])
    with new_session() as db:
        who = _find(db, ana["Authorization"].removeprefix("Bearer "))
        assert client.post("/auth/sign-out", headers=ana).status_code == 204
        with pytest.raises(HTTPException) as no:
            enter(db, "dev", "another", link_to=who)
    assert no.value.status_code == 401


def test_remove_a_way_to_sign_in_and_whoever_used_it(client, auth, token, invite, member):
    """A stolen token could add a stranger's sign-in; this takes it out again, with their phone."""
    from app.auth import _find

    with new_session() as db:
        _, strangers = enter(db, "dev", "stranger", link_to=_find(db, token))
    strangers = {"Authorization": f"Bearer {strangers}"}
    assert client.get("/me", headers=strangers).json()["is_owner"]
    added = client.get("/me", headers=auth).json()["identities"][0]["id"]
    assert client.delete(f"/me/identities/{added}", headers=member()).status_code == 404
    assert client.delete(f"/me/identities/{added}", headers=auth).status_code == 204
    assert client.get("/me", headers=strangers).status_code == 401
    with pytest.raises(HTTPException):
        come_in("stranger")


def test_your_only_way_in_stays(client, invite):
    _, ana = come_in("ana", invite()["code"])
    only = client.get("/me", headers=ana).json()["identities"][0]["id"]
    assert client.delete(f"/me/identities/{only}", headers=ana).status_code == 409
    assert client.get("/me", headers=ana).status_code == 200


def test_a_used_invite_cannot_be_cancelled(client, auth, invite):
    made = invite()
    come_in("ana", made["code"])
    assert client.delete(f"/household/invites/{made['id']}", headers=auth).status_code == 404


def test_eight_people_with_one_code(invite):
    from concurrent.futures import ThreadPoolExecutor

    code = invite()["code"]

    def attempt(i):
        try:
            return come_in(f"person-{i}", code)[0]
        except HTTPException as no:
            return no.status_code

    with ThreadPoolExecutor(8) as pool:
        out = list(pool.map(attempt, range(8)))
    assert out.count(403) == 7
