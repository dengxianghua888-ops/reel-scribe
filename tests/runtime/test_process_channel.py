"""Engineering review 2026-12-14, item 1.2: raw-output decodes run through exec_tool.

The colour readbacks (color_ops, color_check_ops, color_input_ops) and the multicam sync decode used to call
subprocess directly. A failing FFmpeg then raised CalledProcessError, which the runtime recorded as INTERNAL_ERROR, a
hung one held a cancellation for up to the 600 s timeout, and the source binding never observed the read. They now
use exec_tool(binary=True): TOOL_FAILED (or the operation's own code) with a tool-termination-N.json diagnostic,
TOOL_TIMEOUT, and cancellation within a fraction of a second. A fake FFmpeg (a Python script) stands in for the real
one; the real FFprobe still probes the media.
"""

import contextlib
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
import editing_runtime as runtime  # noqa: E402

FFMPEG, FFPROBE = shutil.which('ffmpeg'), shutil.which('ffprobe')
needs_media = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason='ffmpeg and ffprobe required')

FAKE = '''#!{python}
import os, sys, time
mode = os.environ.get('FAKE_TOOL_MODE', 'ok')
if mode == 'fail':
    sys.stderr.write('fake decoder: invalid data found when processing input\\n')
    sys.exit(3)
if mode == 'hang':
    time.sleep(60)
sys.stdout.buffer.write(b'\\x00' * (7 if mode == 'short' else 48))
'''


@pytest.fixture
def fake(tmp_path, monkeypatch):
    path = tmp_path / 'fake-ffmpeg'
    path.write_text(FAKE.format(python=sys.executable), encoding='utf-8')
    path.chmod(0o755)

    def mode(value):
        monkeypatch.setenv('FAKE_TOOL_MODE', value)

    return path, mode


class FakeTools(runtime.Tools):
    """The real FFprobe (identity-checked) and a fake FFmpeg, which tool identity would rightly refuse."""

    def __init__(self, fake_ffmpeg):
        super().__init__(FFMPEG, FFPROBE)
        self.fake_ffmpeg = str(fake_ffmpeg)

    def binary(self, name, **options):
        return self.fake_ffmpeg if name == 'ffmpeg' else super().binary(name, **options)


@contextlib.contextmanager
def run_context(directory, cancellation=None):
    tokens = [
        (runtime.RUN_DIRECTORY, runtime.RUN_DIRECTORY.set(directory)),
        (runtime.TOOL_DIAGNOSTIC_SEQUENCE, runtime.TOOL_DIAGNOSTIC_SEQUENCE.set(0)),
        (runtime.RUN_CANCELLATION, runtime.RUN_CANCELLATION.set(cancellation)),
    ]
    try:
        yield
    finally:
        for variable, token in reversed(tokens):
            variable.reset(token)


def test_binary_exec_tool_keeps_bytes_and_diagnoses_failure_timeout_and_cancel(fake, tmp_path):
    path, mode = fake
    with run_context(tmp_path):
        mode('ok')
        assert runtime.exec_tool([str(path)], binary=True).stdout == b'\x00' * 48
        mode('fail')
        with pytest.raises(runtime.ContractError, match='^TOOL_FAILED: fake decoder'):
            runtime.exec_tool([str(path)], binary=True)
        diagnostic = json.loads((tmp_path / 'tool-termination-1.json').read_text(encoding='utf-8'))
        assert diagnostic['exit_code'] == 3 and diagnostic['stdout_bytes'] == 0 and 'stdout' not in diagnostic
        with pytest.raises(runtime.ContractError, match='^SYNC_DECODE_FAILED: fake decoder'):
            runtime.exec_tool([str(path)], binary=True, failure='SYNC_DECODE_FAILED', tail=1000)
        mode('hang')
        started = time.monotonic()
        with pytest.raises(runtime.ContractError, match='^TOOL_TIMEOUT'):
            runtime.exec_tool([str(path)], timeout=0.5, binary=True)
        assert time.monotonic() - started < 5
    cancel = threading.Event()
    with run_context(tmp_path / 'cancel', cancel):
        (tmp_path / 'cancel').mkdir()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        started = time.monotonic()
        with pytest.raises(runtime.OperationCancelled, match='TOOL_CANCELLED'):
            runtime.exec_tool([str(path)], timeout=600, binary=True)
        assert time.monotonic() - started < 1.3, 'cancellation must not wait for the 600 s timeout'
        timer.join()
    # text mode is unchanged
    with run_context(tmp_path / 'text'):
        (tmp_path / 'text').mkdir()
        mode('ok')
        assert runtime.exec_tool([str(path)]).stdout == '\x00' * 48


@needs_media
@pytest.mark.parametrize('site', ['color_ops', 'color_check_ops', 'color_input_ops'])
def test_colour_readbacks_report_tool_failures_not_internal_errors(fake, tmp_path, site):
    path, mode = fake
    tools = FakeTools(path)
    frame = tmp_path / 'frame.mp4'

    def call():
        if site == 'color_ops':
            import color_ops

            return color_ops._rgb_frames(frame, [0], 4, 4, 'tv', tools)
        if site == 'color_check_ops':
            import color_check_ops

            return color_check_ops._luma_frames(frame, [0], 4, 4, tools)
        import color_input_ops

        return color_input_ops._linear_frames(frame, [0], {'range': 'limited', 'transfer': 'pq'}, 203, 4, 4, tools)

    incomplete = {
        'color_ops': 'COLOR_READBACK_DECODE_INCOMPLETE',
        'color_check_ops': 'COLOR_CHECK_DECODE_INCOMPLETE',
        'color_input_ops': 'COLOR_INPUT_DECODE_INCOMPLETE',
    }[site]
    with run_context(tmp_path):
        mode('fail')
        with pytest.raises(runtime.ContractError, match='^TOOL_FAILED: fake decoder'):
            call()
        assert (tmp_path / 'tool-termination-1.json').is_file()
        mode('short')
        with pytest.raises(runtime.ContractError, match=incomplete):
            call()
    cancel = threading.Event()
    (tmp_path / 'cancel').mkdir()
    with run_context(tmp_path / 'cancel', cancel):
        mode('hang')
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        started = time.monotonic()
        with pytest.raises(runtime.OperationCancelled):
            call()
        assert time.monotonic() - started < 1.3
        timer.join()


@needs_media
def test_sync_decode_failure_is_a_failed_receipt_with_a_diagnostic(fake, tmp_path):
    path, mode = fake
    noise = tmp_path / 'room.wav'
    subprocess.run(
        [
            FFMPEG,
            '-nostdin',
            '-v',
            'error',
            '-f',
            'lavfi',
            '-i',
            'anoisesrc=color=pink:seed=7:sample_rate=48000:duration=8',
            '-c:a',
            'pcm_s16le',
            str(noise),
        ],
        check=True,
    )
    clips = {}
    for name, start in (('a', 0), ('b', 1)):
        clips[name] = tmp_path / f'cam-{name}.mov'
        subprocess.run(
            [
                FFMPEG,
                '-nostdin',
                '-v',
                'error',
                '-f',
                'lavfi',
                '-i',
                'color=c=red:s=64x64:r=25:d=6',
                '-ss',
                str(start),
                '-t',
                '6',
                '-i',
                str(noise),
                '-shortest',
                '-c:v',
                'libx264',
                '-pix_fmt',
                'yuv420p',
                '-c:a',
                'pcm_s16le',
                str(clips[name]),
            ],
            check=True,
        )

    def ref(p):
        return {'path': str(p), 'sha256': runtime.sha256(p)}

    windows = [
        {'follower_start': 0.5, 'duration': 1.0, 'reference_start': 0, 'reference_end': 4},
        {'follower_start': 3.0, 'duration': 1.0, 'reference_start': 2.0, 'reference_end': 5.5},
    ]
    request = {
        'operation': 'sync-offset-measure',
        'method': 'audio-correlation',
        'reference': ref(clips['a']),
        'follower': ref(clips['b']),
        'max_spread_seconds': 0.002,
        'min_span_seconds': 2,
        'windows': windows,
        'sample_rate': 8000,
        'min_score': 0.8,
        'min_peak_margin': 0.1,
        'peak_exclusion_seconds': 0.05,
    }
    mode('fail')
    receipt = runtime.run(request, tmp_path / 'run', FakeTools(path))
    assert receipt['status'] == 'FAILED'
    assert receipt['error'].startswith('SYNC_DECODE_FAILED: fake decoder'), receipt['error']
    assert 'INTERNAL_ERROR' not in receipt['error'] and (tmp_path / 'run' / 'tool-termination-1.json').is_file()
    mode('hang')
    cancel = threading.Event()
    timer = threading.Timer(0.5, cancel.set)
    timer.start()
    started = time.monotonic()
    token = runtime.RUN_CANCELLATION.set(cancel)  # as the MCP server does for a cancellable call
    try:
        receipt = runtime.run(request, tmp_path / 'run-cancelled', FakeTools(path))
    finally:
        runtime.RUN_CANCELLATION.reset(token)
        timer.join()
    assert receipt['status'] == 'FAILED' and receipt.get('cancelled') is True, receipt.get('error')
    assert receipt['error'].startswith('TOOL_CANCELLED')
    assert time.monotonic() - started < 10, 'a hung decoder no longer holds the run for its 300 s timeout'


# Follow-up (2026-12-17): the internal measurement and rendering modules also run their tools through exec_tool,
# so cancellation and timeout stop the whole process group (the HTML renderer's browser included) and the calls
# appear in the receipt's tool_calls. Each keeps its own error code; review_gates keeps a failed loudness
# measurement as unknown, which is why exec_tool gained check=False.
CONVERTED = ['cut_points', 'material_profile', 'subject_zones', 'review_gates', 'html_render']


@pytest.mark.parametrize('module', CONVERTED)
def test_measurement_and_render_modules_run_tools_through_exec_tool(module):
    text = (ROOT / 'runtime' / f'{module}.py').read_text(encoding='utf-8')
    assert 'subprocess' not in text and 'exec_tool(' in text


def test_stdin_input_survives_a_slow_reader_and_needs_binary(tmp_path):
    payload = bytes(range(256)) * 8192  # 2 MiB, far beyond a pipe buffer: the write spans several 0.1 s polls
    echo = [sys.executable, '-c', 'import sys, time; time.sleep(0.3); sys.stdout.buffer.write(sys.stdin.buffer.read())']
    with run_context(tmp_path):
        assert runtime.exec_tool(echo, timeout=30, binary=True, input=payload).stdout == payload
        with pytest.raises(runtime.ContractError, match='^TOOL_INPUT_NEEDS_BINARY'):
            runtime.exec_tool(echo, timeout=30, input=payload)


def test_check_false_hands_back_the_exit_but_still_diagnoses_and_stops(fake, tmp_path):
    path, mode = fake
    with run_context(tmp_path):
        mode('fail')
        result = runtime.exec_tool([str(path)], check=False)
        assert result.returncode == 3 and 'invalid data' in result.stderr
        assert json.loads((tmp_path / 'tool-termination-1.json').read_text(encoding='utf-8'))['exit_code'] == 3
        mode('hang')
        with pytest.raises(runtime.ContractError, match='^TOOL_TIMEOUT'):
            runtime.exec_tool([str(path)], timeout=0.5, check=False)


@needs_media
def test_failed_loudness_measurement_stays_unknown_and_is_traced(tmp_path):
    import review_gates

    calls = {'calls': [], 'omitted': 0}
    token = runtime.TOOL_CALLS.set(calls)
    try:
        assert review_gates.measure_loudness(runtime.Tools(FFMPEG, FFPROBE), tmp_path / 'missing.mp4') == (None, None)
    finally:
        runtime.TOOL_CALLS.reset(token)
    assert len(calls['calls']) == 1 and calls['calls'][0]['exit_code'] != 0


def test_binary_stdin_writer_stops_when_unread(tmp_path):
    payload = b'x' * (2 * 1024 * 1024)
    command = [sys.executable, '-c', 'import time; time.sleep(60)']
    with run_context(tmp_path), pytest.raises(runtime.ContractError, match='^TOOL_TIMEOUT'):
        runtime.exec_tool(command, timeout=0.5, binary=True, input=payload)
    cancel = threading.Event()
    cancellation_path = tmp_path / 'cancel'
    cancellation_path.mkdir()
    timer = threading.Timer(0.3, cancel.set)
    with run_context(cancellation_path, cancel):
        timer.start()
        try:
            with pytest.raises(runtime.OperationCancelled, match='^TOOL_CANCELLED'):
                runtime.exec_tool(command, timeout=3, binary=True, input=payload)
        finally:
            timer.join()


def test_binary_stdin_allows_empty_payload_and_early_close(tmp_path):
    with run_context(tmp_path):
        read = [sys.executable, '-c', 'import sys; print(len(sys.stdin.buffer.read()))']
        assert runtime.exec_tool(read, binary=True, input=b'').stdout == b'0\n'
        early = [sys.executable, '-c', 'print("ok")']
        assert runtime.exec_tool(early, binary=True, input=b'x' * (2 * 1024 * 1024)).stdout == b'ok\n'
