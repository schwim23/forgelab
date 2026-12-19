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


@pytest.fixture(autouse=True)
def phone_sign_in_on(monkeypatch):
    """It's off by default; the tests here turn it on."""
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "sms_sender", "fake")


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
    assert [(i["provider"], i["label"]) for i in me["identities"]] == [("apple", None)]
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


def test_the_old_device_token_can_go_once_apple_is_added(client, auth, nonce):
    """The phone and the Watch have the session by then, and it doesn't lean on the token."""
    from app.tokens import main

    n = nonce()
    new = bearer(client.post("/auth/apple", headers=auth, json={"identity_token": apple_token(n, sub="001.mike"), "nonce": n, "link": True}))
    assert new != auth and main(["revoke", "test-phone"]) == 0
    assert client.get("/me", headers=auth).status_code == 401
    me = client.get("/me", headers=new).json()
    assert me["is_owner"] and client.get("/settings", headers=new).status_code == 200
    assert [p["current"] for p in client.get("/me/sessions", headers=new).json()] == [True]
    # Apple is the only way back in now, so it can't be taken off by mistake
    assert client.delete(f"/me/identities/{me['identities'][0]['id']}", headers=new).status_code == 409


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


# --------------------------------------------------------------------------- phone


ANA = "(908) 555-0123"


@pytest.fixture
def texts():
    from app.signin.sms import fake

    fake.sent.clear()
    return fake.sent


def wait(db, seconds):
    """Makes every code that much older."""
    db.execute(text("update phone_codes set created_at = created_at - make_interval(secs => :s), "
                    "expires_at = expires_at - make_interval(secs => :s)"), {"s": seconds})
    db.commit()


LAST = {}  # the last request id for a phone, as the app keeps it


def ask(client, phone=ANA, code=None, headers=None):
    r = client.post("/auth/phone/start", json={"phone": phone, "invite_code": code}, headers=headers)
    if r.status_code == 202:
        LAST[phone] = r.json()["request_id"]
    return r


def check(client, digits, phone=ANA, headers=None, **kw):
    return client.post("/auth/phone/verify", headers=headers,
                       json={"phone": phone, "code": digits, "request_id": LAST.get(phone, "none"), **kw})


def other(digits):
    return f"{(int(digits) + 1) % 10**6:06d}"


def test_phone_first_time_then_again(client, code, texts, db):
    invite = code("Ana")
    r = ask(client, code=invite)
    assert r.status_code == 202 and r.json()["expires_in"] == 600
    to, message = texts[-1]
    assert to == "+19085550123"
    r = check(client, message[:6], invite_code=invite)
    assert r.status_code == 200, r.text
    assert [(i["provider"], i["label"]) for i in r.json()["me"]["identities"]] == [("phone", "ends in 0123")]
    wait(db, 60)
    ask(client, "+1 908-555-0123")  # the same number, written another way, and no invite now
    r = check(client, texts[-1][1][:6], request_id=LAST["+1 908-555-0123"])
    assert r.status_code == 200 and r.json()["me"]["id"] == 2


def test_a_code_works_once(client, code, texts):
    invite = code()
    ask(client, code=invite)
    digits = texts[-1][1][:6]
    assert check(client, digits, invite_code=invite).status_code == 200
    assert check(client, digits).status_code == 401


def test_five_wrong_tries_and_the_right_code_is_no_good(client, code, texts):
    invite = code()
    ask(client, code=invite)
    digits = texts[-1][1][:6]
    for i in range(5):
        r = check(client, other(digits), invite_code=invite)
        assert r.status_code == 401
        assert ("Too many tries" in r.json()["detail"]) == (i == 4)
    assert check(client, digits, invite_code=invite).status_code == 401


def test_four_wrong_tries_leave_one(client, code, texts):
    invite = code()
    ask(client, code=invite)
    digits = texts[-1][1][:6]
    for _ in range(4):
        check(client, other(digits))
    assert check(client, digits, invite_code=invite).status_code == 200


def test_guesses_sent_all_at_once_still_count(client, code, texts):
    from concurrent.futures import ThreadPoolExecutor

    invite = code()
    ask(client, code=invite)
    digits = texts[-1][1][:6]
    with ThreadPoolExecutor(8) as pool:
        out = list(pool.map(lambda _: check(client, other(digits)).status_code, range(12)))
    assert set(out) <= {401, 429}  # 429: turned away while another was being checked
    for _ in range(5):
        check(client, other(digits))
    with_right = check(client, digits, invite_code=invite)
    assert with_right.status_code == 401 and "Too many tries" in with_right.json()["detail"]


def test_a_code_runs_out_after_ten_minutes(client, code, texts, db):
    invite = code()
    ask(client, code=invite)
    wait(db, 601)
    assert check(client, texts[-1][1][:6], invite_code=invite).status_code == 401


def test_a_code_belongs_to_the_request_that_asked_for_it(client, code, texts, db):
    """A stranger asking for a member's number can't cancel the member's code or use up its tries."""
    invite = code()
    mine = ask(client, code=invite).json()["request_id"]
    wait(db, 31)
    theirs = ask(client).json()["request_id"]  # someone else, same number
    digits = texts[0][1][:6]
    for _ in range(5):
        assert check(client, other(digits), request_id=theirs).status_code == 401
    assert check(client, digits, request_id=theirs, invite_code=invite).status_code == 401
    assert check(client, digits, request_id="made-up", invite_code=invite).status_code == 401
    assert check(client, digits, request_id=mine, invite_code=invite).status_code == 200


def test_guessing_stops_for_the_day_after_fifteen(client, code, texts, db):
    invite = code()
    for _ in range(3):
        ask(client, code=invite)
        for _ in range(5):
            assert check(client, other(texts[-1][1][:6])).status_code == 401
        wait(db, 31)
    ask(client, code=invite)
    r = check(client, texts[-1][1][:6], invite_code=invite)
    assert r.status_code == 429 and "today" in r.json()["detail"]
    wait(db, 86400)
    ask(client, code=invite)
    assert check(client, texts[-1][1][:6], invite_code=invite).status_code == 200


def test_strangers_get_no_text_and_no_hint(client, code, texts):
    known = ask(client, code=code())
    stranger = ask(client, "+44 20 7946 0958")
    assert known.status_code == stranger.status_code and known.json().keys() == stranger.json().keys()
    assert [to for to, _ in texts] == ["+19085550123"]
    assert check(client, "123456", "+442079460958").status_code == 401


def test_a_right_code_with_no_invite_can_be_sent_again_with_one(client, code, texts):
    invite = code()
    ask(client, code=invite)
    digits = texts[-1][1][:6]
    assert check(client, digits).status_code == 403
    assert check(client, digits, invite_code=invite).status_code == 200


def test_codes_are_rationed(client, code, texts, db):
    invite = code()
    assert ask(client, code=invite).status_code == 202
    assert ask(client, code=invite).status_code == 429  # straight away
    for _ in range(4):
        wait(db, 31)
        assert ask(client, code=invite).status_code == 202
    wait(db, 31)
    r = ask(client, code=invite)
    assert r.status_code == 429 and "hour" in r.json()["detail"]
    assert ask(client, "908 555 0199", invite).status_code == 202  # another number isn't held up


def test_the_code_is_stored_hashed(client, code, texts, db):
    from app.models import PhoneCode

    ask(client, code=code())
    digits, row = texts[-1][1][:6], db.scalar(select(PhoneCode))
    assert digits not in row.code_hash and len(row.code_hash) == 64
    assert row.code_hash != sha256_hex(digits)


@pytest.mark.parametrize("phone", ["", "12", "555-0123", "not a phone", "+1", "+" + "9" * 16, "٩٠٨٥٥٥٠١٢٣"])
def test_numbers_that_are_not(client, phone):
    assert ask(client, phone).status_code == 422


def test_phone_is_off_unless_turned_on(client, monkeypatch):
    from app.config import Settings, get_settings

    p = client.get("/auth/providers").json()
    assert p["phone"] and p["phone_codes_in_log"]
    monkeypatch.delenv("SMS_SENDER", raising=False)
    monkeypatch.setattr(get_settings(), "sms_sender", Settings().sms_sender)
    p = client.get("/auth/providers").json()
    assert not p["phone"] and not p["phone_codes_in_log"]
    assert ask(client).status_code == 404 and check(client, "123456").status_code == 404


def test_a_member_adds_their_number(client, auth, texts):
    assert ask(client, headers=auth).status_code == 202
    r = check(client, texts[-1][1][:6], headers=auth, link=True)
    assert r.status_code == 200 and r.json()["me"]["id"] == 1


# --------------------------------------------------------------------------- Google


CLIENT = "123-abc.apps.googleusercontent.com"


@pytest.fixture
def google_on(monkeypatch):
    from app.config import get_settings

    monkeypatch.setattr(get_settings(), "google_client_id", CLIENT)


def google_token(raw, /, **claims):
    """Google puts the nonce in as it is, where Apple gets its hash."""
    return apple_token(raw, **{"iss": "https://accounts.google.com", "aud": CLIENT, "sub": "10769", "nonce": raw, **claims})


def test_google_is_off_without_a_client_id(client, nonce):
    assert client.get("/auth/providers").json()["google_client_id"] is None
    n = nonce()
    assert client.post("/auth/google", json={"id_token": google_token(n), "nonce": n}).status_code == 404


@pytest.mark.parametrize("iss", ["https://accounts.google.com", "accounts.google.com"])
def test_google_signs_in(client, code, nonce, google_on, iss):
    assert client.get("/auth/providers").json()["google_client_id"] == CLIENT
    n = nonce()
    r = client.post("/auth/google", json={"id_token": google_token(n, iss=iss), "nonce": n, "invite_code": code("Ana")})
    assert r.status_code == 200 and [i["provider"] for i in r.json()["me"]["identities"]] == ["google"]


@pytest.mark.parametrize("bad", [{"aud": "456.apps.googleusercontent.com"}, {"aud": BUNDLE}, {"nonce": "x"}, {"exp": 2},
                                 {"iss": "https://appleid.apple.com"}, {"key": OTHER_KEY}])
def test_google_tokens_that_do_not_check_out(client, code, nonce, google_on, bad):
    n = nonce()
    r = client.post("/auth/google", json={"id_token": google_token(n, **bad), "nonce": n, "invite_code": code()})
    assert r.status_code == 401


def test_the_same_id_at_two_providers_is_two_people(client, code, nonce, google_on):
    """Only the pair of provider and id means anyone."""
    n = nonce()
    a = client.post("/auth/apple", json={"identity_token": apple_token(n, sub="same"), "nonce": n, "invite_code": code("A")})
    n = nonce()
    body = {"id_token": google_token(n, sub="same"), "nonce": n}
    assert client.post("/auth/google", json=body).status_code == 403
    g = client.post("/auth/google", json={**body, "invite_code": code("G")})
    assert a.json()["me"]["id"] != g.json()["me"]["id"]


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

    for name in ("SMS_SENDER", "AUTH_DEV_LOGIN", "GOOGLE_CLIENT_ID"):
        monkeypatch.setenv(name, "")
    s = Settings()
    assert (s.sms_sender, s.auth_dev_login, s.google_client_id) == ("off", False, "")
