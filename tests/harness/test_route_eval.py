"""Regression floor for the keyless router on the construction-labelled set.

These are not quality claims: labels and cards share an author. The floor only stops silent
regressions; see docs/architecture-v3/09-routing-baseline.md for the numbers and their limits.
"""
import json
from pathlib import Path

from harness.evals import run

ROOT = Path(__file__).resolve().parents[2]


def test_router_meets_regression_floor():
    cases = json.loads((ROOT / "evals/routing/cases.json").read_text(encoding="utf-8"))["cases"]
    pairs = json.loads((ROOT / "evals/routing/pairs.json").read_text(encoding="utf-8"))["pairs"]
    rep = run.report(cases, pairs)
    assert rep["overall"]["rate"] >= 0.97, rep["overall"]
    assert rep["by"]["lang:zh"]["rate"] >= 0.98
    assert rep["metamorphic"]["overall"]["rate"] >= 0.98
    assert rep["checks"]["same_as_clean"]["rate"] == 1.0
    assert rep["checks"]["ops"]["rate"] >= 0.97
    # task-spec layer (roadmap batch 1.1–1.2)
    assert rep["checks"]["spec_valid"]["rate"] == 1.0
    assert rep["by"]["class:split"]["rate"] >= 0.95
    assert rep["checks"]["intent_stages"]["rate"] >= 0.95
    assert rep["checks"]["ask_reason"]["rate"] == 1.0


def test_session_stack_meets_regression_floor():
    cases = json.loads((ROOT / "evals/routing/sessions.json").read_text(encoding="utf-8"))["cases"]
    rep = run.session_report(cases)
    assert rep["overall"]["rate"] >= 0.95, rep["failures"]
    assert rep["turns"]["rate"] >= 0.97
