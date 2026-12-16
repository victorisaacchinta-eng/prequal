"""Tests for the memory log limit and the retain retry queue. No Hindsight or Groq keys needed.

Run from the repo root with `python -m pytest backend/tests`.
"""

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

from backend import agent, main


@pytest.mark.parametrize("limit", [0, -1, 201])
def test_memory_log_rejects_out_of_range_limit(limit):
    resp = TestClient(main.app).get(f"/api/memory/log?limit={limit}")
    assert resp.status_code == 422


@pytest.mark.parametrize("limit", [1, 60, 200])
def test_memory_log_accepts_limit_in_range(limit):
    resp = TestClient(main.app).get(f"/api/memory/log?limit={limit}")
    assert resp.status_code == 200
    assert len(resp.json()["events"]) <= limit


class _FlakyMemory:
    def __init__(self, fail: bool):
        self.fail = fail
        self.calls = []

    def retain(self, content, *, context=None, timestamp=None, tags=None, document_id=None):
        if self.fail:
            raise RuntimeError("memory down")
        self.calls.append(timestamp)


def _question():
    return {"client": "Acme", "questionnaire_title": "Vendor PQ", "text": "Turnover?",
            "questionnaire_slug": "acme"}


def test_retry_keeps_review_time(monkeypatch):
    queue = []
    monkeypatch.setattr(agent.db, "queue_retain", queue.append)
    monkeypatch.setattr(agent.db, "pop_pending_retains", lambda: [queue.pop(0) for _ in list(queue)])

    down = _FlakyMemory(fail=True)
    monkeypatch.setattr(agent.mem, "get_memory", lambda: down)
    before = datetime.utcnow()
    agent.retain_review(_question(), "Rs 4.2 crore", None)
    after = datetime.utcnow()
    assert len(queue) == 1
    reviewed_at = datetime.fromisoformat(queue[0]["timestamp"])
    assert before <= reviewed_at <= after

    up = _FlakyMemory(fail=False)
    monkeypatch.setattr(agent.mem, "get_memory", lambda: up)
    assert agent.flush_pending_retains() == 1
    assert up.calls == [reviewed_at]


def test_retry_of_old_row_without_timestamp_uses_now(monkeypatch):
    old_row = {"content": "x", "context": "c", "tags": ["review"]}
    monkeypatch.setattr(agent.db, "pop_pending_retains", lambda: [old_row])
    monkeypatch.setattr(agent.db, "queue_retain", lambda p: pytest.fail("should not requeue"))
    up = _FlakyMemory(fail=False)
    monkeypatch.setattr(agent.mem, "get_memory", lambda: up)
    before = datetime.utcnow()
    assert agent.flush_pending_retains() == 1
    assert before <= up.calls[0] <= datetime.utcnow()


def _no_memory():
    raise RuntimeError("HINDSIGHT_API_KEY is not set.")


def test_review_is_queued_when_memory_client_cannot_be_created(monkeypatch):
    queue = []
    monkeypatch.setattr(agent.db, "queue_retain", queue.append)
    monkeypatch.setattr(agent.mem, "get_memory", _no_memory)
    agent.retain_review(_question(), "Rs 4.2 crore", "audited figure")
    assert len(queue) == 1
    assert "Rs 4.2 crore" in queue[0]["content"]


def test_flush_puts_rows_back_when_memory_client_cannot_be_created(monkeypatch):
    rows = [{"content": "a", "tags": ["review"]}, {"content": "b", "tags": ["review"]}]
    queue = []
    monkeypatch.setattr(agent.db, "pop_pending_retains", lambda: list(rows))
    monkeypatch.setattr(agent.db, "queue_retain", queue.append)
    monkeypatch.setattr(agent.mem, "get_memory", _no_memory)
    with pytest.raises(RuntimeError):
        agent.flush_pending_retains()
    assert queue == rows
