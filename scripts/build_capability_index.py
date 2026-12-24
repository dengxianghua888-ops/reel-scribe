#!/usr/bin/env python3
"""Generate registry/capability-index.json from registry/skills.json and registry/cards/.

``--check`` fails when the checked-in index is stale (used in CI).
"""

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.intent import cards  # noqa: E402


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args(argv)
    text = cards.render(cards.build_index())
    if args.check:
        current = cards.INDEX_PATH.read_text(encoding="utf-8") if cards.INDEX_PATH.exists() else ""
        if current != text:
            print("CAPABILITY_INDEX_STALE: run python3 scripts/build_capability_index.py")
            return 1
        print("capability index up to date")
        return 0
    cards.INDEX_PATH.write_text(text, encoding="utf-8")
    print("wrote", cards.INDEX_PATH.relative_to(ROOT))
    return 0


if __name__ == "__main__":
    sys.exit(main())
