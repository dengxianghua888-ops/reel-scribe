#!/usr/bin/env python3
"""Run the batch-5 synthetic end-to-end task set: every task k times, answered by a program.

The set (``evals/tasks/acceptance-set.json``) covers talk cleanup, local revision, fast path,
highlights and captions on synthetic material built by ``harness/evals/acceptance_tasks.py``. Each
attempt is accepted by the program gates (A0–A6, with A5 content checks where the profile makes them
blocking) and then compared with the generator's own ground truth. Every task compiles from a
template; negative tasks give the scripted agent a known wrong pick and pass only when the report
says FAILED with the named check.

Writes ``summary.json`` (pass@k and pass^k per suite, replay identity, call counts, wall time) and one
folder per attempt. Exit status 1 when any task misses pass^k, its replay differs between attempts,
its pictures differ beyond the encoding tolerance, or the fixture changed.

    python3 scripts/run_acceptance_tasks.py --out /tmp/acceptance-tasks --repeat 3
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness.evals import acceptance_tasks  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--tasks", default=str(acceptance_tasks.TASKS))
    parser.add_argument("--out", required=True, help="new folder for the fixture and every attempt")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--only", nargs="*", help="task ids to run")
    args = parser.parse_args(argv)
    summary = acceptance_tasks.run(
        args.out, repeat=args.repeat, only=args.only, tasks_path=args.tasks, log=lambda line: print(line, flush=True)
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
