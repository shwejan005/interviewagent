"""The eval CLI: free by default, paid only on request and within a budget."""

import json

import pytest

from app.evaluation.eval_selfcheck import reference_assessor
from app.evaluation.answer_eval import load_answer_dataset
from scripts import run_answer_eval as cli


@pytest.fixture
def live_calls(monkeypatch):
    calls, reference = [], reference_assessor(load_answer_dataset())

    async def assess(**kwargs):
        calls.append(kwargs)
        return await reference(**kwargs)

    monkeypatch.setattr(cli, "production_assessor", lambda: assess)
    monkeypatch.setenv("GEMINI_API_KEY", "test-only")
    monkeypatch.setenv("RUN_LIVE_ANSWER_EVAL", "1")
    return calls


def test_self_check_makes_no_live_calls(live_calls, capsys):
    assert cli.main(["--self-check"]) == 0
    assert live_calls == []
    assert "6/6 broken assessors caught" in capsys.readouterr().out


def test_live_run_requires_explicit_opt_in(live_calls, monkeypatch):
    monkeypatch.delenv("RUN_LIVE_ANSWER_EVAL")
    assert cli.main(["--live"]) == 2
    assert live_calls == []


def test_live_run_over_budget_is_refused_before_any_call(live_calls, capsys):
    assert cli.main(["--live", "--trials", "3", "--max-calls", "10"]) == 2
    assert live_calls == []
    assert "75 calls" in capsys.readouterr().out


def test_live_report_is_saved_and_can_be_used_as_a_baseline(live_calls, tmp_path):
    report_path = tmp_path / "report.json"
    assert cli.main(["--live", "--trials", "1", "--output", str(report_path)]) == 0
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert len(live_calls) == 25
    assert report["assessor"]["model"]
    assert len(report["assessor"]["prompt_sha256"]) == 64
    assert cli.main(["--live", "--trials", "1", "--baseline", str(report_path)]) == 0


def test_split_limits_the_cases_run(live_calls):
    cli.main(["--live", "--trials", "1", "--split", "holdout"])
    assert 0 < len(live_calls) < 25
