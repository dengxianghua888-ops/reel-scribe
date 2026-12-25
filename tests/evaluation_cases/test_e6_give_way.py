"""E6 pack arms: captions give way to full-screen components (evals/e6/b1p.json pack_arm_captions).

A cue loses only the part inside a full-screen window; what is left outside stays, split in two when the window
falls inside the cue, and pieces too short to be read are dropped rather than flashed.
"""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


arms = _load('e6_arms_give_way', ROOT / 'evals' / 'e6' / 'arms.py')
NORM = {'clips': [{'id': 'c1', 'output_start': 0.0}, {'id': 'c2', 'output_start': 5.0}]}


def _cue(clip, start, end):
    return {'clip_id': clip, 'start': start, 'end': end, 'text': '字幕'}


def test_a_cue_keeps_what_lies_outside_a_full_screen_window():
    doc = {
        'captions': {
            'a': _cue('c1', 0.5, 2.0),  # window 1–3 s covers its tail: 0.5–1.0 stays
            'b': _cue('c1', 2.2, 2.8),  # wholly inside: gives way
            'e': _cue('c1', 2.9, 3.1),  # 0.1 s left after the window: dropped, not flashed
            'f': _cue('c1', 3.0, 4.0),  # starts where the window ends: untouched
            'c': _cue('c2', 0.5, 3.0),  # 5.5–8.0 s around the 6–7 s window: split in two
            'd': _cue('c2', 3.5, 3.7),
        }
    }  # short, but touches no window: untouched
    gave_way = arms.give_way(doc, NORM, [[1000, 3000], [6000, 7000]], {'min_piece_s': 0.3, 'max_chars_per_s': 9})
    assert gave_way == {'removed': ['b', 'e'], 'clipped': {'a': ['a'], 'c': ['c', 'c~2']}}
    assert {k: (v['clip_id'], v['start'], v['end']) for k, v in doc['captions'].items()} == {
        'a': ('c1', 0.5, 1.0),
        'f': ('c1', 3.0, 4.0),
        'c': ('c2', 0.5, 1.0),
        'c~2': ('c2', 2.0, 3.0),
        'd': ('c2', 3.5, 3.7),
    }
    assert all(v['text'] == '字幕' for v in doc['captions'].values())


def test_what_stays_passes_the_release_gate_as_the_whole_cue_did():
    """Else the pack, and not B1-P, would fail the technical gate for a caption too short to read."""
    doc = {
        'captions': {
            'a': _cue('c1', 0.0, 1.8),  # 0.6 s left: less than the gate's 5/6 s
            'b': dict(_cue('c1', 2.0, 4.0), text='十二个字的字幕要看一会儿'),  # 1 s left for 12 characters
            'c': _cue('c2', 0.0, 2.0),  # 1 s left for 2 characters
        }
    }
    assert arms.give_way(doc, NORM, [[600, 3000], [6000, 8000]]) == {'removed': ['a', 'b'], 'clipped': {'c': ['c']}}
    shown = [{'id': 'c', 'timeline_start': 5.0, 'timeline_end': 6.0, 'text': '字幕'}]
    assert not [r for r in arms.review_gates.b0_captions(shown, None, (1920, 1080), 25) if r['status'] == 'fail']


def test_no_window_leaves_the_captions_alone():
    doc = {'captions': {'a': _cue('c1', 0.5, 2.0)}}
    assert arms.give_way(doc, NORM, []) == {'removed': [], 'clipped': {}}
    assert doc['captions'] == {'a': _cue('c1', 0.5, 2.0)}
