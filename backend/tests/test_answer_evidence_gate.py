"""The gate between the interview assessor's output and a stored score."""

import asyncio

import pytest

from app.ai_interview import service
from app.ai_interview.dto import AnswerAssessment
from app.ai_interview.service import _build_competency_scores, _evidence_is_acceptable

ANSWER = "I added a bounded retry with jitter and alerted on the dead-letter queue."


def _assessment(score, quote):
    return AnswerAssessment(score=score, evidence_quote=quote, summary="Assessed.", next_difficulty=1)


def test_exact_quote_is_accepted():
    assert _evidence_is_acceptable(_assessment(8, "bounded retry with jitter"), ANSWER, 6.0)


def test_invented_quote_is_rejected_even_with_a_low_score():
    assert not _evidence_is_acceptable(_assessment(1, "I used a circuit breaker"), ANSWER, 6.0)


def test_non_answer_can_be_scored_low_without_a_quote():
    """The prompt asks for an empty quote here; "No idea" is too short to quote at all."""
    assert _evidence_is_acceptable(_assessment(0, ""), "No idea", 6.0)


@pytest.mark.parametrize("score", [6.0, 9.5])
def test_passing_score_without_a_quote_is_rejected(score):
    assert not _evidence_is_acceptable(_assessment(score, ""), ANSWER, 6.0)


def _turn(score, quote):
    return {
        "competency_key": "reliability",
        "state": "ASSESSED",
        "phase": "TECHNICAL",
        "difficulty": 2,
        "assessment": {"score": score, "evidence_quote": quote, "summary": "Assessed."},
    }


POLICY = {"competencies": [{"key": "reliability", "label": "Reliability", "weight": 1}]}


def test_unquoted_non_answer_still_lowers_the_competency_score():
    """Dropping it from the average would reward a candidate for not answering."""
    row = _build_competency_scores(POLICY, [_turn(8, "bounded retry with jitter"), _turn(0, "")])[0]
    assert row["score"] == 4.0
    assert "bounded retry with jitter" in row["evidence"]
    assert "No quotable evidence" in row["evidence"]


def test_competency_with_no_assessed_turns_stays_unscored():
    assert _build_competency_scores(POLICY, [])[0]["score"] is None


def test_non_answer_is_recorded_instead_of_sending_the_interview_to_review(monkeypatch):
    applied, failures = [], []
    context = {
        "state": "ANSWER_QUEUED", "answer_text": "No idea", "policy_snapshot": POLICY,
        "competency_key": "reliability", "role": "Backend Engineer", "phase": "TECHNICAL",
        "difficulty": 2, "question_text": "How do retries fail?", "prior_turns": [],
    }

    async def assess_answer(**_kwargs):
        return _assessment(0, ""), "{}"

    monkeypatch.setattr(service.interview_db, "get_answer_context", lambda *_: context)
    monkeypatch.setattr(service.interview_db, "apply_answer_assessment", lambda *args: applied.append(args))
    monkeypatch.setattr(service.interview_db, "mark_job_failure", lambda *args: failures.append(args))
    monkeypatch.setattr(service.llm, "assess_answer", assess_answer)

    asyncio.run(service.assess_application_answer(1, 2))

    assert failures == []
    assert applied[0][2]["score"] == 0


def test_quote_survives_typography_and_whitespace_changes():
    answer = "We didn\u2019t page anyone \u2014 the alert\nwas   routed to the dead-letter queue."
    quote = "didn't page anyone - the alert was routed"
    assert _evidence_is_acceptable(_assessment(8, quote), answer, 6.0)


def test_paraphrase_or_case_change_is_still_rejected():
    assert not _evidence_is_acceptable(_assessment(8, "Bounded Retry With Jitter"), ANSWER, 6.0)
    assert not _evidence_is_acceptable(_assessment(8, "added retries with jitter"), ANSWER, 6.0)
