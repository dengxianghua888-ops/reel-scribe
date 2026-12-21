"""caption-coverage-check, cue-alignment-check and localization-plan-compile on synthetic documents.

Caption text, cue markers, translations and dub audio are caller-supplied
fixtures. These checks prove declared timing and text arithmetic only: no
rendering, listening, translation quality or lip sync is claimed.
"""

import copy

import pytest

import synthetic_media as sm
from editing_runtime import fingerprint


@pytest.fixture(scope='module')
def media(tmp_path_factory):
    folder = tmp_path_factory.mktemp('captions')
    video = sm.colour_video(folder / 'main.mkv', 2, colour='navy', audio='sine')
    tone = sm.wav(folder / 'tone.wav', 2)
    other = sm.wav(folder / 'other.wav', 2, frequency=660)
    short_dub = sm.wav(folder / 'dub-short.wav', 0.8, frequency=330)
    long_dub = sm.wav(folder / 'dub-long.wav', 0.9, frequency=330)  # fits t1's 1 s slot, not t2's 0.8 s
    return {
        'folder': folder,
        'video': video,
        'tone': tone,
        'other': other,
        'short_dub': short_dub,
        'long_dub': long_dub,
        'font': sm.stand_in_font(folder),
    }


@pytest.fixture
def run(tmp_path):
    return sm.Runner(tmp_path, sm.tools())


CAPTIONS = {
    'hello': {'clip_id': 'one', 'start': 0, 'end': 1, 'text': '你好，世界'},
    'bye': {'clip_id': 'one', 'start': 1, 'end': 1.8, 'text': 'Goodbye'},
}


def document(media, captions=CAPTIONS, audio_tracks=None):
    return sm.work_document(
        media['video'], captions=copy.deepcopy(captions), font=media['font'], audio_tracks=audio_tracks
    )


# caption-coverage-check


def coverage(doc, **requirement):
    item = {
        'id': 'greeting',
        'text': '你好',
        'match': 'contains',
        'caption_ids': ['hello'],
        'start': 0.2,
        'end': 0.9,
        'min_continuous_seconds': 0.5,
    }
    item.update(requirement)
    return {
        'operation': 'caption-coverage-check',
        'document': doc,
        'expected_document_sha256': fingerprint(doc),
        'requirements': [item],
    }


def test_caption_coverage_reports_the_covered_window(media, run):
    report = run.ok(coverage(document(media)))
    assert report['status'] == 'COVERED'
    row = report['requirements'][0]
    assert row['coverage'] == [[0.2, 0.9]] and row['continuous_seconds'] == pytest.approx(0.7)
    assert report['rendered_visibility'] == 'NOT_RUN'


def test_coverage_can_span_adjacent_captions(media, run):
    doc = document(media, captions={**CAPTIONS, 'bye': {'clip_id': 'one', 'start': 1, 'end': 1.8, 'text': '你好再见'}})
    report = run.ok(coverage(doc, caption_ids=['hello', 'bye'], start=0.5, end=1.5, min_continuous_seconds=1))
    assert report['requirements'][0]['coverage'] == [[0.5, 1.5]]


@pytest.mark.parametrize(
    'change, code',
    [
        ({'text': '你好，世界!', 'match': 'exact'}, 'CAPTION_TEXT_MISMATCH'),
        ({'end': 1.5}, 'CAPTION_WINDOW_NOT_COVERED'),
        ({'caption_ids': ['missing']}, 'CAPTION_ID_UNKNOWN'),
        ({'match': 'fuzzy'}, 'MATCH_MODE_UNSUPPORTED'),
        ({'min_continuous_seconds': 0.8}, 'MINIMUM_EXCEEDS_WINDOW'),
    ],
)
def test_caption_coverage_rejections(media, run, change, code):
    run.fails(coverage(document(media), **change), code)


def test_caption_coverage_rejects_a_stale_document(media, run):
    request = coverage(document(media))
    request['expected_document_sha256'] = '0' * 64
    run.fails(request, 'DOCUMENT_REVISION_CONFLICT')


# cue-alignment-check


def cue_request(media, frame_offset=25, marker_source='tone', track_source='tone', schema='audio-cue-markers/1'):
    tracks = {
        'music': {
            'source': sm.ref(media[track_source]),
            'start': 0,
            'end': 2,
            'anchor_clip_id': None,
            'offset': 0,
            'gain_db': -6,
        }
    }
    doc = document(media, captions={}, audio_tracks=tracks)
    markers = {
        'schema': schema,
        'source': sm.ref(media[marker_source]),
        'basis': 'declared',
        'points': [{'id': 'hit', 'time': 1.0, 'label': 'declared hit', 'uncertainty_seconds': 0.01}],
    }
    path = media['folder'] / f'markers-{schema.replace("/", "-")}-{marker_source}.json'
    check = {
        'id': 'c1',
        'audio_track_id': 'music',
        'marker_id': 'hit',
        'clip_id': 'one',
        'frame_offset': frame_offset,
        'desired_delta_seconds': 0,
        'tolerance_seconds': 0.02,
    }
    return {
        'operation': 'cue-alignment-check',
        'document': doc,
        'expected_document_sha256': fingerprint(doc),
        'markers': sm.write_json(path, markers),
        'checks': [check],
    }


def test_cue_on_the_matching_frame_is_aligned(media, run):
    report = run.ok(cue_request(media))
    assert report['status'] == 'ALIGNED'
    row = report['checks'][0]
    assert row['visual_time'] == 1.0 and row['audio_time'] == 1.0 and row['uncertainty_seconds'] == 0.01
    assert report['perceptual_sync'] == 'NOT_RUN'


def test_cue_five_frames_early_is_misaligned(media, run):
    report = run.ok(cue_request(media, frame_offset=20))
    assert report['status'] == 'MISALIGNED'
    assert report['checks'][0]['error_seconds'] == pytest.approx(-0.2)


@pytest.mark.parametrize(
    'change, code',
    [
        ({'marker_source': 'other'}, 'MARKER_TRACK_SOURCE_MISMATCH'),
        ({'schema': 'beat-grid/1'}, 'MARKER_SCHEMA_UNSUPPORTED'),
        ({'frame_offset': 51}, 'FRAME_OFFSET_INVALID'),
    ],
)
def test_cue_alignment_rejections(media, run, change, code):
    run.fails(cue_request(media, **change), code)


def test_cue_markers_must_match_their_declared_hash(media, run):
    request = cue_request(media)
    path = request['markers']['path']
    with open(path, 'a', encoding='utf-8') as handle:
        handle.write(' ')
    run.fails(request, 'SOURCE_HASH_MISMATCH')


# localization-plan-compile

PROFILE = {
    'max_lines': 2,
    'max_codepoints_per_line': 12,
    'max_codepoints_per_second': 15,
    'count_spaces': False,
    'overflow_action': 'report',
}


def source_script(media, doc, name='source'):
    script = {
        'schema': 'localization-source/1',
        'document_sha256': fingerprint(doc),
        'provenance': 'authored',
        'units': [
            {
                'id': 'u1',
                'clip_id': 'one',
                'start': 0,
                'end': 1,
                'text': '你好，世界',
                'speaker_id': 'host',
                'language': 'zh-Hans',
            },
            {
                'id': 'u2',
                'clip_id': 'one',
                'start': 1,
                'end': 1.8,
                'text': '再见',
                'speaker_id': 'host',
                'language': 'zh-Hans',
            },
        ],
    }
    return sm.write_json(media['folder'] / f'{name}.json', script)


def localization(media, *, mode='captions', cues=None, omissions=(), protected=(), profile=None, dub=None):
    doc = document(media)
    script = source_script(media, doc)
    cues = cues or [
        {
            'id': 't1',
            'source_ids': ['u1'],
            'speaker_ids': ['host'],
            'clip_id': 'one',
            'start': 0,
            'end': 1,
            'text': 'Hello world',
        },
        {
            'id': 't2',
            'source_ids': ['u2'],
            'speaker_ids': ['host'],
            'clip_id': 'one',
            'start': 1,
            'end': 1.8,
            'text': 'Goodbye',
        },
    ]
    if mode == 'dub':
        for cue in cues:
            cue.update(audio=sm.ref(dub or media['short_dub']), gain_db=0)
    translation = {
        'source_script_sha256': script['sha256'],
        'target_locale': 'en-US',
        'mode': mode,
        'protected_source_ids': list(protected),
        'omissions': list(omissions),
        'cues': cues,
        'literal_locks': [{'id': 'name', 'cue_ids': ['t1'], 'text': 'Hello', 'match': 'contains'}],
    }
    return {
        'operation': 'localization-plan-compile',
        'document': doc,
        'expected_document_sha256': fingerprint(doc),
        'source_script': script,
        'translation': translation,
        'reading_profile': dict(profile or PROFILE),
    }


def test_caption_localization_compiles_without_rewriting(media, run):
    report = run.ok(localization(media))
    assert report['status'] == 'COMPILED' and report['reading_warnings'] == []
    assert report['captions']['t1']['text'] == 'Hello world'
    assert report['mapping'][0]['codepoints'] == 10  # spaces not counted
    assert report['semantic_review'] == 'NOT_RUN' and report['audio_tracks'] == {}


def test_reading_overflow_is_reported_or_rejected(media, run):
    tight = {**PROFILE, 'max_codepoints_per_second': 5}
    report = run.ok(localization(media, profile=tight))
    assert report['status'] == 'COMPILED_WITH_READING_WARNINGS'
    assert {w['cue_id'] for w in report['reading_warnings']} == {'t1', 't2'}
    run.fails(localization(media, profile={**tight, 'overflow_action': 'reject'}), 'READING_PROFILE_EXCEEDED')


def test_omissions_must_be_declared_and_cannot_drop_protected_units(media, run):
    only_first = [
        {
            'id': 't1',
            'source_ids': ['u1'],
            'speaker_ids': ['host'],
            'clip_id': 'one',
            'start': 0,
            'end': 1,
            'text': 'Hello world',
        }
    ]
    run.fails(localization(media, cues=copy.deepcopy(only_first)), 'SOURCE_COVERAGE_INCOMPLETE')
    omission = [{'source_id': 'u2', 'reason': 'farewell covered by picture'}]
    report = run.ok(localization(media, cues=copy.deepcopy(only_first), omissions=omission))
    assert report['omissions'] == omission
    run.fails(
        localization(media, cues=copy.deepcopy(only_first), omissions=omission, protected=['u2']),
        'PROTECTED_SOURCE_OMITTED',
    )


def test_translation_bound_to_an_older_source_script_is_rejected(media, run):
    request = localization(media)
    request['translation']['source_script_sha256'] = '0' * 64
    run.fails(request, 'TRANSLATION_SOURCE_REVISION_CONFLICT')


def test_literal_lock_and_speaker_mapping_are_enforced(media, run):
    request = localization(media)
    request['translation']['literal_locks'][0]['text'] = 'Hi'
    run.fails(request, 'TARGET_LITERAL_MISMATCH')
    request = localization(media)
    request['translation']['cues'][0]['speaker_ids'] = ['guest']
    run.fails(request, 'SPEAKER_MAPPING_MISMATCH')


def test_dub_assets_become_anchored_audio_tracks(media, run):
    report = run.ok(localization(media, mode='dub'))
    track = report['audio_tracks']['t2']
    assert track['anchor_clip_id'] == 'one' and track['offset'] == 1 and track['end'] == pytest.approx(0.8)
    assert report['mapping'][1]['audio_text_alignment'] == 'DECLARED_NOT_VERIFIED'
    assert report['voice_and_lip_sync'] == 'NOT_RUN'


def test_dub_longer_than_its_slot_is_rejected(media, run):
    run.fails(localization(media, mode='dub', dub=media['long_dub']), 'DUB_EXCEEDS_SLOT: t2')
