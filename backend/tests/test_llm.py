"""Tests for the Groq retry loop. No Groq key needed: the client is faked.

Run from the repo root with `python -m pytest backend/tests`.
"""

from types import SimpleNamespace

import httpx
import pytest
from groq import RateLimitError

from backend import llm


def _rate_limited(**_):
    req = httpx.Request("POST", "https://api.groq.com/openai/v1/chat/completions")
    raise RateLimitError("rate limited", response=httpx.Response(429, request=req), body=None)


def test_call_model_does_not_sleep_after_the_last_attempt(monkeypatch):
    calls, sleeps = [], []

    def create(**kwargs):
        calls.append(kwargs["model"])
        _rate_limited()

    client = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    monkeypatch.setattr(llm, "_groq", lambda: client)
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)

    with pytest.raises(RateLimitError):
        llm._call_model("some-model", [{"role": "user", "content": "hi"}])

    assert len(calls) == 3
    assert sleeps == [1.5, 3.0]
