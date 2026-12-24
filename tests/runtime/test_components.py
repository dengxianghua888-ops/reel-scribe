"""R1.10: design-token resolution, the component framework and the six stage-1 components.

Rules run everywhere. Font binding and golden frames run where fontTools and the HTML renderer
are installed; golden frames compare the frame at 2.0 s with a small tolerance, since pixels are
only stable within one browser version.
"""

import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import component_render as cr  # noqa: E402
import design_tokens as dt  # noqa: E402
import editing_runtime as runtime  # noqa: E402
import html_render  # noqa: E402

GOLDEN = ROOT / 'tests' / 'runtime' / 'fixtures' / 'golden'
SPEC = {
    'title': '续航对比',
    'rows': [
        {'label': '电池', 'value': '5000', 'unit': 'mAh'},
        {'label': '重量', 'value': '500', 'unit': 'g'},
        {'label': '快充', 'value': '67', 'unit': 'W'},
    ],
    'active_row': 1,
}
QUOTE = {'text': '先看续航，再谈性能', 'emphasis_range': [{'start': 2, 'end': 4}], 'attribution': '测评结论'}
VALUE = {'value': '5000', 'unit': 'mAh', 'label': '电池容量', 'trend': 'up'}
IMPACT = {'number': '3.5', 'unit': '倍', 'caption': '同价位里续航最长的一台'}
STROKE = {'text': '慢一点，反而更快', 'stroke_range': [{'start': 4, 'end': 8}]}
NOTE = {'title': '旁注', 'note': '这里的数据来自官方，实测会略低一些。'}
# component, props, design system, slot, duration: one build per stage-1 component
CASES = [
    ('spec-table', SPEC, 'tech-redblack', 'beside-subject-right', 3.0),
    ('quote-giant', QUOTE, 'bold-type-yellow', 'fullscreen', 2.5),
    ('value-callout', VALUE, 'tech-redblack', 'beside-subject-right', 3.0),
    ('number-impact', IMPACT, 'bold-type-yellow', 'fullscreen', 2.5),
    ('highlighter-stroke', STROKE, 'paper-highlighter', 'lower-third', 3.0),
    ('margin-note', NOTE, 'paper-highlighter', 'margin-note-right', 3.0),
]
try:
    import fontTools  # noqa: F401

    FONTTOOLS = True
except ImportError:
    FONTTOOLS = False


# ---------------------------------------------------------------- tokens


@pytest.mark.parametrize('design', ['tech-redblack', 'bold-type-yellow', 'paper-highlighter'])
def test_every_design_system_resolves_on_both_aspects_it_defines(design):
    facet = dt.load_design_system(design)
    for width, height in ((1920, 1080), (1080, 1920)):
        tokens = dt.resolve(facet, width, height)
        assert all(
            x % 2 == 0 and y % 2 == 0 and w % 2 == 0 and h % 2 == 0 and x + w <= width and y + h <= height
            for x, y, w, h in tokens['slots'].values()
        )
        assert set(tokens['type']) >= {'title', 'value', 'label', 'body'}
        assert tokens['css'].startswith(':root {') and '--accent:' in tokens['css']


def test_sizes_scale_with_the_short_edge_and_failures_are_named():
    facet = dt.load_design_system('ds/tech-redblack@0.1.0')
    full, small = dt.resolve(facet, 1920, 1080), dt.resolve(facet, 640, 360)
    assert full['type']['value']['px'] == 56 and small['type']['value']['px'] == 19  # ceil(56 / 3)
    assert full['slots']['beside-subject-right'] == [1114, 194, 692, 648]
    for args, code in (
        ((facet, 1000, 1000 + 1), 'CANVAS_INVALID'),
        ((facet, 1200, 900), 'ASPECT_UNSUPPORTED'),
        ((facet, 1080, 1080), 'DESIGN_SYSTEM_ASPECT_MISSING'),
    ):
        with pytest.raises(dt.TokenError, match=code):
            dt.resolve(*args)
    with pytest.raises(dt.TokenError, match='DESIGN_SYSTEM_VERSION'):
        dt.load_design_system('ds/tech-redblack@9.9.9')
    unbound = json.loads(json.dumps(facet))
    del unbound['body']['typography']['families']['mono']['font_id']
    with pytest.raises(dt.TokenError, match='FONT_UNBOUND'):
        dt.resolve(unbound, 1920, 1080)


# ---------------------------------------------------------------- props and builds


def test_props_are_checked_against_the_component_table():
    spec = cr.load_component('cmp/spec-table@0.1.0')[0]['body']['props']
    filled, problems = cr.check_props(spec, SPEC)
    assert problems == [] and filled['show_inactive'] is True
    _, problems = cr.check_props(
        spec, {**SPEC, 'active_row': 3, 'title': '这是一个超过十二个字的很长标题啊', 'colour': 'red'}
    )
    assert any('unknown prop: colour' in p for p in problems)
    assert any('at most 12' in p for p in problems) and any('must index rows' in p for p in problems)
    _, problems = cr.check_props(spec, {'rows': [{'label': '电池', 'value': 5000}]})
    assert any('rows[0].value must be string' in p for p in problems)
    quote = cr.load_component('quote-giant')[0]['body']['props']
    _, problems = cr.check_props(quote, {**QUOTE, 'emphasis_range': [{'start': 3, 'end': 30}]})
    assert any('0 <= start < end <= 9' in p for p in problems)


def test_builds_follow_the_component_rules_and_escape_prop_text(tmp_path):
    hostile = {**SPEC, 'title': '<script>x</script>'[:12]}
    manifest = cr.build(
        'spec-table', hostile, 'tech-redblack', 640, 360, 'beside-subject-right', 3.0, tmp_path / 'spec', fonts=False
    )
    page = (tmp_path / 'spec' / 'index.html').read_text(encoding='utf-8')
    assert '<script>x' not in page and '\\u003cscript' in page and '{{' not in page
    assert html_render.check_composition(tmp_path / 'spec') == []
    assert manifest['slot'] == {'name': 'beside-subject-right', 'rect': [372, 64, 230, 216]}
    cr.build('quote-giant', QUOTE, 'bold-type-yellow', 1080, 1920, 'fullscreen', 2.5, tmp_path / 'quote', fonts=False)
    assert html_render.check_composition(tmp_path / 'quote') == []
    for kwargs, code in (
        ({'slot': 'lower-third'}, 'SLOT_NOT_ALLOWED'),
        ({'duration_s': 1.0}, 'DURATION_TOO_SHORT'),
        ({'duration_s': 30.0}, 'DURATION_TOO_LONG'),
        ({'props': {**SPEC, 'active_row': 7}}, 'PROPS_INVALID'),
    ):
        args = {
            'component_id': 'spec-table',
            'props': SPEC,
            'design_system': 'tech-redblack',
            'width': 640,
            'height': 360,
            'slot': 'beside-subject-right',
            'duration_s': 3.0,
            'folder': tmp_path / code,
            'fonts': False,
            **kwargs,
        }
        with pytest.raises(cr.ComponentError, match=code):
            cr.build(**args)


@pytest.mark.parametrize('component, props, design, slot, duration', CASES)
def test_every_component_builds_clean_and_declares_a_motion_its_design_system_allows(
    tmp_path, component, props, design, slot, duration
):
    facet = cr.load_component(component)[0]
    assert facet['body']['motion'] in dt.load_design_system(design)['body']['motion']['allowed']
    assert facet['provenance']['type'] == 'original'
    cr.build(component, props, design, 640, 360, slot, duration, tmp_path / component, fonts=False)
    assert html_render.check_composition(tmp_path / component) == []
    _, problems = cr.check_props(facet['body']['props'], {**props, 'extra': 1})
    assert problems == ['unknown prop: extra']


def test_new_component_rules_are_enforced(tmp_path):
    stroke = cr.load_component('highlighter-stroke')[0]['body']['props']
    _, problems = cr.check_props(stroke, {**STROKE, 'stroke_range': [{'start': 0, 'end': 9}]})
    assert any('0 <= start < end <= 8' in p for p in problems)
    _, problems = cr.check_props(stroke, {**STROKE, 'stroke_range': [{'start': 0, 'end': 2}, {'start': 4, 'end': 6}]})
    assert any('at most 1' in p for p in problems)
    value = cr.load_component('value-callout')[0]['body']['props']
    _, problems = cr.check_props(value, {**VALUE, 'trend': 'sideways', 'value': '12345678901'})
    assert any('trend must be one of' in p for p in problems) and any('at most 10' in p for p in problems)
    for args, code in (
        (('value-callout', VALUE, 'paper-highlighter', 640, 360, 'lower-third', 3.0), 'MOTION_NOT_ALLOWED'),
        (('margin-note', NOTE, 'paper-highlighter', 360, 640, 'margin-note-right', 3.0), 'SLOT_NOT_ALLOWED'),
        (('number-impact', IMPACT, 'bold-type-yellow', 640, 360, 'lower-third', 2.5), 'SLOT_NOT_ALLOWED'),
    ):
        with pytest.raises(cr.ComponentError, match=code):
            cr.build(*args, tmp_path / code, fonts=False)


@pytest.mark.skipif(not FONTTOOLS, reason='fontTools not installed (pip install fonttools==4.60.1)')
def test_fonts_bind_the_chinese_face_and_record_hashes(tmp_path):
    from fontTools.ttLib import TTFont

    manifest = cr.build('quote-giant', QUOTE, 'bold-type-yellow', 640, 360, 'fullscreen', 2.5, tmp_path / 'q')
    record = next(f for f in manifest['fonts'] if f['weight'] == 700)
    font = TTFont(str(tmp_path / 'q' / 'fonts' / 'noto-sans-cjk-sc-700.otf'))
    assert record['source']['face'] == 'Noto Sans CJK SC' and font['name'].getDebugName(1) == 'Noto Sans CJK SC'
    assert len(record['subset_sha256']) == 64 and record['license'] == 'OFL-1.1'
    assert all(ord(ch) in font.getBestCmap() for ch in QUOTE['text'])


# ---------------------------------------------------------------- golden frames


def _difference(a, b):
    from PIL import Image, ImageChops

    one, two = Image.open(a).convert('RGB'), Image.open(b).convert('RGB')
    assert one.size == two.size
    histogram = ImageChops.difference(one, two).histogram()
    total = sum(i * n for channel in range(3) for i, n in enumerate(histogram[channel * 256 : (channel + 1) * 256]))
    return total / (one.size[0] * one.size[1] * 3)


@pytest.mark.skipif(not (FONTTOOLS and html_render.available()), reason='needs fontTools and the HTML renderer')
@pytest.mark.parametrize(
    'component, props, design, slot, duration, golden',
    [
        ('spec-table', SPEC, 'tech-redblack', 'beside-subject-right', 3.0, 'spec-table.tech-redblack.640x360.t2.png'),
        ('quote-giant', QUOTE, 'bold-type-yellow', 'fullscreen', 2.5, 'quote-giant.bold-type-yellow.640x360.t2.png'),
        (
            'value-callout',
            VALUE,
            'tech-redblack',
            'beside-subject-right',
            3.0,
            'value-callout.tech-redblack.640x360.t2.png',
        ),
        (
            'number-impact',
            IMPACT,
            'bold-type-yellow',
            'fullscreen',
            2.5,
            'number-impact.bold-type-yellow.640x360.t2.png',
        ),
        (
            'highlighter-stroke',
            STROKE,
            'paper-highlighter',
            'lower-third',
            3.0,
            'highlighter-stroke.paper-highlighter.640x360.t2.png',
        ),
        (
            'margin-note',
            NOTE,
            'paper-highlighter',
            'margin-note-right',
            3.0,
            'margin-note.paper-highlighter.640x360.t2.png',
        ),
    ],
)
def test_render_matches_its_golden_frame(tmp_path, component, props, design, slot, duration, golden):
    tools = runtime.Tools()
    result = cr.render(
        component, props, design, 640, 360, 25, slot, duration, tmp_path / 'out.mp4', tools, tmp_path / 'project'
    )
    frame = tmp_path / 'frame.png'
    tools.ff(['-ss', '2.0', '-i', str(tmp_path / 'out.mp4'), '-frames:v', '1', str(frame)])
    assert _difference(frame, GOLDEN / golden) < 1.5
    assert result['renderer']['version'] == html_render.PINNED and result['props_sha256']
