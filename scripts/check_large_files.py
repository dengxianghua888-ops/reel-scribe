#!/usr/bin/env python3
"""No new file over 1 MB in the Git tree: every clone carries it for good (used in CI).

Media for the README belongs in GitHub Release assets. The four demonstration files that were
committed before this rule, and the register of evaluation materials that came with the v2.1 line, are
listed with their exact size, so replacing one also needs a decision.
"""

import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
LIMIT = 1_000_000
ALLOWED = {
    'docs/assets/readme/en/showcase.mp4': 6032015,
    'docs/assets/readme/en/showcase.webp': 5839980,
    'docs/assets/readme/showcase.mp4': 6163645,
    'docs/assets/readme/showcase.webp': 5845384,
    'evals/materials/registry.json': 3431086,
}


def tracked(root):
    done = subprocess.run(['git', '-C', str(root), 'ls-files', '-z'], capture_output=True, check=True)
    return [name for name in done.stdout.decode('utf-8').split('\0') if name]


def problems(root, names, allowed=ALLOWED):
    rows = []
    for name in names:
        path = root / name
        size = path.lstat().st_size if path.exists() or path.is_symlink() else 0
        if name in allowed:
            if size != allowed[name]:
                rows.append({'path': name, 'bytes': size, 'problem': 'EXCEPTION_SIZE_CHANGED'})
        elif size > LIMIT:
            rows.append({'path': name, 'bytes': size, 'problem': 'LARGER_THAN_LIMIT'})
    rows += [
        {'path': name, 'bytes': 0, 'problem': 'EXCEPTION_NOT_NEEDED'} for name in sorted(set(allowed) - set(names))
    ]
    return rows


def main():
    names = tracked(ROOT)
    found = problems(ROOT, names)
    print(json.dumps({'limit_bytes': LIMIT, 'files': len(names), 'problems': found}, ensure_ascii=False, indent=2))
    return 1 if found else 0


if __name__ == '__main__':
    sys.exit(main())
