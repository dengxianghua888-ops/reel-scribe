#!/usr/bin/env python3
"""Run the batch-3 vertical slice: every task k times on a fresh synthetic fixture.

Writes ``summary.json`` (pass^k per suite, replay identity, picture replay, call counts, wall time) and
one folder per attempt with the task record, plan, receipts, trace, acceptance report and reply. Exit
status 1 when any task fails any attempt, its decisions, verdicts, document or reproducible outputs
differ between attempts, or its rendered pictures differ beyond the encoding tolerance.

    python3 scripts/run_vertical_tasks.py --out /tmp/vertical --repeat 3
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness.evals import vertical  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tasks", default=str(ROOT / "evals" / "tasks" / "vertical-slice.json"))
    parser.add_argument("--out", required=True, help="new folder for the fixture and every attempt")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", nargs="*", help="task ids to run")
    args = parser.parse_args(argv)
    summary = vertical.run_batch(
        vertical.load_tasks(args.tasks),
        args.out,
        repeat=args.repeat,
        only=args.only,
        log=lambda line: print(line, flush=True),
    )
    print(
        json.dumps(
            {
                "suites": summary["suites"],
                "fixture_unchanged_at_end": summary["fixture_unchanged_at_end"],
                "wall_seconds": summary["wall_seconds"],
            },
            ensure_ascii=False,
            indent=2,
        )
    )
    ok = (
        all(t["pass_k"] and t["replay_identical"] and t["picture_replay"]["within_tolerance"] for t in summary["tasks"])
        and summary["fixture_unchanged_at_end"]
    )
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
