"""media-signal-scan, evidence-plan-compile and event-plan-compile on synthetic colour clips.

The picture cuts from black to white at 1 s and the audio is a tone then
silence, so the expected luma jump and loudness drop are known in advance.
Units, occurrences and events are caller declarations; nothing here detects
an event or judges its meaning.
"""

import copy

import pytest

import synthetic_media as sm
import highlight_ops
from editing_runtime import fingerprint


@pytest.fixture(scope='module')
def media(tmp_path_factory):
    folder = tmp_path_factory.mktemp('signals')
    cut = sm.two_colour_video(folder / 'cut.mkv', 'black', 'white', 1)
    mute = sm.colour_video(folder / 'mute.mkv', 2, colour='gray')
    note = sm.write_json(folder / 'declared-evidence.json', {'note': 'caller-declared synthetic evidence'})
    return {'folder': folder, 'cut': cut, 'mute': mute, 'note': note, 'font': sm.stand_in_font(folder)}


@pytest.fixture
def run(tmp_path):
    return sm.Runner(tmp_path, sm.tools())


def scan(path, video=True, audio=True, max_rows=500):
    return {
        'operation': 'media-signal-scan',
        'source': sm.ref(path),
        'start': 0,
        'end': 2,
        'max_rows': max_rows,
        'video': {'width': 16, 'height': 16, 'delta_threshold': 20} if video else None,
        'audio': {'sample_rate': 16000, 'window_samples': 1600, 'rms_threshold_db': -30} if audio else None,
    }


def test_signal_scan_finds_the_cut_and_the_loudness_drop(media, run):
    report = run.ok(scan(media['cut']))
    video = report['video']
    assert video['frame_count'] == 50
    assert video['frames'][0]['mean_absolute_luma_delta'] is None
    assert video['threshold_crossings'] == [pytest.approx(1.0, abs=0.001)]
    assert video['frames'][10]['mean_luma'] < 20 < 200 < video['frames'][40]['mean_luma']
    audio = report['audio']
    assert audio['status'] == 'MEASURED' and len(audio['windows']) == 20
    loud = audio['threshold_crossings']
    assert loud and max(loud) < 1.0 and min(loud) == pytest.approx(0.0, abs=0.001)
    assert report['editorial_selection'] == 'NOT_RUN' and report['event_recall'] == 'NOT_MEASURED'


def test_signal_scan_waits_longer_for_a_longer_recording(tmp_path):
    waited = []

    class Tools:
        def probe(self, path):
            return {'duration': 7200.0, 'streams': [{'codec_type': 'video'}, {'codec_type': 'audio'}]}

        def ff(self, args, cwd=None, timeout=300):
            waited.append(timeout)
            (cwd / 'video-metadata.txt').write_text(
                'frame:0 pts:0 pts_time:0\nlavfi.signalstats.YAVG=16\nlavfi.signalstats.YDIF=0\nlavfi.other=1\n'
            )
            (cwd / 'audio-metadata.txt').write_text(
                'frame:0 pts:0 pts_time:0\nlavfi.astats.Overall.RMS_level=-inf\n'
                'lavfi.astats.Overall.Peak_level=-inf\nlavfi.astats.Overall.Number_of_samples=1600\n'
            )

    recording = tmp_path / 'match.mkv'
    recording.write_bytes(b'stands in for two hours')
    request = scan(recording)
    for end, seconds in ((60, 300), (7200, 14400)):
        folder = tmp_path / str(end)
        folder.mkdir()
        report = highlight_ops.signal_scan({**request, 'end': end}, folder, Tools())
        assert waited == [seconds, seconds]
        assert report['video']['frame_count'] == 1 and report['audio']['windows'][0]['rms_dbfs'] is None
        waited.clear()


def test_signal_scan_reports_missing_audio_without_failing(media, run):
    report = run.ok(scan(media['mute'], video=False))
    assert report['audio'] == {'status': 'NO_AUDIO', 'windows': [], 'threshold_crossings': []}
    assert report['video'] is None


@pytest.mark.parametrize(
    'change, code',
    [
        ({'video': None, 'audio': None}, 'MEASUREMENT_REQUIRED'),
        ({'max_rows': 10}, 'MEASUREMENT_ROW_LIMIT'),
        ({'max_rows': 0}, 'POSITIVE_ROW_LIMIT_REQUIRED'),
        ({'video': {'width': 15, 'height': 16, 'delta_threshold': 20}}, 'MEASUREMENT_DIMENSIONS_INVALID'),
        ({'audio': {'sample_rate': 4000, 'window_samples': 1600, 'rms_threshold_db': -30}}, 'SAMPLE_RATE_INVALID'),
        ({'end': 3}, 'SOURCE_RANGE_INVALID'),
    ],
)
def test_signal_scan_rejections(media, run, change, code):
    request = scan(media['cut'])
    request.update(change)
    run.fails(request, code)


def test_signal_scan_needs_a_video_stream_for_video_measurement(media, run, tmp_path):
    tone = sm.wav(tmp_path / 'tone.wav', 2)
    request = scan(tone, audio=False)
    run.fails(request, 'VIDEO_STREAM_REQUIRED')


# evidence-plan-compile and event-plan-compile

PHASES = [('setup', 0, 0.6), ('action', 0.6, 1.2), ('outcome', 1.2, 1.8)]


def unit(media, uid, start, end, requires=()):
    return {
        'id': uid,
        'label': uid.title(),
        'kind': 'phase',
        'speaker': 'none',
        'modality': 'video',
        'source': sm.ref(media['cut']),
        'start': start,
        'end': end,
        'evidence': media['note'],
        'requires': [{'unit_id': r, 'relation': 'prerequisite'} for r in requires],
    }


def occurrence(oid, uid, clip='one', dependencies=None):
    return {
        'id': oid,
        'unit_id': uid,
        'carriers': [{'type': 'clip-video', 'id': clip}],
        'dependencies': dependencies or {},
    }


def evidence_request(media, document=None, *, chapters=(), replay=False):
    document = document or sm.work_document(media['cut'])
    units = [
        unit(media, 'setup', 0, 0.6),
        unit(media, 'action', 0.6, 1.2, requires=['setup']),
        unit(media, 'outcome', 1.2, 1.8),
    ]
    occurrences = [
        occurrence('setup-1', 'setup'),
        occurrence('action-1', 'action', dependencies={'setup': 'setup-1'}),
        occurrence('outcome-1', 'outcome'),
    ]
    if replay:
        occurrences.append(occurrence('action-2', 'action', clip='two', dependencies={'setup': 'setup-1'}))
    return {
        'operation': 'evidence-plan-compile',
        'document': document,
        'expected_document_sha256': fingerprint(document),
        'units': units,
        'occurrences': occurrences,
        'required_units': ['setup', 'action', 'outcome'],
        'chapters': list(chapters),
    }


def replay_document(media, caption='Replay 回放'):
    clips = [
        {'id': 'one', 'source_id': 'main', 'start': 0, 'end': 2, 'gain_db': 0},
        {'id': 'two', 'source_id': 'main', 'start': 0.6, 'end': 1.2, 'gain_db': 0},
    ]
    captions = {'replay-label': {'clip_id': 'two', 'start': 0, 'end': 0.6, 'text': caption}}
    return sm.work_document(media['cut'], clips=clips, captions=captions, font=media['font'], allow_source_reuse=True)


def test_evidence_compile_maps_declared_units_to_output_time(media, run):
    chapters = [{'id': 'c1', 'title': 'Whole event', 'occurrence_ids': ['setup-1', 'action-1', 'outcome-1']}]
    report = run.ok(evidence_request(media, chapters=chapters))
    spans = {o['id']: (o['output_start'], o['output_end']) for o in report['occurrences']}
    assert spans == {'setup-1': (0, 0.6), 'action-1': (0.6, 1.2), 'outcome-1': (1.2, 1.8)}
    assert report['declared_coverage'] == 'COMPLETE' and report['semantic_review'] == 'NOT_RUN'
    assert report['chapters'][0]['start'] == 0 and report['chapters'][0]['end'] == 1.8


def test_evidence_compile_rejections(media, run):
    request = evidence_request(media)
    request['expected_document_sha256'] = '0' * 64
    run.fails(request, 'WORK_DOCUMENT_REVISION_CONFLICT')
    short = sm.work_document(
        media['cut'], clips=[{'id': 'one', 'source_id': 'main', 'start': 0, 'end': 1.5, 'gain_db': 0}]
    )
    run.fails(evidence_request(media, short), 'EVIDENCE_TRUNCATED_REORDERED_OR_REPEATED')
    request = evidence_request(media)
    request['required_units'].append('missing')
    run.fails(request, 'REQUIRED_UNIT_UNKNOWN')
    request = evidence_request(media)
    request['occurrences'][1]['dependencies'] = {}
    run.fails(request, 'DEPENDENCY_BINDING_MISMATCH')
    request = evidence_request(media, chapters=[{'id': 'c1', 'title': 'Part', 'occurrence_ids': ['setup-1']}])
    run.fails(request, 'UNCHAPTERED_OCCURRENCE')


def event(
    eid, mode='complete', setup=('setup-1',), action=('action-1',), outcome=('outcome-1',), replay_of=None, captions=()
):
    return {
        'id': eid,
        'label': eid.title(),
        'mode': mode,
        'setup': list(setup),
        'action': list(action),
        'outcome': list(outcome),
        'replay_of': replay_of,
        'replay_caption_ids': list(captions),
    }


def event_request(media, events, document=None, replay=False):
    request = evidence_request(media, document, replay=replay)
    request.update(operation='event-plan-compile', events=events)
    return request


def test_complete_event_with_labelled_replay(media, run):
    events = [
        event('goal'),
        event(
            'goal-replay',
            mode='replay',
            setup=(),
            action=('action-2',),
            outcome=(),
            replay_of='goal',
            captions=('replay-label',),
        ),
    ]
    report = run.ok(event_request(media, events, replay_document(media), replay=True))
    assert report['primary_event_count'] == 1 and report['replay_count'] == 1
    replay = report['events'][1]
    assert replay['canonical_event_id'] == 'goal' and (replay['output_start'], replay['output_end']) == (2, 2.6)
    assert report['semantic_review'] == 'NOT_RUN'


def test_replay_needs_visible_replay_wording(media, run):
    events = [
        event('goal'),
        event(
            'goal-replay',
            mode='replay',
            setup=(),
            action=('action-2',),
            outcome=(),
            replay_of='goal',
            captions=('replay-label',),
        ),
    ]
    run.fails(
        event_request(media, events, replay_document(media, caption='Again'), replay=True),
        'EXPLICIT_REPLAY_TEXT_REQUIRED',
    )


def test_event_rejections(media, run):
    run.fails(event_request(media, [event('goal', mode='open', outcome=())]), 'UNASSIGNED_EVENT_OCCURRENCE')
    run.fails(event_request(media, [event('goal', setup=())]), 'COMPLETE_EVENT_NEEDS_SETUP_AND_OUTCOME')
    swapped = event('goal', setup=('outcome-1',), outcome=('setup-1',))
    run.fails(event_request(media, [swapped]), 'EVENT_PHASE_ORDER_VIOLATION')
    run.fails(event_request(media, [event('goal', replay_of='goal')]), 'PRIMARY_EVENT_CANNOT_DECLARE_REPLAY')
    events = [event('goal'), copy.deepcopy(event('goal'))]
    run.fails(event_request(media, events), 'EVENT_ID_DUPLICATE_OR_EMPTY')


def test_open_event_does_not_need_an_outcome(media, run):
    events = [
        event('start', mode='open', outcome=()),
        event('end', mode='open', setup=(), action=('outcome-1',), outcome=()),
    ]
    report = run.ok(event_request(media, events))
    assert report['open_event_count'] == 2
