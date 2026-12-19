"""Every way of signing in, with the provider's side simulated: real signed tokens from test keys."""

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import select, text

from app.models import AuthIdentity, AuthNonce, User
from app.signin import oidc
from app.signin.oidc import sha256_hex

BUNDLE = "com.schwim23.forgelab.app"
KEY, OTHER_KEY = (rsa.generate_private_key(public_exponent=65537, key_size=2048) for _ in range(2))


@pytest.fixture(autouse=True)
def provider_keys(monkeypatch):
    """Apple's and Google's published key is KEY."""
    monkeypatch.setattr(oidc.Provider, "signing_key", lambda self, token: KEY.public_key())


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
    assert r.json()["me"] == {"id": 2, "name": "Ana", "is_owner": False,
                              "identities": [{"provider": "apple", "label": None}]}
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
    def down(self, token):
        raise jwt.PyJWKClientConnectionError("no network")

    monkeypatch.setattr(oidc.Provider, "signing_key", down)
    n = nonce()
    assert client.post("/auth/apple", json={"identity_token": apple_token(n), "nonce": n}).status_code == 503


def test_the_owner_adds_apple_to_the_account_they_have(client, auth, nonce):
    """The installed app's device token becomes a Sign in with Apple on the same account."""
    client.post("/body-weight", headers=auth, json={"client_id": "w", "date": "2026-12-18", "lb": 205})
    n = nonce()
    body = {"identity_token": apple_token(n, sub="001.mike"), "nonce": n, "link": True}
    assert client.post("/auth/apple", json=body).status_code == 401  # link to whom?
    r = client.post("/auth/apple", headers=auth, json=body)
    assert r.status_code == 200 and r.json()["me"]["is_owner"]
    assert client.get("/body-weight", headers=bearer(r)).json()[0]["lb"] == 205
    n = nonce()
    r = client.post("/auth/apple", json={"identity_token": apple_token(n, sub="001.mike"), "nonce": n})
    assert r.json()["me"]["id"] == 1


def test_a_stray_token_does_not_link_by_accident(client, auth, nonce):
    n = nonce()
    r = client.post("/auth/apple", headers=auth, json={"identity_token": apple_token(n), "nonce": n})
    assert r.status_code == 403  # a new person, so they need an invite


def test_providers_say_whats_on(client, monkeypatch):
    from app.config import get_settings

    assert client.get("/auth/providers").json()["apple"] is True
    monkeypatch.setattr(get_settings(), "apple_bundle_id", "")
    assert client.get("/auth/providers").json()["apple"] is False
    assert client.post("/auth/apple", json={"identity_token": "x", "nonce": "x"}).status_code == 404
