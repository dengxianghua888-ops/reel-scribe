"""Engineering review 1.3: operation receipts carry their own clock and tool-call trace.

Runtime 0.18.0-dev adds started_at, finished_at, elapsed_seconds and tool_calls[]
to operation-receipt/1. Each run lists only the processes it started itself; a
nested run lists its own in its own receipt.
"""

from datetime import datetime
import json
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import editing_runtime as rt  # noqa: E402
import process_core  # noqa: E402

PY = sys.executable


class NoTools:
    def doctor(self):
        return {}


def stored(directory):
    return json.loads((Path(directory) / 'receipt.json').read_text(encoding='utf-8'))


def check_clock(receipt):
    start = datetime.fromisoformat(receipt['started_at'])
    end = datetime.fromisoformat(receipt['finished_at'])
    assert start.tzinfo is not None and end.tzinfo is not None
    assert start <= end
    assert isinstance(receipt['elapsed_seconds'], float) and receipt['elapsed_seconds'] >= 0
    # Wall-clock span and monotonic duration agree to within clock granularity.
    assert abs((end - start).total_seconds() - receipt['elapsed_seconds']) < 0.05


def test_runtime_version_is_0_18_0_dev():
    assert rt.VERSION == '0.18.0-dev'


def test_success_failure_and_cancel_receipts_all_carry_the_clock(tmp_path, monkeypatch):
    def execute(request, directory, tools):
        if request['operation'] == 'cancel':
            raise rt.OperationCancelled('TOOL_CANCELLED: test')
        rt.require(request['operation'] == 'ok', 'TEST_REFUSED')
        return {}

    monkeypatch.setattr(rt, 'execute', execute)
    for name, status in (('ok', 'SUCCEEDED'), ('refused', 'FAILED'), ('cancel', 'FAILED')):
        receipt = rt.run({'operation': name}, tmp_path / name, NoTools())
        assert receipt['status'] == status
        check_clock(receipt)
        assert receipt['tool_calls'] == [] and 'tool_calls_omitted' not in receipt
        assert stored(tmp_path / name) == receipt


def test_tool_calls_record_name_digest_duration_exit_and_reason(tmp_path, monkeypatch):
    commands = [[PY, '-c', 'pass'], [PY, '-c', 'import sys; sys.exit(3)'], [PY, '-c', 'import time; time.sleep(5)']]

    def execute(request, directory, tools):
        rt.owned_process(commands[0])
        rt.owned_process(commands[1])
        rt.owned_process(commands[2], timeout=0.3)
        return {}

    monkeypatch.setattr(rt, 'execute', execute)
    receipt = rt.run({'operation': 'trace'}, tmp_path / 'run', NoTools())
    calls = receipt['tool_calls']
    assert [c['executable'] for c in calls] == [Path(PY).name] * 3
    assert [c['exit_code'] for c in calls][:2] == [0, 3]
    assert [c['termination_reason'] for c in calls] == [None, None, 'timeout']
    assert [c['argv_sha256'] for c in calls] == [rt.fingerprint(c) for c in commands]
    assert all(c['elapsed_seconds'] >= 0 for c in calls) and calls[2]['elapsed_seconds'] >= 0.3
    assert set(calls[0]) == {'executable', 'argv_sha256', 'elapsed_seconds', 'exit_code', 'termination_reason'}
    assert receipt['elapsed_seconds'] >= sum(c['elapsed_seconds'] for c in calls) - 0.01


def test_failed_exec_tool_call_is_traced_and_diagnosed(tmp_path, monkeypatch):
    command = [PY, '-c', 'import sys; sys.stderr.write("bad"); sys.exit(2)']

    def execute(request, directory, tools):
        rt.exec_tool(command)
        return {}

    monkeypatch.setattr(rt, 'execute', execute)
    receipt = rt.run({'operation': 'trace'}, tmp_path / 'run', NoTools())
    assert receipt['status'] == 'FAILED' and receipt['error'].startswith('TOOL_FAILED')
    [call] = receipt['tool_calls']
    diagnostic = json.loads((tmp_path / 'run' / 'tool-termination-1.json').read_text(encoding='utf-8'))
    assert call['exit_code'] == diagnostic['exit_code'] == 2
    assert call['argv_sha256'] == rt.fingerprint(diagnostic['argv'])


def test_nested_run_keeps_its_own_trace(tmp_path, monkeypatch):
    def execute(request, directory, tools):
        if request['operation'] == 'parent':
            rt.owned_process([PY, '-c', 'pass'])
            child = rt.run({'operation': 'child'}, Path(directory) / 'child', tools)
            rt.owned_process([PY, '-c', 'import sys; sys.exit(1)'])
            return {'child_elapsed': child['elapsed_seconds']}
        rt.owned_process([PY, '-c', 'import sys; sys.exit(4)'])
        return {}

    monkeypatch.setattr(rt, 'execute', execute)
    parent = rt.run({'operation': 'parent'}, tmp_path / 'run', NoTools())
    child = stored(tmp_path / 'run' / 'child')
    assert [c['exit_code'] for c in parent['tool_calls']] == [0, 1]
    assert [c['exit_code'] for c in child['tool_calls']] == [4]
    assert parent['elapsed_seconds'] >= child['elapsed_seconds'] == parent['result']['child_elapsed']
    assert rt.TOOL_CALLS.get() is None, 'the trace does not outlive its run'


def test_trace_is_capped_and_counts_the_rest(tmp_path, monkeypatch):
    def execute(request, directory, tools):
        for _ in range(3):
            rt.owned_process([PY, '-c', 'pass'])
        return {}

    monkeypatch.setattr(rt, 'execute', execute)
    monkeypatch.setattr(process_core, 'TOOL_CALL_LIMIT', 2)
    receipt = rt.run({'operation': 'many'}, tmp_path / 'run', NoTools())
    assert len(receipt['tool_calls']) == 2 and receipt['tool_calls_omitted'] == 1


def test_cancelled_call_records_its_reason(tmp_path, monkeypatch):
    cancel = threading.Event()

    def execute(request, directory, tools):
        rt.exec_tool([PY, '-c', 'import time; time.sleep(30)'])
        return {}

    monkeypatch.setattr(rt, 'execute', execute)
    token = rt.RUN_CANCELLATION.set(cancel)
    timer = threading.Timer(0.3, cancel.set)
    timer.start()
    try:
        receipt = rt.run({'operation': 'slow'}, tmp_path / 'run', NoTools())
    finally:
        timer.cancel()
        rt.RUN_CANCELLATION.reset(token)
    assert receipt['cancelled'] is True
    [call] = receipt['tool_calls']
    assert call['termination_reason'] == 'cancelled' and call['exit_code'] is not None and call['elapsed_seconds'] < 5


def test_a_tool_that_cannot_start_is_traced(tmp_path, monkeypatch):
    def execute(request, directory, tools):
        rt.exec_tool([str(tmp_path / 'does-not-exist')])
        return {}

    monkeypatch.setattr(rt, 'execute', execute)
    receipt = rt.run({'operation': 'absent'}, tmp_path / 'run', NoTools())
    assert receipt['status'] == 'FAILED'
    [call] = receipt['tool_calls']
    assert call['termination_reason'] == 'spawn-failed' and call['exit_code'] is None


def test_processes_outside_a_run_are_not_traced():
    result = rt.owned_process([PY, '-c', 'pass'])
    assert result.returncode == 0 and rt.TOOL_CALLS.get() is None


@pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='needs ffmpeg and ffprobe')
def test_a_real_operation_traces_its_probe(tmp_path):
    clip = tmp_path / 'clip.mp4'
    subprocess.run(
        [
            'ffmpeg',
            '-v',
            'error',
            '-f',
            'lavfi',
            '-i',
            'color=c=black:s=32x32:r=10:d=1',
            '-pix_fmt',
            'yuv420p',
            str(clip),
        ],
        check=True,
    )
    receipt = rt.run({'operation': 'media-inspect', 'source': {'path': str(clip)}}, tmp_path / 'run', rt.Tools())
    assert receipt['status'] == 'SUCCEEDED' and receipt['runtime_version'] == '0.18.0-dev'
    check_clock(receipt)
    probes = [c for c in receipt['tool_calls'] if c['executable'] == Path(rt.Tools().ffprobe).name]
    assert probes and all(c['exit_code'] == 0 and c['termination_reason'] is None for c in probes)
