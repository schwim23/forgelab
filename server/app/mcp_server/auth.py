"""Who is asking.

The tools only ever call `current_user_id()`, or `writing_user_id()` if they save things. Everything before that is the SDK's: it takes the bearer
token from the request, asks the verifier whose it is, and answers 401 itself.

`build_auth()` is the one place that says how people prove who they are: OAuth, in oauth.py.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import TokenVerifier
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver.exceptions import ToolError
from starlette.routing import Route

from . import apple_web, oauth
from .clients import SCOPE, WRITE_SCOPE
from .config import get_mcp_settings


@dataclass(frozen=True)
class Auth:
    verifier: TokenVerifier
    settings: AuthSettings
    routes: list[Route] = field(default_factory=list)  # the sign-in's own pages


def build_auth() -> Auth:
    apple_web.check_settings()
    s, provider = get_mcp_settings(), oauth.Provider()
    return Auth(
        verifier=provider,
        settings=AuthSettings(issuer_url=s.public_url, resource_server_url=s.resource, validate_token_resource=True,
                              required_scopes=[SCOPE], scopes_supported=[SCOPE, WRITE_SCOPE]),
        routes=oauth.build_routes(provider))


def current_user_id() -> int:
    """The person this request is for. Never a tool argument, so a client can't ask for someone else."""
    token = get_access_token()
    if token is None or not token.subject:
        raise PermissionError("no signed-in person on this request")
    return int(token.subject)


def writing_user_id() -> int:
    """The same, if they agreed to saving. Connections made before there was any agreed only to reading."""
    user_id, token = current_user_id(), get_access_token()
    if WRITE_SCOPE not in token.scopes:
        raise ToolError("This connection was made for reading only. To build and save things, they need to disconnect "
                        "Forge Lab in Claude's connector settings and connect it again.")
    return user_id
