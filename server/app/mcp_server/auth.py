"""Who is asking.

The tools only ever call `current_user_id()`. Everything before that is the SDK's: it takes the bearer
token from the request, asks the verifier whose it is, and answers 401 itself.

For now the verifier knows temporary keys, for testing on this computer. To move to OAuth, change
`build_auth()` alone: return a verifier that checks the access token and puts the Forge Lab user id in
`subject`, with `resource_server_url` set (the SDK then serves the protected-resource metadata and
points to it from the 401) and `validate_token_resource=True`.
"""

from __future__ import annotations

from dataclasses import dataclass

import anyio.to_thread
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken, TokenVerifier
from mcp.server.auth.settings import AuthSettings

from ..auth import hash_token
from .config import get_mcp_settings
from .reader import is_active

SCOPE = "forgelab:read"
KEY_PREFIX = "flmcp_"


@dataclass(frozen=True)
class Auth:
    verifier: TokenVerifier
    settings: AuthSettings


def parse_keys(text: str) -> dict[str, int]:
    """"1:<sha-256>,2:<sha-256>" as hash -> user id. Anything malformed stops the server from starting."""
    keys: dict[str, int] = {}
    for entry in filter(None, (e.strip() for e in text.split(","))):
        uid, _, digest = entry.partition(":")
        if not uid.isdigit() or len(digest) != 64 or set(digest) - set("0123456789abcdef"):
            raise ValueError("MCP_KEYS must be <user id>:<sha-256>, comma-separated (make mcp-key)")
        if digest in keys:
            raise ValueError("MCP_KEYS has the same key twice")
        keys[digest] = int(uid)
    return keys


class KeyVerifier:
    """Temporary: one fixed key per person, kept only as a hash. No sign-in and no expiry, so local only."""

    def __init__(self, keys: dict[str, int]):
        self._keys = keys

    async def verify_token(self, token: str) -> AccessToken | None:
        uid = self._keys.get(hash_token(token)) if token.startswith(KEY_PREFIX) else None
        if uid is None or not await anyio.to_thread.run_sync(is_active, uid):
            return None
        return AccessToken(token=token, client_id="local-key", scopes=[SCOPE], subject=str(uid))


def build_auth() -> Auth:
    """The one place that says how people prove who they are."""
    return Auth(
        verifier=KeyVerifier(parse_keys(get_mcp_settings().keys)),
        # The SDK requires an issuer, but with no resource_server_url it's never shown to anyone.
        settings=AuthSettings(issuer_url="http://127.0.0.1", resource_server_url=None, required_scopes=[SCOPE]),
    )


def current_user_id() -> int:
    """The person this request is for. Never a tool argument, so a client can't ask for someone else."""
    token = get_access_token()
    if token is None or not token.subject:
        raise PermissionError("no signed-in person on this request")
    return int(token.subject)
