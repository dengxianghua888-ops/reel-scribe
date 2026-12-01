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


@pytest.mark.parametrize('old, new, expected', [
    ('<style>', '<script src="https://cdn.jsdelivr.net/npm/gsap@3.15.0/dist/gsap.min.js"></script><style>', 'external URL'),
    ('<style>', '<script src="lib/gsap.min.js"></script><style>', 'GSAP'),
    ('url("fonts/card-cjk-subset.otf")', 'url("https://fonts.example.org/cjk.otf")', 'external URL'),
    ('url("fonts/card-cjk-subset.otf")', 'local("Noto Sans CJK SC")', 'local() font'),
    ('url("fonts/card-cjk-subset.otf")', 'url("fonts/missing.otf")', 'missing local file'),
    ('<div id="note" class="clip"', '<div id="note"', 'without class "clip"'),
    (' data-no-timeline', '', 'neither data-no-timeline'),
])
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


@pytest.mark.skipif(not html_render.available(), reason='renderer not installed: (cd tools/html-render && npm ci --ignore-scripts)')
def test_offline_render_is_byte_identical_across_runs_and_workers(tmp_path):
    tools = runtime.Tools()
    before = {str(p.relative_to(CARD)): runtime.sha256(p) for p in CARD.rglob('*') if p.is_file()}
    one = html_render.render(CARD, tmp_path / 'one.mp4', 25, tools)
    after = {str(p.relative_to(CARD)): runtime.sha256(p) for p in CARD.rglob('*') if p.is_file()}
    assert after == before, 'rendering must not write into the component (HyperFrames keeps .hyperframes/ history there)'
    two = html_render.render(CARD, tmp_path / 'two.mp4', 25, tools, workers=2)
    assert one['video']['sha256'] == two['video']['sha256']
    assert one['renderer']['version'] == html_render.PINNED and one['renderer']['offline'] is True
    media = tools.probe(one['video']['path'])
    video = next(s for s in media['streams'] if s['codec_type'] == 'video')
    assert (video['avg_frame_rate'], int(video['nb_frames']), video.get('color_transfer')) == ('25/1', 75, 'bt709')
