"""A5 content checks: each check passes the clean case and fails the defect it exists for (no media files)."""

import copy

import numpy as np
import pytest

import synthetic_media  # noqa: F401  (puts runtime/ on the path)
import acceptance
import content_checks as cc

TH = cc.thresholds_of({'loudness_target_lufs': -16.0})


def norm_of(clips, fps=25):
    """A normalized-plan stand-in: clips of (id, source_start, source_end) laid end to end."""
    out, cursor = [], 0
    for clip_id, a, b in clips:
        frames = round((b - a) * fps)
        out.append(
            {
                'id': clip_id,
                'source_id': 'talk',
                'speed': '1',
                'frames': frames,
                'output_start_frame': cursor,
                'output_end_frame': cursor + frames,
                'output_start': cursor / fps,
                'output_end': (cursor + frames) / fps,
                'source_to_output_map': {
                    'source_start': a,
                    'source_end': a + frames / fps,
                    'output_start': cursor / fps,
                    'output_end': (cursor + frames) / fps,
                },
            }
        )
        cursor += frames
    return {'fps': str(fps), 'clips': out, 'total_frames': cursor, 'duration': cursor / fps, 'sources': {}}


TRANSCRIPT = {
    'words': [
        {'id': 'w1', 'text': '大家好', 'start': 0.5, 'end': 1.0},
        {'id': 'w2', 'text': '今天', 'start': 1.1, 'end': 1.4},
        {'id': 'w3', 'text': '嗯', 'start': 1.8, 'end': 1.95},
        {'id': 'w4', 'text': '剪辑', 'start': 2.4, 'end': 2.8},
    ]
}


def test_cut_in_word_passes_cuts_in_gaps_and_fails_a_cut_inside_a_word():
    clean = norm_of([('c1', 0.4, 1.48), ('c2', 2.32, 2.92)])
    assert cc.cut_in_word(clean, {'talk': TRANSCRIPT}, TH)[0]['status'] == 'passed'
    inside = norm_of([('c1', 0.4, 1.28), ('c2', 2.32, 2.92)])
    rows = cc.cut_in_word(inside, {'talk': TRANSCRIPT}, TH)
    assert [r['id'] for r in rows] == ['a5.cut-in-word:c1:out'] and rows[0]['word'] == 'w2'
    # within the margin of a word edge counts as a boundary cut
    edge = norm_of([('c1', 0.4, 1.12), ('c2', 2.32, 2.92)])
    assert cc.cut_in_word(edge, {'talk': TRANSCRIPT}, TH)[0]['status'] == 'passed'
    assert cc.cut_in_word(clean, {}, TH)[0]['status'] == 'not_applicable'


def test_must_keep_by_word_ids_and_by_text():
    norm = norm_of([('c1', 0.4, 1.48), ('c2', 2.32, 2.92)])
    rows = cc.must_keep(
        norm,
        {'talk': TRANSCRIPT},
        [{'id': 'm1', 'word_ids': ['w1', 'w2']}, {'id': 'm2', 'text': '剪辑'}, {'id': 'm3', 'word_ids': ['w3']}],
        TH,
    )
    assert [r['status'] for r in rows] == ['passed', 'passed', 'failed']
    assert rows[2]['missing_word_ids'] == ['w3']
    assert cc.must_keep(norm, {'talk': TRANSCRIPT}, [], TH)[0]['status'] == 'not_applicable'


def test_kept_text_needs_a_same_engine_pair_and_compares_character_error_rate():
    assert cc.kept_text('大家好', None, '大家好', TH)[0]['status'] == 'not_run'
    assert cc.kept_text('大家好今天剪辑', '大家好今天剪辑', '大家好，今天剪辑', TH)[0]['status'] == 'passed'
    row = cc.kept_text('大家好今天剪辑', '大家好今天嗯剪辑', '大家好今天剪辑', TH)[0]
    assert row['status'] == 'failed' and row['character_error_rate'] == pytest.approx(1 / 7, abs=1e-4)
    assert cc.edit_distance('abc', 'abd') == 1 and cc.edit_distance('', 'ab') == 2


def moving(n, seed=1):
    """Thumbnails that drift slowly frame to frame."""
    rng = np.random.default_rng(seed)
    base = rng.integers(40, 200, size=(3, 18, 32)).astype(float)
    return np.stack([np.clip(base + 0.6 * k, 0, 255) for k in range(n)]).astype(np.uint8)


def test_flash_frames_inside_a_shot_and_at_a_cut():
    shot = moving(40)
    assert cc.flash_frames(shot, [], TH)[0]['status'] == 'passed'
    flashed = shot.copy()
    flashed[12] = 235
    row = cc.flash_frames(flashed, [], TH)[0]
    assert row['status'] == 'failed' and row['runs'][0]['start_frame'] == 12 and row['runs'][0]['frames'] == 1
    two = shot.copy()
    two[20:22] = 30
    run = cc.flash_frames(two, [], TH)[0]['runs'][0]
    assert (run['start_frame'], run['frames'], run['at_cut']) == (20, 2, False)
    # A planned cut between two different shots is not a flash; one foreign frame at the cut is.
    cut = np.concatenate([moving(20, 1), moving(20, 2)])
    assert cc.flash_frames(cut, [20], TH)[0]['status'] == 'passed'
    cut[20] = 235
    assert cc.flash_frames(cut, [20], TH)[0]['runs'][0]['at_cut'] is True
    # Outside the judged range a flash is not reported.
    assert cc.flash_frames(flashed, [], TH, within=[(20, 40)])[0]['status'] == 'passed'


def test_cut_clicks_find_a_step_at_a_cut_and_ignore_quiet_cuts():
    rate = 48000
    rng = np.random.default_rng(3)
    quiet = rng.standard_normal(rate * 2) * 10 ** (-62 / 20)
    assert cc.cut_clicks(quiet, rate, [1.0], TH)[0]['status'] == 'passed'
    popped = quiet.copy()
    n = rate
    popped[n : n + 400] += 0.1 * np.exp(-np.arange(400) / 144)
    row = cc.cut_clicks(popped, rate, [1.0], TH)[0]
    assert row['status'] == 'failed' and row['clicks'][0]['cut_seconds'] == 1.0
    # A loud steady tone has a large slope everywhere; a cut through it at a zero crossing is not a pop.
    t = np.arange(rate * 2) / rate
    tone = 0.3 * np.sin(2 * np.pi * 200 * t)
    assert cc.cut_clicks(tone, rate, [1.0], TH)[0]['status'] == 'passed'
    assert cc.cut_clicks(quiet, rate, [], TH)[0]['status'] == 'not_applicable'


def test_caption_timing_overlap_speed_line_length_and_punctuation():
    cues = [
        {'id': 'a', 'start': 0.0, 'end': 2.0, 'text': '大家好今天'},
        {'id': 'b', 'start': 2.1, 'end': 4.0, 'text': '聊聊剪辑'},
    ]
    assert cc.caption_timing(cues, TH)[0]['status'] == 'passed'
    overlap = copy.deepcopy(cues)
    overlap[1]['start'] = 1.6
    assert [r['id'] for r in cc.caption_timing(overlap, TH)] == ['a5.caption-overlap:a:b']
    fast = [{'id': 'f', 'start': 0, 'end': 1.0, 'text': '这一句字幕在一秒钟里有太多的字'}]
    ids = {r['id'] for r in cc.caption_timing(fast, TH)}
    assert ids == {'a5.caption-cps:f'}
    long_line = [{'id': 'l', 'start': 0, 'end': 4.0, 'text': '这一句字幕特别长而且没有任何断行所以会越出'}]
    assert {r['id'] for r in cc.caption_timing(long_line, TH)} == {'a5.caption-cpl:l'}
    # letters are read about twice as fast as Chinese characters and take half their room
    english = [{'id': 'e', 'start': 0, 'end': 2.0, 'text': 'Today we are going to look at'}]
    assert cc.caption_timing(english, TH)[0]['status'] == 'passed'
    english[0]['end'] = 1.0
    assert {r['id'] for r in cc.caption_timing(english, TH)} == {'a5.caption-cps:e'}
    punct = [{'id': 'p', 'start': 0, 'end': 3.0, 'text': '第一行\n，第二行'}]
    assert [r['id'] for r in cc.caption_timing(punct, TH)] == ['a5.caption-punctuation:p']
    # scoped to the edited cue only
    assert cc.caption_timing(overlap, TH, only=['zzz'])[0]['status'] == 'passed'
    assert cc.caption_timing([], TH)[0]['status'] == 'not_applicable'


def test_safe_area_constraints_are_a_valid_layout_request():
    c = cc.safe_area_constraints(320, 180, [0.05, 0.05, 0.05, 0.05])
    assert c['subtitle_band'] == {'x': 16, 'y': 9, 'width': 288, 'height': 162}
    assert {r['id'] for r in c['protected_regions']} == {'left', 'right', 'top', 'bottom'}


def test_phash_ignores_flat_frames_and_separates_different_pictures():
    flat = np.full((32, 32), 120, np.uint8)
    assert cc.phash(flat) is None
    x = np.tile(np.linspace(20, 220, 32), (32, 1)).astype(np.uint8)
    y = x.T.copy()
    assert int(np.sum(cc.phash(x) != cc.phash(x))) == 0
    assert int(np.sum(cc.phash(x) != cc.phash(y))) > 10


def test_frozen_sound_sees_a_one_decibel_bed_change_under_louder_sound():
    rate = 48000
    t = np.arange(rate) / rate
    voice = 0.2 * np.sin(2 * np.pi * 150 * t) * (1 + 0.5 * np.sin(2 * np.pi * 3 * t))
    bed = 0.03 * np.sin(2 * np.pi * 523.25 * t)
    rng = np.random.default_rng(5)
    noise = lambda: rng.standard_normal(rate) * 1e-4  # noqa: E731
    same = cc.frozen_sound(voice + bed + noise(), voice + bed + noise(), TH)
    louder = cc.frozen_sound(voice + bed, voice + bed * 10 ** (1 / 20), TH)
    assert same < 0.1 and 0.8 < louder < 1.2


def test_highlight_coverage_and_beats():
    rows = cc.highlight_coverage([(1.0, 4.0), (10.0, 12.0)], [2.0, 11.0], 5.0, TH)
    assert [r['status'] for r in rows] == ['passed', 'passed']
    rows = cc.highlight_coverage([(1.0, 4.0)], [2.0, 11.0], 5.0, TH)
    assert [r['status'] for r in rows] == ['failed', 'failed']
    assert cc.cuts_on_beats([1.0, 2.02, 3.0], [1.0, 2.0, 3.0], TH)[0]['status'] == 'passed'
    assert cc.cuts_on_beats([1.0, 2.3, 3.4], [1.0, 2.0, 3.0], TH)[0]['status'] == 'failed'


def test_turn_down_reports_without_blocking():
    rows = [{'id': 'a5.cut-clicks', 'status': 'failed'}, {'id': 'a5.flash-frames', 'status': 'failed'}]
    acceptance.turn_down(rows, ['a5.cut-clicks'])
    assert [r['status'] for r in rows] == ['observation', 'failed']
    result = acceptance._gate_result('A5', [rows[0], {'id': 'a5.flash-frames', 'status': 'passed'}])
    assert result['status'] == 'passed'


def test_a5_gate_status_needs_a_check_that_ran():
    assert acceptance._gate_result('A5', [{'id': 'x', 'status': 'not_run'}])['status'] == 'not_applicable'
    assert (
        acceptance._gate_result('A5', [{'id': 'x', 'status': 'passed'}, {'id': 'y', 'status': 'failed'}])['status']
        == 'failed'
    )
    assert (
        acceptance._gate_result('A5', [{'id': 'x', 'status': 'passed'}, {'id': 'y', 'status': 'not_run'}])['status']
        == 'passed'
    )
