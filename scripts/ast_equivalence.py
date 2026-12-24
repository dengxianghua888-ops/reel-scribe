#!/usr/bin/env python3
"""Prove a formatting-only change: every changed Python file parses to the same AST.

    python3 scripts/ast_equivalence.py --base HEAD            # working tree against HEAD
    python3 scripts/ast_equivalence.py --base A --head B      # two revisions

Positions, comments and layout are ignored; docstrings are compared with each
line stripped, as a formatter may re-indent them. Any other difference fails,
so a reformatting commit that passes here can go into .git-blame-ignore-revs.
"""

import argparse
import ast
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]


def _git(*args):
    return subprocess.run(['git', *args], cwd=ROOT, capture_output=True, check=True).stdout


def _normalized_docstrings(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                first.value.value = '\n'.join(line.strip() for line in first.value.value.strip().splitlines())
    return tree


def fingerprint(source):
    return ast.dump(_normalized_docstrings(ast.parse(source)), include_attributes=False)


def changed_files(base, head):
    names = _git('diff', '--name-only', '--diff-filter=M', base, *([head] if head else []), '--', '*.py').decode()
    return [name for name in names.splitlines() if name]


def compare(base, head=None):
    report = {'base': base, 'head': head or 'working tree', 'checked': 0, 'different': []}
    for name in changed_files(base, head):
        before = _git('show', f'{base}:{name}')
        after = _git('show', f'{head}:{name}') if head else (ROOT / name).read_bytes()
        report['checked'] += 1
        if fingerprint(before) != fingerprint(after):
            report['different'].append(name)
    report['status'] = 'EQUIVALENT' if not report['different'] else 'DIFFERENT'
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--base', required=True)
    parser.add_argument('--head')
    args = parser.parse_args(argv)
    report = compare(args.base, args.head)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['status'] == 'EQUIVALENT' else 1


if __name__ == '__main__':
    sys.exit(main())
