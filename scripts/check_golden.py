#!/usr/bin/env python3
"""Compare render, colour and caption statistics against the stored numeric baseline (engineering 4.3).

Builds the synthetic fixtures under ``--out``, measures every case in ``harness/evals/golden.py`` with
the FFmpeg on PATH (or EDITING_FFMPEG / EDITING_FFPROBE), writes ``golden-report.json`` and exits 1
when any statistic leaves its tolerance. ``--update`` rewrites the baseline from this measurement
instead; do that only for a reviewed change and say why in the commit.

    python3 scripts/check_golden.py --out /tmp/golden
    EDITING_FFMPEG=/opt/ff71/bin/ffmpeg EDITING_FFPROBE=/opt/ff71/bin/ffprobe python3 scripts/check_golden.py --out /tmp/g71
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness.evals import golden  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, help="new folder for fixtures, renders and golden-report.json")
    parser.add_argument("--baseline", default=str(golden.BASELINE))
    parser.add_argument("--update", action="store_true", help="write the baseline from this measurement")
    args = parser.parse_args(argv)
    measurement = golden.measure(args.out, log=lambda line: print(line, flush=True))
    out = Path(args.out)
    (out / "golden-measurement.json").write_text(
        json.dumps(measurement, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    if args.update:
        Path(args.baseline).parent.mkdir(parents=True, exist_ok=True)
        Path(args.baseline).write_text(
            json.dumps(golden.baseline_from(measurement), ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
        )
        print(f"baseline written: {args.baseline}")
        return 0
    baseline = golden.load_baseline(args.baseline)
    rows = golden.compare(measurement, baseline)
    failed = [r for r in rows if r["status"] != "passed"]
    report = {
        "schema": "numeric-golden-report/1",
        "environment": measurement["environment"],
        "baseline_recorded_with": baseline["recorded_with"],
        "passed": not failed,
        "compared": len(rows),
        "failed": failed,
        "rows": rows,
    }
    (out / "golden-report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    print(
        json.dumps(
            {k: report[k] for k in ("environment", "passed", "compared", "failed")}, ensure_ascii=False, indent=1
        )
    )
    return 0 if not failed else 1


if __name__ == "__main__":
    sys.exit(main())
