"""The one place Forge Lab calls the Claude API.

Every call asks for JSON that matches a schema (structured outputs), and the caller still
validates it: the model only ever proposes; the planner rules decide. Any failure (no key,
coach turned off, timeout, network, API error, refusal, cut-off or unparsable output) raises
CoachUnavailable with a short reason, and the caller falls back to the rules.

Privacy: callers send workout numbers, exercise ids and your own short notes only; no name,
email or device data.
"""

from __future__ import annotations

import json
import logging
from typing import Protocol

import anthropic

from ..config import get_settings

log = logging.getLogger("forgelab.coach")

# Models that take the server-side refusal fallback (a declined request is re-run on another
# model inside the same call). Others are called without it.
FALLBACK_PREFIXES = ("claude-opus-5", "claude-fable-5", "claude-mythos-5", "claude-sonnet-5-5")
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class CoachUnavailable(Exception):
    """The AI path can't be used for this request; `reason` is logged and stored."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


class Coach(Protocol):
    model: str

    def ask(self, system: str, payload: dict, schema: dict, max_tokens: int = 4000) -> dict: ...


class ClaudeCoach:
    def __init__(self, api_key: str, model: str, effort: str = "medium", timeout_s: float = 25.0):
        self.model = model
        self.effort = effort
        # one retry inside the timeout budget; the caller falls back after that
        self._client = anthropic.Anthropic(api_key=api_key, timeout=timeout_s, max_retries=1)

    def ask(self, system: str, payload: dict, schema: dict, max_tokens: int = 4000) -> dict:
        request = dict(
            model=self.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": json.dumps(payload, default=str)}],
            output_config={"effort": self.effort,
                           "format": {"type": "json_schema", "schema": schema}},
        )
        try:
            if self.model.startswith(FALLBACK_PREFIXES):
                resp = self._client.beta.messages.create(
                    betas=[FALLBACK_BETA], fallbacks="default", **request)
            else:
                resp = self._client.messages.create(**request)
        except anthropic.APITimeoutError as exc:
            raise CoachUnavailable("timeout") from exc
        except anthropic.AuthenticationError as exc:
            raise CoachUnavailable("API key rejected") from exc
        except anthropic.RateLimitError as exc:
            raise CoachUnavailable("rate limited") from exc
        except anthropic.APIStatusError as exc:
            raise CoachUnavailable(f"API error {exc.status_code}") from exc
        except anthropic.APIConnectionError as exc:
            raise CoachUnavailable("can't reach the Claude API") from exc
        except anthropic.AnthropicError as exc:
            raise CoachUnavailable(f"SDK error {type(exc).__name__}") from exc

        if resp.stop_reason == "refusal":
            raise CoachUnavailable("model declined")
        if resp.stop_reason == "max_tokens":
            raise CoachUnavailable("answer cut off")
        text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), None)
        if not text:
            raise CoachUnavailable("empty answer")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise CoachUnavailable("answer was not JSON") from exc
        if not isinstance(data, dict):
            raise CoachUnavailable("answer was not a JSON object")
        log.info("coach call ok model=%s in=%s out=%s", resp.model,
                 getattr(resp.usage, "input_tokens", "?"), getattr(resp.usage, "output_tokens", "?"))
        return data


def get_coach() -> Coach | None:
    """FastAPI dependency: the Claude coach when COACH_ENABLED and a key are set, else None.
    Tests override it with a fake."""
    s = get_settings()
    if not s.coach_ready:
        return None
    return ClaudeCoach(s.anthropic_api_key, s.coach_model_id, s.coach_effort, s.coach_timeout_s)


def off_reason() -> str:
    s = get_settings()
    if not s.coach_enabled:
        return "coach is off (COACH_ENABLED=false)"
    return "no ANTHROPIC_API_KEY"
