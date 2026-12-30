"""R1.3 tool groups v1: tiers, describe and invoke, list_skills visibility, and the group tools
driving the R0.7 revision baseline the way a host would.

The surface checks need no media. The flow checks build the baseline Work with FFmpeg and
judge every task with the same judge.py the R0.7 experiment uses. No model is called.
"""

from contextlib import closing
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TASKDIR = ROOT / 'evals' / 'tasks' / 'revision-baseline'
sys.path.insert(0, str(ROOT / 'runtime'))
import tool_groups as groups  # noqa: E402
import write_channel as channel  # noqa: E402
from synthetic_media import held_upright  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup_state = _load('groups_setup_state', TASKDIR / 'setup_state.py')
judge = _load('groups_judge', TASKDIR / 'judge.py')


def _media_ready():
    try:
        setup_state.find_font()
    except SystemExit:
        return False
    return bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


needs_media = pytest.mark.skipif(
    not _media_ready(), reason='ffmpeg, ffprobe and fonts-noto-cjk are required (CI installs them)'
)


# ---------------------------------------------------------------- surface


@pytest.mark.parametrize('tier', groups.TIERS)
def test_each_tier_lists_at_most_twenty_well_formed_tools(tier):
    stats = groups.surface(tier)
    assert stats['tools'] <= groups.MAX_LISTED
    specs = groups.listed_specs(tier)
    assert (tier == 'atomic') == (specs == [])
    for spec in specs:
        assert re.fullmatch(r'[a-z][a-z0-9_]{0,63}', spec['name']), spec['name']
        assert spec['inputSchema']['type'] == 'object' and spec['inputSchema']['additionalProperties'] is False
        assert all(type(v) is bool for v in spec['annotations'].values())
        assert len(spec['description']) <= 260, spec['name']
    names = {s['name'] for s in specs}
    assert ('describe' in names, 'invoke' in names) == ((tier == 'drilldown'),) * 2
    assert 'run_operation' not in names
    assert stats['group_definition_bytes'] < 16000


def test_composite_lists_the_planned_groups_and_entries():
    names = {s['name'] for s in groups.listed_specs('composite')}
    assert {n.split('_')[0] for n in names} == {
        'work',
        'edit',
        'render',
        'review',
        'media',
        'transcript',
        'style',
        'guide',
    }
    assert {'edit_replace_same_length', 'work_undo_edit', 'edit_propose', 'edit_commit'} <= names
    # Read tools never advertise writes. A write is idempotent only when the caller must give its edit_id: a call
    # without one gets a fresh id, so repeating edit_apply insert or add_component adds the content again.
    for tier in ('composite', 'drilldown'):
        for spec in groups.listed_specs(tier):
            if spec['name'] in ('describe', 'invoke'):
                continue
            op = groups.OPS[spec['name']]
            assert spec['annotations']['readOnlyHint'] is (op['access'] == 'read')
            keyed = 'edit_id' in op['schema']['required']
            assert spec['annotations']['idempotentHint'] is (op['access'] == 'read' or keyed), spec['name']
    hints = {s['name']: s['annotations']['idempotentHint'] for s in groups.listed_specs('composite')}
    assert (
        hints['edit_commit'] and not hints['edit_apply'] and not hints['edit_propose'] and not hints['work_undo_edit']
    )


def test_describe_drills_down_to_every_operation():
    overview = groups.describe()
    listed = {row['tool'] for rows in overview['groups'].values() for row in rows}
    assert listed == set(groups.OPS) | {'run_operation'}
    direct = groups.describe('run_operation')
    assert direct['group'] == 'direct' and '直接请求' in direct['summary']
    detail = groups.describe('edit_propose')
    assert detail['example']['op'] == 'set_clip' and 'params' in detail['input']['properties']
    assert {row['tool'] for row in groups.describe('work')['tools']} >= {'work_read', 'work_undo_edit', 'work_list'}
    with pytest.raises(groups.ToolError, match='TOOL_UNKNOWN'):
        groups.describe('edit_everything')


def test_tiers_gate_what_can_be_called(tmp_path):
    session = groups.Session(workspace=tmp_path)
    for tier, name in (
        ('composite', 'describe'),
        ('composite', 'work_list'),
        ('atomic', 'work_read'),
        ('drilldown', 'run_operation'),
        ('drilldown', 'work_list'),
    ):
        with pytest.raises(groups.ToolError, match='TOOL_NOT_EXPOSED'):
            groups.call(session, tier, name, {})
    assert groups.call(session, 'drilldown', 'invoke', {'tool': 'work_list'}) == {'works': []}
    with pytest.raises(groups.ToolError, match='ARGUMENTS_INVALID'):
        groups.call(session, 'drilldown', 'media_inspect', {'path': 'x.mp4', 'loud': True})
    with pytest.raises(groups.ToolError, match='ARGUMENTS_INVALID'):
        groups.call(session, 'drilldown', 'media_frames', {'path': 'x.mp4'})
    with pytest.raises(groups.ToolError, match='PATH_OUTSIDE_WORKSPACE'):
        groups.call(session, 'drilldown', 'media_inspect', {'path': '../outside.mp4'})
    with pytest.raises(groups.ToolError, match='NO_WORK_FOUND'):
        groups.call(session, 'drilldown', 'work_read', {})
    assert [c[0] for c in session.calls][-1] == 'work_read' and session.calls[-1][2] is False


def test_hidden_tools_are_gone_for_the_run(tmp_path, monkeypatch):
    """E6 decision D1: an evaluation arm can take tools away; hidden means not listed, not described, not callable."""
    session = groups.Session(workspace=tmp_path)
    before = groups.surface('drilldown')['tools']
    monkeypatch.setenv(groups.HIDE_ENV, 'style_search, guide_search,style_card')
    names = {s['name'] for s in groups.listed_specs('drilldown')}
    assert not names & {'style_search', 'guide_search'} and groups.surface('drilldown')['tools'] == before - 2
    assert 'style_card' not in [t['tool'] for t in groups.describe()['groups']['style']]
    for args in (
        ('drilldown', 'style_search', {'query': '复古'}),
        ('drilldown', 'invoke', {'tool': 'style_card', 'arguments': {}}),
        ('drilldown', 'invoke', {'tool': 'guide_search', 'arguments': {'query': 'x'}}),
    ):
        with pytest.raises(groups.ToolError, match='TOOL_NOT_EXPOSED'):
            groups.call(session, *args)
    with pytest.raises(groups.ToolError, match='TOOL_UNKNOWN'):
        groups.describe('guide_search')
    found = groups.call(session, 'drilldown', 'invoke', {'tool': 'style_components', 'arguments': {'aspect': '9:16'}})
    margin = next(c for c in found['components'] if c['component'].startswith('cmp/margin-note'))
    assert margin['motion'] == 'fade' and 'note' in margin['props']
    paper = next(d for d in found['design_systems'] if d['design_system'].startswith('ds/paper-highlighter'))
    assert list(paper['slots']) == ['9:16'] and 'margin-note-right' not in paper['slots']['9:16']
    monkeypatch.delenv(groups.HIDE_ENV)
    assert groups.surface('drilldown')['tools'] == before


def test_list_skills_separates_internal_units_from_visible_cards():
    registry = json.loads((ROOT / 'registry' / 'skills.json').read_text(encoding='utf-8'))
    listing = groups.list_skills(ROOT, 'composite')
    rows = {row['id']: row for row in listing['entries']}
    assert len(rows) == len(registry['entries'])
    assert {row['visibility'] for row in rows.values() if row['layer'] == 'atomic'} == {'internal'}
    assert {row['visibility'] for row in rows.values() if row['layer'] != 'atomic'} == {'visible'}
    assert rows['work-version']['reached_through'] == ['work_diff', 'work_history', 'work_read']
    assert rows['raven-local-revision']['scenario_status'] == 'active'
    assert rows['raven-drama-production']['scenario_status'].startswith('dormant')
    assert set(groups.SCENARIO_STATUS) <= set(rows)
    drill = {row['id']: row for row in groups.list_skills(ROOT, 'drilldown')['entries']}
    assert 'invoke work_list' in drill['work-version']['reached_through']
    assert drill['tts-macos']['reached_through'] == ['invoke run_operation (direct request)']


def test_diff_documents_names_fields_by_object():
    before = {
        'schema': 'work-document/1',
        'plan': {
            'fps': '25',
            'sources': {'s1': {'path': 'a', 'sha256': '0'}},
            'clips': [
                {'id': 'c1', 'source_id': 's1', 'start': 0, 'end': 2, 'gain_db': 0},
                {'id': 'c2', 'source_id': 's1', 'start': 2, 'end': 4, 'gain_db': 0},
            ],
        },
        'captions': {'cap1': {'clip_id': 'c1', 'start': 0, 'end': 1, 'text': 'a'}},
        'caption_style': None,
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {},
    }
    after = json.loads(json.dumps(before))
    after['plan']['clips'].reverse()
    after['plan']['clips'][0]['mute'] = True
    after['plan']['fps'] = '30'
    after['captions']['cap1']['text'] = 'b'
    after['color'] = {'grades': {}}
    diff = groups.diff_documents(before, after)
    assert diff['clips'] == {'added': [], 'removed': [], 'reordered': True, 'changed': {'c2': ['mute:added']}}
    assert diff['captions'] == ['captions.cap1.text'] and diff['other'] == ['color', 'plan.fps']


def test_style_search_reads_the_catalogs():
    found = groups.call(groups.Session(workspace=ROOT), 'composite', 'style_search', {'query': '忠实修补'})
    assert any(c['scope'] == 'revision' and c['id'] == 'faithful-repair' for c in found['cards'])
    card = groups.call(
        groups.Session(workspace=ROOT),
        'drilldown',
        'invoke',
        {'tool': 'style_card', 'arguments': {'scope': 'revision', 'id': 'faithful-repair'}},
    )
    assert card['card']['name'] == '忠实修补'


# ---------------------------------------------------------------- flows on the baseline Work


@pytest.fixture(scope='module')
def baseline(tmp_path_factory):
    root = tmp_path_factory.mktemp('groups-baseline')
    (root / 'work').mkdir()
    (root / 'run').mkdir()
    setup_state.build(root / 'work', root / 'run')
    return root, json.loads((root / 'run' / 'initial.json').read_text(encoding='utf-8'))


@pytest.fixture
def workspace(baseline, tmp_path):
    root, initial = baseline
    shutil.copytree(root / 'work', tmp_path / 'ws')
    session = groups.Session(workspace=tmp_path / 'ws', holder='test-host')
    yield session, initial
    session.close()


def call(session, name, **arguments):
    return groups.call(session, 'drilldown', name, arguments)


def frozen_for(task_id, head):
    targets = judge.TARGETS[task_id]
    clips = [c['id'] for c in head['plan']['clips'] if c['id'] not in targets.get('clips', [])]
    return (
        ['clips:' + ','.join(clips)]
        + ['captions.' + c for c in sorted(head['captions']) if c not in targets.get('captions', [])]
        + ([] if targets.get('audio') else ['audio_tracks'])
        + ['caption_style', 'notes']
    )


def host(session, task_id, head):
    """What a careful host would call for each baseline task, using only group tools."""
    frozen = frozen_for(task_id, head)
    apply = lambda op, params: call(session, 'edit_apply', op=op, params=params, frozen=frozen)  # noqa: E731
    if task_id in ('T02', 'T10'):
        start = 2 if task_id == 'T02' else 0
        return call(
            session,
            'edit_replace_same_length',
            clip_id='c2' if task_id == 'T02' else 'c1',
            file='media/clip_09.mp4',
            start=start,
            end=start + 2,
            frozen=frozen,
        )
    if task_id == 'T08':
        history = call(session, 'work_history')['revisions']
        target = next(r for r in history if r['message'] == '第 3 段压低 6 dB')
        return call(session, 'work_undo_edit', sequence=target['sequence'], frozen=frozen)
    return apply(
        *{
            'T01': ('set_clip', {'clip_id': 'c2', 'gain_db': -3}),
            'T03': ('mix_audio', {'track_id': 'music', 'gain_db': -24}),
            'T04': ('remove', {'clip_ids': ['c4'], 'ripple': True}),
            'T05': ('trim_clip', {'clip_id': 'c1', 'end': 1.8}),
            'T06': ('set_clip', {'clip_id': 'c5', 'mute': True}),
            'T07': ('edit_caption', {'caption_id': 'cap2', 'text': '三点之前提交'}),
            'T09': ('reorder', {'clip_ids': ['c4', 'c3']}),
        }[task_id]
    )


@needs_media
@pytest.mark.parametrize('task_id', [t['id'] for t in judge.TASKS])
def test_baseline_task_through_group_tools(workspace, task_id):
    session, initial = workspace
    read = call(session, 'work_read')
    assert read['version'] == initial['head_version'] and [c['id'] for c in read['clips']] == [
        'c1',
        'c2',
        'c3',
        'c4',
        'c5',
    ]
    assert 'sha256' not in json.dumps(read) and read['clips'][0]['source'].endswith('c1.mp4')
    result = host(session, task_id, initial['head_document'])
    assert result['status'] == 'COMMITTED', result
    document, history, sequence = judge.read_store(session.workspace / 'work.sqlite3')
    verdict = judge.verdict(task_id, initial, document, history, sequence)
    assert (verdict['pass'], verdict['locked_violation']) == (True, False), verdict['detail']


@needs_media
def test_retrying_an_old_commit_does_not_rewind_the_session(workspace):
    """A committed, B committed after it, then a retry of A's commit: the replay returns A's receipt, and the next
    edit still builds on B."""
    session, _ = workspace
    call(session, 'work_read')
    call(
        session,
        'edit_propose',
        op='set_clip',
        params={'clip_id': 'c2', 'gain_db': -3},
        frozen=['audio_tracks'],
        edit_id='rewind-a-0001',
    )
    assert call(session, 'edit_commit', edit_id='rewind-a-0001')['status'] == 'COMMITTED'
    assert (
        call(
            session,
            'edit_apply',
            op='set_clip',
            params={'clip_id': 'c1', 'gain_db': -2},
            frozen=['audio_tracks'],
            edit_id='rewind-b-0001',
        )['status']
        == 'COMMITTED'
    )
    assert call(session, 'edit_commit', edit_id='rewind-a-0001')['status'] == 'REPLAYED'
    third = call(
        session,
        'edit_apply',
        op='set_clip',
        params={'clip_id': 'c5', 'gain_db': -1},
        frozen=['audio_tracks'],
        edit_id='rewind-c-0001',
    )
    assert third['status'] == 'COMMITTED', third


def test_summary_positions_and_duration_are_whole_output_frames():
    """Sixty 0.51 s clips at 25 fps render as sixty 13-frame clips (31.2 s), not 30.6 s: the summary, which
    review_check uses as the expected duration, must say what the renderer will produce."""

    class Show:
        show = staticmethod(str)

    clips = [{'id': f'c{i}', 'source_id': 's', 'start': 0, 'end': 0.51, 'gain_db': 0} for i in range(60)]
    doc = {
        'plan': {'fps': '25', 'width': 320, 'height': 180, 'sources': {'s': {'path': 'a.mp4'}}, 'clips': clips},
        'captions': {'k': {'clip_id': 'c59', 'start': 0.1, 'end': 0.4, 'text': '末'}},
        'audio_tracks': {},
        'caption_style': None,
        'notes': {},
        'style_bindings': {},
    }
    summary = groups.summarize(doc, Show())
    assert summary['duration_s'] == 31.2
    assert summary['clips'][59]['timeline_start'] == 30.68 and summary['captions'][0]['timeline_start'] == 30.78


def test_the_caption_gates_read_each_cue_as_rendered():
    import hashlib

    text = '第一行第二行第三行'
    breaks = {'text_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(), 'offsets': [3, 6]}
    document = {
        'captions': {
            'k1': {
                'clip_id': 'c1',
                'start': 0,
                'end': 2,
                'text': text,
                'style_override': {'margin_v': 0, 'line_breaks': breaks},
            },
            'k2': {'clip_id': 'c1', 'start': 2, 'end': 4, 'text': '普通一行'},
        }
    }
    captions = [{'id': 'k1', 'text': text}, {'id': 'k2', 'text': '普通一行'}]
    assert groups.presented(document, captions) == [
        {'id': 'k1', 'text': '第一行\n第二行\n第三行', 'margin_v': 0},
        {'id': 'k2', 'text': '普通一行'},
    ]


def test_a_broken_preference_store_never_replaces_an_edit_result(tmp_path, monkeypatch):
    # observe() runs after a commit; a corrupt preference log is reported, not raised over the committed receipt
    store = tmp_path / '.reel-scribe' / 'preferences.sqlite3'
    store.parent.mkdir()
    store.write_bytes(b'not a database' * 100)
    monkeypatch.delenv('EDITING_SKILL_PREFERENCE_LOG', raising=False)
    session = groups.Session(workspace=tmp_path, holder='prefs-test')
    try:
        noted = session.observe({'kind': 'adopt', 'event_id': 'pe-1'})
    finally:
        session.close()
    assert noted == {'recorded': False, 'event_id': 'pe-1', 'reason': 'PREFERENCE_STORE_UNAVAILABLE: DatabaseError'}


@needs_media
def test_retrying_an_applied_edit_with_its_edit_id_replays_it(workspace):
    # A client that lost the first response retries the same request; the session has since seen the new
    # version, but the retry must keep the base the edit was recorded with and replay, not mismatch.
    session, _ = workspace
    call(session, 'work_read')
    request = {'op': 'set_clip', 'params': {'clip_id': 'c2', 'gain_db': -3}, 'edit_id': 'retry-gain-0001'}
    first = call(session, 'edit_apply', **request)
    assert first['status'] == 'COMMITTED', first
    again = call(session, 'edit_apply', **request)
    assert again['status'] == 'REPLAYED', again
    assert again['receipt']['new_version'] == first['receipt']['new_version']
    changed = call(session, 'edit_apply', **{**request, 'params': {'clip_id': 'c2', 'gain_db': -6}})
    assert changed['status'] == 'REJECTED' and changed['receipt']['rejection']['code'] == 'EDIT_ID_INTENT_MISMATCH', (
        changed
    )


def _counted_scans(session):
    """Decoded scans the session's tools make from here on, as (window start, window end)."""
    scans, observe = [], session.tools.selected_video_clock

    def counted(path, media, start, end):
        scans.append((float(start), float(end)))
        return observe(path, media, start, end)

    session.tools.selected_video_clock = counted
    return scans


@needs_media
def test_later_edits_of_a_session_scan_only_what_is_new(workspace):
    session, _ = workspace
    scans = _counted_scans(session)
    call(session, 'work_read')
    first = call(session, 'edit_apply', op='set_clip', params={'clip_id': 'c2', 'gain_db': -3})
    assert first['status'] == 'COMMITTED' and scans, first
    scans.clear()
    second = call(session, 'edit_apply', op='set_clip', params={'clip_id': 'c2', 'gain_db': -6})
    assert second['status'] == 'COMMITTED' and scans == [], (second, scans)
    trimmed = call(session, 'edit_apply', op='trim_clip', params={'clip_id': 'c1', 'end': 1.8})
    assert trimmed['status'] == 'COMMITTED' and scans == [(0.0, 1.8)], (trimmed, scans)


@needs_media
def test_a_source_changed_between_edits_is_refused_though_its_scan_is_kept(workspace):
    session, initial = workspace
    call(session, 'work_read')
    assert call(session, 'edit_apply', op='set_clip', params={'clip_id': 'c2', 'gain_db': -3})['status'] == 'COMMITTED'
    source = Path(initial['head_document']['plan']['sources']['s2']['path'])  # shared with the other tests: put back
    original = source.read_bytes()
    try:
        source.write_bytes(original + b'x')
        refused = call(session, 'edit_apply', op='set_clip', params={'clip_id': 'c2', 'gain_db': -6})
    finally:
        source.write_bytes(original)
    assert refused['status'] == 'REJECTED', refused
    assert 'SOURCE_HASH_MISMATCH' in json.dumps(refused['receipt']['rejection'], ensure_ascii=False), refused


@needs_media
def test_read_first_preview_commit_check_and_discard(workspace):
    session, initial = workspace
    with pytest.raises(groups.ToolError, match='READ_FIRST'):
        call(session, 'edit_apply', op='set_clip', params={'clip_id': 'c2', 'gain_db': -3})
    call(session, 'work_read')
    proposed = call(
        session,
        'edit_propose',
        op='set_clip',
        params={'clip_id': 'c2', 'gain_db': -3},
        frozen=['audio_tracks'],
        edit_id='flow-gain-0001',
        preview=True,
    )
    assert proposed['status'] == 'PROPOSED' and proposed['predicted_diff']['clips']['changed'] == ['c2']
    assert (session.workspace / proposed['preview']['file']).is_file()
    assert proposed['preview']['of'] == 'candidate flow-gain-0001'
    assert call(session, 'render_preview', edit_id='flow-gain-0001')['of'] == 'candidate flow-gain-0001'
    committed = call(session, 'edit_commit', edit_id='flow-gain-0001')
    assert committed['status'] == 'COMMITTED' and committed['receipt']['readback']['status'] == 'verified'
    assert call(session, 'edit_commit', edit_id='flow-gain-0001')['status'] == 'REPLAYED'
    with pytest.raises(groups.ToolError, match='EDIT_NOT_PROPOSED'):
        call(session, 'render_preview', edit_id='flow-gain-0001')
    diff = call(session, 'work_diff', from_sequence=initial['head_sequence'])
    assert diff['changes']['clips']['changed'] == {'c2': ['gain_db']}
    with pytest.raises(groups.ToolError, match='RENDER_FIRST'):
        call(session, 'review_check')
    rendered = call(session, 'render_preview')
    assert rendered['of'] == 'current version'
    checked = call(session, 'review_check')
    b0 = {c['name']: c for c in checked['gates'][0]['checks']}
    assert checked['status'] == 'PASSED' and b0['audio-covers-picture']['status'] == 'pass', checked
    second = call(
        session, 'edit_propose', op='mix_audio', params={'track_id': 'music', 'gain_db': -20}, edit_id='flow-music-0001'
    )
    dropped = call(session, 'invoke', tool='edit_discard', arguments={'edit_id': 'flow-music-0001'})
    assert second['status'] == 'PROPOSED' and dropped['receipt']['rejection']['code'] == 'DISCARDED'
    frames = call(session, 'media_frames', path='media/c2.mp4', times=[0.5, 1.5])
    assert all((session.workspace / f['image']).is_file() for f in frames['frames'])
    assert call(session, 'media_inspect', path='media/clip_09.mp4')['duration_s'] == pytest.approx(6, abs=0.1)
    shown = call(session, 'media_inspect', path='media/clip_09.mp4')['video']
    held_upright(session.workspace / 'media/clip_09.mp4', session.workspace / 'media/phone.mp4')
    turned = call(session, 'media_inspect', path='media/phone.mp4')['video']
    assert (turned['width'], turned['height']) == (shown['height'], shown['width'])
    exported = call(session, 'invoke', tool='render_export', arguments={'output': 'exports/v4.mp4'})
    assert (session.workspace / 'exports' / 'v4.mp4').is_file() and '_video' not in exported


@needs_media
def test_review_check_reads_the_document_the_render_was_made_from(workspace):
    """A proposal's preview is checked against the proposal, not the head: margin_v 0 fails the safe area on the
    candidate's video while the head still passes. A render of an earlier version is refused once the Work moves on,
    and a candidate preview is never checked as a release."""
    session, initial = workspace
    call(session, 'work_read')
    head_render = call(session, 'render_preview')
    proposed = call(session, 'edit_propose', op='set_caption_style', params={'margin_v': 0}, edit_id='review-bind-0001')
    assert proposed['status'] == 'PROPOSED', proposed
    preview = call(session, 'render_preview', edit_id='review-bind-0001')
    checked = call(session, 'review_check', file=preview['file'])
    safe = {c['name']: c for c in checked['gates'][0]['checks']}['caption-safe-area']
    assert safe['status'] == 'fail' and 'margin_v 0 px' in safe['detail'], safe
    assert checked['of'] == 'candidate review-bind-0001'
    current = call(session, 'review_check', file=head_render['file'])
    assert current['of'] == 'current version'
    assert {c['name']: c for c in current['gates'][0]['checks']}['caption-safe-area']['status'] == 'pass'
    with pytest.raises(groups.ToolError, match='CANDIDATE_NOT_RELEASABLE'):
        call(session, 'review_check', file=preview['file'], purpose='release')
    call(session, 'invoke', tool='edit_discard', arguments={'edit_id': 'review-bind-0001'})
    assert call(session, 'edit_apply', op='set_clip', params={'clip_id': 'c2', 'gain_db': -3})['status'] == 'COMMITTED'
    with pytest.raises(groups.ToolError, match='RENDER_STALE'):
        call(session, 'review_check', file=head_render['file'])
    # Another session, with no record of the render, finds the binding beside the video.
    fresh = groups.Session(workspace=session.workspace, holder='test-reviewer')
    try:
        again = groups.call(fresh, 'drilldown', 'review_check', {'file': preview['file']})
        assert again['of'] == 'candidate (not committed)'
        assert {c['name']: c for c in again['gates'][0]['checks']}['caption-safe-area']['status'] == 'fail'
    finally:
        fresh.close()


@needs_media
def test_a_changed_only_preview_shows_the_edit_and_is_never_checked(workspace):
    session, _ = workspace
    head = call(session, 'work_read')
    with pytest.raises(groups.ToolError, match='CHANGED_ONLY_NEEDS_PROPOSAL'):
        call(session, 'render_preview', changed_only=True)
    params = {'clip_id': 'c2', 'gain_db': -3}
    assert call(session, 'edit_propose', op='set_clip', params=params, edit_id='part-0001')['status'] == 'PROPOSED'
    part = call(session, 'render_preview', edit_id='part-0001', changed_only=True)
    assert part['of'] == 'changed parts of candidate part-0001'
    shown = sum(end - start for start, end in (p['in_preview_s'] for p in part['changed_parts']))
    assert 'c2' in part['changed_parts'][0]['clips'] and 0 < shown < part['whole_candidate_s']
    length = call(session, 'media_inspect', path=part['file'])['duration_s']
    assert length == pytest.approx(shown, abs=0.1), part
    assert part['whole_candidate_s'] == pytest.approx(head['duration_s'], abs=0.05)
    # The binding beside the video says so too, so another session refuses it as well.
    fresh = groups.Session(workspace=session.workspace, holder='test-reviewer')
    try:
        for reader in (session, fresh):
            with pytest.raises(groups.ToolError, match='PARTIAL_PREVIEW_NOT_CHECKABLE'):
                groups.call(reader, 'drilldown', 'review_check', {'file': part['file']})
    finally:
        fresh.close()
    assert call(session, 'edit_commit', edit_id='part-0001')['status'] == 'COMMITTED'


@needs_media
def test_a_cancel_reaches_grouped_writes_and_stops_them_before_commit(workspace, monkeypatch):
    import threading

    session, _ = workspace
    call(session, 'work_read')
    store = session.workspace / 'work.sqlite3'
    before = setup_state.read_head(store)['version']
    # Cancelled before the call: the write channel runs with the event bound, so its tools stop and the edit is refused.
    cancel = threading.Event()
    cancel.set()
    refused = groups.call(
        session,
        'drilldown',
        'edit_apply',
        {'op': 'set_clip', 'params': {'clip_id': 'c2', 'gain_db': -3}},
        cancel_event=cancel,
    )
    assert refused['status'] == 'REJECTED' and refused['receipt']['rejection']['code'] == 'TOOL_CANCELLED', refused
    # Cancelled while the proposal was being made: nothing is committed, and the proposal waits for edit_commit.
    late, propose = threading.Event(), channel.propose
    monkeypatch.setattr(channel, 'propose', lambda *a, **k: (propose(*a, **k), late.set())[0])
    request = {'op': 'set_clip', 'params': {'clip_id': 'c2', 'gain_db': -3}, 'edit_id': 'cancelled-gain-0001'}
    with pytest.raises(groups.ToolError, match='CANCELLED_BEFORE_COMMIT'):
        groups.call(session, 'drilldown', 'edit_apply', request, cancel_event=late)
    with pytest.raises(groups.ToolError, match='CANCELLED_BEFORE_COMMIT'):
        groups.call(session, 'drilldown', 'edit_commit', {'edit_id': 'cancelled-gain-0001'}, cancel_event=late)
    assert setup_state.read_head(store)['version'] == before, 'a cancelled write leaves the Work as it was'
    assert groups.runtime.RUN_CANCELLATION.get() is None, 'the binding ends with the call'
    committed = call(session, 'edit_commit', edit_id='cancelled-gain-0001')
    assert committed['status'] == 'COMMITTED' and setup_state.read_head(store)['version'] != before


@needs_media
def test_stale_view_one_pen_and_direct_requests(workspace):
    session, initial = workspace
    call(session, 'work_read')
    assert call(session, 'edit_apply', op='set_clip', params={'clip_id': 'c2', 'gain_db': -3})['status'] == 'COMMITTED'
    # While this session holds the lease, other writers are refused: another session, and a direct request.
    other = groups.Session(workspace=session.workspace, holder='second-host')
    call(other, 'work_read')
    with pytest.raises(groups.ToolError, match='LEASE_HELD'):
        call(other, 'edit_apply', op='set_clip', params={'clip_id': 'c3', 'gain_db': -1})
    store = session.workspace / 'work.sqlite3'
    head = setup_state.read_head(store)
    folder = session.workspace / 'scratch'
    folder.mkdir()
    document = judge.expected('T03', head['document'], initial['clip_09'])
    setup_state.work_ops.timeline_revise(
        {
            'operation': 'timeline-revise',
            'base_version': head['version'],
            'document': head['document'],
            'expected_document_sha256': head['document_sha256'],
            'candidate': document,
            'scope': setup_state.permissive_scope(head['document'], document),
        },
        folder,
        session.tools,
    )
    candidate = folder / 'candidate.json'
    direct = call(
        session,
        'invoke',
        tool='run_operation',
        arguments={
            'request': {
                'operation': 'work-version',
                'action': 'commit',
                'store': str(store),
                'expected_version': head['version'],
                'candidate': {'path': str(candidate), 'sha256': groups.runtime.sha256(candidate)},
                'author': 'agent',
                'message': 'direct write',
            }
        },
    )
    assert direct['status'] == 'FAILED' and direct['receipt']['error'].startswith('WORK_LEASE_HELD')
    # A hand edit lands after the lease is released; the stale session must re-read.
    session.close()
    scratch = session.workspace / 'hand'
    scratch.mkdir()
    setup_state.commit(store, session.tools, scratch, document, 'human', 'hand edit')
    stale = call(session, 'edit_apply', op='set_clip', params={'clip_id': 'c5', 'gain_db': -2})
    assert stale['status'] == 'REJECTED' and stale['receipt']['rejection']['code'] == 'WORK_VERSION_CONFLICT'
    call(session, 'work_read')
    assert call(session, 'edit_apply', op='set_clip', params={'clip_id': 'c5', 'gain_db': -2})['status'] == 'COMMITTED'
    other.close()


@needs_media
def test_undo_keeps_later_edits_and_refuses_conflicts(workspace):
    session, initial = workspace
    call(session, 'work_read')
    call(session, 'edit_apply', op='edit_caption', params={'caption_id': 'cap1', 'text': '名额已满'})
    conflict = call(session, 'work_undo_edit', sequence=3)  # the hand edit to cap1, changed again since
    assert conflict['status'] == 'REJECTED' and conflict['receipt']['rejection'] == {
        'code': 'UNDO_CONFLICT',
        'conflicts': ['captions.cap1.text'],
        'relaxable': ['只撤销之后没有再被改动的部分', '先用 work_diff 看之后的修改，再写明确的反向意图'],
    }
    undone = call(session, 'work_undo_edit', sequence=2)  # clip 3 lowered by 6 dB
    assert undone['status'] == 'COMMITTED'
    document = judge.read_store(session.workspace / 'work.sqlite3')[0]
    assert document['plan']['clips'][2]['gain_db'] == 0 and document['captions']['cap1']['text'] == '名额已满'
    again = call(session, 'work_undo_edit', sequence=2)
    assert call(session, 'work_undo_edit', sequence=1)['receipt']['rejection']['code'] == 'UNDO_TARGET_NOT_AN_EDIT'
    assert again['receipt']['rejection']['code'] == 'NO_CHANGE'
    call(session, 'edit_apply', op='remove', params={'clip_ids': ['c4'], 'ripple': True})
    head = call(session, 'work_history')['head_sequence']
    assert call(session, 'work_undo_edit', sequence=head)['receipt']['rejection']['code'] == 'UNDO_SCOPE_UNSUPPORTED'
    assert call(session, 'work_undo_edit', sequence=99)['receipt']['rejection']['code'] == 'UNDO_TARGET_UNKNOWN'


@needs_media
def test_mcp_server_drilldown_tier_over_stdio(workspace):
    session, _ = workspace
    session.close()
    env = {k: v for k, v in os.environ.items() if not k.startswith('EDITING_')}
    env.update(
        EDITING_SKILL_TOOL_EXPOSURE='drilldown',
        EDITING_SKILL_WORKSPACE=str(session.workspace),
        PYTHONDONTWRITEBYTECODE='1',
    )
    messages = [
        {'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list'},
        {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/call', 'params': {'name': 'work_read', 'arguments': {}}},
        {
            'jsonrpc': '2.0',
            'id': 3,
            'method': 'tools/call',
            'params': {
                'name': 'edit_apply',
                'arguments': {
                    'op': 'mix_audio',
                    'params': {'track_id': 'music', 'gain_db': -24},
                    'edit_id': 'stdio-music-01',
                },
            },
        },
        {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'run_operation', 'arguments': {}}},
        {'jsonrpc': '2.0', 'id': 5, 'method': 'tools/call', 'params': {'name': 'list_skills', 'arguments': {}}},
    ]
    result = subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'mcp_server.py')],
        cwd=session.workspace,
        input=''.join(json.dumps(m) + '\n' for m in messages),
        text=True,
        capture_output=True,
        env=env,
        timeout=300,
        check=True,
    )
    rows = {row['id']: row for row in map(json.loads, result.stdout.splitlines())}
    names = [t['name'] for t in rows[1]['result']['tools']]
    assert (
        len(names) <= 20
        and {'describe', 'invoke', 'work_read', 'list_skills'} <= set(names)
        and 'run_operation' not in names
    )
    body = lambda i: json.loads(rows[i]['result']['content'][0]['text'])  # noqa: E731
    assert body(2)['work_id'] == 'revision-baseline' and not rows[2]['result']['isError']
    assert body(3)['status'] == 'COMMITTED'
    assert rows[4]['result']['isError'] and body(4)['error'] == 'TOOL_NOT_EXPOSED'
    assert body(5)['exposure'] == 'drilldown'
    # The process released its lease on exit, so a new writer can take the pen.
    lease = channel.open_lease(session.workspace / 'work.sqlite3', 'after-exit')
    channel.release_lease(session.workspace / 'work.sqlite3', lease['lease_id'])


@needs_media
def test_caption_style_time_freezes_and_whole_version_restore(workspace):
    session, initial = workspace
    store = session.workspace / 'work.sqlite3'
    call(session, 'work_read')
    styled = call(
        session,
        'edit_apply',
        op='set_caption_style',
        params={'font_size': 30, 'color_rgb': 'ffcc00'},
        frozen=['captions', 'positions:c1..c5', 'duration'],
    )
    assert styled['status'] == 'COMMITTED', styled
    style = judge.read_store(store)[0]['caption_style']
    assert (style['font_size'], style['color_rgb']) == (30, 'FFCC00')
    # Time freezes: a shorter clip 1 moves everything after it, and removing a clip changes the length.
    moved = call(
        session, 'edit_apply', op='trim_clip', params={'clip_id': 'c1', 'end': 1.8}, frozen=['positions:c2..c5']
    )
    assert moved['receipt']['rejection']['conflicts'] == [
        'positions.c2',
        'positions.c3',
        'positions.c4',
        'positions.c5',
    ]
    shorter = call(session, 'edit_apply', op='remove', params={'clip_ids': ['c4'], 'ripple': True}, frozen=['duration'])
    assert shorter['receipt']['rejection']['conflicts'] == ['duration:10->8']
    # Whole-version restore is an intent like any other: frozen objects still hold.
    blocked = call(session, 'edit_apply', op='restore_version', params={'sequence': 1}, frozen=['captions'])
    assert blocked['receipt']['rejection']['code'] == 'FROZEN_TARGET_CHANGED'
    assert 'captions.cap1.text' in blocked['receipt']['rejection']['conflicts']
    head = call(session, 'work_history')['head_sequence']
    assert (
        call(session, 'edit_apply', op='restore_version', params={'sequence': head})['receipt']['rejection']['code']
        == 'RESTORE_TARGET_UNKNOWN'
    )
    restored = call(session, 'edit_apply', op='restore_version', params={'sequence': 1})
    assert restored['status'] == 'COMMITTED', restored
    document, history, sequence = judge.read_store(store)
    with closing(setup_state.work_ops.connect(str(store))) as db:
        first = setup_state.work_ops.load(db, 1)['document']
    assert document == first and sequence == head + 1 and len(history) == head + 1
