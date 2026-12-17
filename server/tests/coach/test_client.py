"""The Claude client with the API mocked: every failure becomes CoachUnavailable."""

import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app.coach.client import ClaudeCoach, CoachUnavailable

SCHEMA = {"type": "object", "properties": {"a": {"type": "string"}}, "required": ["a"],
          "additionalProperties": False}


def reply(text, stop="end_turn"):
    return SimpleNamespace(stop_reason=stop, model="m", usage=SimpleNamespace(input_tokens=1, output_tokens=1),
                           content=[SimpleNamespace(type="thinking", thinking=""),
                                    SimpleNamespace(type="text", text=text)])


class FakeMessages:
    def __init__(self, result):
        self.result, self.calls = result, []

    def create(self, **kw):
        self.calls.append(kw)
        if isinstance(self.result, Exception):
            raise self.result
        return self.result


def coach_with(result, model="claude-opus-5-5"):
    c = ClaudeCoach("sk-test", model)
    plain, beta = FakeMessages(result), FakeMessages(result)
    c._client = SimpleNamespace(messages=plain, beta=SimpleNamespace(messages=beta))
    return c, plain, beta


def test_structured_answer_comes_back_parsed_with_effort_and_schema():
    c, plain, beta = coach_with(reply(json.dumps({"a": "hi"})))
    assert c.ask("sys", {"x": 1}, SCHEMA) == {"a": "hi"}
    kw = beta.calls[0]
    assert not plain.calls
    assert kw["output_config"]["format"] == {"type": "json_schema", "schema": SCHEMA}
    assert kw["output_config"]["effort"] == "medium"
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert json.loads(kw["messages"][0]["content"]) == {"x": 1}
    assert "thinking" not in kw and "temperature" not in kw


def test_models_without_server_fallback_use_the_plain_endpoint():
    c, plain, beta = coach_with(reply('{"a": "x"}'), model="claude-haiku-5-5")
    c.ask("sys", {}, SCHEMA)
    assert plain.calls and not beta.calls
    assert "fallbacks" not in plain.calls[0]


REQ = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


@pytest.mark.parametrize("result, reason", [
    (anthropic.APITimeoutError(request=REQ), "timeout"),
    (anthropic.APIConnectionError(request=REQ), "can't reach the Claude API"),
    (anthropic.AuthenticationError("bad", response=httpx2.Response(401, request=REQ), body=None),
     "API key rejected"),
    (anthropic.RateLimitError("slow", response=httpx2.Response(429, request=REQ), body=None), "rate limited"),
    (anthropic.InternalServerError("boom", response=httpx2.Response(500, request=REQ), body=None),
     "API error 500"),
    (reply("{}", stop="refusal"), "model declined"),
    (reply('{"a": "cut', stop="max_tokens"), "answer cut off"),
    (reply("not json"), "answer was not JSON"),
    (reply("[1, 2]"), "answer was not a JSON object"),
])
def test_failures_become_a_reason_to_fall_back(result, reason):
    c, _, _ = coach_with(result)
    with pytest.raises(CoachUnavailable) as e:
        c.ask("sys", {}, SCHEMA)
    assert e.value.reason == reason


def test_get_coach_is_none_without_flag_or_key(monkeypatch):
    from app.coach import client
    from app.config import get_settings

    for enabled, key, ready in (("false", "sk-x", False), ("true", "", False), ("true", "sk-x", True)):
        monkeypatch.setenv("COACH_ENABLED", enabled)
        monkeypatch.setenv("ANTHROPIC_API_KEY", key)
        monkeypatch.setenv("COACH_MODEL", "")
        get_settings.cache_clear()
        coach = client.get_coach()
        assert (coach is not None) is ready
        if coach:
            assert coach.model == "claude-opus-5-5"
    monkeypatch.delenv("COACH_ENABLED")
    monkeypatch.setenv("RECAP_ENABLED", "true")          # the M1 name still works
    get_settings.cache_clear()
    assert get_settings().coach_enabled
    get_settings.cache_clear()
