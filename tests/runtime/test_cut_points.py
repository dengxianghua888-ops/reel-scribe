"""R1.8: cut-point-snap, breath-policy and room-tone-fill on a deterministic speech-like signal.

Property checks (never into a protected word, lower energy, breaths whole) plus golden values
in fixtures/cut_points/golden.json. To regenerate the golden file after a deliberate change:
  CUT_POINTS_WRITE_GOLDEN=1 python3 -m pytest tests/runtime/test_cut_points.py
"""

import json
import os
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(ROOT / 'tests' / 'runtime'))
import cut_points as cp  # noqa: E402
import editing_runtime as runtime  # noqa: E402
import speech_like  # noqa: E402

np = pytest.importorskip('numpy')
pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg and ffprobe required'
)
TOOLS = runtime.Tools()
GOLDEN = ROOT / 'tests' / 'runtime' / 'fixtures' / 'cut_points' / 'golden.json'


@pytest.fixture(scope='module')
def signal(tmp_path_factory):
    path = tmp_path_factory.mktemp('cut-points') / 'speech-like.wav'
    return path, speech_like.build(path, TOOLS)


def cuts_for(words):
    w = {x['id']: x for x in words}
    return [
        {'id': 'pause-after-w1', 't': w['w1']['end'] + 0.015},
        {'id': 'pause-before-w3', 't': w['w3']['start'] - 0.025},
        {'id': 'inside-w2', 't': w['w2']['start'] + 0.1},
        {'id': 'w4-between-syllables', 't': w['w4']['start'] + 0.2},
        {'id': 'next-to-w5', 't': w['w5']['start'] - 0.01},
    ]


def protected_for(words):
    return [[x['start'], x['end']] for x in words if x['id'] != 'w4']  # w4 is unprotected on purpose


def run_all(path, info, out):
    snap = cp.snap_cuts(path, cuts_for(info['words']), TOOLS, protected=protected_for(info['words']))
    plans = {p: cp.breath_plan(path, info['words'], p, TOOLS) for p in ('tight-explainer', 'companion', 'formal')}
    fill = cp.room_tone_fill(path, out, TOOLS)
    return snap, plans, fill


def golden_view(snap, plans, fill):
    return {
        'snap': {c['id']: c.get('sample', c['status']) for c in snap['cuts']},
        'plans': {
            name: [[p['pause_ms'], p['decision'], p.get('remove')] for p in plan['pauses']]
            for name, plan in plans.items()
        },
        'tone': [fill['tone']['start'], fill['tone']['end']],
        'holes': fill['holes'],
    }


def test_snapping_finds_quieter_points_and_respects_protected_words(signal):
    path, info = signal
    snap = cp.snap_cuts(path, cuts_for(info['words']), TOOLS, protected=protected_for(info['words']))
    result = {c['id']: c for c in snap['cuts']}
    assert result['inside-w2']['status'] == 'REFUSED' and result['inside-w2']['reason'] == 'CUT_INSIDE_PROTECTED'
    words = {w['id']: w for w in info['words']}
    for cid, cut in result.items():
        if cut['status'] == 'REFUSED':
            continue
        assert abs(cut['shift_ms']) <= cp.WINDOW_MS + 1
        assert cut['energy_db']['snapped'] <= cut['energy_db']['requested'] + 1e-9, cid
        assert not any(a < cut['snapped'] < b for a, b in protected_for(info['words'])), cid
    # an unprotected word: the cut moves into the 30 ms dip between its syllables, not out of the word
    dip = words['w4']['start'] + speech_like.SYLLABLE_MS / 1000
    assert dip <= result['w4-between-syllables']['snapped'] <= dip + speech_like.DIP_MS / 1000
    # a candidate 10 ms from a protected word cannot be pushed past the word start
    assert result['next-to-w5']['snapped'] <= words['w5']['start']
    assert result['next-to-w5']['search_s'][1] == pytest.approx(words['w5']['start'])


def test_breath_policies_follow_the_rhythm(signal):
    path, info = signal
    tight = cp.breath_plan(path, info['words'], 'rhythm/tight-explainer@0.1.0', TOOLS)
    companion = cp.breath_plan(path, info['words'], 'companion', TOOLS)
    formal = cp.breath_plan(path, info['words'], 'formal', TOOLS)
    assert [p['pause_ms'] for p in tight['pauses']] == [180, 350, 600, 180], 'the 60 ms pause is not a pause'
    assert [p['breath'] for p in tight['pauses']] == [False, True, True, False]
    for p in tight['pauses']:
        assert p['decision'] == 'shorten' and 100 <= p['result_ms'] <= 140, p
        if p['breath']:  # tight removes a breath whole
            a, b = p['breath_s']
            assert any(x <= a and b <= y for x, y in p['remove']), p
    decisions = [(p['pause_ms'], p['decision']) for p in companion['pauses']]
    assert decisions == [(180, 'keep'), (350, 'keep'), (600, 'shorten'), (180, 'keep')]
    long = companion['pauses'][2]
    assert long['breath_kept'] and 380 <= long['result_ms'] <= 420
    a, b = long['breath_s']
    assert all(y <= a or x >= b for x, y in long['remove']), 'companion never cuts through the breath'
    assert 'never lengthened' in companion['pauses'][0]['note']
    assert all(p['decision'] == 'keep' for p in formal['pauses'])
    words = [(w['start'], w['end']) for w in info['words']]
    for plan in (tight, companion):
        for p in plan['pauses']:
            for x, y in p.get('remove', []):
                assert not any(s < y and x < e for s, e in words), 'removals stay inside the pause'
    with pytest.raises(cp.CutPointError, match='BREATH_POLICY_UNKNOWN'):
        cp.breath_plan(path, info['words'], 'rhythm/unknown@1', TOOLS)


def test_room_tone_fills_digital_silence_and_nothing_else(signal, tmp_path):
    path, info = signal
    report = cp.room_tone_fill(path, tmp_path / 'filled.wav', TOOLS)
    assert report['holes'] == [{'start': 5.2, 'end': 5.5, 'ms': 300.0}]
    assert report['tone']['end'] <= 5.2 and report['tone']['start'] >= info['words'][-1]['end']
    before, rate = cp.load_audio(path, TOOLS)
    after, _ = cp.load_audio(tmp_path / 'filled.wav', TOOLS)
    a, b = int(5.2 * rate), int(5.5 * rate)
    assert np.array_equal(before[:a], after[:a]) and np.array_equal(before[b:], after[b:]), (
        'outside the hole, unchanged'
    )
    hole = after[a + 480 : b - 480].astype('float64')  # inside the 10 ms edge fades
    level = 20 * np.log10(np.sqrt(np.mean(hole**2)))
    assert abs(level - report['tone']['rms_db']) <= 3.0
    assert cp._silent_runs(after, rate) == []


def test_room_tone_keeps_the_picture(signal, tmp_path):
    path, _ = signal
    video = tmp_path / 'clip.mp4'
    TOOLS.ff(
        [
            '-f',
            'lavfi',
            '-i',
            'color=c=0x336699:s=64x64:r=25:d=6',
            '-i',
            str(path),
            '-map',
            '0:v',
            '-map',
            '1:a',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-c:a',
            'pcm_s16le',
            '-shortest',
            str(tmp_path / 'clip.mov'),
        ]
    )
    TOOLS.ff(['-i', str(tmp_path / 'clip.mov'), '-c:v', 'copy', '-c:a', 'aac', str(video)])
    report = cp.room_tone_fill(video, tmp_path / 'filled.mp4', TOOLS)
    assert report['picture'] == 'copied'

    def picture(p):
        import subprocess

        return subprocess.run(
            [TOOLS.binary('ffmpeg'), '-v', 'error', '-i', str(p), '-map', '0:v', '-c', 'copy', '-f', 'hash', '-'],
            capture_output=True,
            text=True,
        ).stdout.strip()

    assert picture(video) == picture(tmp_path / 'filled.mp4')


def test_golden_values(signal, tmp_path):
    path, info = signal
    view = json.loads(json.dumps(golden_view(*run_all(path, info, tmp_path / 'filled.wav'))))
    if os.environ.get('CUT_POINTS_WRITE_GOLDEN'):
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(view, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    golden = json.loads(GOLDEN.read_text(encoding='utf-8'))
    assert view['snap'] == golden['snap']
    assert view['tone'] == golden['tone'] and view['holes'] == golden['holes']
    for name, pauses in golden['plans'].items():
        for got, want in zip(view['plans'][name], pauses, strict=True):
            assert got[:2] == want[:2]
            assert (got[2] is None) == (want[2] is None)
            for (x, y), (u, v) in zip(got[2] or [], want[2] or [], strict=True):
                assert abs(x - u) < 1e-5 and abs(y - v) < 1e-5


def test_a_breath_longer_than_the_target_is_kept_whole_under_keep_range():
    """A 0.8-2.1 s pause with a breath at 1.1-1.7 s under companion (400 ms target): the breath stays, only the
    silence beside it goes, and the pause keeps the breath plus a little silence. shorten still removes it whole."""
    kept = cp._removals(0.8, 2.1, 400, [1.1, 1.7], True)
    assert kept and all(y <= 1.1 or x >= 1.7 for x, y in kept), kept
    left = 1.3 - sum(y - x for x, y in kept)
    assert abs(left - (0.6 + cp.BREATH_MARGIN_S)) < 1e-9
    ((x, y),) = cp._removals(0.8, 2.1, 120, [1.1, 1.7], False)
    assert x <= 1.1 and y >= 1.7, 'shorten removes the breath entirely'
