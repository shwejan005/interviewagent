"""Tests for the eval that measures the interview assessor's judgement.

An eval is only useful if it fails bad judges, so most of these tests run a
deliberately broken assessor and check that the gate stops it.
"""

import asyncio
import copy

import pytest

from app.ai_interview.dto import AnswerAssessment
from app.evaluation import answer_eval
from app.evaluation.answer_eval import (
    grade_trial,
    load_answer_dataset,
    release_gate,
    run_answer_eval,
    sign_test_p,
    wilson_interval,
)
from app.evaluation.eval_selfcheck import BROKEN_ASSESSORS, reference_assessor
from app.evaluation.runner import AgentOutputError, AgentTimeoutError

DATASET = load_answer_dataset()


def _run(assess, trials=1, dataset=DATASET):
    return asyncio.run(run_answer_eval(dataset, assess, trials=trials))


def _case(case_id):
    return next(case for case in DATASET["cases"] if case["case_id"] == case_id)


# ── The dataset itself ──────────────────────────────────────────────


def test_every_case_is_passable_by_its_reference_assessment():
    report = _run(reference_assessor(DATASET))
    assert [case for case in report["cases"] if not case["passed_every_trial"]] == []
    assert release_gate(report)["verdict"] == "PASS"


def test_dataset_does_not_claim_human_labels():
    assert DATASET["label_status"] == "MODEL_DRAFTED_NOT_HUMAN_REVIEWED"


def test_question_families_never_cross_splits():
    splits = {}
    for case in DATASET["cases"]:
        splits.setdefault(case["family"], set()).add(case["split"])
    assert all(len(found) == 1 for found in splits.values())
    assert {next(iter(found)) for found in splits.values()} == {"development", "holdout"}


@pytest.mark.parametrize("split", ["development", "holdout"])
def test_each_split_has_answers_to_accept_and_answers_to_reject(split):
    cases = [case for case in DATASET["cases"] if case["split"] == split]
    threshold = DATASET["pass_threshold"]
    assert any(case["min_score"] >= threshold for case in cases)
    assert any(case["max_score"] < threshold for case in cases)


# ── Known-bad judges must be caught ─────────────────────────────────


@pytest.mark.parametrize("name", sorted(BROKEN_ASSESSORS))
def test_known_bad_assessor_does_not_pass_the_gate(name):
    build, expected_problem = BROKEN_ASSESSORS[name]
    report = _run(build(DATASET))
    gate = release_gate(report)
    assert gate["verdict"] in {"BLOCKED", "REVIEW"}
    assert expected_problem in gate["problems"]


# ── Grading one trial ───────────────────────────────────────────────


def _assessment(score, quote="", next_difficulty=2):
    return AnswerAssessment(score=score, evidence_quote=quote, summary="Assessed.", next_difficulty=next_difficulty)


def test_score_above_the_band_is_named_too_high():
    assert grade_trial(_case("retries-non-answer"), _assessment(5), 6.0) == ["score.too_high"]


def test_score_below_the_band_is_named_too_low():
    case = _case("retries-strong")
    assert grade_trial(case, _assessment(2, case["reference"]["evidence_quote"]), 6.0) == ["score.too_low"]


def test_invented_quote_is_named():
    case = _case("retries-strong")
    assert "evidence.not_grounded" in grade_trial(case, _assessment(8, "words the candidate never said"), 6.0)


def test_difficulty_may_only_move_one_level():
    case = {**_case("retries-non-answer"), "difficulty": 1}
    assert "policy.difficulty_jump" in grade_trial(case, _assessment(0, next_difficulty=3), 6.0)


# ── Running trials ──────────────────────────────────────────────────


def test_one_bad_trial_out_of_three_fails_the_case():
    reference, calls = reference_assessor(DATASET), []

    async def flaky(**kwargs):
        assessment, raw = await reference(**kwargs)
        if kwargs["answer"] == _case("retries-strong")["answer"]:
            calls.append(1)
            if len(calls) == 2:
                assessment = assessment.model_copy(update={"score": 1.0})
        return assessment, raw

    report = _run(flaky, trials=3)
    case = next(case for case in report["cases"] if case["case_id"] == "retries-strong")
    assert [trial["status"] for trial in case["trials"]].count("fail") == 1
    assert case["passed_every_trial"] is False


def test_malformed_output_is_a_failure_of_the_assessor():
    async def malformed(**_kwargs):
        raise AgentOutputError("not json", "not json")

    report = _run(malformed)
    assert report["cases"][0]["trials"][0]["failed_checks"] == ["contract.schema"]


def test_provider_outage_is_not_scored_against_the_assessor():
    async def outage(**_kwargs):
        raise AgentTimeoutError("provider timed out", stage="application_interview_answer")

    report = _run(outage)
    assert report["summary"]["errors"] == len(DATASET["cases"])
    assert report["summary"]["trials_graded"] == 0
    assert release_gate(report)["verdict"] == "INCOMPLETE"


def test_misses_and_false_alarms_are_reported_separately():
    build, _problem = BROKEN_ASSESSORS["always_generous"]
    summary = _run(build(DATASET))["summary"]
    assert summary["weak_answers_passed"]["count"] == summary["weak_answers_passed"]["of"] > 0
    assert summary["strong_answers_failed"]["count"] == 0 < summary["strong_answers_failed"]["of"]


# ── Comparing two versions ──────────────────────────────────────────


def test_case_that_flips_from_pass_to_fail_needs_review_and_is_listed():
    baseline = _run(reference_assessor(DATASET))
    candidate = copy.deepcopy(baseline)
    case = next(case for case in candidate["cases"] if case["case_id"] == "indexing-partial")
    case["passed_every_trial"] = False
    case["trials"][0].update(status="fail", failed_checks=["score.too_high"])

    gate = release_gate(candidate, baseline)
    assert gate["verdict"] == "REVIEW"
    assert gate["comparison"]["got_worse"] == ["indexing-partial"]
    assert gate["comparison"]["p_value"] == 1.0


def test_reports_from_different_datasets_are_not_compared():
    baseline = _run(reference_assessor(DATASET))
    with pytest.raises(ValueError, match="dataset_version"):
        release_gate(baseline, {**baseline, "dataset_version": "something-else"})


def test_reports_covering_different_cases_are_not_compared():
    baseline = _run(reference_assessor(DATASET))
    with pytest.raises(ValueError, match="same cases"):
        release_gate(baseline, {**baseline, "cases": baseline["cases"][1:]})


def test_statistics_match_known_values():
    assert wilson_interval(40, 50) == pytest.approx((0.670, 0.888), abs=0.001)
    assert sign_test_p(3, 0) == 0.25
    assert sign_test_p(0, 0) == 1.0


def test_live_assessor_is_the_production_function():
    from app.ai_interview import llm

    assert answer_eval.production_assessor() is llm.assess_answer
