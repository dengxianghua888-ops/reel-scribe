"""Which of the three entries stays: the decision rules of ``evals/prereg/entry-choice.md`` §5 as code.

    python3 -m harness.evals.entry_choice FLASH.json            # stage one: stop, or pay for the second model
    python3 -m harness.evals.entry_choice FLASH.json PRO.json   # stage two: which entry stays

Each file is what ``scripts/run_model_matrix.py --part entries`` wrote for one model. The slim entry stays
unless v2 is shown to choose better on both models.
"""

import argparse
import json
from pathlib import Path

from harness.evals import live

STAGE_ONE, STAGE_TWO = ("long", "slim", "v2"), ("slim", "v2")
CASES = 135
MOST_MISSING = 0.05  # a group with more unanswered cases than this decides nothing


class ResultError(ValueError):
    pass


def _group(result, name):
    if name not in result:
        raise ResultError(f"GROUP_MISSING: {name}")
    rows = {r["id"]: r for r in result[name]["rows"]}
    if len(rows) != len(result[name]["rows"]):
        raise ResultError(f"CASE_REPEATED: {name}")
    return rows


def _compare(result, first, second):
    """``live.paired`` over the same cases, and the same for the scenario alone (reported, never decides)."""
    a, b = _group(result, first), _group(result, second)
    if set(a) != set(b):
        raise ResultError(f"CASES_DIFFER: {first} and {second}")
    ids = sorted(a)
    out = live.paired([a[i]["pass"] for i in ids], [b[i]["pass"] for i in ids])
    named = [i for i in ids if "scenario" in a[i]["checks"]]
    if named:
        flags = ([rows[i]["checks"]["scenario"] for i in named] for rows in (a, b))
        out["scenario_only"] = live.paired(*flags)
    return out


def _read(result, groups):
    """What one model's result says, or why it says nothing."""
    out = {"void": [], "pass": {}, "v2-slim": _compare(result, "v2", "slim")}
    for name in groups:
        rows = _group(result, name).values()
        if len(rows) != CASES:
            raise ResultError(f"CASES_INCOMPLETE: {name} has {len(rows)} of {CASES}")
        out["pass"][name] = live.rate(r["pass"] for r in rows)
        if sum(bool(r["error"]) for r in rows) > MOST_MISSING * len(rows):
            out["void"].append(name)
    return out


def decide(flash, pro=None):
    """``{next, ...}``: ``rerun``, ``find-out-why``, ``keep-slim``, ``run-the-second-model`` or ``adopt-v2``."""
    report = {"flash": _read(flash, STAGE_ONE)}
    report["flash"]["slim-long"] = _compare(flash, "slim", "long")
    if pro is not None:
        report["pro"] = _read(pro, STAGE_TWO)
    if any(part["void"] for part in report.values()):
        return {"next": "rerun", **report}
    if report["flash"]["slim-long"]["difference"] < 0:  # against X1: something else changed
        return {"next": "find-out-why", **report}
    if report["flash"]["v2-slim"]["difference"] <= 0:
        return {"next": "keep-slim", **report}
    if pro is None:
        return {"next": "run-the-second-model", **report}
    better = all(part["v2-slim"]["ci95"][0] > 0 for part in report.values())
    return {"next": "adopt-v2" if better else "keep-slim", **report}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("flash")
    parser.add_argument("pro", nargs="?")
    args = parser.parse_args(argv)
    results = [json.loads(Path(p).read_text(encoding="utf-8")) for p in (args.flash, args.pro) if p]
    try:
        print(json.dumps(decide(*results), ensure_ascii=False, indent=1))
    except ResultError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
