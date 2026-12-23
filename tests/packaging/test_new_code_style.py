"""R1.17: stricter ruff rules apply to every file outside the legacy list, new files included."""

from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
import check_new_code_style  # noqa: E402


def test_findings_outside_the_legacy_list_fail_and_clean_legacy_files_are_noted():
    found = {
        'runtime/new_ops.py': ['runtime/new_ops.py:3:9: E701 Multiple statements on one line (colon)'],
        'runtime/old_ops.py': ['runtime/old_ops.py:1:1: C901 `f` is too complex (16 > 15)'],
    }
    problems, clean = check_new_code_style.check(found, {'runtime/old_ops.py', 'runtime/fixed_ops.py'})
    assert problems == ['runtime/new_ops.py:3:9: E701 Multiple statements on one line (colon)']
    assert clean == ['runtime/fixed_ops.py']


def test_the_legacy_list_names_existing_files_only():
    legacy = check_new_code_style.read_legacy()
    assert legacy and all((ROOT / relative).is_file() for relative in legacy)
    assert not legacy & {'scripts/check_new_code_style.py', 'scripts/coverage_baseline.py', 'scripts/check_counts.py'}


def test_the_repository_passes():
    pytest.importorskip('ruff')
    assert check_new_code_style.main([]) == 0
