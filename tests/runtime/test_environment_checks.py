"""A missing CJK font is one clear collection failure, not many scattered test failures."""

import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[2]


def project(tmp_path):
    source = (ROOT / 'tests' / 'conftest.py').read_text(encoding='utf-8')
    source, count = re.subn(
        r'KNOWN_LOCATIONS = \((?:.|\n)*?\n\)\n', "KNOWN_LOCATIONS = (Path('/nonexistent/font.ttc'),)\n", source
    )
    assert count == 1
    (tmp_path / 'conftest.py').write_text(source, encoding='utf-8')
    (tmp_path / 'test_sample.py').write_text(
        'def test_needs_font(cjk_font):\n    assert cjk_font\n\n'
        'def test_needs_font_too(cjk_font):\n    assert cjk_font\n\n'
        'def test_plain():\n    assert True\n',
        encoding='utf-8',
    )
    env = {key: value for key, value in os.environ.items() if key != 'EDITING_TEST_CJK_FONT'}
    env['PATH'] = str(tmp_path)  # no fc-match
    return env


def run(tmp_path, env, *args):
    return subprocess.run(
        [sys.executable, '-m', 'pytest', '-q', '-p', 'no:cacheprovider', str(tmp_path), *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=tmp_path,
        timeout=120,
    )


def test_missing_font_stops_collection_once_with_install_hint(tmp_path):
    result = run(tmp_path, project(tmp_path))
    output = result.stdout + result.stderr
    assert result.returncode != 0
    assert output.count('2 selected tests need the CJK font') == 1
    assert 'fonts-noto-cjk' in output and 'EDITING_TEST_CJK_FONT' in output
    assert 'passed' not in output and 'failed' not in output


def test_explicit_deselection_runs_the_rest(tmp_path):
    result = run(tmp_path, project(tmp_path), '-m', 'not cjk_font')
    assert result.returncode == 0, result.stdout + result.stderr
    assert '1 passed, 2 deselected' in result.stdout


def test_configured_font_must_exist(tmp_path):
    env = project(tmp_path)
    env['EDITING_TEST_CJK_FONT'] = str(tmp_path / 'missing.ttc')
    result = run(tmp_path, env)
    assert result.returncode != 0
    assert 'must name an existing absolute font file' in result.stdout + result.stderr


def test_configured_font_is_used(tmp_path):
    env = project(tmp_path)
    font = tmp_path / 'stand-in.ttc'
    font.write_bytes(b'not checked here')
    env['EDITING_TEST_CJK_FONT'] = str(font)
    result = run(tmp_path, env)
    assert result.returncode == 0, result.stdout + result.stderr
    assert '3 passed' in result.stdout
