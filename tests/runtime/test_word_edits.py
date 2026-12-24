"""R1.2b word-level intents: trim_words and restore_words through the write channel.

A 6 s synthetic talk with a word transcript: cuts land midway in the pauses, protected and
tightly spaced words are refused, captions and anchored sound follow the kept picture,
restore rejoins a cut, and the result renders with sound covering the picture.
"""

import importlib.util
import json
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import editing_runtime as runtime  # noqa: E402
import tool_groups as groups  # noqa: E402
import work_ops  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    'words_setup_state', ROOT / 'evals' / 'tasks' / 'revision-baseline' / 'setup_state.py'
)
setup_state = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(setup_state)


def _ready():
    try:
        setup_state.find_font()
    except SystemExit:
        return False
    return bool(shutil.which('ffmpeg') and shutil.which('ffprobe'))


pytestmark = pytest.mark.skipif(
    not _ready(), reason='ffmpeg, ffprobe and fonts-noto-cjk are required (CI installs them)'
)

WORDS = [
    ('w1', '我们', 0.3, 0.6),
    ('w2', '嗯', 0.9, 1.2),
    ('w3', '先看', 1.5, 1.8),
    ('w4', '结果', 2.1, 2.4),
    ('w5', '然后', 2.7, 3.0),
    ('w6', '那个', 3.02, 3.3),
    ('w7', '再', 3.9, 4.2),
    ('w8', '说', 4.5, 4.8),
    ('w9', '原因', 5.1, 5.4),
]


def ref(path):
    return {'path': str(Path(path).resolve()), 'sha256': runtime.sha256(path)}


@pytest.fixture(scope='module')
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp('talk-media')
    ffmpeg = shutil.which('ffmpeg')
    subprocess.run(
        [
            ffmpeg,
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-f',
            'lavfi',
            '-i',
            'color=c=0x335577:s=320x180:r=25:d=6',
            '-f',
            'lavfi',
            '-i',
            'sine=frequency=330:sample_rate=48000:duration=6',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-c:a',
            'aac',
            '-shortest',
            str(root / 'talk.mp4'),
        ],
        check=True,
    )
    subprocess.run(
        [
            ffmpeg,
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-f',
            'lavfi',
            '-i',
            'sine=frequency=880:sample_rate=48000:duration=0.5',
            '-ac',
            '2',
            '-c:a',
            'pcm_s16le',
            str(root / 'ding.wav'),
        ],
        check=True,
    )
    return root


def transcript(talk, timing='model-aligned'):
    return {
        'schema': 'word-transcript/1',
        'source': ref(talk),
        'language': 'zh',
        'timing': timing,
        'origin': {'method': 'synthetic', 'reference': 'test fixture'},
        'words': [
            {'id': i, 'text': t, 'start': a, 'end': b, 'speaker': 's1', 'confidence': 0.9} for i, t, a, b in WORDS
        ],
    }


@pytest.fixture
def session(media, tmp_path, request):
    ws = tmp_path / 'ws'
    (ws / 'media').mkdir(parents=True)
    for name in ('talk.mp4', 'ding.wav'):
        shutil.copyfile(media / name, ws / 'media' / name)
    (ws / 'talk.words.json').write_text(
        json.dumps(transcript(ws / 'media' / 'talk.mp4'), ensure_ascii=False), encoding='utf-8'
    )
    (ws / 'talk.estimated.json').write_text(
        json.dumps(transcript(ws / 'media' / 'talk.mp4', 'estimated'), ensure_ascii=False), encoding='utf-8'
    )
    document = {
        'schema': 'work-document/1',
        'plan': {
            'schema': 'execution-plan/1',
            'fps': '25',
            'width': 320,
            'height': 180,
            'fit': 'contain',
            'sources': {'talk': ref(ws / 'media' / 'talk.mp4')},
            'clips': [{'id': 'c1', 'source_id': 'talk', 'start': 0, 'end': 6, 'gain_db': 0}],
        },
        'captions': {
            'cap1': {'clip_id': 'c1', 'start': 0.3, 'end': 1.2, 'text': '我们 嗯'},
            'cap2': {'clip_id': 'c1', 'start': 1.5, 'end': 2.4, 'text': '先看结果'},
        },
        'caption_style': {
            'font': ref(setup_state.find_font()),
            'font_family': 'Noto Sans CJK SC',
            'font_size': 20,
            'margin_v': 10,
            'color_rgb': 'FFFFFF',
        },
        'audio_tracks': {
            'ding': {
                'source': ref(ws / 'media' / 'ding.wav'),
                'start': 0,
                'end': 0.5,
                'anchor_clip_id': 'c1',
                'offset': 4.5,
                'gain_db': -12,
            }
        },
        'style_bindings': {},
        'notes': {},
    }
    settings = getattr(request, 'param', {})
    if 'anchor_offset' in settings:
        document['audio_tracks']['ding']['offset'] = settings['anchor_offset']
    if 'word_end' in settings:
        path = ws / 'talk.words.json'
        transcript_data = json.loads(path.read_text(encoding='utf-8'))
        wid, end = settings['word_end']
        next(w for w in transcript_data['words'] if w['id'] == wid)['end'] = end
        path.write_text(json.dumps(transcript_data, ensure_ascii=False), encoding='utf-8')
    if 'clip_span' in settings:
        document['plan']['clips'][0].update(zip(('start', 'end'), settings['clip_span'], strict=True))
        document['captions'] = {}
        document['audio_tracks'] = {}
    if settings.get('visual_layer'):  # a picture-in-picture inset on the talk, 4.6-4.8 s of c1
        document['visual_layers'] = {
            'inset': {
                'source': ref(ws / 'media' / 'talk.mp4'),
                'source_start_frame': 0,
                'anchor_clip_id': 'c1',
                'offset_frames': 115,
                'duration_frames': 5,
                'rect': [0, 0, 64, 36],
                'opacity': 1,
                'z': 1,
                'allow_upscale': False,
                'input_color': 'bt709-sdr-limited',
            }
        }
    if settings.get('graded'):  # a manual grade and a protected region on c1 alone, as a colourist would set them
        document['color'] = {
            'schema': 'work-color/1',
            'inputs': {'talk': {'space': 'bt709-sdr', 'range': 'limited', 'basis': 'caller-declared'}},
            'grades': {
                'warm': {
                    'targets': ['c1'],
                    'interpretation': 'bt709-sdr-display',
                    'lut_size': 33,
                    'ops': [{'type': 'exposure', 'stops': 0.5}],
                }
            },
            'order': ['warm'],
            'protections': {
                'face': {
                    'kind': 'region',
                    'targets': ['c1'],
                    'box': [0.1, 0.1, 0.9, 0.9],
                    'max_median_delta_e2000': 2.0,
                    'action': 'fail',
                }
            },
        }
    if settings.get('existing_suffix'):
        document['plan']['clips'][0]['end'] = 5.5
        document['plan']['clips'].append({'id': 'c1-2', 'source_id': 'talk', 'start': 5.55, 'end': 6, 'gain_db': 0})
    init = tmp_path / 'init'
    init.mkdir()
    work_ops.work_version(
        {
            'operation': 'work-version',
            'action': 'init',
            'store': str(ws / 'talk.sqlite3'),
            'work_id': 'talk',
            'document': document,
            'author': 'agent',
            'message': '口播初版',
        },
        init,
        runtime.Tools(),
    )
    tools = groups.Session(workspace=ws, holder='word-test')
    yield tools
    tools.close()


def call(session, name, **arguments):
    return groups.call(session, 'drilldown', name, arguments)


def trim(session, ids, **extra):
    return call(
        session,
        'edit_apply',
        op='trim_words',
        params={'transcript': 'talk.words.json', 'word_ids': ids, **extra.pop('params', {})},
        **extra,
    )


def head(session):
    return call(session, 'work_read', full=True)['document']


def test_trim_cuts_midway_in_pauses_and_keeps_captions_and_sound_on_their_picture(session):
    listed = call(session, 'transcript_words', path='talk.words.json')
    assert listed['total'] == 9 and all(w['in_timeline'] for w in listed['words'])
    head(session)
    done = trim(session, ['w2'], params={'protected_word_ids': ['w1', 'w3']})
    assert done['status'] == 'COMMITTED', done
    receipt = done['receipt']
    assert receipt['readback']['status'] == 'verified'
    assert receipt['actual_diff']['clips']['added'] == ['c1-2'] and receipt['actual_diff']['clips']['changed'] == ['c1']
    checks = {c['name']: c for c in receipt['checks']}
    assert checks['caption-text:cap1']['status'] == 'not-run' and '嗯' in checks['caption-text:cap1']['detail']
    assert checks['boundary-evidence']['status'] == 'not-run'
    document = head(session)
    clips = [(c['id'], c['start'], c['end']) for c in document['plan']['clips']]
    assert clips == [('c1', 0, 0.75), ('c1-2', 1.35, 6)]
    assert document['captions']['cap1'] == {'clip_id': 'c1', 'start': 0.3, 'end': 0.75, 'text': '我们 嗯'}
    assert {k: document['captions']['cap2'][k] for k in ('clip_id', 'start', 'end')} == {
        'clip_id': 'c1-2',
        'start': 0.15,
        'end': 1.05,
    }
    assert (document['audio_tracks']['ding']['anchor_clip_id'], document['audio_tracks']['ding']['offset']) == (
        'c1-2',
        3.15,
    )
    words = {w['id']: w['in_timeline'] for w in call(session, 'transcript_words', path='talk.words.json')['words']}
    assert words['w2'] is False and all(v for k, v in words.items() if k != 'w2')
    rendered = call(session, 'render_preview')
    checked = call(session, 'review_check')
    assert rendered['technical_status'] == 'PASSED' and checked['status'] == 'PASSED', checked


def test_refusals_for_protected_tight_estimated_and_missing_words(session):
    head(session)
    protected = trim(session, ['w1'], params={'protected_word_ids': ['w1']})
    assert protected['receipt']['rejection']['code'] == 'PROTECTED_WORD_DELETED'
    tight = trim(session, ['w6'])
    assert tight['receipt']['rejection']['code'] == 'JOIN_TOO_TIGHT'
    assert (
        tight['receipt']['rejection']['conflicts'] == ['w5|w6']
        and '保留这个词' in tight['receipt']['rejection']['relaxable']
    )
    estimated = call(
        session, 'edit_apply', op='trim_words', params={'transcript': 'talk.estimated.json', 'word_ids': ['w2']}
    )
    assert estimated['receipt']['rejection']['code'] == 'ESTIMATED_WORD_TIMES_NOT_EDIT_BOUNDARIES'
    unknown = trim(session, ['w42'])
    assert unknown['receipt']['rejection']['code'] == 'WORD_UNKNOWN'
    frozen = trim(session, ['w2'], frozen=['positions:c1', 'duration'])
    assert frozen['receipt']['rejection']['code'] == 'FROZEN_TARGET_CHANGED'
    assert frozen['receipt']['rejection']['conflicts'] == ['positions.c1', 'duration:6->5.4']
    assert len(call(session, 'work_history')['revisions']) == 1


def test_run_removal_restore_and_partial_restore(session):
    head(session)
    assert trim(session, ['w5', 'w6'])['status'] == 'COMMITTED'
    assert trim(session, ['w2'])['status'] == 'COMMITTED'
    again = trim(session, ['w2'])
    assert again['receipt']['rejection']['code'] == 'WORD_NOT_IN_TIMELINE'
    partial = call(
        session, 'edit_apply', op='restore_words', params={'transcript': 'talk.words.json', 'word_ids': ['w5']}
    )
    assert partial['receipt']['rejection']['code'] == 'RESTORE_PARTIAL_GAP_UNSUPPORTED'
    assert partial['receipt']['rejection']['conflicts'] == ['w6']
    undo = call(session, 'work_undo_edit', sequence=2)
    assert undo['receipt']['rejection']['code'] == 'UNDO_SCOPE_UNSUPPORTED'
    assert undo['receipt']['rejection']['relaxable'][0] == '删词的撤销用 restore_words'
    restored = call(
        session, 'edit_apply', op='restore_words', params={'transcript': 'talk.words.json', 'word_ids': ['w2']}
    )
    assert restored['status'] == 'COMMITTED', restored
    document = head(session)
    first = document['plan']['clips'][0]
    assert (first['id'], first['start']) == ('c1', 0) and first['end'] == 2.55  # rejoined up to the w5-w6 cut
    assert {k: document['captions']['cap2'][k] for k in ('clip_id', 'start', 'end')} == {
        'clip_id': 'c1',
        'start': 1.5,
        'end': 2.4,
    }
    both = call(
        session, 'edit_apply', op='restore_words', params={'transcript': 'talk.words.json', 'word_ids': ['w5', 'w6']}
    )
    assert both['status'] == 'COMMITTED'
    document = head(session)
    assert [(c['id'], c['start'], c['end']) for c in document['plan']['clips']] == [('c1', 0, 6)]
    assert (document['audio_tracks']['ding']['anchor_clip_id'], document['audio_tracks']['ding']['offset']) == (
        'c1',
        4.5,
    )
    assert all(w['in_timeline'] for w in call(session, 'transcript_words', path='talk.words.json')['words'])


@pytest.mark.parametrize('session', [{'visual_layer': True}], indirect=True)
def test_restoring_words_brings_a_visual_layer_back_onto_the_rejoined_clip(session):
    head(session)
    assert trim(session, ['w5', 'w6'])['status'] == 'COMMITTED'
    cut = head(session)
    moved = cut['visual_layers']['inset']
    assert moved['anchor_clip_id'] != 'c1', 'the inset rode with its picture onto the part after the cut'
    restored = call(
        session, 'edit_apply', op='restore_words', params={'transcript': 'talk.words.json', 'word_ids': ['w5', 'w6']}
    )
    assert restored['status'] == 'COMMITTED', restored
    document = head(session)
    assert [(c['id'], c['start'], c['end']) for c in document['plan']['clips']] == [('c1', 0, 6)]
    layer = document['visual_layers']['inset']
    assert (layer['anchor_clip_id'], layer['offset_frames'], layer['duration_frames']) == ('c1', 115, 5)


@pytest.mark.parametrize('session', [{'graded': True}], indirect=True)
def test_a_grade_on_a_split_clip_covers_every_part_that_is_left(session):
    """A grade and a protection name whole clips. Cutting c1 leaves c1, c1-2 and c1-3: all three are what is left of
    the graded clip, so all three stay graded and checked; restoring the cuts joins them back under one name."""
    import work_color

    head(session)
    cut = trim(session, ['w2'])
    assert cut['status'] == 'COMMITTED', cut
    ranges = [{'source_id': 'talk', 'start': 3.5, 'end': 3.7}]
    removed = call(session, 'edit_apply', op='remove_ranges', params={'ranges': ranges})['receipt']
    assert removed['outcome'] == 'committed', removed
    doc = head(session)
    parts = [c['id'] for c in doc['plan']['clips']]
    assert len(parts) == 3
    assert doc['color']['grades']['warm']['targets'] == parts
    assert doc['color']['protections']['face']['targets'] == parts
    norm = runtime.normalize_plan(doc['plan'], runtime.Tools())
    total = norm['clips'][-1]['output_end_frame']
    assert work_color.frame_ranges(norm, set(doc['color']['grades']['warm']['targets'])) == [[0, total]]
    assert any(c['name'] == 'color-targets' for c in removed['checks'])
    restored = call(
        session, 'edit_apply', op='restore_words', params={'transcript': 'talk.words.json', 'word_ids': ['w2']}
    )
    assert restored['status'] == 'COMMITTED', restored
    doc = head(session)
    assert doc['color']['grades']['warm']['targets'] == [c['id'] for c in doc['plan']['clips']]
    assert doc['color']['protections']['face']['targets'] == [c['id'] for c in doc['plan']['clips']]


@pytest.mark.parametrize('session', [{'graded': True}], indirect=True)
def test_restoring_a_cut_between_a_graded_and_an_ungraded_part_is_refused(session):
    """When only one side of a cut is graded, the rejoined clip cannot be graded as both: refuse."""
    import write_channel

    head(session)
    assert trim(session, ['w2'])['status'] == 'COMMITTED'
    doc = head(session)
    ws = Path(doc['plan']['sources']['talk']['path']).parents[1]
    first = doc['plan']['clips'][0]['id']
    for kind, key in (('grades', 'warm'), ('protections', 'face')):
        changed = json.loads(json.dumps(doc))
        changed['color'][kind][key]['targets'] = [first]
        words = json.loads((ws / 'talk.words.json').read_text(encoding='utf-8'))
        with pytest.raises(write_channel.Rejection) as refused:
            write_channel.compile_intent(
                {'op': 'restore_words', 'params': {'transcript': 'talk.words.json', 'word_ids': ['w2']}},
                changed,
                ws / 'talk.sqlite3',
                'digest',
                transcript=words,
            )
        assert (refused.value.code, refused.value.conflicts) == ('RESTORE_PARTS_DIFFER', [f'color.{kind}.{key}'])


@pytest.mark.parametrize('session', [{'existing_suffix': True}], indirect=True)
def test_word_trim_allocates_unique_ids_for_every_retained_part(session):
    head(session)
    done = trim(session, ['w2', 'w5', 'w6'])
    assert done['status'] == 'COMMITTED', done
    assert done['receipt']['readback']['status'] == 'verified'
    assert [clip['id'] for clip in head(session)['plan']['clips']] == ['c1', 'c1-3', 'c1-4', 'c1-2']


@pytest.mark.parametrize('session', [{'anchor_offset': 0.75}, {'anchor_offset': 1.05}], indirect=True)
def test_word_trim_refuses_to_move_audio_with_an_anchor_in_the_removed_region(session):
    before = head(session)
    done = trim(session, ['w2'])
    assert done['receipt']['rejection']['code'] == 'AUDIO_ANCHOR_IN_REMOVED_REGION'
    assert head(session) == before
    assert len(call(session, 'work_history')['revisions']) == 1


@pytest.mark.parametrize('session', [{'anchor_offset': 1.35}], indirect=True)
def test_word_trim_keeps_audio_at_the_first_point_of_the_retained_part(session):
    head(session)
    done = trim(session, ['w2'])
    assert done['status'] == 'COMMITTED', done
    track = head(session)['audio_tracks']['ding']
    assert (track['anchor_clip_id'], track['offset']) == ('c1-2', 0)


@pytest.mark.parametrize(
    ('session', 'word', 'expected'),
    [
        ({'clip_span': (0.45, 6)}, 'w2', [(0.45, 0.75), (1.35, 6)]),
        ({'clip_span': (0, 5.3)}, 'w8', [(0, 4.35), (4.95, 5.3)]),
    ],
    indirect=['session'],
)
def test_word_trim_preserves_neighbor_already_split_by_clip_edge(session, word, expected):
    head(session)
    done = trim(session, [word])
    assert done['status'] == 'COMMITTED', done
    assert [(c['start'], c['end']) for c in head(session)['plan']['clips']] == expected


@pytest.mark.parametrize('session', [{'clip_span': (0, 6), 'word_end': ('w1', 2.3)}], indirect=True)
def test_word_trim_refuses_to_delete_overlapping_kept_audio(session):
    before = head(session)
    result = trim(session, ['w4'], params={'protected_word_ids': ['w1']})
    assert result['receipt']['rejection']['code'] == 'JOIN_TOO_TIGHT'
    assert head(session) == before


@pytest.mark.parametrize('session', [{'existing_suffix': True}], indirect=True)
def test_remove_ranges_uses_unique_ids_and_keeps_sound_on_original_picture(session):
    ranges = [{'source_id': 'talk', 'start': a, 'end': b} for a, b in [(2.6, 2.8), (3.5, 3.7)]]
    head(session)
    receipt = call(session, 'edit_apply', op='remove_ranges', params={'ranges': ranges})['receipt']
    assert receipt['outcome'] == 'committed', receipt
    doc = head(session)
    assert [c['id'] for c in doc['plan']['clips']] == ['c1', 'c1-3', 'c1-4', 'c1-2']
    track = doc['audio_tracks']['ding']
    assert (track['anchor_clip_id'], track['offset']) == ('c1-4', 0.8)


@pytest.mark.parametrize('session', [{'anchor_offset': 2.7}], indirect=True)
def test_remove_ranges_refuses_to_move_sound_and_does_not_advance_revision(session):
    before = call(session, 'work_read', full=True)
    receipt = call(
        session, 'edit_apply', op='remove_ranges', params={'ranges': [{'source_id': 'talk', 'start': 2.6, 'end': 2.8}]}
    )['receipt']
    assert (receipt['outcome'], receipt['rejection']['code']) == ('rejected', 'AUDIO_ANCHOR_IN_REMOVED_REGION'), receipt
    after = call(session, 'work_read', full=True)
    assert (after['version'], after['document']) == (before['version'], before['document'])
