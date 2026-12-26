"""Which AI clients may ask to connect.

Claude's id is the address of a page it publishes about itself (a Client ID Metadata Document), so this server
fetches that page; so is ChatGPT's (Codex). Only from DOCUMENT_HOSTS, so nobody can make it fetch anything else.
A client without one can register itself.

Where a sign-in may send someone back to: an address in MCP_REDIRECT_URIS, or, for a client whose page is on one of
DOCUMENT_HOSTS and says so, an app on the person's own computer (http://127.0.0.1 or http://localhost, on whatever
port it's listening, RFC 8252). That's how Codex signs in. Or, for ChatGPT's own page on chatgpt.com, ChatGPT's
one fixed callback there (OFFICIAL_REDIRECTS). A client that registered itself gets only the first.
"""

from __future__ import annotations

import json
import logging
import re
import time
from urllib.parse import urlsplit

import anyio
import anyio.to_thread
import httpx
from mcp.server.auth.provider import RegistrationError
from mcp.shared.auth import OAuthClientInformationFull
from pydantic import ValidationError

from . import store
from .config import get_mcp_settings

log = logging.getLogger("forgelab.mcp")

SCOPE = "forgelab:read"
WRITE_SCOPE = "forgelab:write"
SCOPES = [SCOPE, WRITE_SCOPE, "offline_access"]  # the last only says "with a refresh token"
DOCUMENT_HOSTS = ("claude.ai", "chatgpt.com")  # a new one is a change to review, not a setting
DOCUMENT_PATH = re.compile(r"/oauth/[A-Za-z0-9_\-/.]{1,100}")
LOOPBACK = ("127.0.0.1", "localhost")
# Where ChatGPT on the web, which connects from OpenAI's servers, wants people sent back. Only for a document from
# that host, and only this exact address. It's the one ChatGPT uses with a server that names itself in every answer
# (RFC 9207), as this one does; its document is https://chatgpt.com/oauth/client.json.
OFFICIAL_REDIRECTS = {"chatgpt.com": frozenset({"https://chatgpt.com/connector_platform_oauth_redirect"})}
MAX_BYTES = 16_384
STALE_OK = 24 * 3600  # if claude.ai can't be reached, the last copy does for a day

NAMELESS = "An AI client"  # one that registered without a name
_documents: dict[str, tuple[float, float, OAuthClientInformationFull]] = {}  # id -> (fresh until, fetched, client)


def is_document(client_id: str) -> bool:
    u = urlsplit(client_id)
    return (u.netloc in DOCUMENT_HOSTS and client_id == f"https://{u.netloc}{u.path}"
            and bool(DOCUMENT_PATH.fullmatch(u.path)) and "/." not in u.path)


def _loopback(uri: str) -> bool:
    """An app on the person's own computer, as its page names it: no port, no query."""
    u = urlsplit(uri)
    return (u.scheme == "http" and u.netloc in LOOPBACK and u.path.startswith("/") and not u.query
            and not u.fragment and uri == f"http://{u.netloc}{u.path}")


class _Client(OAuthClientInformationFull):
    def validate_redirect_uri(self, redirect_uri):
        """Exact, as the SDK checks it, except that an app on the person's computer may use any port."""
        if redirect_uri is not None:
            r = urlsplit(str(redirect_uri))
            for named in map(str, self.redirect_uris or []):
                k = urlsplit(named)
                if (_loopback(named) and str(redirect_uri) == f"http://{r.netloc}{r.path}"
                        and r.netloc in (k.netloc, f"{k.netloc}:{r.port}") and r.path == k.path):
                    return redirect_uri
        return super().validate_redirect_uri(redirect_uri)


def _public(client_id: str, name: str, redirects: list[str]) -> OAuthClientInformationFull:
    """Every client is a public one: no secret, PKCE instead."""
    return _Client.model_validate({
        "client_id": client_id, "client_name": name, "redirect_uris": redirects, "scope": " ".join(SCOPES),
        "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
        "token_endpoint_auth_method": "none"})


def _read_document(client_id: str, body: bytes) -> OAuthClientInformationFull:
    doc = json.loads(body)
    if not isinstance(doc, dict) or doc.get("client_id") != client_id:
        raise ValueError("it isn't about this client")
    name, uris = doc.get("client_name"), doc.get("redirect_uris")
    if not isinstance(name, str) or not name.strip() or not isinstance(uris, list):
        raise ValueError("client_name or redirect_uris is missing")
    # It must be able to sign in without a secret, the only way here: its one method is "none", or "none" is among the
    # ones it lists (ChatGPT's prefers private_key_jwt but lists both, and then uses what both sides have).
    methods = doc.get("token_endpoint_auth_methods_supported")
    public = doc.get("token_endpoint_auth_method", "none") == "none" or (
        isinstance(methods, list) and "none" in methods)
    if not public or "client_secret" in doc:
        raise ValueError("it isn't a public client")
    official = OFFICIAL_REDIRECTS.get(urlsplit(client_id).netloc, frozenset())
    allowed = [u for u in uris if isinstance(u, str) and (
        u in get_mcp_settings().redirects or u in official or _loopback(u))]
    if not allowed:
        raise ValueError("none of its redirect_uris is allowed here")
    return _public(client_id, name.strip()[:80], allowed)


async def _get(url: str) -> tuple[bytes, float]:
    """The page, and how many seconds it may be kept."""
    with anyio.fail_after(6):
        async with httpx.AsyncClient(timeout=5, follow_redirects=False) as http:
            async with http.stream("GET", url, headers={"Accept": "application/json"}) as r:
                if r.status_code != 200 or "json" not in r.headers.get("content-type", ""):
                    raise ValueError(f"HTTP {r.status_code}, {r.headers.get('content-type', 'no type')[:40]}")
                body = b""
                async for part in r.aiter_bytes():
                    body += part
                    if len(body) > MAX_BYTES:
                        raise ValueError("it's too big")
                age = re.search(r"max-age=(\d{1,9})", r.headers.get("cache-control", ""))
    return body, min(max(int(age[1]) if age else 0, 60), 3600)


async def _from_document(client_id: str) -> OAuthClientInformationFull | None:
    kept = _documents.get(client_id)
    if kept and time.monotonic() < kept[0]:
        return kept[2]
    try:
        body, keep = await _get(client_id)
    except (httpx.HTTPError, TimeoutError, ValueError) as exc:
        log.warning("couldn't get the client document %s: %s", client_id, exc or type(exc).__name__)
        return kept[2] if kept and time.monotonic() < kept[1] + STALE_OK else None
    try:
        client = _read_document(client_id, body)
    except (ValueError, ValidationError) as exc:
        log.warning("refused the client document %s: %s", client_id, exc)
        _documents.pop(client_id, None)
        return None
    if len(_documents) >= 32:
        _documents.clear()
    _documents[client_id] = (time.monotonic() + keep, time.monotonic(), client)
    return client


async def get(client_id: str) -> OAuthClientInformationFull | None:
    if is_document(client_id):
        return await _from_document(client_id)
    if not re.fullmatch(r"[0-9a-f-]{36}", client_id):
        return None
    row = await anyio.to_thread.run_sync(store.load_client, client_id)
    allowed = [u for u in row.redirect_uris if u in get_mcp_settings().redirects] if row else []
    return _public(row.id, row.name, allowed) if allowed else None


async def register(client: OAuthClientInformationFull) -> None:
    """Keeps a client that registered itself, and changes what it's told to what it got: no secret."""
    uris = [str(u) for u in client.redirect_uris or []]
    if not uris or not set(uris) <= get_mcp_settings().redirects:
        raise RegistrationError("invalid_redirect_uri", "This server only connects to Claude")
    name = " ".join((client.client_name or "").split())[:80] or NAMELESS
    if not await anyio.to_thread.run_sync(store.save_client, client.client_id, name, uris):
        raise RegistrationError("invalid_client_metadata", "Too many clients have registered. Try again tomorrow")
    client.client_secret = client.client_secret_expires_at = None
    client.token_endpoint_auth_method = "none"
    client.client_name, client.scope = name, " ".join(SCOPES)
    client.grant_types, client.response_types = ["authorization_code", "refresh_token"], ["code"]


def describe(client_id: str) -> str:
    """Short, for the log."""
    return urlsplit(client_id).netloc if is_document(client_id) else client_id[:8]
