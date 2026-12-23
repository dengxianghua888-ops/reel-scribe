#!/usr/bin/env python3
"""R1.17: stricter ruff rules for new code, without reformatting old files.

  python3 scripts/check_new_code_style.py                  # exit 1 when a file outside the legacy list has findings
  python3 scripts/check_new_code_style.py --write-legacy   # rewrite the legacy list from the current findings

Rules: one statement per line (E701, E702), function complexity at most 15 (C901) and flake8-bugbear (B). The files
that had findings when the rules were introduced are listed in scripts/style-legacy.txt and are not checked; every
other Python file under the checked directories must have none, including files added later. A legacy file that has
become clean is reported so it can leave the list; that never fails the check.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
DIRECTORIES = ('runtime', 'evals', 'scripts', 'tests', 'tools/editor-adapters')
RULES = 'E701,E702,C901,B'
MAX_COMPLEXITY = 15
LEGACY = ROOT / 'scripts' / 'style-legacy.txt'
HEADER = (
    '# R1.17: files that had findings under E701, E702, C901 (max 15) or B on 2026-12-08.\n'
    '# They are not checked and are not reformatted in bulk; remove a file once it is clean.\n'
)


def findings(root=ROOT):
    """{repository-relative path: [finding, ...]} from ruff."""
    completed = subprocess.run(
        [
            sys.executable,
            '-m',
            'ruff',
            'check',
            *DIRECTORIES,
            '--select',
            RULES,
            '--config',
            f'lint.mccabe.max-complexity={MAX_COMPLEXITY}',
            '--output-format',
            'json',
            '--exit-zero',
        ],
        cwd=root,
        capture_output=True,
        text=True,
        check=True,
    )
    result = {}
    for row in json.loads(completed.stdout):
        relative = Path(row['filename']).resolve().relative_to(Path(root).resolve()).as_posix()
        result.setdefault(relative, []).append(
            f"{relative}:{row['location']['row']}:{row['location']['column']}: {row['code']} {row['message']}"
        )
    return result


def read_legacy(path=LEGACY):
    lines = Path(path).read_text(encoding='utf-8').splitlines() if Path(path).is_file() else []
    return {line.strip() for line in lines if line.strip() and not line.startswith('#')}


def check(found, legacy):
    """(problems, legacy files now clean)."""
    problems = [line for relative in sorted(found) if relative not in legacy for line in found[relative]]
    return problems, sorted(legacy - set(found))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n')[0])
    parser.add_argument('--write-legacy', action='store_true', help='rewrite the legacy list from the current findings')
    args = parser.parse_args(argv)
    found = findings()
    if args.write_legacy:
        LEGACY.write_text(HEADER + ''.join(f'{relative}\n' for relative in sorted(found)), encoding='utf-8')
        print(f'{len(found)} files written to {LEGACY.relative_to(ROOT)}')
        return 0
    problems, clean = check(found, read_legacy())
    for line in problems:
        print(line)
    for relative in clean:
        print(f'note: {relative} is clean now; remove it from {LEGACY.relative_to(ROOT)}')
    print(f'{"FAILED" if problems else "PASSED"}: {len(problems)} findings outside the legacy list')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
