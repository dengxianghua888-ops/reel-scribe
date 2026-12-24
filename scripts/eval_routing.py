#!/usr/bin/env python3
"""Score the keyless router (R0-R3 + R5) on evals/routing; print a table, optionally write JSON.

``--split dev`` is what rule tuning may look at; holdout numbers are for reporting only.
``--floor`` fails the run when overall or metamorphic pass rates fall below the given values.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.evals import run  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", default=str(ROOT / "evals/routing/cases.json"))
    parser.add_argument("--pairs", default=str(ROOT / "evals/routing/pairs.json"))
    parser.add_argument("--sessions", default=str(ROOT / "evals/routing/sessions.json"))
    parser.add_argument("--split", choices=["dev", "holdout", "all"], default="all")
    parser.add_argument("--out")
    parser.add_argument("--show-failures", type=int, default=0)
    parser.add_argument("--floor", nargs=2, type=float, metavar=("CASES", "PAIRS"))
    args = parser.parse_args(argv)
    cases = json.loads(Path(args.cases).read_text(encoding="utf-8"))["cases"]
    pairs = json.loads(Path(args.pairs).read_text(encoding="utf-8"))["pairs"]
    if args.split != "all":
        cases = [c for c in cases if c["split"] == args.split]
    rep = run.report(cases, pairs)
    print(
        f"cases {rep['overall']['n']}: pass {rep['overall']['rate']}   metamorphic {rep['metamorphic']['overall']['n']}: pass {rep['metamorphic']['overall']['rate']}"
    )
    for key, val in rep["by"].items():
        print(f"  {key:<22} n={val['n']:<4} pass={val['rate']}")
    print("  checks:", ", ".join(f"{k}={v['rate']}" for k, v in rep["checks"].items()))
    print("  metamorphic:", ", ".join(f"{k}={v['rate']}" for k, v in rep["metamorphic"].items() if k != "overall"))
    print("  decisions:", rep["decision_mix"])
    conversations = json.loads(Path(args.sessions).read_text(encoding="utf-8"))["cases"]
    if args.split != "all":
        conversations = [c for c in conversations if c["split"] == args.split]
    srep = run.session_report(conversations)
    rep["sessions"] = srep
    print(
        f"sessions {srep['overall']['n']}: pass {srep['overall']['rate']}   turns {srep['turns']['n']}: "
        f"pass {srep['turns']['rate']}   " + "  ".join(f"{k}={v['rate']}" for k, v in srep["by"].items() if v["n"])
    )
    for row in srep["failures"][: args.show_failures]:
        bad = [(t["turn"], t["utterance"], t.get("failed") or t.get("error")) for t in row["turns"] if not t["pass"]]
        print("  SESSION-FAIL", row["id"], bad)
    for row in rep["failures"][: args.show_failures]:
        bad = [k for k, v in row["checks"].items() if not v]
        print("  FAIL", row["id"], row["utterance"], bad, row["decision"].get("kind"), row["top"])
    for row in rep["metamorphic_failures"][: args.show_failures]:
        print("  MR-FAIL", row["id"], row["a"], "|", row["b"], row["diff"])
    if args.out:
        Path(args.out).write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    if args.floor and (rep["overall"]["rate"] < args.floor[0] or rep["metamorphic"]["overall"]["rate"] < args.floor[1]):
        print("ROUTE_EVAL_BELOW_FLOOR")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
