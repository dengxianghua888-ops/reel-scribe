"""R1.10 spike: HTML components rendered offline and deterministically by a pinned HyperFrames.

The component rules run everywhere. The render test runs where the renderer is installed
((cd tools/html-render && npm ci --ignore-scripts) plus a headless Chromium); it renders the
fixture card twice, with one and two workers, and expects byte-identical output.
"""

import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import editing_runtime as runtime  # noqa: E402
import html_render  # noqa: E402

CARD = ROOT / 'tests' / 'runtime' / 'fixtures' / 'html-card'


def variant(tmp_path, old, new):
    target = tmp_path / 'card'
    shutil.copytree(CARD, target)
    page = target / 'index.html'
    text = page.read_text(encoding='utf-8')
    assert old in text
    page.write_text(text.replace(old, new), encoding='utf-8')
    return target


def test_fixture_follows_the_component_rules():
    assert html_render.check_composition(CARD) == []


@pytest.mark.parametrize(
    'old, new, expected',
    [
        (
            '<style>',
            '<script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script><style>',
            'external URL',
        ),
        ('<style>', '<script src="lib/gsap.min.js"></script><style>', 'GSAP'),
        ('url("fonts/card-cjk-subset.otf")', 'url("https://fonts.example.org/cjk.otf")', 'external URL'),
        ('url("fonts/card-cjk-subset.otf")', 'local("Noto Sans CJK SC")', 'local() font'),
        ('url("fonts/card-cjk-subset.otf")', 'url("fonts/missing.otf")', 'missing local file'),
        ('<div id="note" class="clip"', '<div id="note"', 'without class "clip"'),
        (' data-no-timeline', '', 'neither data-no-timeline'),
    ],
)
def test_rule_violations_are_named(tmp_path, old, new, expected):
    problems = html_render.check_composition(variant(tmp_path, old, new))
    assert any(expected in p for p in problems), problems


def test_pinned_version_matches_the_lockfile():
    lock = json.loads((ROOT / 'tools' / 'html-render' / 'package-lock.json').read_text(encoding='utf-8'))
    manifest = json.loads((ROOT / 'tools' / 'html-render' / 'package.json').read_text(encoding='utf-8'))
    assert manifest['dependencies']['hyperframes'] == html_render.PINNED
    assert lock['packages']['node_modules/hyperframes']['version'] == html_render.PINNED
    assert all(entry.get('integrity') for name, entry in lock['packages'].items() if name)
    assert lock['packages']['node_modules/hyperframes']['license'] == 'Apache-2.0'


def test_fixture_font_carries_its_licence():
    fonts = CARD / 'fonts'
    assert (fonts / 'OFL.txt').read_text(encoding='utf-8').count('SIL OPEN FONT LICENSE Version 1.1') == 1
    assert 'Noto Sans CJK SC' in (fonts / 'NOTICE.md').read_text(encoding='utf-8')
    assert (fonts / 'card-cjk-subset.otf').stat().st_size < 64 * 1024


def test_render_refuses_a_rule_breaking_component(tmp_path):
    broken = variant(tmp_path, ' data-no-timeline', '')
    with pytest.raises(html_render.RenderError, match='COMPONENT_RULES'):
        html_render.render(broken, tmp_path / 'out.mp4', 25, runtime.Tools())


def test_a_configured_ffmpeg_counts_without_one_on_path(tmp_path, monkeypatch):
    """FFmpeg set through EDITING_FFMPEG / EDITING_FFPROBE or Tools(...) is the one the render hands to HyperFrames,
    so the renderer is available without another copy on PATH."""
    bin_dir = tmp_path / 'bin'
    bin_dir.mkdir()
    for name in ('ffmpeg', 'ffprobe'):
        (bin_dir / name).write_text('#!/bin/sh\n', encoding='utf-8')
    entry = tmp_path / 'hf' / 'bin' / 'hyperframes.mjs'
    entry.parent.mkdir(parents=True)
    entry.write_text('', encoding='utf-8')
    (tmp_path / 'hf' / 'package.json').write_text('{"version": "0.0.0-not-pinned"}', encoding='utf-8')
    monkeypatch.setattr(html_render, 'cli', lambda root=None: entry)
    monkeypatch.setattr(html_render, 'browser', lambda: entry)
    monkeypatch.setattr(html_render.shutil, 'which', lambda name, *a, **k: '/usr/bin/node' if name == 'node' else None)
    for name in ('EDITING_FFMPEG', 'EDITING_FFPROBE'):
        monkeypatch.delenv(name, raising=False)
    assert not html_render.available()
    tools = runtime.Tools(ffmpeg=str(bin_dir / 'ffmpeg'), ffprobe=str(bin_dir / 'ffprobe'))
    assert html_render.available(tools=tools)
    # the render gets past the availability check and stops at the next one (a fake HyperFrames of another version)
    with pytest.raises(html_render.RenderError, match='HTML_RENDERER_VERSION'):
        html_render.render(CARD, tmp_path / 'out.mp4', 25, tools)
    monkeypatch.setenv('EDITING_FFMPEG', str(bin_dir / 'ffmpeg'))
    monkeypatch.setenv('EDITING_FFPROBE', str(bin_dir / 'ffprobe'))
    assert html_render.available() and html_render.available(tools=runtime.Tools())


@pytest.mark.skipif(
    not html_render.available(), reason='renderer not installed: (cd tools/html-render && npm ci --ignore-scripts)'
)
def test_offline_render_is_byte_identical_across_runs_and_workers(tmp_path):
    tools = runtime.Tools()
    before = {str(p.relative_to(CARD)): runtime.sha256(p) for p in CARD.rglob('*') if p.is_file()}
    one = html_render.render(CARD, tmp_path / 'one.mp4', 25, tools)
    after = {str(p.relative_to(CARD)): runtime.sha256(p) for p in CARD.rglob('*') if p.is_file()}
    assert after == before, (
        'rendering must not write into the component (HyperFrames keeps .hyperframes/ history there)'
    )
    two = html_render.render(CARD, tmp_path / 'two.mp4', 25, tools, workers=2)
    assert one['video']['sha256'] == two['video']['sha256']
    assert one['renderer']['version'] == html_render.PINNED and one['renderer']['offline'] is True
    media = tools.probe(one['video']['path'])
    video = next(s for s in media['streams'] if s['codec_type'] == 'video')
    assert (video['avg_frame_rate'], int(video['nb_frames']), video.get('color_transfer')) == ('25/1', 75, 'bt709')
