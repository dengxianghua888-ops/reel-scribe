"""R0.21: one synthetic case per atomic operation that the registry marks local-synthetic-tested but that had no
test in this repository (multi-camera sync and plan, signal scan and event plan, caption coverage, cue alignment,
localization plan, plus audio-extract, audio-envelope and evidence-plan-compile).

Each case goes through the operation entry (`editing_runtime.run`) on generated media and checks one number the
operation reports, plus one refusal. These are smoke tests on synthetic media, not quality evidence.
"""

import json
from pathlib import Path
import shutil
import subprocess
import sys
import wave

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import editing_runtime as runtime  # noqa: E402

FFMPEG = shutil.which('ffmpeg')
FFPROBE = shutil.which('ffprobe')
pytestmark = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason='ffmpeg and ffprobe required')


def ref(path):
    return {'path': str(path), 'sha256': runtime.sha256(path)}


def ffmpeg(*args):
    subprocess.run([FFMPEG, '-nostdin', '-v', 'error', '-y', *map(str, args)], check=True)


def run(request, folder):
    return runtime.run(request, folder, runtime.Tools(FFMPEG, FFPROBE))


def ok(receipt):
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    return receipt['result']


def refused(receipt, code):
    assert receipt['status'] != 'SUCCEEDED' and code in json.dumps(receipt.get('error'), ensure_ascii=False), (
        receipt.get('error')
    )


@pytest.fixture
def media(tmp_path):
    """Two seconds of picture with a 440 Hz tone, and a second picture whose first second is black and second white."""
    talk = tmp_path / 'talk.mp4'
    ffmpeg(
        '-f',
        'lavfi',
        '-i',
        'testsrc2=size=64x64:rate=25:duration=2',
        '-f',
        'lavfi',
        '-i',
        'sine=frequency=440:sample_rate=48000:duration=2',
        '-shortest',
        '-c:v',
        'libx264',
        '-pix_fmt',
        'yuv420p',
        '-c:a',
        'aac',
        talk,
    )
    flash = tmp_path / 'flash.mp4'
    ffmpeg(
        '-f',
        'lavfi',
        '-i',
        'color=c=black:s=64x64:r=25:d=1',
        '-f',
        'lavfi',
        '-i',
        'color=c=white:s=64x64:r=25:d=1',
        '-filter_complex',
        '[0:v][1:v]concat=n=2:v=1:a=0[v]',
        '-map',
        '[v]',
        '-c:v',
        'libx264',
        '-pix_fmt',
        'yuv420p',
        flash,
    )
    return {'talk': talk, 'flash': flash, 'dir': tmp_path}


def document(path, *, captions=None, audio_tracks=None, folder=None):
    plan = {
        'schema': 'execution-plan/1',
        'fps': '25',
        'width': 64,
        'height': 64,
        'fit': 'contain',
        'sources': {'main': ref(path)},
        'clips': [{'id': 'one', 'source_id': 'main', 'start': 0, 'end': 2, 'gain_db': 0, 'speed': '1', 'mute': False}],
        'allow_source_reuse': False,
    }
    style = None
    if captions:
        # Coverage and localization checks never render, so the style only has to be well formed.
        font = folder / 'font-not-rendered.bin'
        font.write_bytes(b'not rendered by these checks')
        style = {
            'font': ref(font),
            'font_family': 'Not Rendered',
            'font_size': 12,
            'margin_v': 4,
            'color_rgb': 'FFFFFF',
        }
    return {
        'schema': 'work-document/1',
        'plan': plan,
        'captions': captions or {},
        'caption_style': style,
        'audio_tracks': audio_tracks or {},
        'style_bindings': {},
        'notes': {},
    }


def test_audio_extract_returns_the_exact_sample_count(media):
    request = {
        'operation': 'audio-extract',
        'source': ref(media['talk']),
        'start': 0.5,
        'end': 1.5,
        'sample_rate': 16000,
        'channels': 1,
    }
    result = ok(run(request, media['dir'] / 'extract'))
    assert result['samples'] == 16000
    with wave.open(str(media['dir'] / 'extract' / 'audio.wav'), 'rb') as wav:
        assert (wav.getnframes(), wav.getframerate(), wav.getnchannels()) == (16000, 16000, 1)
    refused(run({**request, 'source': ref(media['flash'])}, media['dir'] / 'extract-silent'), 'NO_AUDIO')


def test_audio_envelope_applies_explicit_fades_without_padding(media):
    request = {
        'operation': 'audio-envelope',
        'source': ref(media['talk']),
        'start': 0,
        'end': 1,
        'sample_rate': 48000,
        'channels': 1,
        'gain_db': -6,
        'fade_in': 0.1,
        'fade_out': 0.2,
        'curve': 'qsin',
    }
    result = ok(run(request, media['dir'] / 'envelope'))
    assert (result['samples'], result['fade_in_samples'], result['fade_out_samples']) == (48000, 4800, 9600)
    refused(
        run({**request, 'fade_in': 0.6, 'fade_out': 0.6}, media['dir'] / 'envelope-overlap'), 'FADES_EXCEED_INTERVAL'
    )


def test_caption_coverage_check_needs_the_whole_window(media):
    captions = {
        'a': {'clip_id': 'one', 'start': 0.2, 'end': 1.0, 'text': '限时 三点前'},
        'b': {'clip_id': 'one', 'start': 1.0, 'end': 1.6, 'text': '限时 三点前'},
    }
    doc = document(media['talk'], captions=captions, folder=media['dir'])
    need = {
        'id': 'deadline',
        'text': '三点前',
        'match': 'contains',
        'caption_ids': ['a', 'b'],
        'start': 0.4,
        'end': 1.5,
        'min_continuous_seconds': 1.0,
    }
    request = {
        'operation': 'caption-coverage-check',
        'document': doc,
        'expected_document_sha256': runtime.fingerprint(doc),
        'requirements': [need],
    }
    result = ok(run(request, media['dir'] / 'coverage'))
    assert result['status'] == 'COVERED' and result['requirements'][0]['coverage'] == [[0.4, 1.5]]
    gap = {**request, 'requirements': [{**need, 'caption_ids': ['a']}]}
    refused(run(gap, media['dir'] / 'coverage-gap'), 'CAPTION_WINDOW_NOT_COVERED')


def test_cue_alignment_check_reports_misalignment_as_a_result(media):
    tone = media['dir'] / 'tone.wav'
    ffmpeg('-f', 'lavfi', '-i', 'sine=frequency=220:sample_rate=48000:duration=2', '-c:a', 'pcm_s16le', tone)
    doc = document(
        media['talk'],
        audio_tracks={
            'music': {'source': ref(tone), 'start': 0, 'end': 2, 'anchor_clip_id': 'one', 'offset': 0, 'gain_db': -12}
        },
    )
    markers = media['dir'] / 'markers.json'
    markers.write_text(
        json.dumps(
            {
                'schema': 'audio-cue-markers/1',
                'source': ref(tone),
                'basis': 'declared',
                'points': [{'id': 'm1', 'time': 1.0, 'label': '用户给定的点', 'uncertainty_seconds': None}],
            }
        ),
        encoding='utf-8',
    )
    check = {
        'id': 'hit',
        'audio_track_id': 'music',
        'marker_id': 'm1',
        'clip_id': 'one',
        'frame_offset': 25,
        'desired_delta_seconds': 0,
        'tolerance_seconds': 0.001,
    }
    request = {
        'operation': 'cue-alignment-check',
        'document': doc,
        'expected_document_sha256': runtime.fingerprint(doc),
        'markers': ref(markers),
        'checks': [check],
    }
    assert ok(run(request, media['dir'] / 'cue'))['status'] == 'ALIGNED'
    late = ok(run({**request, 'checks': [{**check, 'frame_offset': 26}]}, media['dir'] / 'cue-late'))
    assert late['status'] == 'MISALIGNED' and late['checks'][0]['error_seconds'] == pytest.approx(0.04)


def test_media_signal_scan_finds_the_cut_and_reports_no_audio(media):
    request = {
        'operation': 'media-signal-scan',
        'source': ref(media['flash']),
        'start': 0,
        'end': 2,
        'video': {'width': 16, 'height': 16, 'delta_threshold': 100},
        'audio': {'sample_rate': 16000, 'window_samples': 1600, 'rms_threshold_db': -40},
        'max_rows': 100,
    }
    result = ok(run(request, media['dir'] / 'scan'))
    assert [round(t, 2) for t in result['video']['threshold_crossings']] == [1.0]
    assert result['audio']['status'] == 'NO_AUDIO'
    refused(run({**request, 'video': None, 'audio': None}, media['dir'] / 'scan-empty'), 'MEASUREMENT_REQUIRED')


def _evidence_request(media):
    doc = document(media['talk'])
    note = media['dir'] / 'evidence-note.txt'
    note.write_text('caller-declared: the speaker shows the card', encoding='utf-8')

    def unit(uid, start, end, requires=()):
        return {
            'id': uid,
            'label': uid,
            'kind': 'demonstration',
            'speaker': 'host',
            'modality': 'video',
            'source': ref(media['talk']),
            'start': start,
            'end': end,
            'evidence': ref(note),
            'requires': [{'unit_id': r, 'relation': 'prerequisite'} for r in requires],
        }

    def occurrence(oid, uid, deps=None):
        return {
            'id': oid,
            'unit_id': uid,
            'carriers': [{'type': 'clip-video', 'id': 'one'}],
            'dependencies': deps or {},
        }

    return {
        'operation': 'evidence-plan-compile',
        'document': doc,
        'expected_document_sha256': runtime.fingerprint(doc),
        'units': [unit('setup', 0.2, 0.8), unit('show', 1.0, 1.6, ['setup'])],
        'occurrences': [occurrence('o-setup', 'setup'), occurrence('o-show', 'show', {'setup': 'o-setup'})],
        'required_units': ['setup', 'show'],
        'chapters': [{'id': 'ch1', 'title': '演示', 'occurrence_ids': ['o-setup', 'o-show']}],
    }


def test_evidence_plan_compile_maps_declared_units_onto_output_time(media):
    request = _evidence_request(media)
    result = ok(run(request, media['dir'] / 'evidence'))
    spans = {o['id']: (o['output_start'], o['output_end']) for o in result['occurrences']}
    assert spans == {'o-setup': (0.2, 0.8), 'o-show': (1.0, 1.6)}
    assert result['chapters'][0]['start'] == 0.2 and result['declared_coverage'] == 'COMPLETE'
    late = {**request, 'units': [request['units'][0] | {'start': 1.7, 'end': 1.9}, request['units'][1]]}
    refused(run(late, media['dir'] / 'evidence-order'), 'PREREQUISITE_NOT_BEFORE_UNIT')


def test_event_plan_compile_needs_setup_and_outcome_for_a_complete_event(media):
    request = _evidence_request(media)
    request['events'] = [
        {
            'id': 'e1',
            'label': '展示卡片',
            'mode': 'open',
            'setup': ['o-setup'],
            'action': ['o-show'],
            'outcome': [],
            'replay_of': None,
            'replay_caption_ids': [],
        }
    ]
    request['operation'] = 'event-plan-compile'
    result = ok(run(request, media['dir'] / 'events'))
    assert (result['primary_event_count'], result['open_event_count']) == (1, 1)
    assert (result['events'][0]['output_start'], result['events'][0]['output_end']) == (0.2, 1.6)
    request['events'][0]['mode'] = 'complete'
    refused(run(request, media['dir'] / 'events-complete'), 'COMPLETE_EVENT_NEEDS_SETUP_AND_OUTCOME')


def test_localization_plan_compile_keeps_literals_and_flags_reading_rate(media):
    doc = document(
        media['talk'],
        captions={'zh': {'clip_id': 'one', 'start': 0.2, 'end': 1.8, 'text': '三点之前提交'}},
        folder=media['dir'],
    )
    script = media['dir'] / 'source-script.json'
    script.write_text(
        json.dumps(
            {
                'schema': 'localization-source/1',
                'document_sha256': runtime.fingerprint(doc),
                'provenance': 'authored',
                'units': [
                    {
                        'id': 'u1',
                        'clip_id': 'one',
                        'start': 0.2,
                        'end': 1.8,
                        'text': '三点之前提交',
                        'speaker_id': 'host',
                        'language': 'zh-Hans',
                    }
                ],
            },
            ensure_ascii=False,
        ),
        encoding='utf-8',
    )
    translation = {
        'source_script_sha256': runtime.sha256(script),
        'target_locale': 'en-US',
        'mode': 'captions',
        'protected_source_ids': ['u1'],
        'omissions': [],
        'cues': [
            {
                'id': 'en1',
                'source_ids': ['u1'],
                'speaker_ids': ['host'],
                'clip_id': 'one',
                'start': 0.2,
                'end': 1.8,
                'text': 'Submit before 3 PM',
            }
        ],
        'literal_locks': [{'id': 'time', 'cue_ids': ['en1'], 'text': '3 PM', 'match': 'contains'}],
    }
    profile = {
        'max_lines': 2,
        'max_codepoints_per_line': 42,
        'max_codepoints_per_second': 17,
        'count_spaces': True,
        'overflow_action': 'report',
    }
    request = {
        'operation': 'localization-plan-compile',
        'document': doc,
        'expected_document_sha256': runtime.fingerprint(doc),
        'source_script': ref(script),
        'translation': translation,
        'reading_profile': profile,
    }
    result = ok(run(request, media['dir'] / 'localize'))
    assert result['status'] == 'COMPILED' and result['captions']['en1']['text'] == 'Submit before 3 PM'
    fast = ok(
        run(
            {**request, 'reading_profile': {**profile, 'max_codepoints_per_second': 10}}, media['dir'] / 'localize-fast'
        )
    )
    assert fast['status'] == 'COMPILED_WITH_READING_WARNINGS' and fast['reading_warnings'][0]['exceeded'] == [
        'READING_RATE'
    ]
    dropped = {**translation, 'cues': [{**translation['cues'][0], 'text': 'Submit before three'}]}
    refused(run({**request, 'translation': dropped}, media['dir'] / 'localize-literal'), 'TARGET_LITERAL_MISMATCH')


@pytest.fixture
def angles(tmp_path):
    """Two camera angles sharing one recorded noise track; the follower starts 1 s into the reference."""
    noise = tmp_path / 'room.wav'
    ffmpeg('-f', 'lavfi', '-i', 'anoisesrc=color=pink:seed=7:sample_rate=48000:duration=8', '-c:a', 'pcm_s16le', noise)
    reference = tmp_path / 'cam-a.mov'
    ffmpeg(
        '-f',
        'lavfi',
        '-i',
        'color=c=red:s=64x64:r=25:d=8',
        '-i',
        noise,
        '-shortest',
        '-c:v',
        'libx264',
        '-pix_fmt',
        'yuv420p',
        '-c:a',
        'pcm_s16le',
        reference,
    )
    follower = tmp_path / 'cam-b.mov'
    ffmpeg(
        '-f',
        'lavfi',
        '-i',
        'color=c=blue:s=64x64:r=25:d=6',
        '-ss',
        '1',
        '-t',
        '6',
        '-i',
        noise,
        '-shortest',
        '-c:v',
        'libx264',
        '-pix_fmt',
        'yuv420p',
        '-c:a',
        'pcm_s16le',
        follower,
    )
    return {'a': reference, 'b': follower, 'dir': tmp_path}


def _measure(angles, folder):
    windows = [
        {'follower_start': 0.5, 'duration': 1.0, 'reference_start': 0, 'reference_end': 4},
        {'follower_start': 3.0, 'duration': 1.0, 'reference_start': 2.5, 'reference_end': 6.5},
    ]
    return run(
        {
            'operation': 'sync-offset-measure',
            'method': 'audio-correlation',
            'reference': ref(angles['a']),
            'follower': ref(angles['b']),
            'max_spread_seconds': 0.002,
            'min_span_seconds': 2,
            'windows': windows,
            'sample_rate': 8000,
            'min_score': 0.8,
            'min_peak_margin': 0.1,
            'peak_exclusion_seconds': 0.05,
        },
        folder,
    )


def test_sync_offset_measure_finds_the_known_offset(angles):
    result = ok(_measure(angles, angles['dir'] / 'sync'))
    assert result['measurement_state'] == 'CONSISTENT', result['issues']
    assert result['candidate_offset_seconds'] == pytest.approx(1.0, abs=1 / 8000)
    assert result['automatically_applied'] is False


def test_multicam_plan_compile_switches_angles_on_the_session_clock(angles):
    ok(_measure(angles, angles['dir'] / 'sync'))
    measured = angles['dir'] / 'sync' / 'sync-measurement.json'
    offset = json.loads(measured.read_text(encoding='utf-8'))['candidate_offset_seconds']
    master = {
        'schema': 'multicam-master/1',
        'reference_id': 'a',
        'sources': {'a': ref(angles['a']), 'b': ref(angles['b'])},
        'placements': {
            'a': {'offset_seconds': 0, 'evidence': None},
            'b': {'offset_seconds': offset, 'evidence': ref(measured)},
        },
    }
    request = {
        'operation': 'multicam-plan-compile',
        'master': master,
        'expected_revision': runtime.fingerprint(master),
        'output': {'fps': '25', 'width': 64, 'height': 64, 'fit': 'contain'},
        'segments': [
            {
                'id': 's1',
                'start': 1.6,
                'end': 4.4,
                'shots': [
                    {'id': 'wide', 'angle_id': 'a', 'start': 1.6, 'end': 3.0},
                    {'id': 'close', 'angle_id': 'b', 'start': 3.0, 'end': 4.4},
                ],
                'program_audio': [{'source_id': 'a', 'gain_db': 0}],
            }
        ],
        'allow_reorder': False,
        'allow_session_reuse': False,
    }
    result = ok(run(request, angles['dir'] / 'multicam'))
    close = next(m for m in result['picture_mapping'] if m['clip_id'] == 'close')
    assert close['source_range'] == pytest.approx([3.0 - offset, 4.4 - offset])
    assert result['duration'] == pytest.approx(2.8) and result['camera_embedded_audio'].startswith('muted explicitly')
    wrong = {
        **master,
        'placements': {**master['placements'], 'b': {'offset_seconds': offset + 0.04, 'evidence': ref(measured)}},
    }
    refused(
        run(
            {**request, 'master': wrong, 'expected_revision': runtime.fingerprint(wrong)},
            angles['dir'] / 'multicam-wrong',
        ),
        'SYNC_OFFSET_EVIDENCE_MISMATCH',
    )
