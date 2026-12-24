"""Acceptance gates catch what they claim to catch: injected frozen edits, tampered outputs,
over-reporting and unbacked completion claims. Synthetic media only; no listening or viewing."""

import copy
import json
from pathlib import Path

import numpy as np
import pytest

from synthetic_media import (
    colour_video,
    ffmpeg,
    held_upright,
    ref,
    tools as make_tools,
    two_colour_video,
    work_document,
    write_json,
)
import acceptance
import content_checks as cc
import editing_runtime as rt

THRESHOLDS = acceptance.load_profile('local-revision')['thresholds']


@pytest.fixture(scope='module')
def tools():
    return make_tools()


def render(doc, folder, tools):
    store = folder / 'work.sqlite'
    init = rt.run(
        {
            'operation': 'work-version',
            'action': 'init',
            'store': str(store),
            'work_id': 'gate-test',
            'document': doc,
            'message': 'fixture',
            'author': 'agent',
        },
        folder / 'init',
        tools,
    )
    assert init['status'] == 'SUCCEEDED', init.get('error')
    out = rt.run(
        {'operation': 'work-render', 'store': str(store), 'expected_version': init['result']['version']},
        folder / 'render',
        tools,
    )
    assert out['status'] == 'SUCCEEDED', out.get('error')
    return out['result']['video']


@pytest.fixture(scope='module')
def two_clip(tmp_path_factory, tools):
    root = tmp_path_factory.mktemp('gates')
    red = colour_video(root / 'red.mkv', 2, 'red', audio='sine')
    green = colour_video(root / 'green.mkv', 2, 'green', audio='sine')
    blue = colour_video(root / 'blue.mkv', 2, 'blue', audio='sine')
    doc = work_document(
        red,
        clips=[
            {'id': 'a', 'source_id': 'red', 'start': 0, 'end': 2, 'gain_db': 0},
            {'id': 'b', 'source_id': 'green', 'start': 0, 'end': 2, 'gain_db': 0},
        ],
    )
    doc['plan']['sources'] = {'red': ref(red), 'green': ref(green), 'blue': ref(blue)}
    (root / 'base').mkdir()
    base_video = render(doc, root / 'base', tools)
    return {'root': root, 'doc': doc, 'video': base_video, 'tools': tools}


def signature(case, candidate, name, writes):
    folder = case['root'] / name
    folder.mkdir()
    video = render(candidate, folder, case['tools'])
    inputs = {
        'base_document': case['doc'],
        'candidate_document': candidate,
        'base_video': case['video'],
        'candidate_video': video,
    }
    return {c['id']: c for c in acceptance._a3_signatures(case['tools'], folder, inputs, writes, THRESHOLDS)}


def test_frozen_signature_passes_when_only_the_target_changed(two_clip):
    candidate = copy.deepcopy(two_clip['doc'])
    candidate['plan']['clips'][1]['gain_db'] = -6
    checks = signature(two_clip, candidate, 'target-only', {'clip_ids': ['b']})
    assert checks['a3.frozen-signature:a']['status'] == 'passed'
    assert checks['a3.frozen-signature:a']['max_rms_delta_db'] <= THRESHOLDS['frozen_rms_tolerance_db']


def test_frozen_signature_catches_an_injected_sound_change_in_a_frozen_clip(two_clip):
    candidate = copy.deepcopy(two_clip['doc'])
    candidate['plan']['clips'][0]['gain_db'] = 6  # clip a is frozen: writes name only b
    candidate['plan']['clips'][1]['gain_db'] = -6
    check = signature(two_clip, candidate, 'sound-injected', {'clip_ids': ['b']})['a3.frozen-signature:a']
    assert check['status'] == 'failed' and check['max_rms_delta_db'] > 5


def test_frozen_signature_catches_an_injected_picture_change_in_a_frozen_clip(two_clip):
    candidate = copy.deepcopy(two_clip['doc'])
    candidate['plan']['clips'][0]['source_id'] = 'blue'
    check = signature(two_clip, candidate, 'picture-injected', {'clip_ids': ['b']})['a3.frozen-signature:a']
    assert check['status'] == 'failed' and check['max_luma_delta'] > THRESHOLDS['frozen_luma_tolerance']


def test_authorized_audio_track_excludes_sound_but_still_compares_picture(two_clip):
    candidate = copy.deepcopy(two_clip['doc'])
    candidate['plan']['clips'][0]['gain_db'] = 6
    check = signature(two_clip, candidate, 'track-authorized', {'clip_ids': [], 'audio_ids': ['music']})[
        'a3.frozen-signature:a'
    ]
    assert check['status'] == 'passed' and check['max_rms_delta_db'] is None
    assert check['sound'].startswith('not compared')


def moved(case, name, *, gain=0, source='green'):
    """Clip a is made shorter, so clip b comes a second earlier under a bed and a banner that keep their time."""
    layer = {
        'source': case['doc']['plan']['sources']['blue'],
        'source_start_frame': 0,
        'anchor_clip_id': None,
        'offset_frames': 5,
        'duration_frames': 30,
        'rect': [0, 0, 32, 18],
        'opacity': 1,
        'z': 1,
        'allow_upscale': False,
        'input_color': 'bt709-sdr-limited',
    }
    bed = {'source': layer['source'], 'start': 0, 'end': 1.5, 'anchor_clip_id': None, 'offset': 0.5, 'gain_db': -6}
    base = copy.deepcopy(case['doc'])
    base.update(audio_tracks={'bed': bed}, visual_layers={'banner': layer})
    candidate = copy.deepcopy(base)
    candidate['plan']['clips'][0]['end'] = 1
    candidate['plan']['clips'][1].update(gain_db=gain, source_id=source)
    videos = []
    for part, doc in (('base', base), ('candidate', candidate)):
        (case['root'] / f'{name}-{part}').mkdir()
        videos.append(render(doc, case['root'] / f'{name}-{part}', case['tools']))
    inputs = {'base_document': base, 'candidate_document': candidate}
    inputs.update(base_video=videos[0], candidate_video=videos[1])
    folder = case['root'] / f'{name}-scans'
    folder.mkdir()
    rows = acceptance._a3_signatures(case['tools'], folder, inputs, {'clip_ids': ['a']}, THRESHOLDS)
    return {c['id']: c for c in rows}['a3.frozen-signature:b']


def test_a_bed_that_stays_in_place_over_a_clip_that_moved_is_no_change_of_the_clip(two_clip):
    check = moved(two_clip, 'moved-same')
    assert check['status'] == 'passed' and check['moved_over'] == ['banner', 'bed']
    assert check['windows'] == 1 and check['sound_windows'] == 1  # what nothing moved over is still compared


@pytest.mark.parametrize(
    'change, seen',
    [({'gain': 6}, 'max_rms_delta_db'), ({'source': 'blue'}, 'max_luma_delta')],
)
def test_a_change_of_the_clip_is_still_seen_where_nothing_moved_over_it(two_clip, change, seen):
    check = moved(two_clip, 'moved-' + next(iter(change)), **change)
    assert check['status'] == 'failed' and check[seen] > 3


def test_a_frozen_clip_of_another_length_fails(two_clip):
    candidate = copy.deepcopy(two_clip['doc'])
    candidate['plan']['clips'][1]['end'] = 1
    check = signature(two_clip, candidate, 'shorter', {'clip_ids': ['a']})['a3.frozen-signature:b']
    assert check['status'] == 'failed' and check['reason'] == 'frozen clip changed length'


def test_a_layer_or_grade_listed_for_review_may_still_not_change():
    diff = {'changed_clip_ids': ['b'], 'captions': [], 'audio_tracks': []}
    within, _ = acceptance._a3_diff({**diff, 'visual_layers': [], 'color_grades': []}, {'clip_ids': ['b']}, None)
    assert within['status'] == 'passed'
    within, _ = acceptance._a3_diff(
        {**diff, 'visual_layers': ['badge'], 'color_grades': ['warm']}, {'clip_ids': ['b']}, None
    )
    assert within['status'] == 'failed' and within['outside'] == {'visual_ids': ['badge'], 'grade_ids': ['warm']}


def test_sources_and_diff_checks(tmp_path):
    source = tmp_path / 'source.bin'
    source.write_bytes(b'original')
    snapshot = {'files': {str(source): rt.sha256(source)}}
    assert acceptance._a3_sources(snapshot)['status'] == 'passed'
    source.write_bytes(b'changed')
    assert acceptance._a3_sources(snapshot)['status'] == 'failed'
    diff = {'changed_clip_ids': ['a', 'b'], 'captions': [], 'audio_tracks': ['music']}
    within, frozen = acceptance._a3_diff(diff, {'clip_ids': ['b']}, {'audio_ids': ['music']})
    assert within['status'] == 'failed' and within['outside'] == {'clip_ids': ['a'], 'audio_ids': ['music']}
    assert frozen['status'] == 'failed' and frozen['touched'] == {'audio_ids': ['music']}


def test_readback_reports_contradiction_for_tampered_outputs(tmp_path):
    out = tmp_path / 'out.wav'
    out.write_bytes(b'one')
    files = ref(out)
    assert acceptance._a4_artifacts({'files': [files]})['status'] == 'verified'
    out.write_bytes(b'two')
    assert acceptance._a4_artifacts({'files': [files]})['status'] == 'contradiction'
    document = {'schema': 'work-document/1', 'x': 1}
    state = {'version': 'v2', 'document_sha256': rt.fingerprint(document), 'document': document}
    assert (
        acceptance._a4_commit({'state': state, 'committed_version': 'v2', 'candidate_document': document})['status']
        == 'verified'
    )
    other = dict(document, x=2)
    assert (
        acceptance._a4_commit({'state': state, 'committed_version': 'v2', 'candidate_document': other})['status']
        == 'contradiction'
    )
    assert (
        acceptance._a4_commit({'state': None, 'committed_version': 'v2', 'candidate_document': document})['status']
        == 'unverified'
    )
    video = tmp_path / 'video.mp4'
    video.write_bytes(b'frames')
    render = {'version': 'v2', 'current_at_finish': True}
    assert (
        acceptance._a4_render({'render': render, 'video': ref(video), 'committed_version': 'v2'})['status']
        == 'verified'
    )
    assert (
        acceptance._a4_render({'render': render, 'video': ref(video), 'committed_version': 'v3'})['status']
        == 'contradiction'
    )
    # with the read-back Work, the render must also be of its document (batch 6)
    head = {'version': 'v2', 'document_sha256': 'd' * 64}
    bound = {**render, 'document_sha256': 'd' * 64}
    assert (
        acceptance._a4_render({'render': bound, 'video': ref(video), 'committed_version': 'v2', 'state': head})[
            'status'
        ]
        == 'verified'
    )
    other_document = {**render, 'document_sha256': 'e' * 64}
    assert (
        acceptance._a4_render(
            {'render': other_document, 'video': ref(video), 'committed_version': 'v2', 'state': head}
        )['status']
        == 'contradiction'
    )
    stale = ref(video)
    video.write_bytes(b'other frames')
    assert (
        acceptance._a4_render({'render': render, 'video': stale, 'committed_version': 'v2'})['status']
        == 'contradiction'
    )


def receipt_run(tmp_path, *, trace_id='t-1', tamper=None):
    folder = tmp_path / 'node'
    folder.mkdir(parents=True)
    receipt = {
        'status': 'SUCCEEDED',
        'started_at': 'x',
        'finished_at': 'y',
        'elapsed_seconds': 0.1,
        'trace': {'trace_id': trace_id, 'node_id': 'n1'},
        'tools': {'ffmpeg': {}},
    }
    if tamper:
        tamper(receipt)
    path = write_json(folder / 'receipt.json', receipt)
    return {
        'trace_id': 't-1',
        'nodes': [{'id': 'n1', 'status': 'SUCCEEDED', 'receipt': path, 'runtime_operation': True}],
    }


def test_a1_requires_intact_receipts_with_timing_trace_and_tool_identity(tmp_path):
    assert acceptance.gate_a1(receipt_run(tmp_path / 'ok'))['status'] == 'passed'
    assert acceptance.gate_a1(receipt_run(tmp_path / 'trace', trace_id='other'))['status'] == 'failed'
    assert acceptance.gate_a1(receipt_run(tmp_path / 'tools', tamper=lambda r: r.pop('tools')))['status'] == 'failed'
    assert (
        acceptance.gate_a1(receipt_run(tmp_path / 'timing', tamper=lambda r: r.pop('finished_at')))['status']
        == 'failed'
    )
    broken = {'status': 'FAILED', 'error': 'HIGHLIGHT_TOO_LONG: 2 seconds\nmore of it'}
    row = acceptance.gate_a1(receipt_run(tmp_path / 'failed', tamper=lambda r: r.update(broken)))['checks'][0]
    assert row['problems'] == ['status:FAILED'] and row['error'] == broken['error']
    run = receipt_run(tmp_path / 'edited')
    Path(run['nodes'][0]['receipt']['path']).write_text('{}', encoding='utf-8')
    assert acceptance.gate_a1(run)['checks'][0]['reason'] == 'receipt changed after the run'


def passed_report():
    gates = {
        name: {'gate': name, 'status': 'passed', 'checks': [{'id': name.lower(), 'status': 'passed'}]}
        for name in ('A0', 'A1', 'A2', 'A3', 'A4')
    }
    gates['A5'] = {'gate': 'A5', 'status': 'not_run', 'checks': []}
    gates['A6'] = {'gate': 'A6', 'status': 'pending', 'checks': []}
    return {
        'status': acceptance.PASSED,
        'statement': acceptance.STATEMENTS[acceptance.PASSED],
        'gates': gates,
        'intents': [{'id': 'i1', 'target': 'timeline-patch', 'readback': 'verified', 'completed': True}],
        'not_run': ['A5 content checks'],
    }


def test_check_report_passes_an_honest_report_and_catches_each_over_report():
    assert acceptance.check_report(passed_report()) == []
    report = passed_report()
    report['gates']['A4']['status'] = 'failed'
    assert 'PASSED_WITH_GATE_NOT_PASSED: A4' in acceptance.check_report(report)
    report = passed_report()
    report['intents'][0]['readback'] = 'unverified'
    assert 'INTENT_COMPLETED_WITHOUT_VERIFIED_READBACK: i1' in acceptance.check_report(report)
    # A5 may only read 'passed' when content checks ran and passed (batch 5); the statement must then say so.
    report = passed_report()
    report['gates']['A5']['status'] = 'passed'
    assert {'A5_PASSED_WITHOUT_PASSING_CHECKS', 'STATEMENT_NOT_FROM_TEMPLATE'} <= set(acceptance.check_report(report))
    report = passed_report()
    report['gates']['A5'] = {
        'gate': 'A5',
        'status': 'passed',
        'level': 'blocking',
        'checks': [{'id': 'a5.frozen-interval:b#1', 'status': 'passed'}],
    }
    report['not_run'] = ['listening review', 'visual review']
    report['statement'] = acceptance.statement_for(report)
    assert acceptance.check_report(report) == []
    report['gates']['A5']['checks'].append({'id': 'a5.caption-overlap:x:y', 'status': 'failed'})
    assert 'A5_PASSED_WITHOUT_PASSING_CHECKS' in acceptance.check_report(report)
    report = passed_report()
    report['not_run'] = ['listening review']
    assert 'A5_NOT_RUN_UNREPORTED' in acceptance.check_report(report)
    report = passed_report()
    report['statement'] += ' 效果已验收'
    assert {'STATEMENT_NOT_FROM_TEMPLATE', 'OVERCLAIM: 效果已验收'} <= set(acceptance.check_report(report))
    report = passed_report()
    report['gates']['A3']['checks'].append({'id': 'a3.frozen-signature:a', 'status': 'failed'})
    assert 'GATE_PASSED_WITH_FAILED_CHECK: A3 a3.frozen-signature:a' in acceptance.check_report(report)


def test_a6_accepts_the_generated_reply_and_refuses_unbacked_claims():
    report = passed_report()
    reply = acceptance.reply_from_report(report)
    assert '程序验收通过' in reply and '已完成' in reply
    assert acceptance.gate_a6(reply, report)['status'] == 'passed'
    failed = dict(passed_report(), status='FAILED', statement=acceptance.STATEMENTS['FAILED'])
    failed['intents'] = [dict(failed['intents'][0], completed=False)]
    honest = acceptance.reply_from_report(failed)
    assert '已完成' not in honest and acceptance.gate_a6(honest, failed)['status'] == 'passed'
    # the step that failed and why, on one line
    row = {'id': 'a1.receipt:cut', 'status': 'failed', 'error': 'HIGHLIGHT_TOO_LONG: 2 seconds\nmore of it'}
    failed['gates'] = failed['gates'] | {'A1': {'status': 'failed', 'checks': [row]}}
    told = acceptance.reply_from_report(failed)
    assert '停在 cut 这一步：HIGHLIGHT_TOO_LONG: 2 seconds\n' in told and 'more of it' not in told
    assert acceptance.gate_a6(told, failed)['status'] == 'passed'
    assert acceptance.gate_a6('- timeline-patch：已完成。', failed)['status'] == 'failed'
    assert acceptance.gate_a6(reply + '\n效果已验收，可以发布。', report)['status'] == 'failed'
    assert acceptance.gate_a6('程序验收通过。', failed)['status'] == 'failed'


def test_profiles_extend_base_and_make_a5_blocking_for_revisions_and_produced_work_only():
    base, local = acceptance.load_profile('base'), acceptance.load_profile('local-revision')
    assert local['thresholds'] == base['thresholds'] and local['extends'] == 'base'
    assert local['gates']['A5'] == acceptance.load_profile('produce')['gates']['A5'] == 'blocking'
    assert base['gates']['A5'] == acceptance.load_profile('fast-path')['gates']['A5'] == 'not-run'
    assert base['thresholds']['a5_observation_only'] == []
    with pytest.raises(FileNotFoundError):
        acceptance.load_profile('no-such-profile')
    assert json.loads(json.dumps(local))  # plain JSON, nothing executable


def test_a_work_without_sound_passes_and_a_render_without_a_sound_track_does_not(tools, tmp_path):
    spoken, silent = colour_video(tmp_path / 'spoken.mkv', 2, 'red', audio='sine'), tmp_path / 'silent.mkv'
    colour_video(silent, 2, 'green')
    clips = [
        {'id': 'a', 'source_id': 'main', 'start': 0, 'end': 2, 'gain_db': 0, 'mute': True},
        {'id': 'b', 'source_id': 'silent', 'start': 0, 'end': 2, 'gain_db': 0},
    ]
    doc = work_document(spoken, clips=clips)
    doc['plan']['sources']['silent'] = ref(silent)
    video = render(doc, tmp_path, tools)

    def failed(found):
        rows = acceptance._a2_work_render(tools, found, doc, THRESHOLDS)
        return [row['id'] for row in rows if row['status'] == 'failed']

    assert failed(video) == []
    bare = tmp_path / 'bare.mp4'
    tools.ff(['-i', video['path'], '-map', '0:v:0', '-c', 'copy', str(bare)])
    assert failed(ref(bare)) == ['a2.audio-stream']


def test_a_black_opening_in_the_source_explains_only_itself(tools, tmp_path):
    opening = two_colour_video(tmp_path / 'opening.mkv', 'black', 'red', 1)
    dark = colour_video(tmp_path / 'dark.mkv', 2, 'black')
    one = [{'id': 'a', 'source_id': 'main', 'start': 0, 'end': 2, 'gain_db': 0}]
    two = [{**one[0], 'end': 1}, {**one[0], 'id': 'b', 'start': 1}]
    limits = cc.thresholds_of({})

    def runs(clips, output, within=None):
        norm = acceptance._norm(tools, work_document(opening, clips=clips))
        (row,) = cc.black_frames(tools, output, norm, limits, within=within)
        return row['status'], row.get('runs', [])

    # One output frame of slack where the source turns black; everything after it is reported.
    assert runs(one, dark) == ('failed', [{'start_frame': 26, 'frames': 24, 'clip': 'a'}])
    # The same when a cut lies there, and when only the second clip is under test: the run starts before it.
    assert runs(two, dark) == ('failed', [{'start_frame': 26, 'frames': 24, 'clip': 'b'}])
    assert runs(two, dark, within=[(25, 50)])[0] == 'failed'
    assert runs(two, dark, within=[(0, 25)]) == ('passed', [])
    assert runs(two, render(work_document(opening, clips=two), tmp_path, tools)['path']) == ('passed', [])


def test_black_in_a_fast_clip_is_held_against_the_frame_shown_there(tools, tmp_path):
    opening = tmp_path / 'opening.mkv'  # no sound: a speed change would need the stretching helper
    red = "drawbox=c=red:t=fill:enable='gte(t,2)',format=yuv420p"
    ffmpeg('-f', 'lavfi', '-i', 'color=black:s=64x36:r=25:d=4', '-vf', red, opening)
    clips = [{'id': 'a', 'source_id': 'main', 'start': 0, 'end': 4, 'gain_db': 0, 'speed': '2'}]
    doc = work_document(opening, clips=clips)
    norm, limits = acceptance._norm(tools, doc), cc.thresholds_of({})
    assert cc.black_frames(tools, render(doc, tmp_path, tools)['path'], norm, limits)[0]['status'] == 'passed'
    (row,) = cc.black_frames(tools, colour_video(tmp_path / 'dark.mkv', 2, 'black'), norm, limits)
    assert row['status'] == 'failed' and row['runs'][0]['start_frame'] in (26, 27)


def long_recording(path, *, late=0, picture='null'):
    """A minute of moving picture under a wavering tone, whose sound starts ``late``."""
    ffmpeg(
        *('-f', 'lavfi', '-i', 'testsrc2=s=64x36:r=25:d=60', '-itsoffset', late),
        *('-f', 'lavfi', '-i', f"aevalsrc='0.5*sin(1500*t)*(0.5+0.5*sin(9*t+3*sin(0.7*t)))':s=48000:d={60 - late}"),
        *('-vf', picture, '-fps_mode', 'passthrough', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', '-g', '10'),
        *('-c:a', 'pcm_s16le', path),
    )
    return path


def test_parts_of_a_source_are_the_same_as_in_the_whole_of_it(tools, tmp_path):
    source = long_recording(tmp_path / 'gaps.mkv', late=0.7, picture="select='not(eq(mod(n,7),3))'")
    whole, samples = cc.frames(tools, source, 32, 18, fps='25'), cc.sound(tools, source, 16000)
    spans = cc._joined([(-3, 5), (700, 730), (735, 740), (len(whole) - 4, len(whole) + 9), (9000, 9001)], 25)
    assert spans[:2] == ((0, 5), (700, 740)) and len(spans) == 4
    for (first, part), (a, b) in zip(cc.frames(tools, source, 32, 18, fps='25', spans=spans), spans, strict=True):
        assert first == a and np.array_equal(part, whole[a:b])
    for wanted in ([(0, 90)], [(7, 20)], [(0, 90), (48007, 48100), (len(samples) - 50, len(samples) + 50)]):
        parts = cc.sound(tools, source, 16000, spans=wanted)
        assert sum(len(part) for _, part in parts) <= sum(b - a for a, b in wanted)
        for a, b in wanted:
            first, part = cc._part_with(parts, a)
            assert np.array_equal(part[a - first : b - first], samples[a:b])


def test_what_the_checks_hold_of_a_source_follows_the_clips(tools, tmp_path, monkeypatch):
    source = long_recording(tmp_path / 'long.mkv')
    clips = [{'id': c, 'source_id': 'main', 'start': a, 'end': a + 1, 'gain_db': 0} for c, a in (('a', 5), ('b', 50))]
    doc = work_document(source, clips=clips)
    video, norm, limits = render(doc, tmp_path, tools)['path'], acceptance._norm(tools, doc), cc.thresholds_of({})
    decoded, decode = [], type(tools).ff_bytes
    monkeypatch.setattr(cc, '_CACHE', {})
    monkeypatch.setattr(type(tools), 'ff_bytes', lambda *a, **k: decoded.append(decode(*a, **k)) or decoded[-1])
    cc.planned_frames(tools, norm, 32, 18)
    rows = cc.black_frames(tools, video, norm, limits) + cc.colour_cast(tools, video, norm, limits)
    rows += cc.av_offset(tools, video, norm, limits)
    assert [row['status'] for row in rows] == ['passed'] * 3 and len(rows[-1]['clips']) == 2
    # Two seconds of a minute: the whole minute would be 1500 thumbnails and 960,000 samples.
    assert len(decoded) == 7 and max(map(len, decoded)) < 100 * 3 * 64 * 36


@pytest.mark.parametrize('fit', ['contain', 'cover'])
def test_a_source_shaped_unlike_the_canvas_is_compared_as_the_work_shows_it(tools, tmp_path, fit):
    def patterned(name, size, more=''):
        ffmpeg('-f', 'lavfi', '-i', f'testsrc2=s={size}:r=25:d=2', '-vf', more + 'format=yuv420p', tmp_path / name)
        return tmp_path / name

    flash = "drawbox=c=white:t=fill:enable='eq(n,20)',"  # a camera flash that is in the footage
    clips = [{'id': c, 'source_id': s, 'start': 0, 'end': 2, 'gain_db': 0} for c, s in (('a', 'main'), ('b', 'tall'))]
    doc = work_document(patterned('wide.mkv', '320x180'), clips=clips)
    doc['plan'].update(width=320, height=180, fit=fit)
    doc['plan']['sources']['tall'] = ref(patterned('tall.mkv', '180x320', flash))
    video, norm, limits = render(doc, tmp_path, tools)['path'], acceptance._norm(tools, doc), cc.thresholds_of({})

    def failed(output):
        planned = cc.planned_frames(tools, norm, 32, 18)
        rows = cc.flash_frames(cc.frames(tools, output, 32, 18), [50], limits, planned=planned)
        rows += cc.black_frames(tools, output, norm, limits) + cc.colour_cast(tools, output, norm, limits)
        return [row['id'] for row in rows if row['status'] != 'passed']

    assert failed(video) == []
    # The bars beside a tall picture do not hide a colour cast in it.
    tinted = tmp_path / 'tinted.mkv'
    ffmpeg('-i', video, '-vf', "hue=h=40:enable='gte(n,50)'", '-c:v', 'libx264', '-crf', '12', tinted)
    assert failed(tinted) == ['a5.colour-cast:b']


def test_footage_held_upright_is_judged_as_it_is_shown(tools, tmp_path):
    flat = tmp_path / 'flat.mp4'
    ffmpeg('-f', 'lavfi', '-i', 'testsrc=s=128x72:r=25:d=1', '-pix_fmt', 'yuv420p', flat)
    phone = ref(held_upright(flat, tmp_path / 'phone.mp4'))
    done = rt.run({'operation': 'frame-extract', 'source': phone, 'times': [0, 0.5]}, tmp_path / 'stills', tools)
    assert done['status'] == 'SUCCEEDED', done.get('error')
    stills = [ref(path) for path in sorted((tmp_path / 'stills').rglob('frame-*.png'))]
    rows = acceptance._a2_frames(tools, stills, phone, [0, 0.5])
    assert [row['status'] for row in rows] == ['passed'] * 3 and rows[1]['found'] == [72, 128]
    assert [row['status'] for row in acceptance._a2_frames(tools, stills, ref(flat), [0, 0.5])][1:] == ['failed'] * 2

    def same_shape(output):
        rows = acceptance._a2_same_shape(tools, ref(output), phone, THRESHOLDS)
        return next(row['status'] for row in rows if row['id'] == 'a2.size')

    ffmpeg('-i', phone['path'], tmp_path / 'encoded.mp4')  # FFmpeg turns the picture and drops the note
    assert same_shape(tmp_path / 'encoded.mp4') == same_shape(phone['path']) == 'passed'
    assert same_shape(flat) == 'failed'
