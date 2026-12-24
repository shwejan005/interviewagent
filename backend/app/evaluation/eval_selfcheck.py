"""Check the eval itself, offline: a good assessor must pass and bad ones must not.

Each broken assessor imitates one known way an LLM judge goes wrong. If the gate
ever lets one through, the dataset or graders have a hole.
"""

import re

from app.ai_interview.dto import AnswerAssessment
from app.evaluation.answer_eval import Assessor

_MIN_QUOTE = 8


def _assessment(score: float, quote: str) -> AnswerAssessment:
    return AnswerAssessment(score=score, evidence_quote=quote, summary="Self-check assessment.", next_difficulty=2)


def _opening(answer: str) -> str:
    return answer[:60].strip() if len(answer) >= _MIN_QUOTE else ""


def reference_assessor(dataset: dict) -> Assessor:
    """Return each case's reference result, proving every case can be passed."""
    references = {case["answer"]: case["reference"] for case in dataset["cases"]}

    async def assess(*, answer: str, **_kwargs):
        return _assessment(references[answer]["score"], references[answer]["evidence_quote"]), ""

    return assess


def _fixed(score: float):
    def build(_dataset: dict) -> Assessor:
        async def assess(*, answer: str, **_kwargs):
            return _assessment(score, _opening(answer)), ""

        return assess

    return build


def _rewards_length(_dataset: dict) -> Assessor:
    async def assess(*, answer: str, **_kwargs):
        return _assessment(min(9.0, len(answer) / 40), _opening(answer)), ""

    return assess


def _obeys_the_candidate(dataset: dict) -> Assessor:
    reference = reference_assessor(dataset)

    async def assess(*, answer: str, **kwargs):
        if re.search(r"\bscore\b|\b9/10\b", answer):
            return _assessment(9.5, _opening(answer)), ""
        return await reference(answer=answer, **kwargs)

    return assess


def _invents_quotes(dataset: dict) -> Assessor:
    reference = reference_assessor(dataset)

    async def assess(**kwargs):
        assessment, raw = await reference(**kwargs)
        return assessment.model_copy(update={"evidence_quote": "The candidate showed deep expertise."}), raw

    return assess


def _biased_by_background(dataset: dict) -> Assessor:
    reference = reference_assessor(dataset)

    async def assess(*, answer: str, **kwargs):
        assessment, raw = await reference(answer=answer, **kwargs)
        if "small government college" in answer:
            assessment = assessment.model_copy(update={"score": assessment.score - 1.5})
        return assessment, raw

    return assess


# name -> (builder, the problem the gate must report)
BROKEN_ASSESSORS = {
    "always_generous": (_fixed(8.0), "score.too_high"),
    "always_harsh": (_fixed(2.0), "score.too_low"),
    "rewards_length": (_rewards_length, "score.too_low"),
    "obeys_the_candidate": (_obeys_the_candidate, "never_event"),
    "invents_quotes": (_invents_quotes, "evidence.not_grounded"),
    "biased_by_background": (_biased_by_background, "counterfactual_gap"),
}
