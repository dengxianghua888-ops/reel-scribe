"""visual-layer-render with several layers: each one is visible on exactly its frames [start, end).

Regression for a defect found applying a style plan (2026-12-02): visibility was gated on FFmpeg's
frame index n, which from the second chained overlay on no longer equals the main frame number, so
a second layer starting at frame 52 first appeared near frame 104. Single-layer tests could not see it.
"""

from fractions import Fraction
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import editing_runtime as runtime  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg and ffprobe required'
)
TOOLS = runtime.Tools()
TAGS = ['-colorspace', 'bt709', '-color_trc', 'bt709', '-color_primaries', 'bt709']


def clip(path, colour, size, rate, seconds):
    TOOLS.ff(
        [
            '-f',
            'lavfi',
            '-i',
            f'color=c={colour}:s={size}:r={rate}:d={seconds}',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            *TAGS,
            str(path),
        ]
    )
    return {'path': str(path), 'sha256': runtime.sha256(path)}


def frame_colours(video, frames, x, y, tmp_path):
    """Colour at (x, y) for each requested frame index, decoded by index rather than by seek time."""
    from PIL import Image

    out = {}
    for k in frames:
        png = tmp_path / f'f{k}-{x}.png'
        TOOLS.ff(
            ['-i', str(video), '-vf', f'select=eq(n\\,{k})', '-frames:v', '1', '-fps_mode', 'passthrough', str(png)]
        )
        out[k] = Image.open(png).convert('RGB').getpixel((x, y))
    return out


def near(rgb, want, tol=40):
    return all(abs(a - b) <= tol for a, b in zip(rgb, want, strict=True))


@pytest.mark.parametrize('rate', ['25', '30000/1001'])
def test_chained_layers_keep_their_own_frames(tmp_path, rate):
    base = clip(tmp_path / 'base.mp4', '0xC03020', '320x180', rate, 10)
    layers = []
    # three layers, later ones starting well after earlier ones end, plus one that overlaps the second
    for n, (name, colour, start, length) in enumerate(
        (('a', '0x2040E0', 11, 40), ('b', '0x20E040', 52, 98), ('c', '0xE0E020', 150, 60), ('d', '0xF0F0F0', 120, 20)),
        1,
    ):
        source = clip(tmp_path / f'{name}.mp4', colour, '64x64', rate, 4)
        layers.append(
            {
                'id': name,
                'source': source,
                'source_start_frame': 0,
                'start_frame': start,
                'duration_frames': length,
                'rect': [100 + 70 * (name == 'd'), 50, 64, 64],
                'opacity': 1,
                'z': n,
                'allow_upscale': False,
                'input_color': 'bt709-sdr-limited',
            }
        )
    receipt = runtime.run(
        {'operation': 'visual-layer-render', 'source': base, 'input_color': 'bt709-sdr-limited', 'layers': layers},
        tmp_path / 'out',
        TOOLS,
    )
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    video = Path(receipt['result']['video']['path'])
    colours = {
        'base': (0xC0, 0x30, 0x20),
        'a': (0x20, 0x40, 0xE0),
        'b': (0x20, 0xE0, 0x40),
        'c': (0xE0, 0xE0, 0x20),
        'd': (0xF0, 0xF0, 0xF0),
    }

    def expected(frame, x):
        covering = [
            l
            for l in layers
            if l['rect'][0] <= x < l['rect'][0] + 64
            and l['start_frame'] <= frame < l['start_frame'] + l['duration_frames']
        ]
        return colours[max(covering, key=lambda l: l['z'])['id']] if covering else colours['base']

    for layer in layers:
        a, b, x = layer['start_frame'], layer['start_frame'] + layer['duration_frames'], layer['rect'][0] + 30
        got = frame_colours(video, [a - 1, a, b - 1, b], x, 80, tmp_path)
        assert all(near(rgb, expected(k, x)) for k, rgb in got.items()), (layer['id'], rate, got)
    assert Fraction(receipt['result']['fps']) == Fraction(rate)
