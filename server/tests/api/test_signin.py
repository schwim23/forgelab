"""Sign in with Apple, with Apple's side simulated: real signed tokens from test keys. And the test login."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select, text

from app.models import AuthIdentity, AuthNonce, Invite, User
from app.signin import apple
from app.signin.apple import sha256_hex

BUNDLE = "com.schwim23.forgelab.app"
KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))


@pytest.fixture(autouse=True)
def apples_key(monkeypatch):
    """Apple's published key is KEY."""
    monkeypatch.setattr(apple, "signing_key", lambda token: KEY.public_key())


@pytest.fixture
def code(client, auth):
    return lambda name=None: client.post("/household/invites", headers=auth, json={"name": name}).json()["code"]


@pytest.fixture
def nonce(client):
    def _nonce():
        r = client.post("/auth/nonce")
        assert r.status_code == 201
        return r.json()["nonce"]
    return _nonce


def apple_token(raw, /, key=KEY, alg="RS256", drop=(), **claims):
    now = int(time.time())
    body = {"iss": "https://appleid.apple.com", "aud": BUNDLE, "sub": "001.ana", "iat": now, "exp": now + 600,
            "nonce": sha256_hex(raw), **claims}
    return jwt.encode({k: v for k, v in body.items() if k not in drop}, key, algorithm=alg, headers={"kid": "k"})


def bearer(r):
    return {"Authorization": f"Bearer {r.json()['token']}"}


# --------------------------------------------------------------------------- Apple


def test_apple_first_time_with_an_invite_then_without(client, code, nonce, db):
    n = nonce()
    r = client.post("/auth/apple", json={"identity_token": apple_token(n), "nonce": n, "invite_code": code(),
                                         "name": "Ana", "device": "iPhone"})
    assert r.status_code == 200, r.text
    me = r.json()["me"]
    assert (me["id"], me["name"], me["is_owner"]) == (2, "Ana", False)
    assert [i["provider"] for i in me["identities"]] == ["apple"]
    assert client.get("/history", headers=bearer(r)).json()["sessions"] == []
    n = nonce()
    again = client.post("/auth/apple", json={"identity_token": apple_token(n), "nonce": n})
    assert again.status_code == 200 and again.json()["me"]["id"] == 2
    row = db.scalar(select(AuthIdentity))
    assert (row.provider, row.subject) == ("apple", "001.ana")


def test_apple_without_an_invite_is_refused_and_can_be_sent_again_with_one(client, code, nonce):
    """The app asks for the code only when it's needed, then sends the same sign-in again."""
    n = nonce()
    body = {"identity_token": apple_token(n), "nonce": n}
    r = client.post("/auth/apple", json=body)
    assert r.status_code == 403 and "invite-only" in r.json()["detail"]
    r = client.post("/auth/apple", json={**body, "invite_code": "NOPE"})
    assert r.status_code == 403 and "isn't right" in r.json()["detail"]
    assert client.post("/auth/apple", json={**body, "invite_code": code("Ana")}).status_code == 200


BAD = {
    "another app's": {"aud": "com.example.other"},
    "another issuer": {"iss": "https://evil.example"},
    "run out": {"iat": 1, "exp": 2},
    "another nonce": {"nonce": sha256_hex("something else")},
    "the plain nonce": {"nonce": "PLAIN"},
    "an empty subject": {"sub": ""},
    "no nonce": {"drop": ("nonce",)},
    "no expiry": {"drop": ("exp",)},
    "no subject": {"drop": ("sub",)},
    "someone else's signature": {"key": OTHER_KEY},
    "a shared-secret signature": {"key": "x" * 32, "alg": "HS256"},
    "no signature": {"key": None, "alg": "none"},
}


@pytest.mark.parametrize("why", BAD)
def test_apple_tokens_that_do_not_check_out(client, code, nonce, db, why):
    n = nonce()
    bad = {k: n if v == "PLAIN" else v for k, v in BAD[why].items()}
    r = client.post("/auth/apple", json={"identity_token": apple_token(n, **bad), "nonce": n, "invite_code": code()})
    assert r.status_code == 401, r.text
    assert len(db.scalars(select(User)).all()) == 1


def test_junk_is_a_401_not_a_500(client, nonce, monkeypatch):
    monkeypatch.undo()  # the real key lookup, which reads the token's header first
    assert client.post("/auth/apple", json={"identity_token": "junk", "nonce": nonce()}).status_code == 401


def test_a_nonce_works_once_and_only_from_this_server(client, code, nonce, db):
    n = nonce()
    body = {"identity_token": apple_token(n), "nonce": n, "invite_code": code()}
    assert client.post("/auth/apple", json=body).status_code == 200
    r = client.post("/auth/apple", json=body)
    assert r.status_code == 401 and "used already" in r.json()["detail"]
    mine = "made-up-by-the-caller"
    assert client.post("/auth/apple", json={"identity_token": apple_token(mine), "nonce": mine}).status_code == 401
    n = nonce()
    assert n not in db.scalar(select(AuthNonce.nonce_hash))
    db.execute(text("update auth_nonces set expires_at = now() - interval '1 second'"))
    db.commit()
    assert client.post("/auth/apple", json={"identity_token": apple_token(n), "nonce": n}).status_code == 401


def test_apple_out_of_reach_is_a_503(client, nonce, monkeypatch):
    def down(token):
        raise jwt.PyJWKClientConnectionError("no network")

    monkeypatch.setattr(apple, "signing_key", down)
    n = nonce()
    assert client.post("/auth/apple", json={"identity_token": apple_token(n), "nonce": n}).status_code == 503


def test_the_owner_code_makes_an_apple_id_the_owners(client, auth, nonce, db, capsys):
    """A new server's first sign-in, made on the server itself: the owner's account, with everything in it."""
    from app.owner_code import main

    client.post("/body-weight", headers=auth, json={"client_id": "w", "date": "2026-12-18", "lb": 205})
    assert main() == 0
    secret = capsys.readouterr().out.strip()
    assert secret not in db.scalar(select(Invite.code_hash))
    assert client.get("/household", headers=auth).json()["invites"] == []  # not an invite to hand out
    n = nonce()
    r = client.post("/auth/apple", json={"identity_token": apple_token(n, sub="001.mike"), "nonce": n, "invite_code": secret, "name": "X"})
    assert r.status_code == 200 and (r.json()["me"]["id"], r.json()["me"]["name"], r.json()["me"]["is_owner"]) == (1, "Mike", True)
    assert client.get("/body-weight", headers=bearer(r)).json()[0]["lb"] == 205
    n = nonce()
    assert client.post("/auth/apple", json={"identity_token": apple_token(n, sub="001.mike"), "nonce": n}).json()["me"]["id"] == 1
    n = nonce()  # once only
    assert client.post("/auth/apple", json={"identity_token": apple_token(n), "nonce": n, "invite_code": secret}).status_code == 403


def test_the_owner_code_is_not_for_a_removed_member(client, auth, code, nonce, capsys):
    from app.owner_code import main

    n = nonce()
    ana = client.post("/auth/apple", json={"identity_token": apple_token(n), "nonce": n, "invite_code": code()}).json()["me"]["id"]
    client.delete(f"/household/members/{ana}", headers=auth)
    main()
    n = nonce()
    body = {"identity_token": apple_token(n), "nonce": n, "invite_code": capsys.readouterr().out.strip()}
    assert client.post("/auth/apple", json=body).status_code == 403


def test_signing_in_while_signed_in_does_not_join_the_accounts(client, auth, nonce):
    """Not even when asked to, the way the app from before this could."""
    n = nonce()
    r = client.post("/auth/apple", headers=auth, json={"identity_token": apple_token(n), "nonce": n, "link": True})
    assert r.status_code == 403  # a new person, so they need an invite


def test_apple_is_the_only_way_in(client, auth):
    assert client.get("/auth/providers").json() == {"apple": True, "dev": False}
    for path in ("/auth/google", "/auth/phone/start", "/auth/phone/verify"):
        assert client.post(path, json={}).status_code == 404
    assert client.delete("/me/identities/1", headers=auth).status_code == 404


def test_providers_say_whats_on(client, monkeypatch):
    from app.config import get_settings

    assert client.get("/auth/providers").json()["apple"] is True
    monkeypatch.setattr(get_settings(), "apple_bundle_id", "")
    assert client.get("/auth/providers").json()["apple"] is False
    assert client.post("/auth/apple", json={"identity_token": "x", "nonce": "x"}).status_code == 404


# --------------------------------------------------------------------------- test login


def test_dev_login_is_off_by_default(client, code):
    from app.config import Settings

    assert Settings.model_fields["auth_dev_login"].default is False
    assert client.get("/auth/providers").json()["dev"] is False
    assert client.post("/auth/dev", json={"login": "ana", "invite_code": code()}).status_code == 404


def test_dev_login_still_needs_an_invite(client, code, monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "auth_dev_login", True)
    assert client.post("/auth/dev", json={"login": "ana"}).status_code == 403
    r = client.post("/auth/dev", json={"login": "ana", "invite_code": code("Ana")})
    assert r.status_code == 200 and r.json()["me"]["name"] == "Ana"
    assert client.post("/auth/dev", json={"login": "ana"}).json()["me"]["id"] == r.json()["me"]["id"]
    assert client.post("/auth/dev", json={"login": "mike", "invite_code": ""}).status_code == 403  # not the owner


def test_an_empty_line_in_env_means_the_default(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("AUTH_DEV_LOGIN", "")
    assert Settings().auth_dev_login is False
