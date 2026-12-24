#!/usr/bin/env python3
"""Validate eval case files against route-case/1, metamorphic-pair/1 and session-case/1."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.evals import schema  # noqa: E402

DEFAULT = [
    ROOT / "evals" / "routing" / "cases.json",
    ROOT / "evals" / "routing" / "pairs.json",
    ROOT / "evals" / "routing" / "sessions.json",
    ROOT / "evals" / "routing" / "holdout-v2.json",
    ROOT / "evals" / "routing" / "holdout-v3.json",
]


def main(argv=None):
    paths = [Path(p) for p in (argv if argv is not None else sys.argv[1:])] or DEFAULT
    failed = False
    for path in paths:
        try:
            report = schema.validate_file(path)
            print(
                f"{path.relative_to(ROOT) if path.is_relative_to(ROOT) else path}: {report['schema']} {report['count']} ok"
            )
        except (schema.EvalSchemaError, ValueError, KeyError, OSError) as exc:
            failed = True
            print(f"{path}: {type(exc).__name__}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
