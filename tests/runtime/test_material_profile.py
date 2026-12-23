"""runtime/material_profile.py and runtime/subject_zones.py: deterministic profile aggregation and face summaries."""

import json
import shutil
import subprocess
import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import content_signals as cs  # noqa: E402
import material_profile as mp  # noqa: E402
import subject_zones  # noqa: E402


def schema_errors(profile):
    jsonschema = pytest.importorskip('jsonschema')
    path = ROOT / 'docs' / 'multi-style' / 'schemas' / 'material-profile.schema.json'
    schema = json.loads(path.read_text(encoding='utf-8'))
    return [list(e.path) for e in jsonschema.Draft202012Validator(schema).iter_errors(profile)]


def words(spec):
    """spec: [(text, start, end)]."""
    return [{'id': f'w{i:03d}', 'text': t, 'start': a, 'end': b} for i, (t, a, b) in enumerate(spec)]


def signal(sid, kind, a, b, confidence=0.8, **fields):
    s = {
        'id': sid,
        'type': kind,
        'text': kind,
        'evidence': {'source_id': 'talk', 'source_range_ms': [a, b]},
        'source': 'model',
        'model_identity': 'm',
        'confidence': confidence,
    }
    if fields:
        s['fields'] = fields
    return s


def test_speech_rate_and_pauses():
    w = words([('我们', 0.0, 0.4), ('今天', 0.5, 0.9), ('聊聊。', 1.5, 1.9), ('OK', 2.0, 2.2)])
    # 7 spoken units (2+2+2 CJK, OK as one run); span 2.2 s; one pause of 0.6 s (0.1 s gaps do not count)
    assert mp.speech_measures(w) == {'speech_rate_cps': round(7 / 1.6, 3), 'pause_ratio': round(0.6 / 2.2, 4)}


def test_derived_metrics_are_recomputable_and_skip_what_no_model_observed():
    w = words(
        [
            ('第一句', 0.0, 1.0),
            ('话。', 1.0, 1.4),
            ('第二句', 2.0, 3.0),
            ('话。', 3.0, 3.4),
            ('第三句', 4.0, 5.0),
            ('话。', 5.0, 5.4),
        ]
    )
    signals = [
        signal('num-001', 'numeric', 100, 900, 0.95),
        signal('num-002', 'numeric', 2100, 2900, 0.6),
        signal('obs-001', 'claim', 0, 1400),
        signal('obs-002', 'turn', 2000, 2500, 0.4),
        signal('obs-003', 'story_beat', 4000, 5400),
        signal('obs-004', 'quote', 4100, 4900),
        signal('obs-005', 'emotion_peak', 4000, 4500, arousal=0.9),
        signal('obs-006', 'emotion_peak', 5000, 5400, arousal=0.5),
    ]
    window = (0.0, 60.0)
    derived = mp.derive(
        signals, w, window, model_observed=True, visual_derived={'free_side': 'right', 'face_center_ratio': 0.1}
    )
    assert derived['numeric_density_per_min'] == 1.0, 'only numbers with confidence >= 0.8 count'
    assert derived['sentence_count'] == 3
    assert derived['argument_ratio'] == round(1 / 3, 4), 'the turn below 0.5 confidence does not count'
    assert derived['story_ratio'] == round(1 / 3, 4) and derived['quote_count'] == 1
    assert (derived['emotion_arousal_mean'], derived['emotion_arousal_peak']) == (0.7, 0.9)
    assert (derived['free_side'], derived['face_center_ratio']) == ('right', 0.1)
    rules_only = mp.derive(signals, w, window, model_observed=False)
    assert 'argument_ratio' not in rules_only and 'quote_count' not in rules_only, 'no model ran: absent, not zero'


def test_profile_keeps_signals_inside_the_window_and_follows_the_schema():
    jsonschema = pytest.importorskip('jsonschema')
    assert jsonschema
    t = {
        'schema': 'word-transcript/1',
        'timing': 'model-aligned',
        'words': words([('重', 1.0, 1.2), ('量', 1.2, 1.4), ('187', 1.4, 1.8), ('克', 1.8, 2.0), ('尾', 70.0, 70.3)]),
    }
    signals, _ = cs.rule_signals(t, 'talk')
    late = signal('obs-001', 'claim', 69000, 70300)
    source = {
        'source_id': 'talk',
        'kind': 'video',
        'identity': {'sha256': 'a' * 64},
        'spec': {'duration_ms': 71000, 'width': 1280, 'height': 720, 'fps': '25', 'audio_channels': 2},
    }
    visual = {
        'subject_tracks': [
            {
                'source_id': 'talk',
                'kind': 'face',
                'range_ms': [0, 2000],
                'confidence': 1.0,
                'boxes': [{'t_ms': 0, 'x': 100, 'y': 100, 'width': 200, 'height': 240}],
            }
        ],
        'free_regions': [{'side': 'right', 'ratio_of_time': 1.0, 'basis': 'frames with a face'}],
    }
    profile = mp.build(
        {'work_id': 'e6-x', 'version': 'v', 'document_sha256': 'b' * 64},
        source,
        {'path': '/t.json', 'sha256': 'c' * 64},
        t,
        signals + [late],
        (0.5, 60.0),
        {'goal': 'explain', 'aspect_ratios': ['16:9']},
        True,
        visual=visual,
        visual_derived={'free_side': 'right', 'face_center_ratio': 0.0},
        noise_floor=-58.2,
    )
    assert schema_errors(profile) == []
    assert [s['type'] for s in profile['signals']] == ['numeric', 'spec_pair'], 'the claim after the cut is left out'
    assert profile['transcript_ref']['timing'] == 'model-aligned' and profile['audio']['noise_floor_db'] == -58.2
    broken = dict(profile, derived={**profile['derived'], 'free_side': 'up'})
    assert ['derived', 'free_side'] in schema_errors(broken)


@pytest.mark.parametrize(
    'xs, samples, side, centre',
    [
        ([60, 70, 80, 60], 4, 'right', 0.0),  # face on the left of a 640-wide frame
        ([420, 430, 440, 420], 4, 'left', 0.0),  # on the right
        ([270, 270, 270, 270], 4, 'none', 1.0),  # centred: head and shoulders leave neither side 30 % of the width
        ([60, 70], 5, None, 0.0),  # faces in 2 of 5 samples: too few to say
    ],
)
def test_free_side_from_face_boxes(xs, samples, side, centre):
    boxes = [{'x': x, 'width': 100} for x in xs]
    summary = subject_zones.summarize(boxes, samples, 640)
    assert summary['free_side'] == side and summary['face_center_ratio'] == centre


def test_small_centred_faces_leave_both_sides_free():
    assert subject_zones.summarize([{'x': 300, 'width': 40}] * 3, 3, 640)['free_side'] == 'both'


@pytest.mark.skipif(not shutil.which('ffmpeg'), reason='ffmpeg required')
def test_detect_samples_frames_and_scales_boxes_back(tmp_path):
    pytest.importorskip('numpy')
    video = tmp_path / 'v.mp4'
    subprocess.run(
        [
            'ffmpeg',
            '-nostdin',
            '-v',
            'error',
            '-f',
            'lavfi',
            '-i',
            'testsrc=s=1280x720:r=25:d=6',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            str(video),
        ],
        check=True,
    )
    seen = []

    def detector(gray):
        seen.append(gray.shape)
        return [(20, 30, 64, 80), (10, 10, 8, 8)]

    result = subject_zones.detect(video, 'talk', interval_s=2.0, detector=detector, detector_name='stub', window=(0, 5))
    assert seen and seen[0] == (360, 640), 'frames are scaled to 640 wide'
    track = result['visual']['subject_tracks'][0]
    assert track['boxes'][0] == {'t_ms': 0, 'x': 40, 'y': 60, 'width': 128, 'height': 160}, (
        'largest face, in source pixels'
    )
    assert [b['t_ms'] for b in track['boxes']] == [0, 2000, 4000] and result['derived']['free_side'] == 'right'
    assert result['summary']['detector'] == 'stub' and result['summary']['source_size'] == [1280, 720]


def test_an_opencv_without_the_haar_detector_is_named_in_the_refusal(monkeypatch):
    monkeypatch.setitem(sys.modules, 'cv2', types.SimpleNamespace(__version__='5.1.0'))
    with pytest.raises(RuntimeError, match='FACE_DETECTOR_UNAVAILABLE: OpenCV 5.1.0'):
        subject_zones.haar_detector()


def test_faces_in_footage_held_upright_are_looked_for_in_the_upright_picture(tmp_path):
    from synthetic_media import ffmpeg, held_upright

    ffmpeg('-f', 'lavfi', '-i', 'testsrc=s=320x180:r=25:d=2', '-pix_fmt', 'yuv420p', tmp_path / 'flat.mp4')
    width, height, found = subject_zones.frames(held_upright(tmp_path / 'flat.mp4', tmp_path / 'phone.mp4'))
    assert (width, height) == (180, 320) and found[0][1].shape == (320, 180)
