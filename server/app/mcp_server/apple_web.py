"""Sign in with Apple in a browser. The app's own sign-in never leaves the phone; this one goes to Apple's page
and comes back with a code, which is swapped for the same kind of signed identity token.

Nothing but the Apple id is asked for: no name, no email.
"""

from __future__ import annotations

import base64
import binascii
import logging
import time
from urllib.parse import urlencode

import anyio.to_thread
import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_pem_private_key
from fastapi import HTTPException

from ..signin import apple
from .config import McpSettings, get_mcp_settings

log = logging.getLogger("forgelab.mcp")

AUTHORIZE_URL = "https://appleid.apple.com/auth/authorize"
TOKEN_URL = "https://appleid.apple.com/auth/token"
CALLBACK_PATH = "/oauth/apple/callback"


def _key(s: McpSettings) -> ec.EllipticCurvePrivateKey:
    try:
        key = load_pem_private_key(base64.b64decode(s.apple_key, validate=True), password=None)
    except (ValueError, binascii.Error) as exc:
        raise RuntimeError("MCP_APPLE_KEY isn't the .p8 file in base64 on one line") from exc
    if not isinstance(key, ec.EllipticCurvePrivateKey):
        raise RuntimeError("MCP_APPLE_KEY isn't a Sign in with Apple key")
    return key


def check_settings() -> None:
    """Stops the server from starting half set up."""
    s = get_mcp_settings()
    missing = [f"MCP_{n.upper()}" for n in ("apple_services_id", "apple_team_id", "apple_key_id", "apple_key")
               if not getattr(s, n)]
    if missing:
        raise RuntimeError(f"Set {', '.join(missing)} (server/README.md, \"MCP server\")")
    _key(s)


def redirect_uri() -> str:
    return get_mcp_settings().public_url + CALLBACK_PATH


def authorize_url(state: str, nonce: str) -> str:
    # Like the app, Apple gets the nonce's SHA-256 and puts that in the token.
    return AUTHORIZE_URL + "?" + urlencode({
        "client_id": get_mcp_settings().apple_services_id, "redirect_uri": redirect_uri(), "response_type": "code",
        "response_mode": "query", "state": state, "nonce": apple.sha256_hex(nonce)})


def client_secret() -> str:
    """Proves to Apple that this server is ours: signed with the .p8 key, good for five minutes."""
    s, now = get_mcp_settings(), int(time.time())
    return jwt.encode({"iss": s.apple_team_id, "iat": now, "exp": now + 300, "aud": apple.ISSUER,
                       "sub": s.apple_services_id}, _key(s), algorithm="ES256", headers={"kid": s.apple_key_id})


async def _swap(code: str) -> httpx.Response:
    async with httpx.AsyncClient(timeout=10, follow_redirects=False) as http:
        return await http.post(TOKEN_URL, data={
            "client_id": get_mcp_settings().apple_services_id, "client_secret": client_secret(), "code": code,
            "grant_type": "authorization_code", "redirect_uri": redirect_uri()})


async def subject(code: str, nonce: str) -> str:
    """The Apple id behind the code Apple sent back. An HTTPException, with words for the person, if it isn't good."""
    try:
        r = await _swap(code)
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Can't reach Apple to check the sign-in. Try again soon.") from exc
    try:
        answer = r.json()
    except ValueError:
        answer = {}
    token = answer.get("id_token") if isinstance(answer, dict) else None
    if r.status_code != 200 or not isinstance(token, str):
        # invalid_client means the Services ID, team, key id or key is wrong; invalid_grant, a stale code.
        log.warning("Apple refused the sign-in code: HTTP %s %.40r", r.status_code,
                    answer.get("error") if isinstance(answer, dict) else None)
        raise HTTPException(502, "Apple didn't accept the sign-in. Try again.")
    return await anyio.to_thread.run_sync(apple.subject, token, get_mcp_settings().apple_services_id, nonce)
