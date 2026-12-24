"""R1.10: a style plan applied to a Work through the write channel, and one component instance changed.

Uses the R0.7 baseline Work (five 2-second clips, 320x180, 25 fps). Without Node the component
renderer is replaced by FFmpeg: an opaque box in the component's slot whose colour comes from the
props, transparent elsewhere, so a rendered Work shows which props each instance has. With the
HTML renderer installed, one test also applies a plan with real components.
"""

import copy
import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TASKDIR = ROOT / 'evals' / 'tasks' / 'revision-baseline'
sys.path.insert(0, str(ROOT / 'runtime'))
import design_tokens as dt  # noqa: E402
import editing_runtime as runtime  # noqa: E402
import style_apply  # noqa: E402
import style_pack_compile as spc  # noqa: E402
import write_channel as channel  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup_state = _load('style_setup_state', TASKDIR / 'setup_state.py')
judge = _load('style_judge', TASKDIR / 'judge.py')
TOOLS = runtime.Tools()


def _font_available():
    try:
        setup_state.find_font()
        return True
    except SystemExit:
        return False


pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe') and _font_available()),
    reason='ffmpeg, ffprobe and fonts-noto-cjk are required (CI installs them)',
)


def sig(sid, kind, source, span, **extra):
    return {
        'id': sid,
        'type': kind,
        'text': extra.pop('text', sid),
        'source': 'rule',
        'confidence': 0.95,
        'evidence': {'source_id': source, 'word_ids': [sid + '-w'], 'source_range_ms': span},
        **extra,
    }


PROFILE = {
    'schema': 'material-profile/1',
    'sources': [{'source_id': f's{i}', 'kind': 'video', 'spec': {'width': 320, 'height': 180}} for i in range(1, 6)],
    'signals': [
        sig('n1', 'numeric', 's1', [500, 1100], fields={'value': 40, 'unit': '℃', 'label': '机身温度'}),
        sig('p1', 'spec_pair', 's2', [200, 1200], fields={'label': '电池', 'value': '5000', 'unit': 'mAh', 'index': 0}),
        sig('p2', 'spec_pair', 's4', [100, 1100], fields={'label': '重量', 'value': '500', 'unit': 'g', 'index': 1}),
    ],
    'visual': {
        'subject_tracks': [
            {'source_id': 's2', 'kind': 'face', 'boxes': [{'x': 30, 'y': 30, 'width': 60, 'height': 90}]}
        ]
    },
}


def colour(props):
    return hashlib.sha256(json.dumps(props, ensure_ascii=False, sort_keys=True).encode('utf-8')).hexdigest()[:6].upper()


def fake_renderer(calls):
    def render(job, fps, output, tools, workdir):
        calls.append(job)
        x, y, w, h = dt.resolve(dt.load_design_system(job['design_system']), job['width'], job['height'])['slots'][
            job['slot']
        ]
        frames = round(job['duration_s'] * fps)
        alpha = f"if(between(X,{x},{x + w - 1})*between(Y,{y},{y + h - 1}),255,0)"
        tools.ff(
            [
                '-f',
                'lavfi',
                '-i',
                f'color=c=0x{colour(job["props"])}:s={job["width"]}x{job["height"]}:r={fps}',
                '-frames:v',
                str(frames),
                '-vf',
                f"format=rgba,geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='{alpha}'",
                '-c:v',
                'prores_ks',
                '-profile:v',
                '4444',
                '-pix_fmt',
                'yuva444p12le',
                str(output),
            ]
        )

    return render


@pytest.fixture(scope='module')
def baseline(tmp_path_factory):
    root = tmp_path_factory.mktemp('style-baseline')
    (root / 'work').mkdir()
    (root / 'run').mkdir()
    setup_state.build(root / 'work', root / 'run')
    return root, json.loads((root / 'run' / 'initial.json').read_text(encoding='utf-8'))


@pytest.fixture
def work(baseline, tmp_path, monkeypatch):
    root, initial = baseline
    store = tmp_path / 'work.sqlite3'
    shutil.copyfile(root / 'work' / 'work.sqlite3', store)
    calls = []
    monkeypatch.setattr(style_apply, 'RENDERER', fake_renderer(calls))
    return store, initial, calls


def plan_file(store, doc, pack='speech-spec-redline', size=(320, 180), name='plan.json', profile=None):
    plan = spc.compile_pack(pack, profile or PROFILE, spc.edit_map_from_document(doc), *size)
    path = Path(store).parent / name
    path.write_text(spc.dumps(plan), encoding='utf-8')
    return plan, {'path': name, 'sha256': runtime.sha256(path)}


def intent(initial, op, params, edit_id, base_version=None, frozen=('captions', 'audio_tracks', 'caption_style')):
    return {
        'schema': 'edit-intent/1',
        'edit_id': edit_id,
        'work_id': initial['work_id'],
        'base_version': base_version or initial['head_version'],
        'op': op,
        'params': params,
        'frozen': list(frozen),
    }


def apply(store, initial, ref, edit_id='style-apply-0001', base_version=None):
    lease = channel.open_lease(store, 'test-host')['lease_id']
    receipt = channel.submit(
        store, intent(initial, 'apply_style_plan', {'style_plan': ref}, edit_id, base_version), lease, TOOLS
    )
    channel.release_lease(store, lease)
    return receipt


def test_a_plan_becomes_style_layers_and_nothing_else_changes(work):
    store, initial, calls = work
    plan, ref = plan_file(store, initial['head_document'])
    assert [e['status'] for e in plan['events']] == ['SCHEDULED'] * 3
    receipt = apply(store, initial, ref)
    assert (receipt['outcome'], receipt['readback']['status']) == ('committed', 'verified'), receipt
    assert receipt['actual_diff']['components'] == [
        'style.inst-single-value-1',
        'style.inst-spec-row-1',
        'style.inst-spec-row-2',
    ]
    document, _, _ = judge.read_store(store)
    head = initial['head_document']
    for key in ('plan', 'captions', 'audio_tracks', 'caption_style', 'style_bindings'):
        assert document[key] == head[key], key
    layers = document['visual_layers']
    first = layers['style.inst-single-value-1']
    assert (first['anchor_clip_id'], first['offset_frames']) == ('c1', 11)  # 420 ms at 25 fps
    assert (
        layers['style.inst-spec-row-1']['anchor_clip_id'] == 'c2'
        and layers['style.inst-spec-row-2']['anchor_clip_id'] == 'c4'
    )
    assert all(layer['rect'] == [0, 0, 320, 180] for layer in layers.values())
    note = document['notes']['style_plan']
    assert note['plan_sha256'] == ref['sha256'] and note['pack'] == 'speech-spec-redline@0.1.0'
    assert note['instances']['inst-spec-row-2']['props']['active_row'] == 1
    assert document['notes']['manual-note'] == head['notes']['manual-note']
    assert len(calls) == 3


def test_reapplying_a_changed_plan_replaces_layers_that_keep_their_ids(work):
    """A recompiled plan reuses instance ids: the old layers are listed as removed and come back with new content;
    the readback must not ask for them to be absent."""
    store, initial, calls = work
    _, ref = plan_file(store, initial['head_document'])
    applied = apply(store, initial, ref)
    warmer = copy.deepcopy(PROFILE)
    warmer['signals'][0]['fields']['value'] = 41
    before, _, _ = judge.read_store(store)
    _, changed = plan_file(store, before, name='plan-41.json', profile=warmer)
    receipt = apply(store, initial, changed, 'style-apply-0002', applied['new_version'])
    assert (receipt['outcome'], receipt['readback']['status']) == ('committed', 'verified'), receipt.get('readback')
    after, _, _ = judge.read_store(store)
    hit = 'style.inst-single-value-1'
    assert (
        hit in after['visual_layers']
        and after['visual_layers'][hit]['source'] != before['visual_layers'][hit]['source']
    )
    assert sorted(after['visual_layers']) == sorted(before['visual_layers'])


def test_style_ops_are_refused_by_name_where_the_templates_are_not_installed(work, monkeypatch):
    store, initial, calls = work
    monkeypatch.setattr(channel, 'style_ops_available', lambda root=None: False)
    _, ref = plan_file(store, initial['head_document'])
    refused = apply(store, initial, ref)
    assert refused['outcome'] == 'rejected' and refused['rejection']['code'] == 'STYLE_OPS_NOT_INSTALLED', refused
    assert calls == []


def test_changing_one_instance_rerenders_only_that_one(work, tmp_path):
    store, initial, calls = work
    _, ref = plan_file(store, initial['head_document'])
    applied = apply(store, initial, ref)
    before, _, _ = judge.read_store(store)
    rows = before['notes']['style_plan']['instances']['inst-spec-row-2']['props']['rows']
    rows[1] = {**rows[1], 'value': '0.5', 'unit': 'kg'}
    lease = channel.open_lease(store, 'test-host')['lease_id']
    change = intent(
        initial,
        'set_component_props',
        {'instance_id': 'inst-spec-row-2', 'props': {'rows': rows}},
        'style-props-0001',
        applied['new_version'],
    )
    receipt = channel.submit(store, change, lease, TOOLS)
    assert (receipt['outcome'], receipt['readback']['status']) == ('committed', 'verified'), receipt
    assert receipt['actual_diff']['components'] == ['style.inst-spec-row-2']
    after, _, _ = judge.read_store(store)
    for lid in ('style.inst-single-value-1', 'style.inst-spec-row-1'):
        assert after['visual_layers'][lid] == before['visual_layers'][lid]
    changed = after['visual_layers']['style.inst-spec-row-2']
    assert changed['source'] != before['visual_layers']['style.inst-spec-row-2']['source']
    assert {k: v for k, v in changed.items() if k != 'source'} == {
        k: v for k, v in before['visual_layers']['style.inst-spec-row-2'].items() if k != 'source'
    }
    assert after['notes']['style_plan']['instances']['inst-spec-row-1']['props']['rows'][1]['value'] == '500'
    # The exported Work shows the new value in the second table only.
    render = runtime.run(
        {'operation': 'work-render', 'store': str(store), 'expected_version': receipt['new_version']},
        tmp_path / 'render',
        TOOLS,
    )
    assert render['status'] == 'SUCCEEDED', render.get('error')
    video = Path(render['result']['video']['path'])
    first_props = after['notes']['style_plan']['instances']['inst-spec-row-1']['props']
    second_props = after['notes']['style_plan']['instances']['inst-spec-row-2']['props']
    assert near(pixel(video, 240, 90, 3.0, tmp_path), colour(first_props))
    assert near(pixel(video, 240, 90, 7.0, tmp_path), colour(second_props))
    assert len(calls) == 4


def pixel(video, x, y, t, tmp_path):
    from PIL import Image

    frame = tmp_path / f'px-{t}.png'
    TOOLS.ff(['-ss', str(t), '-i', str(video), '-frames:v', '1', str(frame)])
    return Image.open(frame).convert('RGB').getpixel((x, y))


def near(rgb, hexcolour, tol=24):
    want = tuple(int(hexcolour[i : i + 2], 16) for i in (0, 2, 4))
    return all(abs(a - b) <= tol for a, b in zip(rgb, want, strict=True))


def test_bad_plans_and_props_are_rejected_with_reasons(work):
    store, initial, calls = work
    head = initial['head_document']
    _, wide = plan_file(store, head, size=(640, 360), name='wide.json')
    assert apply(store, initial, wide, 'style-apply-wide')['rejection']['code'] == 'STYLE_PLAN_CANVAS_MISMATCH'
    _, ref = plan_file(store, head)
    tampered = {**ref, 'sha256': '0' * 64}
    assert apply(store, initial, tampered, 'style-apply-hash')['rejection']['code'] == 'STYLE_PLAN_HASH_MISMATCH'
    applied = apply(store, initial, ref)
    again = apply(store, initial, ref, 'style-apply-again', applied['new_version'])
    assert again['rejection']['code'] == 'NO_CHANGE'
    lease = channel.open_lease(store, 'test-host')['lease_id']
    for n, (props, code) in enumerate((({'active_row': 7}, 'PROPS_INVALID'), ({'colour': 'red'}, 'PROPS_INVALID'))):
        bad = intent(
            initial,
            'set_component_props',
            {'instance_id': 'inst-spec-row-1', 'props': props},
            f'style-props-bad-{n:04d}',
            applied['new_version'],
        )
        assert channel.submit(store, bad, lease, TOOLS)['rejection']['code'] == code
    unknown = intent(
        initial,
        'set_component_props',
        {'instance_id': 'inst-nope', 'props': {'title': 'x'}},
        'style-props-unknown',
        applied['new_version'],
    )
    assert channel.submit(store, unknown, lease, TOOLS)['rejection']['code'] == 'COMPONENT_INSTANCE_UNKNOWN'
    # After a cut the plan no longer matches the Work.
    trim = intent(
        initial, 'trim_clip', {'clip_id': 'c1', 'end': 1.5}, 'style-trim-0001', applied['new_version'], frozen=()
    )
    trimmed = channel.submit(store, trim, lease, TOOLS)
    assert trimmed['outcome'] == 'committed', trimmed
    channel.release_lease(store, lease)
    stale = apply(store, initial, ref, 'style-apply-stale', trimmed['new_version'])
    assert stale['rejection']['code'] == 'STYLE_PLAN_STALE'
    assert len(calls) == 3


def test_a_plan_compiled_for_other_media_under_the_same_source_id_is_stale(work):
    store, initial, calls = work
    elsewhere = copy.deepcopy(initial['head_document'])
    elsewhere['plan']['sources']['s1']['sha256'] = 'f' * 64  # same id, same cuts, other bytes
    _, ref = plan_file(store, elsewhere, name='plan-elsewhere.json')
    receipt = apply(store, initial, ref, 'style-apply-elsewhere')
    assert receipt['rejection']['code'] == 'STYLE_PLAN_STALE', receipt
    assert calls == []


def test_renders_are_reused_and_renderer_failures_are_named(work, monkeypatch):
    store, initial, calls = work
    _, ref = plan_file(store, initial['head_document'])
    lease = channel.open_lease(store, 'test-host')['lease_id']
    proposal = channel.propose(
        store, intent(initial, 'apply_style_plan', {'style_plan': ref}, 'style-apply-p1'), lease, TOOLS
    )
    assert proposal['outcome'] == 'proposed', proposal
    channel.discard(store, 'style-apply-p1', lease)
    channel.release_lease(store, lease)
    committed = apply(store, initial, ref, 'style-apply-p2')
    assert committed['outcome'] == 'committed'
    assert len(calls) == 3, 'the second proposal reuses the cached layers'

    def broken(job, fps, output, tools, workdir):
        import html_render

        raise html_render.RenderError(
            'HTML_RENDERER_UNAVAILABLE: install with (cd tools/html-render && npm ci --ignore-scripts)'
        )

    monkeypatch.setattr(style_apply, 'RENDERER', broken)
    document, _, _ = judge.read_store(store)
    _, other = plan_file(store, document, pack='speech-bold-statement', name='bold.json')
    refused = apply(store, initial, other, 'style-apply-bold', committed['new_version'])
    assert refused['rejection']['code'] == 'HTML_RENDERER_UNAVAILABLE'
    assert any('npm ci' in r for r in refused['rejection']['relaxable'])


def test_switching_packs_replaces_the_style_layers(work):
    store, initial, calls = work
    _, red = plan_file(store, initial['head_document'])
    first = apply(store, initial, red)
    document, _, _ = judge.read_store(store)
    _, bold = plan_file(store, document, pack='speech-bold-statement', name='bold.json')
    second = apply(store, initial, bold, 'style-apply-bold', first['new_version'])
    assert second['outcome'] == 'committed', second
    after, _, _ = judge.read_store(store)
    assert sorted(after['visual_layers']) == ['style.inst-number-hit-1']
    assert after['notes']['style_plan']['pack'] == 'speech-bold-statement@0.1.0'
    assert sorted(second['actual_diff']['components']) == [
        'style.inst-number-hit-1',
        'style.inst-single-value-1',
        'style.inst-spec-row-1',
        'style.inst-spec-row-2',
    ]


def test_components_added_directly_go_through_the_same_checks(work):
    """E6 decision D2: add_component without a pack; set_component_props and remove_component on the instance."""
    store, initial, calls = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    params = {
        'component': 'value-callout',
        'design_system': 'tech-redblack',
        'slot': 'lower-third',
        'start': 1.0,
        'duration': 3.0,
        'props': {'value': '67', 'unit': 'W', 'label': '有线快充'},
    }
    added = channel.submit(store, intent(initial, 'add_component', params, 'style-add-0001'), lease, TOOLS)
    assert (added['outcome'], added['readback']['status']) == ('committed', 'verified'), added
    assert added['actual_diff']['components'] == ['style.adhoc-value-callout-1']
    document, _, _ = judge.read_store(store)
    layer = document['visual_layers']['style.adhoc-value-callout-1']
    assert (layer['anchor_clip_id'], layer['offset_frames'], layer['duration_frames']) == ('c1', 25, 75)
    note = document['notes']['style_plan']
    assert (
        note['pack'] == 'adhoc'
        and note['instances']['adhoc-value-callout-1']['design_system'] == 'ds/tech-redblack@0.1.0'
    )
    assert note['instances']['adhoc-value-callout-1']['props']['trend'] == 'none', 'defaults filled in'
    changed = channel.submit(
        store,
        intent(
            initial,
            'set_component_props',
            {'instance_id': 'adhoc-value-callout-1', 'props': {'value': '100'}},
            'style-add-props-1',
            added['new_version'],
        ),
        lease,
        TOOLS,
    )
    assert changed['outcome'] == 'committed', changed
    for n, (change, code) in enumerate(
        (
            (dict(slot='fullscreen'), 'SLOT_NOT_ALLOWED'),
            (dict(design_system='paper-highlighter'), 'MOTION_NOT_ALLOWED'),
            (dict(start=9.0), 'STYLE_EVENT_OUTSIDE_WORK'),
            (dict(duration=1.0), 'DURATION_TOO_SHORT'),
            (dict(props={'value': '67', 'colour': 'red'}), 'PROPS_INVALID'),
            (dict(component='nope'), 'COMPONENT_UNKNOWN'),
        )
    ):
        bad = channel.submit(
            store,
            intent(initial, 'add_component', {**params, **change}, f'style-add-bad-{n:04d}', changed['new_version']),
            lease,
            TOOLS,
        )
        assert bad['rejection']['code'] == code, (change, bad['rejection'])
    removed = channel.submit(
        store,
        intent(
            initial,
            'remove_component',
            {'instance_id': 'adhoc-value-callout-1'},
            'style-remove-0001',
            changed['new_version'],
        ),
        lease,
        TOOLS,
    )
    assert (removed['outcome'], removed['readback']['status']) == ('committed', 'verified'), removed
    document, _, _ = judge.read_store(store)
    assert 'visual_layers' not in document and 'style_plan' not in document['notes']
    assert document['plan'] == initial['head_document']['plan']
    assert len(calls) == 2


def test_real_components_apply_when_the_renderer_is_installed(baseline, tmp_path):
    import html_render

    pytest.importorskip('fontTools')
    if not html_render.available():
        pytest.skip('needs the HTML renderer: (cd tools/html-render && npm ci --ignore-scripts)')
    root, initial = baseline
    store = tmp_path / 'work.sqlite3'
    shutil.copyfile(root / 'work' / 'work.sqlite3', store)
    _, ref = plan_file(store, initial['head_document'])
    receipt = apply(store, initial, ref)
    assert (receipt['outcome'], receipt['readback']['status']) == ('committed', 'verified'), receipt
    document, _, _ = judge.read_store(store)
    probe = TOOLS.probe(document['visual_layers']['style.inst-spec-row-1']['source']['path'])
    assert probe['streams'][0]['pix_fmt'] == 'yuva444p12le'
