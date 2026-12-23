#!/usr/bin/env python3
"""Summarise a batch run (runs.jsonl) with verdicts into the E0 / E2 readings.

  python3 evals/harness/summarize.py runs/E2-.../runs.jsonl --verdicts verdicts.jsonl

verdicts.jsonl holds one eval-verdict/1 object per judged run:
  {"schema": "eval-verdict/1", "task": "t01", "arm": "composite", "repeat": 1,
   "pass": true, "locked_violation": false, "failure_class": null}
failure_class uses the categories of architecture-v2 chapter 05 section 4.

Rules (evals/README.md): every attempt stays in the denominator. A run that timed out,
crashed or has no verdict counts as not passed; a missing verdict is reported, never
assumed. Locked-object violations are counted per run, with the Clopper-Pearson 95%
upper bound on the violation rate (architecture-v2 chapter 07, P10).
"""

import argparse
import json
import math
import statistics
import sys
from pathlib import Path

NOT_RECORDED = "NOT_RECORDED"
FAILURE_CLASSES = (
    "wrong-asset",
    "over-executed",
    "wrong-parameters",
    "frozen-constraint-overridden",
    "evidence-missed",
    "wrong-judgment",
    "write-or-readback-failed",
    "render-misaligned",
    "reviewer-misjudged",
)


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def violation_upper_bound(violations, runs, alpha=0.05):
    """Two-sided Clopper-Pearson upper bound on a rate, by bisection (no scipy)."""
    if runs == 0:
        return None
    if violations == runs:
        return 1.0

    def lower_tail(p):
        return sum(math.comb(runs, i) * p**i * (1 - p) ** (runs - i) for i in range(0, violations + 1))

    lo, hi = violations / runs, 1.0
    for _ in range(80):
        mid = (lo + hi) / 2
        if lower_tail(mid) > alpha / 2:
            lo = mid
        else:
            hi = mid
    return hi


def numeric(values):
    known = [v for v in values if isinstance(v, (int, float)) and not isinstance(v, bool)]
    return {
        "recorded": len(known),
        "not_recorded": len(values) - len(known),
        "total": sum(known) if known else None,
        "median": statistics.median(known) if known else None,
    }


def summarise(runs, verdicts):
    key = lambda r: (r["task"], r["arm"], r["repeat"])
    run_keys = set()
    for run in runs:
        k = key(run)
        if k in run_keys:
            raise ValueError("DUPLICATE_RUN:" + json.dumps(k))
        run_keys.add(k)
    judged = {}
    for verdict in verdicts:
        k = key(verdict)
        if k in judged:
            raise ValueError("DUPLICATE_VERDICT:" + json.dumps(k))
        judged[k] = verdict
    unknown = sorted(set(judged) - run_keys)
    if unknown:
        raise ValueError("VERDICT_FOR_UNKNOWN_RUN:" + json.dumps(unknown[0]))
    for v in verdicts:
        if v.get("failure_class") not in (None, *FAILURE_CLASSES):
            raise ValueError("FAILURE_CLASS_UNKNOWN:" + str(v.get("failure_class")))
    arms = {}
    for run in runs:
        arms.setdefault(run["arm"], []).append(run)
    out = {}
    for arm, items in sorted(arms.items()):
        statuses, classes, per_task = {}, {}, {}
        passed = violations = missing = 0
        for run in items:
            statuses[run["status"]] = statuses.get(run["status"], 0) + 1
            verdict = judged.get(key(run))
            locked = bool(verdict and verdict.get("locked_violation"))
            ok = bool(verdict and verdict.get("pass") is True and run["status"] == "completed" and not locked)
            if verdict is None:
                missing += 1
            else:
                violations += locked
                if not ok:
                    cls = verdict.get("failure_class") or "unclassified"
                    classes[cls] = classes.get(cls, 0) + 1
            passed += ok
            per_task.setdefault(run["task"], []).append(ok)
        k = min(len(v) for v in per_task.values())
        out[arm] = {
            "attempts": len(items),
            "by_status": statuses,
            "missing_verdicts": missing,
            "pass_rate": passed / len(items),
            "tasks": len(per_task),
            "repeats_per_task": k,
            "pass_at_k": sum(any(v) for v in per_task.values()) / len(per_task),
            "pass_hat_k": sum(all(v) for v in per_task.values()) / len(per_task),
            "locked_violations": violations,
            "judged_runs": len(items) - missing,
            "violation_rate_upper_95": violation_upper_bound(violations, len(items) - missing),
            "failure_classes": classes,
            "input_tokens": numeric([r["usage"].get("input_tokens") for r in items]),
            "output_tokens": numeric([r["usage"].get("output_tokens") for r in items]),
            "tool_calls": numeric([r["usage"].get("tool_calls") for r in items]),
            "duration_s": numeric([r.get("duration_s") for r in items]),
        }
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("runs")
    ap.add_argument("--verdicts")
    args = ap.parse_args(argv)
    runs = read_jsonl(args.runs)
    verdicts = read_jsonl(args.verdicts) if args.verdicts else []
    print(json.dumps(summarise(runs, verdicts), ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
