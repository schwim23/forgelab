"""In front of everything: limits on how often one address may ask, a small body, and a log with nothing private.

Tailscale sets X-Forwarded-For itself, over anything the caller sent, and nothing else can reach the port.
"""

from __future__ import annotations

import ipaddress
import logging
import time
from typing import Any

from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.context import CallNext, HandlerResult, ServerRequestContext
from mcp.server.transport_security import RequestBodyLimitMiddleware
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from .clients import describe

log = logging.getLogger("forgelab.mcp")
# The SDK would log what a refused tool call was told, which can repeat what was asked.
logging.getLogger("mcp.server.mcpserver.server").setLevel(logging.WARNING)

MAX_BODY = 256 * 1024
# What -> (a minute from one address, a minute from everyone). Claude's requests all come from a few addresses.
LIMITS = {"sign-in": (30, 120), "register": (10, 30), "token": (60, 600), "mcp": (300, 1200), "other": (60, 600)}


def kind_of(path: str) -> str:
    if path == "/authorize" or path.startswith("/oauth/"):
        return "sign-in"
    return {"/register": "register", "/token": "token", "/revoke": "token", "/mcp": "mcp"}.get(path, "other")


def address(scope: Scope) -> str:
    """Who's asking. An IPv6 home has a whole /64, so that counts as one."""
    said = Headers(scope=scope).get("x-forwarded-for", "").split(",")[-1].strip()
    try:
        ip = ipaddress.ip_address(said or (scope.get("client") or ("",))[0])
    except ValueError:
        return "unknown"
    return str(ipaddress.ip_network(f"{ip}/64", strict=False)) if ip.version == 6 else str(ip)


class Counter:
    def __init__(self) -> None:
        self._minute, self._counts = 0, {}

    def allow(self, kind: str, who: str) -> bool:
        minute = int(time.monotonic() // 60)
        if minute != self._minute:
            self._minute, self._counts = minute, {}
        one, everyone = LIMITS[kind]
        for key, limit in (((kind, who), one), ((kind, None), everyone)):
            self._counts[key] = self._counts.get(key, 0) + 1
            if self._counts[key] > limit:
                return False
        return True


class Gate:
    def __init__(self, app: ASGIApp):
        self.app, self.counter = RequestBodyLimitMiddleware(app, MAX_BODY), Counter()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        started, status, who = time.monotonic(), 500, address(scope)

        async def noting(message):
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            if self.counter.allow(kind_of(scope["path"]), who):
                await self.app(scope, receive, noting)
            else:
                await JSONResponse({"error": "too_many_requests"}, 429, {"Retry-After": "60"})(scope, receive, noting)
        finally:
            # The path only: what follows the ? can be a sign-in code.
            log.info("%s %.80r %s %dms from %s", scope["method"], scope["path"], status,
                     (time.monotonic() - started) * 1000, who)


async def log_tool_calls(ctx: ServerRequestContext[Any, Any], call_next: CallNext) -> HandlerResult:
    """Who used which tool. Never what they asked or what it said."""
    if ctx.method != "tools/call":
        return await call_next(ctx)
    started, outcome, token = time.monotonic(), "failed", get_access_token()
    try:
        result = await call_next(ctx)
        failed = result.get("isError") if isinstance(result, dict) else getattr(result, "is_error", False)
        outcome = "error" if failed else "ok"
        return result
    finally:
        log.info("tool=%.40r user=%s client=%s %s %dms", (ctx.params or {}).get("name"),
                 token.subject if token else None, describe(token.client_id) if token else None, outcome,
                 (time.monotonic() - started) * 1000)
