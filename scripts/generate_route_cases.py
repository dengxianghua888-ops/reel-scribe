#!/usr/bin/env python3
"""Expand evals/routing/templates.json into cases.json and pairs.json (``--check`` for CI)."""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.evals import generate  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    cases, pairs = generate.build()
    stale = []
    for path, text in ((generate.CASES, cases), (generate.PAIRS, pairs)):
        if args.check:
            if not path.exists() or path.read_text(encoding="utf-8") != text:
                stale.append(path.name)
        else:
            path.write_text(text, encoding="utf-8")
            print("wrote", path.relative_to(ROOT))
    if stale:
        print("ROUTE_CASES_STALE: " + ", ".join(stale) + "; run python3 scripts/generate_route_cases.py")
        return 1
    if args.check:
        print("route cases up to date")
    return 0


if __name__ == "__main__":
    sys.exit(main())
