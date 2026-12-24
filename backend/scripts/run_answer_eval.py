"""Evaluate the interview answer assessor against labelled synthetic answers.

  python scripts/run_answer_eval.py --self-check
      Free and offline. Checks that the eval passes a good assessor and stops
      six deliberately broken ones.

  RUN_LIVE_ANSWER_EVAL=1 python scripts/run_answer_eval.py --live --output report.json
      Paid. Runs the configured production assessor. Add --baseline old.json to
      compare with an earlier report.

Exit codes: 0 gate passed, 1 gate did not pass, 2 nothing was run.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

BACKEND_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND_ROOT))
load_dotenv(BACKEND_ROOT.parent / ".env")
load_dotenv(BACKEND_ROOT / ".env", override=False)

from app.evaluation.agents import LLM_MODEL  # noqa: E402
from app.evaluation.answer_eval import (  # noqa: E402
    load_answer_dataset,
    production_assessor,
    release_gate,
    run_answer_eval,
)
from app.evaluation.eval_selfcheck import BROKEN_ASSESSORS, reference_assessor  # noqa: E402

PROMPT_FILES = ("agents.py", "tasks.py", "dto.py")


def _assessor_version() -> dict:
    """Identify what was tested, so a moved score can be traced to a change."""
    digest = hashlib.sha256()
    for name in PROMPT_FILES:
        digest.update((BACKEND_ROOT / "app" / "ai_interview" / name).read_bytes().replace(b"\r\n", b"\n"))
    return {"model": LLM_MODEL.model, "prompt_sha256": digest.hexdigest()}


def self_check() -> int:
    dataset = load_answer_dataset()
    good = release_gate(asyncio.run(run_answer_eval(dataset, reference_assessor(dataset), trials=1)))
    print(f"reference assessor: {good['verdict']}")
    caught = 0
    for name, (build, expected_problem) in BROKEN_ASSESSORS.items():
        gate = release_gate(asyncio.run(run_answer_eval(dataset, build(dataset), trials=1)))
        found = gate["verdict"] != "PASS" and expected_problem in gate["problems"]
        caught += found
        print(f"{name}: {gate['verdict']} ({', '.join(gate['problems']) or 'no problems found'})")
    print(f"{caught}/{len(BROKEN_ASSESSORS)} broken assessors caught")
    return 0 if good["verdict"] == "PASS" and caught == len(BROKEN_ASSESSORS) else 1


def live(args: argparse.Namespace) -> int:
    if os.getenv("RUN_LIVE_ANSWER_EVAL") != "1":
        print("Not run: set RUN_LIVE_ANSWER_EVAL=1 to allow paid provider calls.")
        return 2
    if not os.getenv("AGENT_BASE_URL", "").strip() and not os.getenv("GEMINI_API_KEY", "").strip():
        print("Not run: configure GEMINI_API_KEY or AGENT_BASE_URL.")
        return 2
    dataset = load_answer_dataset()
    planned = args.trials * sum(args.split in (None, case["split"]) for case in dataset["cases"])
    if planned > args.max_calls:
        print(f"Not run: this needs {planned} calls, over the --max-calls limit of {args.max_calls}.")
        return 2

    report = asyncio.run(run_answer_eval(dataset, production_assessor(), trials=args.trials, split=args.split))
    report["assessor"] = _assessor_version()
    baseline = json.loads(args.baseline.read_text(encoding="utf-8")) if args.baseline else None
    report["gate"] = release_gate(report, baseline)
    if args.output:
        args.output.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(json.dumps({key: report[key] for key in ("assessor", "label_status", "summary", "counterfactuals", "gate")}, indent=2))
    for case in report["cases"]:
        if not case["passed_every_trial"]:
            print(f"{case['case_id']}: {[(trial['score'], trial['failed_checks']) for trial in case['trials']]}")
    return 0 if report["gate"]["verdict"] == "PASS" else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evaluate the interview answer assessor.")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--self-check", action="store_true", help="free, offline check of the eval itself")
    mode.add_argument("--live", action="store_true", help="run the configured provider (paid)")
    parser.add_argument("--trials", type=int, default=3, help="attempts per case (default: 3)")
    parser.add_argument("--max-calls", type=int, default=100, help="refuse to start above this many calls, not counting provider retries")
    parser.add_argument("--split", choices=("development", "holdout"), help="run one split only")
    parser.add_argument("--baseline", type=Path, help="earlier report to compare with")
    parser.add_argument("--output", type=Path, help="where to save the full report")
    args = parser.parse_args(argv)
    if args.trials < 1:
        parser.error("--trials must be at least 1")
    return self_check() if args.self_check else live(args)


if __name__ == "__main__":
    raise SystemExit(main())
