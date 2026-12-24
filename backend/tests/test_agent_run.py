"""Tests for the questionnaire status set by agent.run_questionnaire. No keys needed.

Run from the repo root with `python -m pytest backend/tests`.
"""

import pytest

from backend import agent


@pytest.fixture
def fake_run(monkeypatch):
    statuses = []
    qn = {"client": "Acme", "client_type": "bank", "title": "Vendor PQ", "questions": [
        {"id": i, "ordinal": i, "status": "pending"} for i in (1, 2, 3)]}
    monkeypatch.setattr(agent.db, "get_questionnaire", lambda qid: qn)
    monkeypatch.setattr(agent.db, "set_status", lambda qid, status: statuses.append(status))
    monkeypatch.setattr(agent, "load_cache", lambda: {})
    monkeypatch.setattr(agent, "answer_question", lambda q, cache: dict(
        draft_text="ok", status="auto", confidence=0.9, source="lookup", evidence={}, agent_note=None))
    monkeypatch.setattr(agent.db, "write_draft", lambda question_id, **r: None)
    return statuses


def test_full_run_ends_drafted(fake_run):
    events = list(agent.run_questionnaire(1))
    assert events[-1]["event"] == "done"
    assert fake_run == ["running", "drafted"]


def test_abandoned_run_does_not_stay_running(fake_run):
    gen = agent.run_questionnaire(1)
    assert next(gen)["event"] == "answer"
    gen.close()  # what the server does when the client disconnects mid stream
    assert fake_run[-1] == "partial"


def test_failed_write_does_not_stay_running(fake_run, monkeypatch):
    def boom(question_id, **r):
        raise RuntimeError("disk full")
    monkeypatch.setattr(agent.db, "write_draft", boom)
    with pytest.raises(RuntimeError):
        list(agent.run_questionnaire(1))
    assert fake_run[-1] == "partial"
