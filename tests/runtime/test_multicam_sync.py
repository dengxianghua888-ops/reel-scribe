"""sync-offset-measure (three methods) and multicam-plan-compile on synthetic angles with a known offset.

The follower angle carries the reference's seeded noise starting 1.5 s in, so
the true offset is +1.5 s (session_time = source_time + offset). Synthetic
media only: no physical sync, lip sync or camera footage is claimed.
"""

import copy

import pytest

import synthetic_media as sm

OFFSET = 1.5


@pytest.fixture(scope='module')
def angles(tmp_path_factory):
    folder = tmp_path_factory.mktemp('angles')
    noise = sm.wav(folder / 'noise.wav', 12, kind='noise', seed=11)
    reference = folder / 'reference.mkv'
    sm.ffmpeg(
        '-f',
        'lavfi',
        '-i',
        'color=c=red:s=64x36:r=25:d=12',
        '-i',
        noise,
        '-c:v',
        'libx264',
        '-pix_fmt',
        'yuv420p',
        '-g',
        '1',
        '-c:a',
        'pcm_s16le',
        '-shortest',
        reference,
    )
    follower = folder / 'follower.mkv'
    sm.ffmpeg(
        '-f',
        'lavfi',
        '-i',
        'color=c=blue:s=64x36:r=25:d=10',
        '-ss',
        OFFSET,
        '-t',
        10,
        '-i',
        noise,
        '-c:v',
        'libx264',
        '-pix_fmt',
        'yuv420p',
        '-g',
        '1',
        '-c:a',
        'pcm_s16le',
        '-shortest',
        follower,
    )
    silent = sm.colour_video(folder / 'silent.mkv', 10, colour='green', audio='silence')
    evidence = sm.write_json(folder / 'marker-evidence.json', {'note': 'caller-declared synthetic markers'})
    clock = sm.write_json(folder / 'clock-evidence.json', {'note': 'caller-declared synthetic clock'})
    return {
        'folder': folder,
        'reference': sm.ref(reference),
        'follower': sm.ref(follower),
        'silent': sm.ref(silent),
        'marker_evidence': evidence,
        'clock_evidence': clock,
    }


@pytest.fixture
def run(tmp_path):
    return sm.Runner(tmp_path, sm.tools())


def correlation(angles, follower=None, **overrides):
    windows = [
        {'follower_start': f, 'duration': 2, 'reference_start': f + OFFSET - 1, 'reference_end': f + OFFSET + 3}
        for f in (1, 4, 7)
    ]
    request = {
        'operation': 'sync-offset-measure',
        'method': 'audio-correlation',
        'reference': angles['reference'],
        'follower': follower or angles['follower'],
        'max_spread_seconds': 0.002,
        'min_span_seconds': 5,
        'windows': windows,
        'sample_rate': 8000,
        'min_score': 0.9,
        'min_peak_margin': 0.1,
        'peak_exclusion_seconds': 0.01,
    }
    request.update(overrides)
    return request


def markers(angles, offsets=(OFFSET, OFFSET, OFFSET)):
    points = [{'reference_time': f + o, 'follower_time': f} for f, o in zip((1.0, 3.0, 7.0), offsets, strict=True)]
    return {
        'operation': 'sync-offset-measure',
        'method': 'declared-markers',
        'reference': angles['reference'],
        'follower': angles['follower'],
        'max_spread_seconds': 0.002,
        'min_span_seconds': 5,
        'markers': points,
        'marker_evidence': angles['marker_evidence'],
    }


def declared_clock(angles, coverage=(OFFSET, 11.5)):
    return {
        'operation': 'sync-offset-measure',
        'method': 'declared-clock',
        'reference': angles['reference'],
        'follower': angles['follower'],
        'clock_id': 'timecode-1',
        'reference_origin_seconds': 0,
        'follower_origin_seconds': OFFSET,
        'coverage_session': list(coverage),
        'clock_evidence': angles['clock_evidence'],
        'uncertainty_seconds': 0.001,
    }


def test_audio_correlation_recovers_the_known_offset(angles, run):
    report = run.ok(correlation(angles))
    assert report['measurement_state'] == 'CONSISTENT', report['issues']
    assert report['candidate_offset_seconds'] == pytest.approx(OFFSET, abs=2 / 8000)
    assert len(report['measurements']) == 3
    assert all(m['correlation'] > 0.99 for m in report['measurements'])
    assert report['automatically_applied'] is False and report['physical_sync_review'] == 'NOT_RUN'


def test_envelope_feature_is_a_coarse_candidate(angles, run):
    report = run.ok(
        correlation(
            angles,
            correlation_feature='log-rms-envelope',
            envelope_window_ms=20,
            envelope_hop_ms=10,
            max_spread_seconds=0.03,
            min_peak_margin=0.0,
        )
    )
    assert report['alignment_scope'] == 'coarse-envelope-candidate'
    assert report['candidate_offset_seconds'] == pytest.approx(OFFSET, abs=0.03)


def test_silent_follower_needs_review_instead_of_an_offset(angles, run):
    report = run.ok(correlation(angles, follower=angles['silent']))
    assert report['measurement_state'] == 'REVIEW_NEEDED'
    assert report['candidate_offset_seconds'] is None
    assert all(m['issues'] == ['SILENT_FOLLOWER_WINDOW'] for m in report['measurements'])


@pytest.mark.parametrize(
    'change, code',
    [
        ({'method': 'beat-matching'}, 'SYNC_METHOD_UNSUPPORTED'),
        (
            {'windows': [{'follower_start': 1, 'duration': 2, 'reference_start': 1.5, 'reference_end': 5.5}]},
            'TWO_SYNC_WINDOWS_REQUIRED',
        ),
        (
            {
                'windows': [
                    {'follower_start': 1, 'duration': 2, 'reference_start': 1.5, 'reference_end': 5.5},
                    {'follower_start': 2, 'duration': 2, 'reference_start': 2.5, 'reference_end': 6.5},
                ]
            },
            'FOLLOWER_WINDOWS_OVERLAP',
        ),
        ({'sample_rate': 44100}, 'SYNC_SAMPLE_RATE_UNSUPPORTED'),
        ({'correlation_feature': 'waveform', 'envelope_window_ms': 20}, 'ENVELOPE_FIELDS_WITH_WAVEFORM'),
    ],
)
def test_audio_correlation_rejections(angles, run, change, code):
    run.fails(correlation(angles, **change), code)


def test_declared_markers_report_consistent_offset(angles, run):
    report = run.ok(markers(angles))
    assert report['measurement_state'] == 'CONSISTENT'
    assert report['candidate_offset_seconds'] == OFFSET
    assert report['marker_truth'].startswith('caller-declared')


def test_inconsistent_markers_need_review(angles, run):
    report = run.ok(markers(angles, offsets=(OFFSET, OFFSET, OFFSET + 0.2)))
    assert report['measurement_state'] == 'REVIEW_NEEDED'
    assert 'NONCONSTANT_OFFSET_OR_BAD_MATCH' in report['issues']


def test_marker_rejections(angles, run):
    request = markers(angles)
    request['markers'][1]['follower_time'] = 0.5
    run.fails(request, 'MARKERS_NOT_STRICTLY_CHRONOLOGICAL')
    request = markers(angles)
    request['markers'] = request['markers'][:2]
    run.fails(request, 'THREE_MARKERS_REQUIRED')


def test_declared_clock_imports_without_measuring(angles, run):
    report = run.ok(declared_clock(angles))
    assert report['measurement_state'] == 'DECLARED'
    assert report['candidate_offset_seconds'] == OFFSET
    assert report['measurements'] == []


def test_declared_clock_rejections(angles, run):
    run.fails(declared_clock(angles, coverage=(5, 4)), 'CLOCK_COVERAGE_INVALID')
    run.fails(declared_clock(angles, coverage=(OFFSET, 12.5)), 'SOURCE_RANGE_INVALID')


# multicam-plan-compile


def evidence_file(run, angles, request):
    receipt = run(request)
    assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
    path = run.folder / ('run-%03d' % run.count) / 'sync-measurement.json'
    return sm.ref(path)


def compile_request(angles, evidence, *, offset=OFFSET, segments=None, **policy):
    from editing_runtime import fingerprint

    master = {
        'schema': 'multicam-master/1',
        'reference_id': 'ref',
        'sources': {'ref': angles['reference'], 'cam2': angles['follower']},
        'placements': {
            'ref': {'offset_seconds': 0, 'evidence': None},
            'cam2': {'offset_seconds': offset, 'evidence': evidence},
        },
    }
    segments = segments or [
        {
            'id': 's1',
            'start': 2,
            'end': 6,
            'shots': [
                {'id': 'a', 'angle_id': 'ref', 'start': 2, 'end': 4},
                {'id': 'b', 'angle_id': 'cam2', 'start': 4, 'end': 6},
            ],
            'program_audio': [{'source_id': 'ref', 'gain_db': 0}],
        }
    ]
    request = {
        'operation': 'multicam-plan-compile',
        'master': master,
        'expected_revision': fingerprint(master),
        'output': {'fps': '25', 'width': 64, 'height': 36, 'fit': 'contain'},
        'segments': segments,
        'allow_reorder': False,
        'allow_session_reuse': False,
    }
    request.update(policy)
    return request


def test_compile_maps_shots_onto_source_ranges(angles, run):
    evidence = evidence_file(run, angles, markers(angles))
    report = run.ok(compile_request(angles, evidence))
    picture = {m['clip_id']: m for m in report['picture_mapping']}
    assert picture['a']['source_range'] == [2, 4]
    assert picture['b']['source_range'] == [4 - OFFSET, 6 - OFFSET]
    assert report['duration'] == pytest.approx(4)
    assert report['camera_embedded_audio'].startswith('muted explicitly')
    assert report['physical_sync_review'] == 'NOT_RUN'
    document = (run.folder / ('run-%03d' % run.count) / 'work-document.json').read_text(encoding='utf-8')
    assert '"mute": true' in document


def test_compile_rejects_stale_or_mismatched_evidence(angles, run):
    evidence = evidence_file(run, angles, markers(angles))
    stale = compile_request(angles, evidence)
    stale['expected_revision'] = '0' * 64
    run.fails(stale, 'SYNC_MASTER_REVISION_CONFLICT')
    run.fails(compile_request(angles, evidence, offset=1.4), 'SYNC_OFFSET_EVIDENCE_MISMATCH')
    review = evidence_file(run, angles, markers(angles, offsets=(OFFSET, OFFSET, OFFSET + 0.2)))
    run.fails(compile_request(angles, review), 'SYNC_MEASUREMENT_NOT_CONSISTENT')


def test_declared_clock_evidence_needs_explicit_permission(angles, run):
    evidence = evidence_file(run, angles, declared_clock(angles))
    run.fails(compile_request(angles, evidence), 'DECLARED_CLOCK_NOT_ALLOWED')
    report = run.ok(compile_request(angles, evidence, allow_declared_clock=True))
    assert report['declared_clock_sources']['cam2']['coverage_session'] == [OFFSET, 11.5]


def test_reorder_and_reuse_need_authorization(angles, run):
    evidence = evidence_file(run, angles, markers(angles))
    later = {
        'id': 'late',
        'start': 6,
        'end': 8,
        'shots': [{'id': 'c', 'angle_id': 'ref', 'start': 6, 'end': 8}],
        'program_audio': [{'source_id': 'ref', 'gain_db': 0}],
    }
    earlier = {
        'id': 'early',
        'start': 2,
        'end': 4,
        'shots': [{'id': 'd', 'angle_id': 'ref', 'start': 2, 'end': 4}],
        'program_audio': [{'source_id': 'ref', 'gain_db': 0}],
    }
    run.fails(compile_request(angles, evidence, segments=[later, earlier]), 'SESSION_REORDER_NOT_AUTHORIZED')
    overlap = copy.deepcopy(earlier)
    overlap.update(id='again', shots=[{'id': 'e', 'angle_id': 'ref', 'start': 2, 'end': 4}])
    run.fails(
        compile_request(angles, evidence, segments=[earlier, overlap], allow_reorder=True),
        'SESSION_REUSE_NOT_AUTHORIZED',
    )
    report = run.ok(compile_request(angles, evidence, segments=[later, earlier], allow_reorder=True))
    assert [m['segment_id'] for m in report['picture_mapping']] == ['late', 'early']


def test_picture_must_cover_the_segment(angles, run):
    evidence = evidence_file(run, angles, markers(angles))
    gap = [
        {
            'id': 's1',
            'start': 2,
            'end': 6,
            'shots': [{'id': 'a', 'angle_id': 'ref', 'start': 2, 'end': 5}],
            'program_audio': [{'source_id': 'ref', 'gain_db': 0}],
        }
    ]
    run.fails(compile_request(angles, evidence, segments=gap), 'PICTURE_DOES_NOT_COVER_SEGMENT')
