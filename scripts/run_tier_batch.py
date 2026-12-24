#!/usr/bin/env python3
"""Run the tier batch: the task sets answered by a simulated weak model, against the batch-7 bars.

    python3 scripts/run_tier_batch.py --out /tmp/tiers --level weak

Exit status 1 when a bar is missed. The model is simulated with assumed fault rates; no real model is
called and nothing is sent anywhere.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness.evals import tier_batch, weak_model  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, help="new folder for the fixtures and every attempt")
    parser.add_argument("--level", default="weak", choices=sorted(weak_model.LEVELS))
    parser.add_argument("--trials", type=int, default=150, help="decision-layer trials per task")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--only", nargs="*", help="task ids to run")
    args = parser.parse_args(argv)
    summary = tier_batch.run_batch(
        args.out,
        level=args.level,
        trials=args.trials,
        workers=args.workers,
        only=args.only,
        log=lambda line: print(line, flush=True),
    )
    keys = ("level", "suites", "measures", "bar", "met", "passed", "decisions", "perfect", "wall_seconds", "evidence")
    print(json.dumps({k: summary[k] for k in keys}, ensure_ascii=False, indent=1))
    return 0 if summary["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
