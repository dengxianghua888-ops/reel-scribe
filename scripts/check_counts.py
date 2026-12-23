#!/usr/bin/env python3
"""R0.19: tagged numbers in the Markdown docs equal the counts computed from their sources.

A number is tagged by an HTML comment right after it, which Markdown does not render:

    51<!--#registry.atomic--> 个原子操作        保留 **44<!--#materials.e6-units--> 个单元**

Counts come from the registry (registry/skills.json) and the evaluation material files (evals/materials/registry.json,
materials.lock.json). New counts in docs get a tag; untagged numbers are not checked. Exit 1 on any mismatch or
unknown tag.

  python3 scripts/check_counts.py
"""

import copy
import importlib.util
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
TAG = re.compile(r'(\d[\d,]*)<!--#([a-z0-9][a-z0-9_.-]*)-->')
SKIP_DIRS = {'.git', 'node_modules', '.venv', '__pycache__', '.pytest_cache', '.ruff_cache'}


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def counts(root=ROOT):
    """Every count a doc may tag, computed from its source file."""
    root = Path(root)
    rows = json.loads((root / 'registry' / 'skills.json').read_text(encoding='utf-8'))['entries']
    atomic = [row['status'] for row in rows if row['layer'] == 'atomic']
    values = {
        'registry.complex': sum(row['layer'] == 'complex' for row in rows),
        'registry.atomic': len(atomic),
        'registry.synthetic-tested': atomic.count('local-synthetic-tested'),
        'registry.experimental': sum(status.startswith('experimental') for status in atomic),
    }
    materials = root / 'evals' / 'materials'
    if (materials / 'registry.json').is_file():
        candidates = json.loads((materials / 'registry.json').read_text(encoding='utf-8'))['candidates']
        values['materials.candidates'] = len(candidates)
        values['materials.e6-shortlist'] = sum((c.get('shortlist') or {}).get('tag') == 'E6-R0.11' for c in candidates)
    if (materials / 'materials.lock.json').is_file():
        lock = json.loads((materials / 'materials.lock.json').read_text(encoding='utf-8'))
        values['materials.lock-files'] = len(lock['files'])
        values['materials.verified'] = sum(bool(f.get('verified', {}).get('ok')) for f in lock['files'])
        values['materials.e6-units'] = sum('unit' in f.get('e6', {}) for f in lock['files'])
        select = _load('count_select', materials / 'select_materials.py')
        values['materials.e6-units-source-rules'] = select.units(copy.deepcopy(lock))['units']
    return values


def docs(root=ROOT):
    root = Path(root)
    for path in sorted(root.rglob('*.md')):
        if not SKIP_DIRS.intersection(path.relative_to(root).parts):
            yield path


def check(root=ROOT, texts=None):
    """Problems as strings. texts ({relative path: text}) replaces the files on disk."""
    root = Path(root)
    values = counts(root)
    texts = (
        texts if texts is not None else {str(p.relative_to(root)): p.read_text(encoding='utf-8') for p in docs(root)}
    )
    problems, used = [], 0
    for name, text in sorted(texts.items()):
        for match in TAG.finditer(text):
            used += 1
            found, key = int(match.group(1).replace(',', '')), match.group(2)
            line = text.count('\n', 0, match.start()) + 1
            if key not in values:
                problems.append(f'{name}:{line}: unknown count tag {key}')
            elif found != values[key]:
                problems.append(f'{name}:{line}: says {found} for {key}, the source gives {values[key]}')
    return problems, used


def main():
    problems, used = check()
    print(
        json.dumps(
            {'status': 'FAILED' if problems else 'PASSED', 'tagged_numbers': used, 'problems': problems},
            ensure_ascii=False,
            indent=1,
        )
    )
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
