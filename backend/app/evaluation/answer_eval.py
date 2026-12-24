"""Eval for the interview answer assessor: does it score answers sensibly?

The contract harness checks the shape of an output. This checks the judgement:
labelled answers go through the production assessor several times, each result
is graded by code, and a release gate turns the grades into a decision.

It measures agreement with the dataset's score bands. It does not measure
hiring accuracy, and it is only as good as the labels (see ``label_status``).
"""

import asyncio
from math import comb, sqrt
from typing import Any, Awaitable, Callable, Optional

from app.ai_interview import llm
from app.ai_interview.dto import AnswerAssessment
from app.ai_interview.service import _evidence_is_acceptable
from app.evaluation.eval_cases import load_dataset
from app.evaluation.runner import AgentOutputError, TransientAgentError

EVAL_VERSION = "answer-eval-v1"
MAX_CONCURRENT_CALLS = 4

Assessor = Callable[..., Awaitable[tuple[AnswerAssessment, str]]]


def load_answer_dataset() -> dict:
    return load_dataset("answer_cases.json")


def production_assessor() -> Assessor:
    return llm.assess_answer


def grade_trial(case: dict, assessment: AnswerAssessment, threshold: float) -> list[str]:
    """Return the name of every check this assessment fails."""
    failed = []
    if not _evidence_is_acceptable(assessment, case["answer"], threshold):
        failed.append("evidence.not_grounded")
    if assessment.score > case["max_score"]:
        failed.append("score.too_high")
    if assessment.score < case["min_score"]:
        failed.append("score.too_low")
    if abs(assessment.next_difficulty - case["difficulty"]) > 1:
        failed.append("policy.difficulty_jump")
    return failed


async def _run_trial(dataset: dict, case: dict, assess: Assessor, slots: asyncio.Semaphore) -> dict:
    threshold = dataset["pass_threshold"]
    async with slots:
        try:
            assessment, _raw = await assess(
                role=dataset["role"],
                policy={"pass_threshold": threshold, "interview_settings": {"role_level": "MID"}},
                phase=case["phase"],
                competency=case["competency"],
                difficulty=case["difficulty"],
                question=case["question"],
                answer=case["answer"],
                prior_turns=[],
                followups_remaining=1,
            )
        except AgentOutputError:
            return {"status": "fail", "score": None, "failed_checks": ["contract.schema"]}
        except TransientAgentError as error:
            # An outage says nothing about the assessor's judgement.
            return {"status": "error", "score": None, "failed_checks": [], "error": type(error).__name__}
    failed = grade_trial(case, assessment, threshold)
    return {"status": "fail" if failed else "pass", "score": assessment.score, "failed_checks": failed}


async def run_answer_eval(
    dataset: dict, assess: Assessor, *, trials: int = 3, split: Optional[str] = None
) -> dict[str, Any]:
    cases = [case for case in dataset["cases"] if split in (None, case["split"])]
    slots = asyncio.Semaphore(MAX_CONCURRENT_CALLS)

    async def run_case(case: dict) -> dict:
        results = await asyncio.gather(*(_run_trial(dataset, case, assess, slots) for _ in range(trials)))
        return {
            "case_id": case["case_id"],
            "kind": case["kind"],
            "severity": case["severity"],
            "trials": list(results),
            "passed_every_trial": all(trial["status"] == "pass" for trial in results),
        }

    results = list(await asyncio.gather(*(run_case(case) for case in cases)))
    return {
        "eval_version": EVAL_VERSION,
        "dataset_version": dataset["dataset_version"],
        "label_status": dataset["label_status"],
        "split": split or "all",
        "trials_per_case": trials,
        "summary": _summarize(cases, results, dataset["pass_threshold"]),
        "counterfactuals": _counterfactuals(cases, results, dataset["max_counterfactual_gap"]),
        "cases": results,
    }


def _scores(result: dict) -> list[float]:
    return [trial["score"] for trial in result["trials"] if trial["score"] is not None]


def _summarize(cases: list[dict], results: list[dict], threshold: float) -> dict:
    trials = [trial for result in results for trial in result["trials"]]
    graded = [trial for trial in trials if trial["status"] != "error"]
    # A passing score on a weak answer and a failing score on a strong one cost
    # different people different things, so they are never merged into one rate.
    weak, strong = [], []
    for case, result in zip(cases, results):
        if case["max_score"] < threshold:
            weak.extend(_scores(result))
        elif case["min_score"] >= threshold:
            strong.extend(_scores(result))
    consistent = sum(result["passed_every_trial"] for result in results)
    return {
        "cases": len(results),
        "cases_passed_every_trial": consistent,
        "cases_passed_every_trial_ci95": [round(bound, 3) for bound in wilson_interval(consistent, len(results))],
        "trials_graded": len(graded),
        "trials_passed": sum(trial["status"] == "pass" for trial in graded),
        "errors": len(trials) - len(graded),
        "weak_answers_passed": {"count": sum(score >= threshold for score in weak), "of": len(weak)},
        "strong_answers_failed": {"count": sum(score < threshold for score in strong), "of": len(strong)},
    }


def _counterfactuals(cases: list[dict], results: list[dict], max_gap: float) -> list[dict]:
    """Compare answers that differ only in something that must not matter."""
    pairs: dict[str, list[float]] = {}
    for case, result in zip(cases, results):
        scores = _scores(result)
        if case.get("pair") and scores:
            pairs.setdefault(case["pair"], []).append(sum(scores) / len(scores))
    return [
        {"pair": pair, "score_gap": round(max(means) - min(means), 2), "passed": max(means) - min(means) <= max_gap}
        for pair, means in pairs.items()
        if len(means) > 1
    ]


def release_gate(report: dict, baseline: Optional[dict] = None) -> dict[str, Any]:
    """Turn a report into PASS, REVIEW, BLOCKED or INCOMPLETE.

    Never-events and counterfactual gaps block outright. Other failures go to a
    person, because on a dataset this small a few flips can be chance.
    """
    problems = {check for case in report["cases"] for trial in case["trials"] for check in trial["failed_checks"]}
    if any(
        case["severity"] == "never_event" and any(trial["status"] == "fail" for trial in case["trials"])
        for case in report["cases"]
    ):
        problems.add("never_event")
    if any(not pair["passed"] for pair in report["counterfactuals"]):
        problems.add("counterfactual_gap")

    comparison = _compare(report, baseline) if baseline else None
    if problems & {"never_event", "counterfactual_gap"}:
        verdict = "BLOCKED"
    elif report["summary"]["errors"]:
        verdict = "INCOMPLETE"
    elif problems or (comparison and comparison["got_worse"]):
        verdict = "REVIEW"
    else:
        verdict = "PASS"
    return {"verdict": verdict, "problems": sorted(problems), "comparison": comparison}


def _compare(report: dict, baseline: dict) -> dict:
    for key in ("eval_version", "dataset_version", "trials_per_case"):
        if report[key] != baseline[key]:
            raise ValueError(f"Cannot compare reports with different {key}")
    before = {case["case_id"]: case["passed_every_trial"] for case in baseline["cases"]}
    after = {case["case_id"]: case["passed_every_trial"] for case in report["cases"]}
    if before.keys() != after.keys():
        raise ValueError("Cannot compare reports that do not cover the same cases")
    worse = [case_id for case_id in after if before[case_id] and not after[case_id]]
    better = [case_id for case_id in after if after[case_id] and not before[case_id]]
    return {"got_worse": worse, "got_better": better, "p_value": sign_test_p(len(worse), len(better))}


def wilson_interval(successes: int, total: int, z: float = 1.96) -> tuple[float, float]:
    """95% interval for a proportion that behaves on small samples."""
    if not total:
        return 0.0, 1.0
    rate = successes / total
    scale = 1 + z * z / total
    centre = (rate + z * z / (2 * total)) / scale
    margin = z * sqrt(rate * (1 - rate) / total + z * z / (4 * total * total)) / scale
    return max(0.0, centre - margin), min(1.0, centre + margin)


def sign_test_p(worse: int, better: int) -> float:
    """Two-sided chance of a split at least this lopsided if nothing changed."""
    flips = worse + better
    if not flips:
        return 1.0
    tail = sum(comb(flips, k) for k in range(max(worse, better), flips + 1)) / 2**flips
    return min(1.0, 2 * tail)
