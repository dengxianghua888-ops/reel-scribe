"""audio-mix must keep the whole picture duration of mixed sound.

Regression: with the picture stream copied from the same input that feeds the
filtered base audio, FFmpeg 6.1 stopped the AAC encoder a few frames early, so
the last tens of milliseconds of a track ending at the picture end were dropped
(a 15 s Work lost 88 ms). Synthetic media; no listening claim.
"""

from pathlib import Path
import hashlib
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import editing_runtime as runtime

FFMPEG = shutil.which('ffmpeg')
FFPROBE = shutil.which('ffprobe')
pytestmark = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason='ffmpeg and ffprobe required')


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def samples(path):
    pcm = subprocess.run(
        [FFMPEG, '-v', 'error', '-i', str(path), '-map', '0:a:0', '-f', 's16le', '-ac', '2', '-ar', '48000', '-'],
        check=True,
        capture_output=True,
    ).stdout
    return len(pcm) // 4


@pytest.mark.parametrize('seconds', [3, 15])
def test_mixed_track_reaches_the_picture_end(tmp_path, seconds):
    picture = tmp_path / 'picture.mp4'
    subprocess.run(
        [
            FFMPEG,
            '-v',
            'error',
            '-f',
            'lavfi',
            '-i',
            f'testsrc2=size=320x180:rate=24:duration={seconds}',
            '-f',
            'lavfi',
            '-i',
            f'anullsrc=r=48000:cl=stereo:d={seconds}',
            '-shortest',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-c:a',
            'aac',
            str(picture),
        ],
        check=True,
    )
    track = tmp_path / 'track.wav'
    subprocess.run(
        [
            FFMPEG,
            '-v',
            'error',
            '-f',
            'lavfi',
            '-i',
            f'sine=frequency=440:sample_rate=48000:duration={seconds}',
            '-ac',
            '2',
            '-c:a',
            'pcm_s16le',
            str(track),
        ],
        check=True,
    )
    receipt = runtime.run(
        {
            'operation': 'audio-mix',
            'source': {'path': str(picture), 'sha256': sha(picture)},
            'base_gain_db': 0,
            'tracks': [
                {
                    'source': {'path': str(track), 'sha256': sha(track)},
                    'start': 0,
                    'end': seconds,
                    'output_start': 0,
                    'gain_db': -6,
                }
            ],
        },
        tmp_path / 'mix',
        runtime.Tools(FFMPEG, FFPROBE),
    )
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    mixed = tmp_path / 'mix' / 'mixed.mp4'
    assert samples(mixed) >= seconds * 48000
