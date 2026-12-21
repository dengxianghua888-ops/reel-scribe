#!/usr/bin/env python3
"""Measure how well the A5 program checks find injected defects (roadmap batch 5, M4.4).

Builds the synthetic talk fixture, renders ``--samples`` seeded clean edits, injects one defect per
class into each and writes ``defect-calibration.json`` (detection rate per class, false-positive
rate per check on clean renders and null re-encodes, the numbers behind every check and the
observation-only list the turn-down rule produces). Exit status 1 when any class is detected below
95 % or any check flags more than 2 % of clean samples, unless ``--report-only``.

    python3 scripts/inject_defects.py --out /tmp/defects --samples 50 --workers 4
    python3 scripts/inject_defects.py --resummarize evals/acceptance/defect-calibration.json

Synthetic material only: the rates calibrate the program, not how often real edits have these
defects or whether a person would notice them.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness.evals import defects  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", help="new folder for the fixture, samples and defect-calibration.json")
    parser.add_argument("--samples", type=int, default=50)
    parser.add_argument("--seed", type=int, default=2026)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--classes", nargs="*", default=list(defects.CLASSES), choices=defects.CLASSES)
    parser.add_argument("--keep-media", action="store_true", help="keep every rendered and injected file")
    parser.add_argument("--report-only", action="store_true", help="exit 0 even when the release condition fails")
    parser.add_argument("--resummarize", help="recompute the summary of an existing defect-calibration.json")
    args = parser.parse_args(argv)
    if args.resummarize:
        data = json.loads(Path(args.resummarize).read_text(encoding="utf-8"))
        summary = {**data, **defects.summarize(data["records"], tuple(data["detection"]))}
        Path(args.resummarize).write_text(json.dumps(summary, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    elif args.out:
        summary = defects.measure(
            args.out,
            samples=args.samples,
            seed=args.seed,
            classes=tuple(args.classes),
            workers=args.workers,
            keep_media=args.keep_media,
            log=lambda line: print(line, flush=True),
        )
    else:
        parser.error("give --out or --resummarize")
    keys = (
        "detection",
        "false_positive",
        "clean_samples_flagged_by_any_check",
        "release_condition_met",
        "observation_only",
        "wall_seconds",
    )
    print(json.dumps({k: summary[k] for k in keys if k in summary}, ensure_ascii=False, indent=1))
    return 0 if summary["release_condition_met"] or args.report_only else 1


if __name__ == "__main__":
    sys.exit(main())
