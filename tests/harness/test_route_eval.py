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
    # the operation really chosen for a plain step (09 §十二); it was 0.2 while only the recall was looked at
    assert rep["checks"]["operation_chosen"]["rate"] >= 0.55
    # atomic cards (roadmap batch 1.5): Recall@3 in the atomic layer
    assert rep["checks"]["atomic_recall3"]["rate"] >= 0.9
    assert rep["by"]["class:availability"]["rate"] >= 0.95


def test_an_operation_nobody_asked_for_fails_the_case(monkeypatch):
    cases = json.loads((ROOT / "evals/routing/cases.json").read_text(encoding="utf-8"))["cases"]
    case = next(c for c in cases if c["id"] == "sp.gain-000")
    assert run.score_case(case)["pass"]
    route = run._route

    def with_one_more(*args):
        result = route(*args)
        extra = {"atomic": "timeline-patch", "params": {"speed": 2.0, "segment": {"index": 1}}, "rule": "op.speed"}
        result["decision"]["ops"] = [*result["decision"]["ops"], extra]
        return result

    monkeypatch.setattr(run, "_route", with_one_more)
    scored = run.score_case(case)
    assert scored["checks"]["ops"] is False and not scored["pass"]


def test_session_stack_meets_regression_floor():
    cases = json.loads((ROOT / "evals/routing/sessions.json").read_text(encoding="utf-8"))["cases"]
    rep = run.session_report(cases)
    assert rep["overall"]["rate"] >= 0.95, rep["failures"]
    assert rep["turns"]["rate"] >= 0.97


def test_holdout_v2_stays_fixed():
    """Holdout v2 was 83.1% on its only unseen run (docs/architecture-v3/09 §十一); now a regression set."""
    cases = json.loads((ROOT / "evals/routing/holdout-v2.json").read_text(encoding="utf-8"))["cases"]
    rep = run.report(cases, [])
    assert rep["overall"]["rate"] >= 0.95, [f["id"] for f in rep["failures"]]


def test_holdout_v3_keeps_steps_and_workflows_apart():
    """28 of 40 steps and 28 of 30 workflows on its only unseen run (09 §十二); now a regression set."""
    cases = json.loads((ROOT / "evals/routing/holdout-v3.json").read_text(encoding="utf-8"))["cases"]
    checks = run.report(cases, [])["checks"]
    assert checks["operation_chosen"]["rate"] >= 0.7
    assert checks["operation_not_chosen"]["rate"] == 1.0 and checks["route_decision"]["rate"] >= 0.93
