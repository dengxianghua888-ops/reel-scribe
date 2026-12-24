"""The formatting proof used before a commit goes into .git-blame-ignore-revs."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location('ast_equivalence', ROOT / 'scripts' / 'ast_equivalence.py')
ast_equivalence = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(ast_equivalence)

COMPACT = 'def f(a,b):\n    """Sum.\n\n       Two numbers."""\n    x=a+b;return x\n'
FORMATTED = 'def f(a, b):\n    """Sum.\n\n    Two numbers.\n    """\n    x = a + b\n    return x  # same\n'


def test_layout_comments_and_docstring_indent_are_ignored():
    assert ast_equivalence.fingerprint(COMPACT) == ast_equivalence.fingerprint(FORMATTED)


def test_any_semantic_change_is_detected():
    assert ast_equivalence.fingerprint(COMPACT) != ast_equivalence.fingerprint(COMPACT.replace('a+b', 'b+a'))
    assert ast_equivalence.fingerprint(COMPACT) != ast_equivalence.fingerprint(COMPACT.replace('Two', 'Three'))
    assert ast_equivalence.fingerprint("x = 'a b'\n") != ast_equivalence.fingerprint("x = 'a  b'\n")


def test_working_tree_comparison_runs_against_head():
    report = ast_equivalence.compare('HEAD')
    assert report['status'] in ('EQUIVALENT', 'DIFFERENT') and report['checked'] >= 0
