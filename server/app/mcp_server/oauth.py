"""Signing in to the MCP server: OAuth 2.1 as the MCP spec asks for it, with Sign in with Apple as the login.

The SDK checks the protocol (PKCE, redirects, scopes, the token endpoint). This decides who and what:

1. /authorize: the client asks. Nothing is stored in the database until someone has signed in.
2. /oauth/consent: the person sees who's asking, every time, and continues or cancels.
3. Apple, then /oauth/apple/callback: their Apple id must already belong to someone in the household. Nobody
   can join from here.
4. /token: the client swaps its code for tokens, which belong to that one person (store.py).

Sign-ins under way are kept in memory, so there can only be one of this process.
"""

from __future__ import annotations

import hmac
import logging
import secrets
import time
from dataclasses import dataclass
from urllib.parse import urlsplit

import anyio.to_thread
from fastapi import HTTPException
from mcp.server.auth.handlers.metadata import MetadataHandler
from mcp.server.auth.provider import (
    AccessToken, AuthorizationCode, AuthorizationParams, AuthorizeError, RefreshToken, TokenError, construct_redirect_uri,
)
from mcp.server.auth.routes import build_metadata, cors_middleware, create_auth_routes
from mcp.server.auth.settings import ClientRegistrationOptions, RevocationOptions
from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata, OAuthToken
from pydantic import AnyHttpUrl
from starlette.datastructures import MutableHeaders
from starlette.requests import Request
from starlette.responses import RedirectResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from ..auth import hash_token
from . import apple_web, clients, pages, store
from .clients import SCOPES, describe
from .config import get_mcp_settings

log = logging.getLogger("forgelab.mcp")

SIGN_IN_SECONDS = 600
CODE_SECONDS = 120
MAX_WAITING = 1000
CONSENT_PATH = "/oauth/consent"
# __Host-: only over HTTPS, only for this host, and a neighbour on the tailnet's domain can't set it.
CONSENT_COOKIE, SIGN_IN_COOKIE = "__Host-forgelab-consent", "__Host-forgelab-signin"


@dataclass
class SignIn:
    """One person's way through, from /authorize to the code."""
    client_id: str
    client_name: str
    params: AuthorizationParams
    ends: float
    csrf: str = ""       # on the consent page and in its cookie
    nonce: str = ""      # in Apple's token
    browser: str = ""    # in the cookie of the browser that said yes


@dataclass
class Code:
    code: AuthorizationCode
    client_name: str
    ends: float
    used: bool = False
    again: bool = False
    grant_id: int | None = None


class Waiting[T: (SignIn, Code)]:
    """Things that run out, under the hash of a secret only one side has. The oldest go if there are too many."""

    def __init__(self) -> None:
        self._items: dict[str, T] = {}

    def add(self, item: T) -> str:
        now = time.monotonic()
        for key in [k for k, v in self._items.items() if v.ends < now]:
            del self._items[key]
        while len(self._items) >= MAX_WAITING:
            del self._items[next(iter(self._items))]
        secret = secrets.token_urlsafe(32)
        self._items[hash_token(secret)] = item
        return secret

    def get(self, secret: str) -> T | None:
        item = self._items.get(hash_token(secret))
        return item if item and item.ends >= time.monotonic() else None

    def pop(self, secret: str) -> T | None:
        item = self.get(secret)
        self._items.pop(hash_token(secret), None)
        return item


def _same(a: str, b: str) -> bool:
    return bool(a) and hmac.compare_digest(a.encode(), b.encode())


def _issuer() -> str:
    return get_mcp_settings().public_url


def _back(params: AuthorizationParams, **answer: str) -> str:
    return construct_redirect_uri(str(params.redirect_uri), state=params.state, iss=_issuer(), **answer)


class ClientToken(AccessToken):
    """An access token, and the name the AI app it was given to registered with."""

    client_name: str = ""


class Provider:
    """What the SDK's OAuth endpoints ask."""

    def __init__(self) -> None:
        self.asked: Waiting[SignIn] = Waiting()     # waiting for a yes
        self.at_apple: Waiting[SignIn] = Waiting()  # said yes; the secret is Apple's `state`
        self.codes: Waiting[Code] = Waiting()

    async def get_client(self, client_id: str) -> OAuthClientInformationFull | None:
        return await clients.get(client_id)

    async def register_client(self, client_info: OAuthClientInformationFull) -> None:
        await clients.register(client_info)
        log.info("registered client=%s", describe(client_info.client_id))

    async def authorize(self, client: OAuthClientInformationFull, params: AuthorizationParams) -> str:
        resource = get_mcp_settings().resource
        if params.resource and params.resource.rstrip("/") != resource:
            raise AuthorizeError("invalid_target", f"This server is {resource}")
        waiting = SignIn(client.client_id, client.client_name or clients.NAMELESS, params,
                         time.monotonic() + SIGN_IN_SECONDS)
        return f"{_issuer()}{CONSENT_PATH}?request={self.asked.add(waiting)}"

    def new_code(self, waiting: SignIn, user_id: int) -> str:
        p = waiting.params
        entry = Code(AuthorizationCode(
            code="-", scopes=SCOPES, expires_at=time.time() + CODE_SECONDS, client_id=waiting.client_id,
            code_challenge=p.code_challenge, redirect_uri=p.redirect_uri,
            redirect_uri_provided_explicitly=p.redirect_uri_provided_explicitly,
            resource=get_mcp_settings().resource, subject=str(user_id)),
            waiting.client_name, time.monotonic() + CODE_SECONDS)
        entry.code.code = self.codes.add(entry)
        return entry.code.code

    async def load_authorization_code(self, client: OAuthClientInformationFull, code: str) -> AuthorizationCode | None:
        entry = self.codes.get(code)
        if entry is None or entry.code.client_id != client.client_id:
            return None
        if entry.used:  # twice: someone has a copy, so what it gave is taken back
            entry.again = True
            if entry.grant_id is not None:
                await anyio.to_thread.run_sync(store.revoke, entry.grant_id)
            return None
        return entry.code

    async def exchange_authorization_code(
        self, client: OAuthClientInformationFull, authorization_code: AuthorizationCode,
    ) -> OAuthToken:
        entry = self.codes.get(authorization_code.code)
        if entry is None or entry.used:
            raise TokenError("invalid_grant", "authorization code does not exist")
        entry.used = True
        code = entry.code
        pair = await anyio.to_thread.run_sync(store.open_grant, int(code.subject or 0), code.client_id,
                                              entry.client_name, code.scopes, code.resource or "")
        entry.grant_id = pair.grant_id
        if entry.again:
            await anyio.to_thread.run_sync(store.revoke, pair.grant_id)
            raise TokenError("invalid_grant", "authorization code was used twice")
        log.info("connected user=%s client=%s", code.subject, describe(code.client_id))
        return _tokens(pair, code.scopes)

    async def load_refresh_token(self, client: OAuthClientInformationFull, refresh_token: str) -> RefreshToken | None:
        found = await anyio.to_thread.run_sync(store.find_refresh, refresh_token, client.client_id)
        return found and RefreshToken(
            token=refresh_token, client_id=found.client_id, scopes=found.scopes, resource=found.resource,
            expires_at=int(found.expires_at.timestamp()), subject=str(found.user_id))

    async def exchange_refresh_token(
        self, client: OAuthClientInformationFull, refresh_token: RefreshToken, scopes: list[str],
    ) -> OAuthToken:
        pair = await anyio.to_thread.run_sync(store.rotate, refresh_token.token)
        if pair is None:
            raise TokenError("invalid_grant", "refresh token does not exist")
        return _tokens(pair, refresh_token.scopes)

    async def load_access_token(self, token: str) -> AccessToken | None:
        if not token.startswith("flma_"):
            return None
        found = await anyio.to_thread.run_sync(store.find_access, token)
        return found and ClientToken(
            client_name=found.client_name,
            token=token, client_id=found.client_id, scopes=found.scopes, resource=found.resource,
            expires_at=int(found.expires_at.timestamp()), subject=str(found.user_id))

    verify_token = load_access_token

    async def revoke_token(self, token: AccessToken | RefreshToken) -> None:
        find = store.find_access if isinstance(token, AccessToken) else (
            lambda t: store.find_refresh(t, token.client_id))
        if found := await anyio.to_thread.run_sync(find, token.token):
            await anyio.to_thread.run_sync(store.revoke, found.grant_id)
            log.info("disconnected user=%s client=%s", found.user_id, describe(found.client_id))

    # -------------------------------------------------------------- the pages

    async def consent(self, request: Request) -> Response:
        if request.method != "POST":
            request_id = request.query_params.get("request", "")
            waiting = self.asked.get(request_id)
            if waiting is None:
                return _start_again()
            waiting.csrf = secrets.token_urlsafe(32)
            registered = not clients.is_document(waiting.client_id)
            back_to = urlsplit(str(waiting.params.redirect_uri))
            page = pages.consent(
                request_id, waiting.csrf, waiting.client_name,
                "A client that registered itself" if registered else urlsplit(waiting.client_id).netloc,
                back_to.netloc if back_to.scheme == "https" else f"An app on this computer ({back_to.netloc})",
                f"'self' {_origin(apple_web.AUTHORIZE_URL)} {_origin(str(waiting.params.redirect_uri))}")
            _set_cookie(page, CONSENT_COOKIE, waiting.csrf)
            return page

        form = await request.form()
        request_id, csrf = str(form.get("request", "")), str(form.get("csrf", ""))
        waiting = self.asked.get(request_id)
        if (waiting is None or request.headers.get("origin") != _issuer() or not _same(waiting.csrf, csrf)
                or not _same(waiting.csrf, request.cookies.get(CONSENT_COOKIE, ""))):
            return _start_again()
        self.asked.pop(request_id)
        if form.get("answer") != "yes":
            answer = _go(_back(waiting.params, error="access_denied"))
        else:
            waiting.nonce, waiting.browser = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            answer = _go(apple_web.authorize_url(self.at_apple.add(waiting), waiting.nonce))
            _set_cookie(answer, SIGN_IN_COOKIE, waiting.browser)
        _drop_cookie(answer, CONSENT_COOKIE)
        return answer

    async def apple_callback(self, request: Request) -> Response:
        q = request.query_params
        waiting = self.at_apple.pop(q.get("state", ""))
        if waiting is None or not _same(waiting.browser, request.cookies.get(SIGN_IN_COOKIE, "")):
            return _start_again()
        answer = await self._after_apple(waiting, q.get("code", ""), q.get("error"))
        _drop_cookie(answer, SIGN_IN_COOKIE)
        return answer

    async def _after_apple(self, waiting: SignIn, code: str, error: str | None) -> Response:
        if error or not code:
            return _go(_back(waiting.params, error="access_denied"))
        try:
            subject = await apple_web.subject(code, waiting.nonce)
        except HTTPException as exc:
            return pages.problem(exc.detail, exc.status_code)
        who = await anyio.to_thread.run_sync(store.person, subject)
        if who is None:
            log.warning("sign-in refused: an Apple account that isn't in the household")
            return pages.problem("That Apple account isn’t in this Forge Lab household. Use the one you sign in to "
                                 "the app with.", 403)
        log.info("signed in user=%s client=%s", who[0], describe(waiting.client_id))
        return _go(_back(waiting.params, code=self.new_code(waiting, who[0])))


def _tokens(pair: store.Pair, scopes: list[str]) -> OAuthToken:
    return OAuthToken(access_token=pair.access, refresh_token=pair.refresh, token_type="Bearer",
                      expires_in=store.ACCESS_MINUTES * 60, scope=" ".join(scopes))


def _origin(url: str) -> str:
    u = urlsplit(url)
    return f"{u.scheme}://{u.netloc}"


def _go(url: str) -> Response:
    return RedirectResponse(url, 303, headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"})


def _start_again() -> Response:
    return pages.problem("This sign-in has run out, or was started in another browser. Go back to Claude and "
                         "connect again.", 400)


def _set_cookie(r: Response, name: str, value: str) -> None:
    r.set_cookie(name, value, max_age=SIGN_IN_SECONDS, path="/", secure=True, httponly=True, samesite="lax")


def _drop_cookie(r: Response, name: str) -> None:
    r.delete_cookie(name, path="/", secure=True, httponly=True, samesite="lax")


class _NamingTheIssuer:
    """The SDK sends some errors straight back to the client. They have to say who they're from too (RFC 9207)."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        async def named(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(raw=message["headers"])
                to = headers.get("location")
                if to and not to.startswith(_issuer() + CONSENT_PATH):
                    headers["location"] = construct_redirect_uri(to, iss=_issuer())
            await send(message)
        await self.app(scope, receive, named)


def build_routes(provider: Provider) -> list[Route]:
    """Everything but /mcp and its own metadata, which the SDK adds."""
    issuer = AnyHttpUrl(_issuer())
    registration = ClientRegistrationOptions(enabled=True, valid_scopes=SCOPES, default_scopes=SCOPES)
    revocation = RevocationOptions(enabled=True)
    routes = create_auth_routes(provider, issuer, client_registration_options=registration,
                                revocation_options=revocation)
    metadata = build_metadata(issuer, None, registration, revocation).model_dump(mode="json", exclude_none=True)
    metadata.update(
        issuer=_issuer(),  # compared letter for letter
        client_id_metadata_document_supported=True, authorization_response_iss_parameter_supported=True,
        token_endpoint_auth_methods_supported=["none"], revocation_endpoint_auth_methods_supported=["none"])
    out = []
    for r in routes:
        if r.path == "/.well-known/oauth-authorization-server":
            r = Route(r.path, cors_middleware(MetadataHandler(OAuthMetadata(**metadata)).handle, ["GET", "OPTIONS"]),
                      methods=["GET", "OPTIONS"])
        elif r.path == "/authorize":
            r = Route(r.path, _NamingTheIssuer(r.app), methods=["GET", "POST"])
        out.append(r)
    return out + [Route(CONSENT_PATH, provider.consent, methods=["GET", "POST"]),
                  Route(apple_web.CALLBACK_PATH, provider.apple_callback, methods=["GET"])]
