"""Load versioned eval datasets. Kept free of agent imports so startup can use it."""

import json
from pathlib import Path

EVALS_DIR = Path(__file__).resolve().parents[2] / "evals"


def load_dataset(filename: str) -> dict:
    return json.loads((EVALS_DIR / filename).read_text(encoding="utf-8"))


def load_contract_cases() -> list[dict]:
    return load_dataset("starter_cases.json")["cases"]
