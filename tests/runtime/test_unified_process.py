"""Every raw FFmpeg decode runs through the runtime's owned process path.

A fake FFmpeg fails, hangs or stops short. Each former direct ``subprocess``
call site must then report a contract error (not ``INTERNAL_ERROR``), leave a
``tool-termination-N.json`` diagnostic, and stop within a second of cancellation.
"""

import json
from pathlib import Path
import re
import sys
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import color_check_ops  # noqa: E402
import color_input_ops  # noqa: E402
import color_ops  # noqa: E402
import editing_runtime  # noqa: E402
import multicam_ops  # noqa: E402
from editing_runtime import ContractError, OperationCancelled  # noqa: E402

FAKE = '''#!{python}
import sys, time
mode = {mode!r}
if mode == 'fail':
    sys.stderr.write('boom: invalid data found\\n')
    sys.exit(3)
if mode == 'hang':
    time.sleep(60)
sys.stdout.buffer.write(b'\\x00' * 6)
'''


class FakeTools(editing_runtime.Tools):
    """The real Tools execution path with identity checks replaced by a fixed fake binary."""

    def __init__(self, path):
        super().__init__(ffmpeg=str(path), ffprobe=str(path))

    def binary(self, name):
        return getattr(self, name)


def fake_tools(tmp_path, mode):
    path = tmp_path / ('ffmpeg-' + mode)
    path.write_text(FAKE.format(python=sys.executable, mode=mode), encoding='utf-8')
    path.chmod(0o755)
    return FakeTools(path)


DECODES = {
    'color-lut-apply readback': (
        lambda tools: color_ops._rgb_frames('in.mp4', [0, 1], 4, 2, 'tv', tools),
        'COLOR_READBACK_DECODE_INCOMPLETE',
    ),
    'color-consistency-check luma': (
        lambda tools: color_check_ops._luma_frames('in.mp4', [0, 1], 4, 2, tools),
        'COLOR_CHECK_DECODE_INCOMPLETE',
    ),
    'color-input-transform linear': (
        lambda tools: color_input_ops._linear_frames(
            'in.mp4', [0], {'transfer': 'pq', 'range': 'limited'}, 203, 4, 2, tools
        ),
        'COLOR_INPUT_DECODE_INCOMPLETE',
    ),
    'sync-offset-measure window': (
        lambda tools: multicam_ops.decode_window(tools, 'in.wav', 1.0, 0.5, 8000),
        'SYNC_DECODE_INCOMPLETE',
    ),
}


@pytest.fixture
def run_directory(tmp_path):
    directory = tmp_path / 'run'
    directory.mkdir()
    tokens = (editing_runtime.RUN_DIRECTORY.set(directory), editing_runtime.TOOL_DIAGNOSTIC_SEQUENCE.set(0))
    yield directory
    editing_runtime.TOOL_DIAGNOSTIC_SEQUENCE.reset(tokens[1])
    editing_runtime.RUN_DIRECTORY.reset(tokens[0])


@pytest.mark.parametrize('site', sorted(DECODES))
def test_failure_is_a_tool_failure_with_diagnostic(site, tmp_path, run_directory):
    call, _ = DECODES[site]
    code = 'SYNC_DECODE_FAILED' if site.startswith('sync-offset') else 'TOOL_FAILED'
    with pytest.raises(ContractError, match='^' + code + ': boom'):
        call(fake_tools(tmp_path, 'fail'))
    diagnostic = json.loads((run_directory / 'tool-termination-1.json').read_text(encoding='utf-8'))
    assert diagnostic['exit_code'] == 3
    assert diagnostic['termination_reason'] is None
    assert diagnostic['stdout_bytes'] == 0
    assert 'boom' in diagnostic['stderr']
    assert diagnostic['argv'][1:4] == ['-nostdin', '-v', 'error']


@pytest.mark.parametrize('site', sorted(DECODES))
def test_cancellation_stops_a_hung_decode_within_a_second(site, tmp_path, run_directory):
    call, _ = DECODES[site]
    tools = fake_tools(tmp_path, 'hang')
    cancel = threading.Event()
    token = editing_runtime.RUN_CANCELLATION.set(cancel)
    timer = threading.Timer(0.3, cancel.set)
    timer.start()
    started = time.monotonic()
    try:
        with pytest.raises(OperationCancelled, match='TOOL_CANCELLED'):
            call(tools)
    finally:
        timer.cancel()
        editing_runtime.RUN_CANCELLATION.reset(token)
    assert time.monotonic() - started < 0.3 + 1.0
    diagnostic = json.loads((run_directory / 'tool-termination-1.json').read_text(encoding='utf-8'))
    assert diagnostic['termination_reason'] == 'cancelled'


@pytest.mark.parametrize('site', sorted(DECODES))
def test_short_output_is_reported_by_the_operation(site, tmp_path, run_directory):
    call, code = DECODES[site]
    with pytest.raises(ContractError, match=code):
        call(fake_tools(tmp_path, 'short'))
    assert not list(run_directory.glob('tool-termination-*.json'))


def test_timeout_is_a_contract_error(tmp_path, run_directory):
    tools = fake_tools(tmp_path, 'hang')
    with pytest.raises(ContractError, match='TOOL_TIMEOUT'):
        editing_runtime.exec_tool([tools.ffmpeg], timeout=0.3, binary=True)
    diagnostic = json.loads((run_directory / 'tool-termination-1.json').read_text(encoding='utf-8'))
    assert diagnostic['termination_reason'] == 'timeout'


def test_failed_decode_inside_run_leaves_a_failed_receipt_not_internal_error(tmp_path):
    tools = fake_tools(tmp_path, 'fail')
    original = editing_runtime.execute

    def execute(request, directory, tools):
        return {'frames': len(color_check_ops._luma_frames('in.mp4', [0], 4, 2, tools))}

    editing_runtime.execute = execute
    try:
        receipt = editing_runtime.run({'operation': 'color-consistency-check'}, tmp_path / 'work', tools)
    finally:
        editing_runtime.execute = original
    assert receipt['status'] == 'FAILED'
    assert receipt['error'].startswith('TOOL_FAILED: boom')
    assert 'internal_error' not in receipt
    assert (tmp_path / 'work' / 'tool-termination-1.json').is_file()


def test_tools_never_inherit_the_callers_stdin(tmp_path):
    script = tmp_path / 'reads-stdin'
    script.write_text('#!%s\nimport sys\nprint(repr(sys.stdin.read()))\n' % sys.executable, encoding='utf-8')
    script.chmod(0o755)
    result = editing_runtime.exec_tool([str(script)], timeout=10)
    assert result.stdout.strip() == "''"


ALLOWED = {
    # The one place processes start (the process kernel); diagnostics probe versions and filters outside any run.
    'process_core.py': 1,
    'dependency_discovery.py': 1,
    'tool_identity.py': 1,
}


def test_no_direct_subprocess_outside_the_execution_layer():
    pattern = re.compile(r'subprocess\.(?:run|Popen|call|check_call|check_output)\b')
    found = {}
    for path in sorted((ROOT / 'runtime').glob('*.py')):
        count = len(pattern.findall(path.read_text(encoding='utf-8')))
        if count:
            found[path.name] = count
    assert found == ALLOWED
