"""Seeking to a clip instead of decoding from the file's start must not change one frame or sample of the render.

Compared is what the encoder is given, not the encoded file: some x264 builds with several threads (the one in
Ubuntu 26.04 among them) now and then encode the very same frames into slightly different bytes.
"""

from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import synthetic_media as sm
import editing_runtime as rt
import media_tools
import timeline_render


def recording(path, *codec, seconds=16):
    """A moving picture with B-frames and a long GOP, and a changing tone with noise."""
    picture = f'testsrc2=s=160x90:r=30000/1001:d={seconds}'
    sound = f"aevalsrc='0.3*sin(2*PI*(200+40*t)*t)+0.05*random(0)':s=48000:d={seconds}"
    video = ['-c:v', 'libx264', '-preset', 'veryfast', '-bf', '3', '-g', '200', '-pix_fmt', 'yuv420p']
    sm.ffmpeg('-f', 'lavfi', '-i', picture, '-f', 'lavfi', '-i', sound, *video, *codec, path)
    return Path(path)


def frames_and_samples(plan, folder, monkeypatch):
    """Render for real, then run the same inputs and filters again with a checksum per frame in place of the encoders."""
    calls, real = [], media_tools.Tools.ff
    with monkeypatch.context() as patch:
        patch.setattr(media_tools.Tools, 'ff', lambda self, args, **kw: calls.append(args) or real(self, args, **kw))
        request = {'operation': 'timeline-render', 'plan': plan, 'audio_backend': {'kind': 'ffmpeg-atempo'}}
        receipt = rt.run(request, folder, sm.tools())
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    [args] = [args for args in calls if '-filter_complex' in args]
    given = folder / 'given.framemd5'
    to_encoder = args[: args.index('-c:v')]
    sm.tools().ff([*to_encoder, '-c:v', 'rawvideo', '-c:a', 'pcm_f32le', '-f', 'framemd5', str(given)])
    rows = [line.split(',') for line in given.read_text().splitlines() if not line.startswith('#')]
    picture = [row for row in rows if row[0] == '0']
    assert len(picture) == receipt['result']['decoded_frames'] and len(rows) > len(picture)
    return rows


def test_late_clips_render_the_same_frames_and_samples_with_and_without_seeking(tmp_path, monkeypatch):
    sources = {
        'phone': recording(tmp_path / 'phone.mp4', '-c:a', 'aac'),
        'screen': recording(tmp_path / 'screen.mkv', '-c:a', 'aac', '-output_ts_offset', '1.7'),
    }
    clips = [
        {'id': 'late', 'source_id': 'phone', 'start': 12.313, 'end': 13.4, 'gain_db': 0},
        {'id': 'early', 'source_id': 'phone', 'start': 0.5, 'end': 1.2, 'gain_db': -6},
        {'id': 'fast', 'source_id': 'screen', 'start': 9.07, 'end': 10.9, 'gain_db': 0, 'speed': '5/4'},
        {'id': 'quiet', 'source_id': 'screen', 'start': 13, 'end': 14, 'gain_db': 0, 'mute': True},
        {'id': 'middle', 'source_id': 'phone', 'start': 7.9, 'end': 8.6, 'gain_db': 0},
    ]
    plan = {
        'schema': 'execution-plan/1',
        'fps': '25',
        'width': 160,
        'height': 90,
        'fit': 'contain',
        'sources': {name: sm.ref(path) for name, path in sources.items()},
        'clips': clips,
    }
    sought, real = [], timeline_render._video_seek
    monkeypatch.setattr(timeline_render, '_video_seek', lambda m, a: sought.append(real(m, a)) or sought[-1])
    seeking = frames_and_samples(plan, tmp_path / 'seeking', monkeypatch)
    assert [bool(options) for options in sought] == [True, False, True, True, True]
    monkeypatch.setattr(timeline_render, '_video_seek', lambda media, start: [])
    assert frames_and_samples(plan, tmp_path / 'whole', monkeypatch) == seeking
    clips[0].update(start=clips[0]['start'] + 0.04, end=clips[0]['end'] + 0.04)  # one frame later is seen
    assert frames_and_samples(plan, tmp_path / 'later', monkeypatch) != seeking


@pytest.mark.parametrize(
    'names, start, expected',
    [
        ('mov,mp4,m4a,3gp,3g2,mj2', 65.25, '60.250000'),
        ('matroska,webm', 5.5, '0.500000'),
        ('mov,mp4,m4a,3gp,3g2,mj2', 5, None),
        ('mpegts', 65.25, None),
        ('avi', 65.25, None),
        ('', 65.25, None),
    ],
)
def test_only_indexed_containers_are_sought_in(names, start, expected):
    options = timeline_render._video_seek({'media': {'format': {'format_name': names}}}, start)
    assert (options[-1] if options else None) == expected


def test_the_threaded_frame_scan_sees_the_same_frames(tmp_path):
    source = recording(tmp_path / 'source.mkv', '-c:a', 'aac')
    fields = 'frame=best_effort_timestamp,pkt_duration,duration'
    command = ['-v', 'error', '-select_streams', 'v:0', '-read_intervals', '4.2%9.7', '-show_frames']
    command += ['-show_entries', fields, '-of', 'json', str(source)]
    probe = sm.tools().binary('ffprobe')
    one = subprocess.check_output([probe, '-threads', '1', *command])
    assert one.count(b'timestamp') > 100 and subprocess.check_output([probe, '-threads', '0', *command]) == one
