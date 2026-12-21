"""Tests for the certificate guardrail in agent.apply_guardrails. No Hindsight or Groq keys needed.

Run from the repo root with `python -m pytest backend/tests`.
"""

import pytest

from backend import agent, llm

EVIDENCE = [{"id": "e1", "text": "Site checklist and two-stage handover inspection."}]
CACHE = {
    "documents": {
        "iso_9001": {"name": "ISO 9001 certificate", "status": "not_held"},
        "udyam_certificate": {"name": "Udyam (MSME) registration certificate", "status": "not_held"},
    }
}


def _verdict(text: str) -> dict:
    draft = llm.DraftResult(tool="submit_answer", text=text, confidence=0.9, evidence_ids=["e1"])
    return agent.apply_guardrails({"type": "free_text"}, draft, EVIDENCE, CACHE)


@pytest.mark.parametrize("text", [
    # A negation later in the sentence, about something else, used to cancel the claim.
    "We are ISO 9001 certified and have not had a single quality incident.",
    "We are ISO 9001 certified, with no outstanding audit findings.",
    # A negated mention in one sentence does not cover a positive one in the next.
    "We do not have a quality manual. We are ISO 9001 certified.",
    "We do not hold ISO 9001 yet. Our ISO 9001 certificate is attached.",
    # Nor does one before a contrastive word in the same sentence.
    "We do not hold ISO 14001, but we are ISO 9001 certified.",
    "We do not hold ISO 14001, however, we are ISO 9001 certified.",
    "We do not hold ISO 14001, although we are ISO 9001 certified.",
    "We do not hold ISO 14001 though we are ISO 9001 certified.",
])
def test_positive_claim_of_a_missing_certificate_goes_to_review(text):
    verdict = _verdict(text)
    assert verdict["status"] == "needs_review"
    assert "ISO 9001 positively" in verdict["agent_note"]


@pytest.mark.parametrize("text", [
    "We do not hold ISO 9001.",
    "We do not hold ISO 14001, ISO 9001 or any other certification.",
    "We follow a written site checklist but do not hold ISO 9001.",
    "We are not, however, ISO 9001 certified.",
    "No. We follow a written site checklist but are not ISO 9001 certified.",
    "Registered under the Telangana Shops and Establishments Act since 2013. Not registered under Udyam.",
    "We follow a written site checklist and a two-stage handover inspection.",
])
def test_negated_or_absent_claim_stays_auto(text):
    verdict = _verdict(text)
    assert verdict["status"] == "auto", verdict["agent_note"]
