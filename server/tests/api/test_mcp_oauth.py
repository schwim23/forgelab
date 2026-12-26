"""Signing in to the MCP server, as Claude and a browser do it. Apple and claude.ai are simulated."""

import base64
import hashlib
import json
import logging
import time
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from sqlalchemy import func, select, text, update
from starlette.testclient import TestClient

from app.auth import now
from app.db import new_session
from app.mcp_server import apple_web, clients, connections, gate, store
from app.mcp_server.server import build_app
from app.models import AuthIdentity, OAuthClient, OAuthGrant, OAuthToken, User
from app.signin import apple
from tests.api.test_mcp import call, rpc

URL = "https://forge.example"
CLAUDE = "https://claude.ai/oauth/mcp-oauth-client-metadata"
BACK = "https://claude.ai/api/mcp/auth_callback"
DOCUMENT = {"client_id": CLAUDE, "client_name": "Claude", "client_uri": "https://claude.ai", "redirect_uris": [BACK],
            "grant_types": ["authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:jwt-bearer"],
            "response_types": ["code"], "token_endpoint_auth_method": "none"}
CODEX = "https://chatgpt.com/oauth/codex/client.json"  # as chatgpt.com serves it, 2026-12-25
CODEX_DOCUMENT = {"client_id": CODEX, "client_uri": "https://chatgpt.com/codex", "application_type": "native",
                  "redirect_uris": ["http://127.0.0.1/callback", "http://localhost/callback"],
                  "token_endpoint_auth_method": "none", "token_endpoint_auth_methods_supported": ["none"],
                  "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
                  "client_name": "Codex", "logo_uri": "https://persistent.oaistatic.com/sonic/misc/openai-logo.png"}
CODEX_BACK = "http://127.0.0.1:53817/callback"
CHATGPT = "https://chatgpt.com/oauth/client.json"  # ChatGPT on the web, as chatgpt.com serves it, 2026-12-25
CHATGPT_BACK = "https://chatgpt.com/connector_platform_oauth_redirect"
CHATGPT_DOCUMENT = {"client_id": CHATGPT, "client_uri": "https://chatgpt.com/",
                    "client_ip_ranges_uri": "https://openai.com/chatgpt-connectors-oauth.json",
                    "redirect_uris": [CHATGPT_BACK], "client_name": "ChatGPT",
                    "logo_uri": "https://persistent.oaistatic.com/sonic/misc/openai-logo.png",
                    "token_endpoint_auth_method": "private_key_jwt",
                    "token_endpoint_auth_methods_supported": ["none", "private_key_jwt"],
                    "grant_types": ["authorization_code", "refresh_token", "urn:ietf:params:oauth:grant-type:jwt-bearer"],
                    "response_types": ["code"], "token_endpoint_auth_signing_alg": "RS256",
                    "jwks_uri": "https://chatgpt.com/oauth/jwks.json"}
VERIFIER = "v" * 43
CHALLENGE = base64.urlsafe_b64encode(hashlib.sha256(VERIFIER.encode()).digest()).decode().rstrip("=")
APPLES = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@pytest.fixture
def claude(monkeypatch):
    """What claude.ai serves at its client id, and chatgpt.com at Codex's and ChatGPT's. Change `doc`, `codex` or
    `chatgpt`, or set `down`."""
    class Page:
        doc, codex, chatgpt, down, fetched = dict(DOCUMENT), dict(CODEX_DOCUMENT), dict(CHATGPT_DOCUMENT), False, 0
    page = Page()

    async def get(url):
        page.fetched += 1
        if page.down:
            raise httpx.ConnectError("down")
        return json.dumps({CODEX: page.codex, CHATGPT: page.chatgpt}.get(url, page.doc)).encode(), 300
    monkeypatch.setattr(clients, "_get", get)
    return page


@pytest.fixture
def at_apple(monkeypatch):
    """Apple: `sub` is who signs in there. Checks our client secret as Apple would."""
    class Apple:
        sub, claims, status, nonce, seen = "001.mike", {}, 200, None, []
    a = Apple()
    a.seen = []

    async def swap(code):
        a.seen.append(code)
        s = apple_web.get_mcp_settings()
        secret = jwt.decode(apple_web.client_secret(), apple_web._key(s).public_key(), algorithms=["ES256"],
                            audience="https://appleid.apple.com")
        assert (secret["iss"], secret["sub"]) == ("TEAM123456", "com.example.web") and secret["exp"] - secret["iat"] == 300
        if a.status != 200:
            return httpx.Response(a.status, json={"error": "invalid_grant"})
        t = int(time.time())
        return httpx.Response(200, json={"id_token": jwt.encode(
            {"iss": "https://appleid.apple.com", "aud": "com.example.web", "sub": a.sub, "iat": t, "exp": t + 600,
             "nonce": a.nonce, **a.claims}, APPLES, algorithm="RS256", headers={"kid": "k"})})
    monkeypatch.setattr(apple_web, "_swap", swap)
    monkeypatch.setattr(apple, "signing_key", lambda token: APPLES.public_key())
    return a


@pytest.fixture
def web(mcp_settings, claude, at_apple):
    """The server, with Mike (001.mike) and Ana (001.ana) in the household."""
    with new_session() as db:
        db.add(User(name="Ana"))
        db.flush()
        db.add_all([AuthIdentity(user_id=1, provider="apple", subject="001.mike"),
                    AuthIdentity(user_id=2, provider="apple", subject="001.ana")])
        db.commit()
    with TestClient(build_app(), base_url=URL, follow_redirects=False) as c:
        yield c


def query(url):
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}


def ask(c, **params):
    q = {"response_type": "code", "client_id": CLAUDE, "redirect_uri": BACK, "state": "claudes-state",
         "code_challenge": CHALLENGE, "code_challenge_method": "S256", "scope": "forgelab:read offline_access",
         "resource": f"{URL}/mcp", **params}
    return c.get("/authorize", params={k: v for k, v in q.items() if v is not None})


def consent_form(c, **params):
    r = ask(c, **params)
    assert r.status_code == 302 and r.headers["location"].startswith(f"{URL}/oauth/consent?"), r.text
    page = c.get(r.headers["location"])
    assert page.status_code == 200
    return page, {n: page.text.split(f'name="{n}" value="')[1].split('"')[0] for n in ("request", "csrf")}


def say(c, form, answer="yes", origin=URL):
    return c.post("/oauth/consent", data={**form, "answer": answer}, headers={"Origin": origin} if origin else {})


def to_apple(c, at_apple, **params):
    _, form = consent_form(c, **params)
    r = say(c, form)
    assert r.status_code == 303 and r.headers["location"].startswith("https://appleid.apple.com/auth/authorize?")
    q = query(r.headers["location"])
    at_apple.nonce = q["nonce"]
    return q


def sign_in(c, at_apple, sub="001.mike", **params):
    """All the way to Claude's callback. Returns what it's given."""
    at_apple.sub = sub
    r = c.get("/oauth/apple/callback", params={"code": "apples-code", "state": to_apple(c, at_apple, **params)["state"]})
    assert r.status_code == 303 and r.headers["location"].startswith(BACK + "?"), r.text
    return query(r.headers["location"])


def swap(c, code, **form):
    return c.post("/token", data={"grant_type": "authorization_code", "code": code, "redirect_uri": BACK,
                                  "client_id": CLAUDE, "code_verifier": VERIFIER, "resource": f"{URL}/mcp", **form})


def connect(c, at_apple, sub="001.mike"):
    r = swap(c, sign_in(c, at_apple, sub)["code"])
    assert r.status_code == 200, r.text
    return r.json()


def refresh(c, token, client_id=CLAUDE):
    return c.post("/token", data={"grant_type": "refresh_token", "refresh_token": token, "client_id": client_id})


def works(c, tokens):
    return rpc(c, "tools/list", key=tokens["access_token"]).status_code == 200


# ------------------------------------------------------------------ what the server says about itself


def test_the_metadata_is_what_claude_looks_for(web):
    r = web.get("/.well-known/oauth-protected-resource/mcp").json()
    assert (r["resource"], r["authorization_servers"], r["scopes_supported"]) == (f"{URL}/mcp", [URL], ["forgelab:read", "forgelab:write"])
    m = web.get("/.well-known/oauth-authorization-server").json()
    assert m["issuer"] == URL and m["code_challenge_methods_supported"] == ["S256"]
    assert m["client_id_metadata_document_supported"] is True and m["token_endpoint_auth_methods_supported"] == ["none"]
    assert m["authorization_response_iss_parameter_supported"] is True and "offline_access" in m["scopes_supported"]
    assert {m[f"{e}_endpoint"] for e in ("authorization", "token", "registration", "revocation")} == {
        f"{URL}/{p}" for p in ("authorize", "token", "register", "revoke")}


def test_nothing_else_answers(web):
    for path in ("/", "/health", "/docs", "/openapi.json", "/me", "/settings", "/household", "/history", "/auth/nonce",
                 "/auth/apple", "/mcp/", "/sse", "/messages/", "/.well-known/openid-configuration"):
        assert web.get(path).status_code in (307, 404) and web.post(path).status_code in (307, 404), path
    routes = {r.path for r in web.app.app.app.router.routes}
    assert routes == {"/mcp", "/.well-known/oauth-protected-resource/mcp", "/.well-known/oauth-authorization-server",
                      "/authorize", "/token", "/register", "/revoke", "/oauth/consent", "/oauth/apple/callback"}


# ------------------------------------------------------------------ signing in


def test_the_whole_way(web, at_apple):
    q = to_apple(web, at_apple)
    assert (q["client_id"], q["redirect_uri"]) == ("com.example.web", f"{URL}/oauth/apple/callback")
    assert (q["response_type"], q["response_mode"]) == ("code", "query") and "scope" not in q
    back = sign_in(web, at_apple)
    assert back["state"] == "claudes-state" and back["iss"] == URL and at_apple.seen == ["apples-code"]
    r = swap(web, back["code"])
    t = r.json()
    assert r.headers["cache-control"] == "no-store" and t["token_type"] == "Bearer" and t["expires_in"] == 1800
    assert call(web, "get_profile", t["access_token"])["name"] == "Mike"


def test_each_person_gets_their_own_token(web, at_apple):
    mike, ana = connect(web, at_apple), connect(web, at_apple, "001.ana")
    assert [call(web, "get_profile", t["access_token"])["name"] for t in (mike, ana)] == ["Mike", "Ana"]


def test_only_people_already_in_the_household(web, at_apple):
    for sub, gone in (("001.stranger", False), ("001.ana", True)):
        if gone:
            with new_session() as db:
                db.execute(update(User).where(User.id == 2).values(disabled_at=now()))
                db.commit()
        at_apple.sub = sub
        r = web.get("/oauth/apple/callback", params={"code": "c", "state": to_apple(web, at_apple)["state"]})
        assert r.status_code == 403 and "location" not in r.headers and "household" in r.text
    with new_session() as db:
        assert db.scalar(select(func.count()).select_from(User)) == 2
        assert db.scalar(select(func.count()).select_from(OAuthGrant)) == 0


@pytest.mark.parametrize("claims", [{"aud": "com.schwim23.forgelab.app"}, {"iss": "https://evil.example"},
                                    {"exp": 1}, {"nonce": "another"}, {"sub": ""}])
def test_a_bad_token_from_apple(web, at_apple, claims):
    at_apple.claims = claims
    r = web.get("/oauth/apple/callback", params={"code": "c", "state": to_apple(web, at_apple)["state"]})
    assert r.status_code == 401 and "location" not in r.headers


def test_apple_refusing_the_code_and_the_person_cancelling(web, at_apple):
    at_apple.status = 400
    assert web.get("/oauth/apple/callback",
                   params={"code": "c", "state": to_apple(web, at_apple)["state"]}).status_code == 502
    r = web.get("/oauth/apple/callback",
                params={"error": "user_cancelled_authorize", "state": to_apple(web, at_apple)["state"]})
    assert query(r.headers["location"]) == {"error": "access_denied", "state": "claudes-state", "iss": URL}


def test_apples_answer_counts_once_and_only_in_the_same_browser(web, at_apple):
    state = to_apple(web, at_apple)["state"]
    assert web.get("/oauth/apple/callback", params={"code": "c", "state": state}).status_code == 303
    assert web.get("/oauth/apple/callback", params={"code": "c", "state": state}).status_code == 400
    state = to_apple(web, at_apple)["state"]
    web.cookies.clear()
    assert web.get("/oauth/apple/callback", params={"code": "c", "state": state}).status_code == 400
    assert web.get("/oauth/apple/callback", params={"code": "c", "state": "made-up"}).status_code == 400
    assert len(at_apple.seen) == 1


# ------------------------------------------------------------------ the consent page


def test_the_page_says_who_asks_and_cannot_be_framed(web):
    page, _ = consent_form(web)
    assert "Claude" in page.text and page.text.count("claude.ai") == 2 and "can’t change or delete" in page.text
    csp = page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in csp and "default-src 'none'" in csp
    assert csp.endswith("form-action 'self' https://appleid.apple.com https://claude.ai")
    assert page.headers["x-frame-options"] == "DENY" and page.headers["cache-control"] == "no-store"
    cookie = page.headers["set-cookie"]
    assert cookie.startswith("__Host-") and all(w in cookie for w in ("Secure", "HttpOnly", "SameSite=lax", "Path=/"))


def test_saying_yes_needs_this_page_in_this_browser(web):
    _, form = consent_form(web)
    assert say(web, form, origin="https://evil.example").status_code == 400
    assert say(web, form, origin=None).status_code == 400
    assert say(web, {**form, "csrf": "x"}).status_code == 400
    kept = dict(web.cookies)
    web.cookies.clear()
    assert say(web, form).status_code == 400
    web.cookies.update(kept)
    assert say(web, form).status_code == 303
    assert say(web, form).status_code == 400  # once


def test_saying_no(web):
    _, form = consent_form(web)
    r = say(web, form, "no")
    assert r.headers["location"].startswith(BACK) and query(r.headers["location"])["error"] == "access_denied"


def test_a_clients_name_is_only_text(web, claude):
    claude.doc["client_name"] = "<script>alert(1)</script>"
    page, _ = consent_form(web)
    assert "<script" not in page.text and "&lt;script&gt;" in page.text


# ------------------------------------------------------------------ which clients


@pytest.mark.parametrize("change", [
    {"client_id": "https://claude.ai/oauth/other"}, {"client_name": ""}, {"redirect_uris": ["https://evil.example/cb"]},
    {"redirect_uris": []}, {"token_endpoint_auth_method": "private_key_jwt"}, {"client_secret": "x"}])
def test_a_client_document_that_is_wrong(web, claude, change):
    claude.doc.update(change)
    r = ask(web)
    assert r.status_code == 400 and "location" not in r.headers


@pytest.mark.parametrize("client_id", [
    "https://evil.example/oauth/client", "http://claude.ai/oauth/x", "https://claude.ai:8443/oauth/x",
    "https://claude.ai@evil.example/oauth/x", "https://claude.ai/elsewhere", "https://claude.ai/oauth/x?u=http://10.0.0.1",
    "https://claude.ai.evil.example/oauth/x", "https://127.0.0.1/oauth/x", "https://claude.ai/oauth/../x", "nobody"])
def test_only_claudes_own_pages_are_ever_fetched(web, claude, client_id):
    assert ask(web, client_id=client_id).status_code == 400 and claude.fetched == 0


# ------------------------------------------------------------------ Codex, from ChatGPT: an app on the person's computer


def test_codex_the_whole_way(web, claude, at_apple):
    page, _ = consent_form(web, client_id=CODEX, redirect_uri=CODEX_BACK)
    assert "Let Codex use" in page.text and "chatgpt.com" in page.text and "An app on this computer (127.0.0.1:53817)" in page.text
    assert page.headers["content-security-policy"].endswith("form-action 'self' https://appleid.apple.com http://127.0.0.1:53817")
    r = web.get("/oauth/apple/callback", params={
        "code": "apples-code", "state": to_apple(web, at_apple, client_id=CODEX, redirect_uri=CODEX_BACK)["state"]})
    assert r.status_code == 303 and r.headers["location"].startswith(CODEX_BACK + "?")
    code = query(r.headers["location"])["code"]
    assert swap(web, code, client_id=CODEX).status_code == 400  # not where it was sent
    tokens = swap(web, code, client_id=CODEX, redirect_uri=CODEX_BACK).json()
    assert works(web, tokens) and refresh(web, tokens["refresh_token"], CODEX).status_code == 200
    assert refresh(web, tokens["refresh_token"]).status_code == 400  # Claude can't use Codex's
    with new_session() as db:
        assert db.scalar(select(OAuthGrant.client_name).where(OAuthGrant.client_id == CODEX)) == "Codex"
    assert clients.describe(CODEX) == "chatgpt.com"


@pytest.mark.parametrize("uri", ["http://localhost/callback", "http://127.0.0.1:1/callback", "http://localhost:65535/callback"])
def test_codex_may_use_any_port_on_this_computer(web, uri):
    assert ask(web, client_id=CODEX, redirect_uri=uri).headers["location"].startswith(f"{URL}/oauth/consent?")


@pytest.mark.parametrize("uri", [
    "http://127.0.0.1:53817/other", "http://127.0.0.1:53817/callback/", "http://127.0.0.1:53817/callback?x=1",
    "https://127.0.0.1:53817/callback", "http://127.0.0.2:53817/callback", "http://[::1]:53817/callback",
    "http://me@127.0.0.1:53817/callback", "http://127.0.0.1.evil.example/callback", "http://evil.example/callback", BACK])
def test_codex_is_never_sent_anywhere_else(web, uri):
    r = ask(web, client_id=CODEX, redirect_uri=uri)
    assert r.status_code == 400 and "location" not in r.headers


@pytest.mark.parametrize("uris", [
    ["http://127.0.0.1:53817/callback"], ["https://127.0.0.1/callback"], ["http://10.0.0.1/callback"],
    ["http://127.0.0.1/callback?x=1"], ["http://127.0.0.1"]])
def test_a_codex_page_naming_anywhere_else(web, claude, uris):
    claude.codex["redirect_uris"] = uris
    assert ask(web, client_id=CODEX, redirect_uri=uris[0]).status_code == 400


def test_claude_cannot_be_sent_to_this_computer_unless_its_page_says_so(web, claude):
    assert ask(web, redirect_uri=CODEX_BACK).status_code == 400
    claude.doc["redirect_uris"] = [BACK, "http://localhost/cb"]
    clients._documents.clear()
    assert ask(web, redirect_uri="http://localhost:9/cb").status_code == 302


@pytest.mark.parametrize("client_id", [
    "https://chatgpt.com/oauth/../x", "https://chatgpt.com/oauth/./x", "https://chatgpt.com/oauth/.x",
    "https://chatgpt.com.evil.example/oauth/x.json", "https://openai.com/oauth/codex/client.json",
    "https://chatgpt.com/codex/client.json", "https://chatgpt.com:443/oauth/codex/client.json"])
def test_only_these_pages_on_chatgpt_are_fetched(web, claude, client_id):
    assert ask(web, client_id=client_id).status_code == 400 and claude.fetched == 0


# ------------------------------------------------------------------ ChatGPT on the web: from OpenAI's servers


def test_chatgpt_the_whole_way(web, claude, at_apple):
    page, _ = consent_form(web, client_id=CHATGPT, redirect_uri=CHATGPT_BACK)
    assert "Let ChatGPT use" in page.text and page.text.count("chatgpt.com") == 2
    assert page.headers["content-security-policy"].endswith("form-action 'self' https://appleid.apple.com https://chatgpt.com")
    r = web.get("/oauth/apple/callback", params={
        "code": "apples-code", "state": to_apple(web, at_apple, client_id=CHATGPT, redirect_uri=CHATGPT_BACK)["state"]})
    assert r.status_code == 303 and r.headers["location"].startswith(CHATGPT_BACK + "?")
    back = query(r.headers["location"])
    assert (back["iss"], back["state"]) == (URL, "claudes-state")  # without iss, ChatGPT stops (RFC 9207)
    assert swap(web, back["code"], client_id=CHATGPT).status_code == 400  # not where it was sent
    tokens = swap(web, back["code"], client_id=CHATGPT, redirect_uri=CHATGPT_BACK).json()
    assert works(web, tokens) and refresh(web, tokens["refresh_token"], CHATGPT).status_code == 200
    assert refresh(web, tokens["refresh_token"], CODEX).status_code == 400  # Codex can't use ChatGPT's
    with new_session() as db:
        assert db.scalar(select(OAuthGrant.client_name).where(OAuthGrant.client_id == CHATGPT)) == "ChatGPT"


@pytest.mark.parametrize("uri", [
    CHATGPT_BACK + "/", CHATGPT_BACK + "?x=1", "https://chatgpt.com/connector/oauth/abc123", "https://chatgpt.com/",
    "http://chatgpt.com/connector_platform_oauth_redirect", "https://evil.example/connector_platform_oauth_redirect",
    CODEX_BACK, BACK])
def test_chatgpt_is_never_sent_anywhere_else(web, uri):
    r = ask(web, client_id=CHATGPT, redirect_uri=uri)
    assert r.status_code == 400 and "location" not in r.headers


def test_chatgpts_callback_is_only_for_chatgpts_own_pages(web, claude):
    claude.doc["redirect_uris"] = [BACK, CHATGPT_BACK]
    assert ask(web, redirect_uri=CHATGPT_BACK).status_code == 400  # a page on claude.ai can't name it
    assert register(web, redirect_uris=[CHATGPT_BACK]).json()["error"] == "invalid_redirect_uri"


@pytest.mark.parametrize("change", [
    {"token_endpoint_auth_methods_supported": ["private_key_jwt"]}, {"token_endpoint_auth_methods_supported": "none"},
    {"token_endpoint_auth_methods_supported": None}, {"client_secret": "x"}, {"client_id": CODEX},
    {"redirect_uris": ["https://chatgpt.com/connector/oauth/abc123"]}])
def test_a_chatgpt_document_that_is_wrong(web, claude, change):
    claude.chatgpt.update(change)
    r = ask(web, client_id=CHATGPT, redirect_uri=CHATGPT_BACK)
    assert r.status_code == 400 and "location" not in r.headers


def test_the_document_is_kept_and_an_outage_at_claude_is_survived(web, claude, at_apple):
    t = connect(web, at_apple)
    assert claude.fetched == 1
    fresh, fetched, doc = clients._documents[CLAUDE]
    clients._documents[CLAUDE] = (0, fetched, doc)
    claude.down = True
    assert refresh(web, t["refresh_token"]).status_code == 200
    clients._documents[CLAUDE] = (0, fetched - clients.STALE_OK - 1, doc)
    assert ask(web).status_code == 400


def test_fetching_a_document_for_real(monkeypatch):
    """The HTTP side: size, type, status and redirects."""
    import anyio
    real, answers = httpx.AsyncClient, {
        "/oauth/ok": httpx.Response(200, json=DOCUMENT, headers={"Cache-Control": "public, max-age=300"}),
        "/oauth/forever": httpx.Response(200, json={}, headers={"Cache-Control": "max-age=99999999"}),
        "/oauth/big": httpx.Response(200, json={"a": "x" * 20_000}), "/oauth/html": httpx.Response(200, html="hi"),
        "/oauth/moved": httpx.Response(302, headers={"Location": "http://169.254.169.254/"})}
    monkeypatch.setattr(clients.httpx, "AsyncClient", lambda **kw: real(
        transport=httpx.MockTransport(lambda r: answers[r.url.path]), **kw))
    assert anyio.run(clients._get, "https://claude.ai/oauth/ok")[1] == 300
    assert anyio.run(clients._get, "https://claude.ai/oauth/forever")[1] == 3600
    for path in ("big", "html", "moved"):
        with pytest.raises(ValueError):
            anyio.run(clients._get, f"https://claude.ai/oauth/{path}")


def register(c, **body):
    return c.post("/register", json={"client_name": "Claude", "redirect_uris": [BACK],
                                     "token_endpoint_auth_method": "client_secret_post", **body})


def test_a_client_that_registers_itself_gets_no_secret_and_works(web, at_apple):
    r = register(web)
    me = r.json()
    assert r.status_code == 201 and me["token_endpoint_auth_method"] == "none" and not me.get("client_secret")
    page, _ = consent_form(web, client_id=me["client_id"])
    assert "registered itself" in page.text
    code = sign_in(web, at_apple, client_id=me["client_id"])["code"]
    assert swap(web, code).status_code == 400  # Claude's other id can't use it
    t = swap(web, code, client_id=me["client_id"]).json()
    assert works(web, t) and refresh(web, t["refresh_token"]).status_code == 400
    assert refresh(web, t["refresh_token"], me["client_id"]).status_code == 200


def test_registering_is_only_for_claudes_address_and_has_an_end(web, monkeypatch):
    for uris in (["https://evil.example/cb"], [BACK, "https://evil.example/cb"], [BACK + "/"], ["http://localhost:1/cb"]):
        assert register(web, redirect_uris=uris).json()["error"] == "invalid_redirect_uri"
    monkeypatch.setattr(store, "MAX_CLIENTS", 1)
    assert [register(web).status_code for _ in range(2)] == [201, 400]
    with new_session() as db:
        db.execute(update(OAuthClient).values(created_at=now() - timedelta(days=2)))
        db.commit()
    assert register(web).status_code == 201  # the unused one made room


# ------------------------------------------------------------------ the protocol


@pytest.mark.parametrize("change, error", [
    ({"code_challenge": None}, "invalid_request"), ({"code_challenge_method": "plain"}, "invalid_request"),
    ({"response_type": "token"}, "unsupported_response_type"), ({"scope": "forgelab:admin"}, "invalid_scope"),
    ({"resource": "https://other.example/mcp"}, "invalid_target")])
def test_a_request_that_is_wrong_goes_back_to_claude_saying_so(web, change, error):
    q = query(ask(web, **change).headers["location"])
    assert (q["error"], q["iss"], q["state"]) == (error, URL, "claudes-state")


@pytest.mark.parametrize("uri", ["https://evil.example/cb", BACK + "/", BACK + "?x=1", "https://claude.ai/"])
def test_never_sent_to_an_address_that_is_not_claudes(web, uri):
    r = ask(web, redirect_uri=uri)
    assert r.status_code == 400 and "location" not in r.headers


def test_the_code_needs_its_verifier_and_its_redirect(web, at_apple):
    code = sign_in(web, at_apple)["code"]
    assert swap(web, code, code_verifier="w" * 43).json()["error"] == "invalid_grant"
    assert swap(web, code, redirect_uri=BACK + "x").status_code == 400
    assert swap(web, "made-up").json()["error"] == "invalid_grant"
    assert swap(web, code).status_code == 200


def test_a_code_used_twice_takes_back_what_it_gave(web, at_apple):
    code = sign_in(web, at_apple)["code"]
    t = swap(web, code).json()
    assert works(web, t)
    assert swap(web, code).json()["error"] == "invalid_grant"
    assert not works(web, t) and refresh(web, t["refresh_token"]).status_code == 400


# ------------------------------------------------------------------ tokens


def test_refreshing_gives_a_new_pair_and_an_old_one_cuts_the_connection(web, at_apple):
    first = connect(web, at_apple)
    second = refresh(web, first["refresh_token"]).json()
    assert works(web, second) and second["refresh_token"] != first["refresh_token"]
    retry = refresh(web, first["refresh_token"])  # the answer got lost: fine, for a minute
    assert retry.status_code == 200 and works(web, second)
    with new_session() as db:
        db.execute(update(OAuthToken).where(OAuthToken.used_at.is_not(None)).values(used_at=now() - timedelta(minutes=2)))
        db.commit()
    assert refresh(web, first["refresh_token"]).json()["error"] == "invalid_grant"
    assert not works(web, second) and refresh(web, second["refresh_token"]).json()["error"] == "invalid_grant"


def test_someone_else_cannot_use_or_cut_a_connection(web, at_apple):
    t = connect(web, at_apple)
    other = register(web).json()["client_id"]
    assert refresh(web, t["refresh_token"], other).json()["error"] == "invalid_grant"
    assert web.post("/revoke", data={"token": t["refresh_token"], "client_id": other}).status_code == 200
    assert works(web, t)


@pytest.mark.parametrize("which", ["access_token", "refresh_token"])
def test_revoking(web, at_apple, which):
    mike, ana = connect(web, at_apple), connect(web, at_apple, "001.ana")
    assert web.post("/revoke", data={"token": mike[which], "client_id": CLAUDE}).status_code == 200
    assert not works(web, mike) and refresh(web, mike["refresh_token"]).status_code == 400 and works(web, ana)


def test_only_hashes_are_stored(web, at_apple):
    t = connect(web, at_apple)
    with new_session() as db:
        stored = " ".join(db.scalars(text("select t::text from oauth_tokens t union all select g::text from oauth_grants g")))
    assert t["access_token"] not in stored and t["refresh_token"] not in stored
    assert t["access_token"][5:] not in stored and "001.mike" not in stored


def test_the_owner_can_see_and_cut_connections(web, at_apple, capsys):
    mike, ana = connect(web, at_apple), connect(web, at_apple, "001.ana")
    assert connections.main([]) == 0
    out = capsys.readouterr().out
    assert "Mike  Claude" in out and "Ana  Claude" in out and "2 connected" in out
    assert connections.main(["off", "1"]) == 0 and not works(web, mike) and works(web, ana)
    assert connections.main(["off", "99"]) == 1 and connections.main(["what"]) == 1
    assert connections.main(["off", "all"]) == 0 and not works(web, ana)


# ------------------------------------------------------------------ limits and logs


def test_too_many_sign_ins_from_one_address(web):
    here, there = {"X-Forwarded-For": "203.0.113.5"}, {"X-Forwarded-For": "203.0.113.6"}
    codes = [web.get("/oauth/consent", headers=here).status_code for _ in range(gate.LIMITS["sign-in"][0] + 1)]
    assert set(codes[:-1]) == {400} and codes[-1] == 429
    assert web.get("/oauth/consent", headers=there).status_code == 400
    assert web.get("/.well-known/oauth-authorization-server", headers=here).status_code == 200


def test_an_address_is_the_one_tailscale_gives():
    def said(ip):
        return gate.address({"type": "http", "headers": [(b"x-forwarded-for", ip.encode())], "client": ("10.0.0.1", 1)})
    assert said("1.2.3.4, 203.0.113.5") == "203.0.113.5" and said("rubbish") == "unknown"
    assert said("2001:db8:1:2::1") == said("2001:db8:1:2:ffff::9") != said("2001:db8:1:3::1")


def test_everyones_limit(monkeypatch):
    monkeypatch.setitem(gate.LIMITS, "token", (5, 8))
    c = gate.Counter()
    assert [c.allow("token", f"203.0.113.{i}") for i in range(9)] == [True] * 8 + [False]


def test_a_big_body_is_refused(web):
    assert web.post("/register", content=b"x" * (gate.MAX_BODY + 1)).status_code == 413


def test_the_log_says_who_used_what_and_no_secrets(web, at_apple, caplog):
    with caplog.at_level(logging.INFO):
        t = connect(web, at_apple)
        call(web, "list_workouts", t["access_token"], days=3)
        rpc(web, "tools/call", {"name": "list_workouts", "arguments": {"days": 0}}, t["access_token"])
        rpc(web, "tools/call", {"name": "nope\nuser=2", "arguments": {}}, t["access_token"])
    said = "\n".join(r.getMessage() for r in caplog.records if r.name.startswith("forgelab"))
    assert "tool='list_workouts' user=1 client=claude.ai ok" in said and "client=claude.ai error" in said
    assert "nope\nuser" not in said and "signed in user=1" in said and "connected user=1" in said
    everything = "\n".join(r.getMessage() for r in caplog.records if not r.name.startswith("httpx"))
    for secret in (t["access_token"], t["refresh_token"], "apples-code", "001.mike", "claudes-state"):
        assert secret not in everything


# ------------------------------------------------------------------ starting


@pytest.mark.parametrize("env, says", [
    ({"APPLE_KEY": ""}, "MCP_APPLE_KEY"), ({"APPLE_SERVICES_ID": ""}, "MCP_APPLE_SERVICES_ID"),
    ({"APPLE_KEY": "bm90IGEga2V5"}, "isn't the .p8")])
def test_it_will_not_start_half_set_up(mcp_settings, env, says):
    mcp_settings(**env)
    with pytest.raises(RuntimeError, match=says):
        build_app()


@pytest.mark.parametrize("url", ["http://forge.example", "https://forge.example/mcp", "forge.example", "https://a.b/?x"])
def test_the_public_address_is_https_and_has_no_path(mcp_settings, url):
    mcp_settings(PUBLIC_URL=url)
    with pytest.raises(ValueError, match="MCP_PUBLIC_URL"):
        build_app()
