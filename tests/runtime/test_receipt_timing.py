"""operation-receipt/1 carries start, finish, elapsed time and a per-run tool-call trace."""

from datetime import datetime
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import editing_runtime  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='needs local FFmpeg and ffprobe'
)


def parse_time(value):
    assert value.endswith('Z')
    return datetime.fromisoformat(value[:-1] + '+00:00')


@pytest.fixture(scope='module')
def clip(tmp_path_factory):
    path = tmp_path_factory.mktemp('media') / 'clip.mp4'
    subprocess.run(
        [
            'ffmpeg',
            '-v',
            'error',
            '-y',
            '-f',
            'lavfi',
            '-i',
            'testsrc2=size=64x36:rate=10:duration=1',
            '-f',
            'lavfi',
            '-i',
            'sine=frequency=440:sample_rate=16000:duration=1',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-c:a',
            'aac',
            '-shortest',
            str(path),
        ],
        check=True,
        timeout=60,
    )
    return path


def test_successful_receipt_records_timing_and_tool_calls(clip, tmp_path):
    before = time.monotonic()
    receipt = editing_runtime.run(
        {'operation': 'media-inspect', 'source': {'path': str(clip)}}, tmp_path / 'run', editing_runtime.Tools()
    )
    wall = time.monotonic() - before
    assert receipt['status'] == 'SUCCEEDED'
    assert receipt['runtime_version'] == '0.18.0-dev'
    started, finished = parse_time(receipt['started_at']), parse_time(receipt['finished_at'])
    assert started <= finished
    assert 0 <= receipt['elapsed_seconds'] <= wall
    calls = receipt['tool_calls']
    assert [c['executable'] for c in calls].count('ffprobe') >= 1
    for c in calls:
        assert set(c) == {'executable', 'argv_sha256', 'elapsed_seconds', 'exit_code', 'termination_reason'}
        assert len(c['argv_sha256']) == 64
        assert c['elapsed_seconds'] >= 0
    probe = [c for c in calls if c['executable'] == 'ffprobe' and c['exit_code'] == 0]
    assert probe and all(c['termination_reason'] is None for c in probe)
    # The receipt on disk is the returned one.
    assert json.loads((tmp_path / 'run' / 'receipt.json').read_text(encoding='utf-8')) == receipt


def test_failed_tool_call_is_in_the_trace(tmp_path):
    broken = tmp_path / 'not-media.mp4'
    broken.write_text('not a media file', encoding='utf-8')
    receipt = editing_runtime.run(
        {'operation': 'media-inspect', 'source': {'path': str(broken)}}, tmp_path / 'run', editing_runtime.Tools()
    )
    assert receipt['status'] == 'FAILED' and receipt['error'].startswith('TOOL_FAILED')
    failed = [c for c in receipt['tool_calls'] if c['exit_code'] not in (0, None)]
    assert failed and failed[-1]['executable'] == 'ffprobe'
    assert failed[-1]['termination_reason'] is None
    assert 'elapsed_seconds' in receipt and 'finished_at' in receipt


def test_cancelled_tool_call_records_its_reason(tmp_path):
    script = tmp_path / 'slow'
    script.write_text('#!%s\nimport time\ntime.sleep(30)\n' % sys.executable, encoding='utf-8')
    script.chmod(0o755)
    original = editing_runtime.execute

    def execute(request, directory, tools):
        editing_runtime.exec_tool([str(script)])
        return {}

    cancel = threading.Event()
    token = editing_runtime.RUN_CANCELLATION.set(cancel)
    timer = threading.Timer(0.3, cancel.set)
    editing_runtime.execute = execute
    timer.start()
    try:
        receipt = editing_runtime.run({'operation': 'media-inspect'}, tmp_path / 'run', editing_runtime.Tools())
    finally:
        timer.cancel()
        editing_runtime.execute = original
        editing_runtime.RUN_CANCELLATION.reset(token)
    assert receipt['cancelled'] is True
    slow = [c for c in receipt['tool_calls'] if c['executable'] == 'slow']
    assert len(slow) == 1 and slow[0]['termination_reason'] == 'cancelled'
    assert slow[0]['exit_code'] is not None and slow[0]['elapsed_seconds'] < 5


def test_nested_runs_keep_separate_traces(clip, tmp_path):
    original = editing_runtime.execute
    inner = {}

    def execute(request, directory, tools):
        if request.get('nested'):
            inner['receipt'] = editing_runtime.run(
                {'operation': 'media-inspect', 'source': {'path': str(clip)}}, directory / 'child', tools
            )
            return {}
        return original(request, directory, tools)

    editing_runtime.execute = execute
    try:
        outer = editing_runtime.run(
            {'operation': 'media-inspect', 'nested': True}, tmp_path / 'run', editing_runtime.Tools()
        )
    finally:
        editing_runtime.execute = original
    child = inner['receipt']
    assert child['tool_calls'] and outer['tool_calls'] == []
    assert outer['elapsed_seconds'] >= child['elapsed_seconds']


def test_spawn_failure_is_traced(tmp_path):
    original = editing_runtime.execute

    def execute(request, directory, tools):
        editing_runtime.exec_tool([str(tmp_path / 'does-not-exist')])
        return {}

    editing_runtime.execute = execute
    try:
        receipt = editing_runtime.run({'operation': 'media-inspect'}, tmp_path / 'run', editing_runtime.Tools())
    finally:
        editing_runtime.execute = original
    assert receipt['status'] == 'FAILED'
    assert receipt['tool_calls'][-1]['termination_reason'] == 'spawn-failed'
    assert receipt['tool_calls'][-1]['exit_code'] is None
