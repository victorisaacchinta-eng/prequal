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


@pytest.fixture
def temp_db(tmp_path, monkeypatch):
    monkeypatch.setattr(agent.db, "DB_PATH", str(tmp_path / "test.db"))
    agent.db.init_db()


def _queued():
    return [p for _, p in agent.db.pending_retains()]


def _question():
    return {"client": "Acme", "questionnaire_title": "Vendor PQ", "text": "Turnover?",
            "questionnaire_slug": "acme"}


def test_retry_keeps_review_time(monkeypatch, temp_db):
    down = _FlakyMemory(fail=True)
    monkeypatch.setattr(agent.mem, "get_memory", lambda: down)
    before = datetime.utcnow()
    agent.retain_review(_question(), "Rs 4.2 crore", None)
    after = datetime.utcnow()
    queue = _queued()
    assert len(queue) == 1
    reviewed_at = datetime.fromisoformat(queue[0]["timestamp"])
    assert before <= reviewed_at <= after

    up = _FlakyMemory(fail=False)
    monkeypatch.setattr(agent.mem, "get_memory", lambda: up)
    assert agent.flush_pending_retains() == 1
    assert up.calls == [reviewed_at]
    assert _queued() == []


def test_retry_of_old_row_without_timestamp_uses_now(monkeypatch, temp_db):
    agent.db.queue_retain({"content": "x", "context": "c", "tags": ["review"]})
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


def test_flush_keeps_rows_when_memory_client_cannot_be_created(monkeypatch, temp_db):
    rows = [{"content": "a", "tags": ["review"]}, {"content": "b", "tags": ["review"]}]
    for row in rows:
        agent.db.queue_retain(row)
    monkeypatch.setattr(agent.mem, "get_memory", _no_memory)
    with pytest.raises(RuntimeError):
        agent.flush_pending_retains()
    assert _queued() == rows


def test_flush_route_says_why_it_failed(monkeypatch, temp_db):
    agent.db.queue_retain({"content": "a"})
    monkeypatch.setattr(agent.mem, "get_memory", _no_memory)
    resp = TestClient(main.app, raise_server_exceptions=False).post("/api/memory/flush")
    assert resp.status_code == 502
    assert "HINDSIGHT_API_KEY is not set" in resp.json()["detail"]
    assert len(_queued()) == 1


class _Killed(BaseException):
    """Stands in for the process dying: the flush loop's `except Exception` does not catch it."""


@pytest.mark.parametrize("error, left", [(RuntimeError, ["b"]), (_Killed, ["b", "c"])])
def test_flush_only_drops_rows_that_were_sent(monkeypatch, temp_db, error, left):
    class FailsOnB(_FlakyMemory):
        def retain(self, content, **kwargs):
            if content == "b":
                raise error("stopped at b")

    for content in "abc":
        agent.db.queue_retain({"content": content})
    monkeypatch.setattr(agent.mem, "get_memory", lambda: FailsOnB(fail=False))
    if error is _Killed:
        with pytest.raises(_Killed):
            agent.flush_pending_retains()
    else:
        assert agent.flush_pending_retains() == 2
    assert [p["content"] for p in _queued()] == left
