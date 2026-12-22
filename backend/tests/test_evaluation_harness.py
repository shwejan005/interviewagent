"""Deterministic contract-harness regression tests."""

import json

import pytest

from app.evaluation import harness
from app.evaluation.harness import evaluate_stage_output, load_contract_cases, replay_contract_case


def test_invalid_json_is_a_critical_contract_failure():
    report = evaluate_stage_output("screening", "not json")
    assert report["passed"] is False
    assert report["harness_version"] == "contract-v1"
    assert report["rules"][0]["rule_id"] == "contract.json_object"
    assert report["rules"][0]["severity"] == "critical"


def test_missing_required_confidence_is_a_schema_failure():
    report = evaluate_stage_output(
        "screening",
        json.dumps({"decision": "PASS", "score": 8}),
    )
    assert report["passed"] is False
    assert any(rule["rule_id"] == "contract.schema" for rule in report["rules"])


@pytest.mark.parametrize("case", load_contract_cases(), ids=lambda case: case["case_id"])
def test_contract_case_replays_as_expected(case):
    passed, report = replay_contract_case(case)
    assert passed, report


@pytest.mark.parametrize("stage", ["screening", "technical", "behavioral", "recommendation", "committee"])
def test_every_stage_has_outputs_that_must_pass_and_outputs_that_must_fail(stage):
    expected = {
        all(rule["passed"] for rule in case["expected_rules"])
        for case in load_contract_cases()
        if case["stage"] == stage
    }
    assert expected == {True, False}


@pytest.mark.parametrize("verdict", [True, False])
def test_a_harness_that_always_gives_the_same_verdict_fails_the_benchmark(monkeypatch, verdict):
    """The old replay only held bad outputs, so rejecting everything scored 100%."""
    monkeypatch.setattr(
        harness,
        "evaluate_stage_output",
        lambda stage, raw: {
            "passed": verdict,
            "rules": [
                {"rule_id": rule_id, "passed": verdict}
                for rule_id in ("contract.json_object", "contract.schema")
            ],
        },
    )
    results = [replay_contract_case(case)[0] for case in load_contract_cases()]
    assert not all(results)


def test_seeded_database_cases_match_the_versioned_file(isolated_db):
    from app.review import repository as review_db

    seeded = {case["case_id"]: case for case in review_db.list_benchmark_cases()}
    for case in load_contract_cases():
        assert seeded[case["case_id"]]["input_json"]["raw_output"] == case["raw_output"]
        assert seeded[case["case_id"]]["expected_rules_json"] == case["expected_rules"]
