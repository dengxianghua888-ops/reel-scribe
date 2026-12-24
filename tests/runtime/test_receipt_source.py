"""What a receipt records about the runtime's own source files, and that a change during a run is caught."""

import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

RUNTIME = Path(__file__).resolve().parents[2] / 'runtime'
sys.path.insert(0, str(RUNTIME))
import editing_runtime as rt  # noqa: E402
from contract_core import fingerprint, sha256  # noqa: E402


def run(folder, monkeypatch, execute=lambda request, directory, tools: {'ok': True}):
    monkeypatch.setattr(rt, 'execute', execute)
    tools = rt.Tools(str(folder / 'no-ffmpeg'), str(folder / 'no-ffprobe'))
    return rt.run({'operation': 'media-inspect'}, folder / 'run', tools)


def test_the_file_table_appears_once_with_one_digest(tmp_path, monkeypatch):
    monkeypatch.delenv(rt.FULL_RECEIPT_ENV, raising=False)
    receipt = run(tmp_path, monkeypatch)
    files, source = receipt['runtime_files'], receipt['runtime_source']
    assert files == {p.name: sha256(p) for p in sorted(RUNTIME.glob('*.py'))}
    assert (source['directory'], source['file_count']) == (str(RUNTIME), len(files))
    assert source['tree_sha256'] == fingerprint(files) and 'elsewhere' not in source
    assert {'contract_core', 'process_core', 'operations'} <= set(source['loaded_and_rechecked'])
    text = (tmp_path / 'run' / 'receipt.json').read_text()
    assert [text.count(digest) for digest in set(files.values()) - {receipt['runtime_sha256']}] == [1] * (
        len(set(files.values())) - 1
    )


def test_the_receipt_is_about_half_of_the_earlier_size(tmp_path, monkeypatch):
    sizes = {}
    for full in ('0', '1'):
        monkeypatch.setenv(rt.FULL_RECEIPT_ENV, full)
        (tmp_path / full).mkdir()
        receipt = run(tmp_path / full, monkeypatch)
        sizes[full] = (tmp_path / full / 'run' / 'receipt.json').stat().st_size
        assert ('runtime_source_snapshot' in receipt) == (full == '1') == ('loaded_runtime_modules' in receipt)
    assert sizes['0'] < 0.55 * sizes['1'], sizes
    # The table itself is the remaining bulk: everything else in a minimal receipt stays small.
    table = len(json.dumps(receipt['runtime_files'], indent=2))
    assert sizes['0'] - table < 6000, sizes


def test_the_earlier_tables_are_available_for_one_version_cycle(tmp_path, monkeypatch):
    monkeypatch.setenv(rt.FULL_RECEIPT_ENV, '1')
    receipt = run(tmp_path, monkeypatch)
    snapshot = receipt['runtime_source_snapshot']
    assert {Path(path).name: digest for path, digest in snapshot.items()} == receipt['runtime_files']
    path = str(RUNTIME / 'contract_core.py')
    assert receipt['loaded_runtime_modules']['contract_core'] == {'path': path, 'sha256': snapshot[path]}


def test_a_runtime_file_replaced_during_the_run_fails_it(tmp_path):
    copy = tmp_path / 'runtime'
    shutil.copytree(RUNTIME, copy, ignore=shutil.ignore_patterns('__pycache__'))
    script = """
import pathlib, sys
sys.path.insert(0, sys.argv[1])
import editing_runtime as rt
def execute(request, directory, tools):
    target = pathlib.Path(sys.argv[1]) / 'process_core.py'
    target.write_text(target.read_text() + '\\n# replaced\\n')
    return {'ok': True}
rt.execute = execute
receipt = rt.run({'operation': 'media-inspect'}, sys.argv[2], rt.Tools('/no/ffmpeg', '/no/ffprobe'))
print(receipt['status'], receipt['error'])
"""
    done = subprocess.run(
        [sys.executable, '-B', '-c', script, str(copy), str(tmp_path / 'run')], capture_output=True, text=True
    )
    expected = 'FAILED RUNTIME_MODULE_SOURCE_CHANGED: ' + str((copy / 'process_core.py').resolve())
    assert done.stdout.strip() == expected, done.stderr


@pytest.mark.parametrize('error', (KeyError('clips'), TypeError('unsupported operand')))
def test_a_raw_key_or_type_error_leaves_a_traceback(tmp_path, monkeypatch, error):
    def broken(request, directory, tools):
        raise error

    receipt = run(tmp_path, monkeypatch, broken)
    assert (receipt['status'], receipt['error']) == ('FAILED', str(error)) and 'internal_error' not in receipt
    text = (tmp_path / 'run' / rt.TRACEBACK).read_text()
    assert 'in broken' in text and rt.TRACEBACK in [row['path'] for row in receipt['artifacts']]


def test_a_contract_refusal_leaves_no_traceback(tmp_path, monkeypatch):
    def refused(request, directory, tools):
        raise rt.ContractError('RANGE_INVALID')

    run(tmp_path, monkeypatch, refused)
    assert not (tmp_path / 'run' / rt.TRACEBACK).exists()
