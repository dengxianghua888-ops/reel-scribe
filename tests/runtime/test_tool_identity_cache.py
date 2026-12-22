"""Tool identity between a run's start and end checks compares file state (engineering plan 3.4)."""

import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))

import contract_core  # noqa: E402
import editing_runtime as rt  # noqa: E402
import tool_identity  # noqa: E402

needs_ffmpeg = pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='FFmpeg required')


@pytest.fixture
def clip(tmp_path):
    path = tmp_path / 'clip.mp4'
    subprocess.run(
        [shutil.which('ffmpeg'), '-v', 'error', '-f', 'lavfi', '-i', 'testsrc=size=64x36:rate=25:duration=2',
         '-pix_fmt', 'yuv420p', str(path)],
        check=True,
    )  # fmt: skip
    return {'path': str(path), 'sha256': contract_core.sha256(path)}


@pytest.fixture
def own_tools(tmp_path):
    """Private copies of the real binaries, so a test can replace them without touching the system."""
    folder = tmp_path / 'bin'
    folder.mkdir()
    for name in ('ffmpeg', 'ffprobe'):
        shutil.copy2(Path(shutil.which(name)).resolve(), folder / name)
        (folder / name).chmod(0o755)  # Homebrew installs its binaries read-only
    return folder


def _extract(tools, clip, out, times):
    return rt.run({'operation': 'frame-extract', 'source': clip, 'times': times}, out, tools)


@needs_ffmpeg
def test_a_frame_extract_hashes_the_tools_a_constant_number_of_times(tmp_path, clip):
    counts = []
    for times in ([0.5], [0.1 * i for i in range(1, 13)]):
        before = tool_identity.FULL_HASHES[0]
        receipt = _extract(rt.Tools(), clip, tmp_path / f'out-{len(times)}', times)
        assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
        counts.append(tool_identity.FULL_HASHES[0] - before)
    # Start (doctor) and end check, two files each with the chain re-verified: 8, whatever the frame count.
    assert counts == [8, 8]


def test_an_unchanged_file_state_reuses_the_last_full_hash(tmp_path):
    path = tmp_path / 'tool'
    path.write_bytes(b'version one')
    first = tool_identity.digest(path)
    before = tool_identity.FULL_HASHES[0]
    assert tool_identity.digest(path, trust_unchanged=True) == first
    assert tool_identity.FULL_HASHES[0] == before
    path.write_bytes(b'version two')
    assert tool_identity.digest(path, trust_unchanged=True) != first
    assert tool_identity.FULL_HASHES[0] == before + 1


@needs_ffmpeg
def test_replacing_an_executable_during_a_run_fails_with_identity_changed(tmp_path, clip, own_tools):
    class Swapping(rt.Tools):
        used = 0

        def binary(self, name, full=False):
            if name == 'ffmpeg':
                Swapping.used += 1
                if Swapping.used == 2:  # after the first frame, before the second identity check
                    shutil.copy2(own_tools / 'ffprobe', own_tools / 'ffmpeg.new')
                    (own_tools / 'ffmpeg.new').replace(own_tools / 'ffmpeg')
            return super().binary(name, full)

    tools = Swapping(ffmpeg=str(own_tools / 'ffmpeg'), ffprobe=str(own_tools / 'ffprobe'))
    receipt = _extract(tools, clip, tmp_path / 'out', [0.5, 1.0])
    assert receipt['status'] == 'FAILED'
    assert 'TOOL_IDENTITY_CHANGED: ffmpeg' in receipt['error']


@needs_ffmpeg
def test_a_replacement_that_keeps_the_file_state_is_caught_by_the_full_check(own_tools, monkeypatch):
    tools = rt.Tools(ffmpeg=str(own_tools / 'ffmpeg'), ffprobe=str(own_tools / 'ffprobe'))
    tools.doctor()
    # Simulate the documented gap: same device, inode, size and times, different bytes.
    monkeypatch.setattr(tool_identity, '_stat_key', lambda path: ('same',))
    tool_identity.digest(own_tools / 'ffprobe')  # remember the original bytes under the constant state
    data = bytearray((own_tools / 'ffprobe').read_bytes())
    data[-1] ^= 0xFF
    (own_tools / 'ffprobe').write_bytes(bytes(data))
    assert tools.binary('ffprobe') == str((own_tools / 'ffprobe').resolve())  # between checks: not seen
    with pytest.raises(rt.ContractError, match='TOOL_IDENTITY_CHANGED: ffprobe'):
        tools.binary('ffprobe', full=True)  # the end-of-run check hashes in full


def _give_new_bytes(binary):
    """Other bytes, same program. The copy gets a new inode: macOS kills a signed executable that was
    changed in place, and there the new bytes come from signing it again."""
    changed = binary.with_name(binary.name + '.new')
    shutil.copy2(binary, changed)
    if sys.platform == 'darwin':
        subprocess.run(['codesign', '--force', '--sign', '-', '--identifier', 'changed', str(changed)], check=True)
    else:
        with changed.open('ab') as stream:
            stream.write(b'\0')
    changed.replace(binary)


@needs_ffmpeg
def test_the_version_probe_is_reused_only_for_the_same_binary_bytes(own_tools):
    first = tool_identity.inspect_tool(str(own_tools / 'ffprobe'))
    probes = tool_identity.VERSION_PROBES[0]
    again = tool_identity.inspect_tool(str(own_tools / 'ffprobe'))
    assert again == first  # reuse leaves the report unchanged, so receipts stay comparable
    assert tool_identity.VERSION_PROBES[0] == probes
    _give_new_bytes(own_tools / 'ffprobe')  # a new identity: the probe must run again
    changed = tool_identity.inspect_tool(str(own_tools / 'ffprobe'))
    assert changed['identity_sha256'] != first['identity_sha256'] and changed['version'] == first['version']
    assert tool_identity.VERSION_PROBES[0] == probes + 1
