"""R1.10: visual-layer-render blends layers that carry alpha (ProRes 4444, yuva420p) over an opaque base.

The FFmpeg-made sample runs everywhere FFmpeg does; the HTML component case runs where the
renderer is installed. The base must stay opaque 4:2:0.
"""

from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import editing_runtime as runtime  # noqa: E402
import html_render  # noqa: E402

pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg and ffprobe required'
)


def ff(*args):
    subprocess.run([shutil.which('ffmpeg'), '-nostdin', '-v', 'error', '-y', *args], check=True)


def ref(path):
    return {'path': str(path), 'sha256': runtime.sha256(path)}


@pytest.fixture
def base(tmp_path):
    path = tmp_path / 'base.mp4'
    ff(
        '-f',
        'lavfi',
        '-i',
        'color=c=0xC03020:s=640x360:r=25:d=3',
        '-f',
        'lavfi',
        '-i',
        'sine=frequency=440:duration=3',
        '-c:v',
        'libx264',
        '-pix_fmt',
        'yuv420p',
        '-color_primaries',
        'bt709',
        '-color_trc',
        'bt709',
        '-colorspace',
        'bt709',
        '-c:a',
        'aac',
        '-shortest',
        str(path),
    )
    return path


def alpha_layer(path, pix_fmt='yuva444p12le'):
    """Fully transparent canvas with one opaque white box at (400,100)-(560,260)."""
    codec = ['-c:v', 'prores_ks', '-profile:v', '4444'] if path.suffix == '.mov' else ['-c:v', 'ffv1']
    # geq writes the alpha plane itself; drawbox would paint the box but leave its alpha at 0.
    ff(
        '-f',
        'lavfi',
        '-i',
        "color=c=white:s=640x360:r=25:d=3,format=rgba,"
        "geq=r=255:g=255:b=255:a='if(between(X,400,559)*between(Y,100,259),255,0)'",
        *codec,
        '-pix_fmt',
        pix_fmt,
        '-color_primaries',
        'bt709',
        '-color_trc',
        'bt709',
        '-colorspace',
        'bt709',
        str(path),
    )
    return path


def layer(source, opacity=1.0):
    return {
        'id': 'card',
        'source': ref(source),
        'source_start_frame': 0,
        'start_frame': 0,
        'duration_frames': 75,
        'rect': [0, 0, 640, 360],
        'opacity': opacity,
        'z': 1,
        'allow_upscale': False,
        'input_color': 'bt709-sdr-limited',
    }


def pixel(video, x, y, tmp_path, t=1.0):
    from PIL import Image

    frame = tmp_path / f'px-{x}-{y}-{t}.png'
    ff('-ss', str(t), '-i', str(video), '-frames:v', '1', str(frame))
    return Image.open(frame).convert('RGB').getpixel((x, y))


def composite(base, layers, tmp_path, name):
    receipt = runtime.run(
        {'operation': 'visual-layer-render', 'source': ref(base), 'input_color': 'bt709-sdr-limited', 'layers': layers},
        tmp_path / name,
        runtime.Tools(),
    )
    return receipt


def close(a, b, tol=12):
    return all(abs(x - y) <= tol for x, y in zip(a, b, strict=True))


def test_alpha_layer_is_transparent_outside_and_opaque_inside(base, tmp_path):
    source = alpha_layer(tmp_path / 'card.mov')
    receipt = composite(base, [layer(source)], tmp_path, 'out')
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    video = receipt['result']['video']['path']
    assert receipt['result']['layers'][0]['source_alpha'] is True
    assert close(pixel(video, 50, 50, tmp_path), (0xC0, 0x30, 0x20)), 'outside the box the base shows through'
    assert close(pixel(video, 480, 180, tmp_path), (255, 255, 255)), 'inside the box the layer covers the base'
    half = composite(base, [layer(source, 0.5)], tmp_path, 'half')['result']['video']['path']
    mid = pixel(half, 480, 180, tmp_path)
    assert close(mid, ((0xC0 + 255) // 2, (0x30 + 255) // 2, (0x20 + 255) // 2), tol=16), 'alpha times opacity'
    assert close(pixel(half, 50, 50, tmp_path), (0xC0, 0x30, 0x20))


def test_base_must_stay_opaque(base, tmp_path):
    source = alpha_layer(tmp_path / 'card.mov')
    receipt = runtime.run(
        {
            'operation': 'visual-layer-render',
            'source': ref(source),
            'input_color': 'bt709-sdr-limited',
            'layers': [layer(base)],
        },
        tmp_path / 'swapped',
        runtime.Tools(),
    )
    assert receipt['status'] == 'FAILED' and receipt['error'].startswith('OVERLAY_8BIT_420_REQUIRED')


@pytest.mark.skipif(not html_render.available(), reason='HTML renderer not installed')
def test_html_component_as_an_alpha_layer(base, tmp_path):
    pytest.importorskip('fontTools')
    import component_render as cr
    import html_render

    if not html_render.available():
        pytest.skip('needs the HTML renderer: (cd tools/html-render && npm ci --ignore-scripts)')
    props = {
        'title': '续航对比',
        'rows': [{'label': '电池', 'value': '5000', 'unit': 'mAh'}, {'label': '重量', 'value': '500', 'unit': 'g'}],
        'active_row': 1,
    }
    out = tmp_path / 'spec.mov'
    result = cr.render(
        'spec-table',
        props,
        'tech-redblack',
        640,
        360,
        25,
        'beside-subject-right',
        3.0,
        out,
        runtime.Tools(),
        tmp_path / 'project',
        alpha=True,
    )
    assert result['renderer']['container'] == 'mov'
    video = composite(base, [layer(out)], tmp_path, 'spec')['result']['video']['path']
    assert close(pixel(video, 50, 50, tmp_path, 2.0), (0xC0, 0x30, 0x20)), 'the base shows where the component is not'
    assert close(pixel(video, 590, 270, tmp_path, 2.0), (0x0E, 0x0E, 0x10), tol=14), (
        'the panel background covers the base'
    )


def test_highlighter_note_over_picture(base, tmp_path):
    """The case alpha layers exist for: a paper note with a highlighter stroke over the speaker."""
    pytest.importorskip('fontTools')
    import component_render as cr
    import html_render

    if not html_render.available():
        pytest.skip('needs the HTML renderer: (cd tools/html-render && npm ci --ignore-scripts)')
    out = tmp_path / 'stroke.mov'
    cr.render(
        'highlighter-stroke',
        {'text': '慢一点，反而更快', 'stroke_range': [{'start': 4, 'end': 8}]},
        'paper-highlighter',
        640,
        360,
        25,
        'lower-third',
        3.0,
        out,
        runtime.Tools(),
        tmp_path / 'project',
        alpha=True,
    )
    video = composite(base, [layer(out)], tmp_path, 'stroke')['result']['video']['path']
    assert close(pixel(video, 300, 296, tmp_path, 2.0), (0xC0, 0x30, 0x20)), 'beside the note the speaker shows'
    assert close(pixel(video, 56, 296, tmp_path, 2.0), (0xF6, 0xF1, 0xE7), tol=14), 'the paper covers the picture'
