"""E6 pack arms: captions give way to full-screen components (evals/e6/b1p.json pack_arm_captions).

A cue loses only the part inside a full-screen window; what is left outside stays, split in two when the window
falls inside the cue, and slivers shorter than MIN_PIECE_S are dropped rather than flashed.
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
    doc = {'captions': {'a': _cue('c1', 0.5, 2.0),     # window 1–3 s covers its tail: 0.5–1.0 stays
                        'b': _cue('c1', 2.2, 2.8),     # wholly inside: gives way
                        'e': _cue('c1', 2.9, 3.1),     # 0.1 s left after the window: dropped, not flashed
                        'f': _cue('c1', 3.0, 4.0),     # starts where the window ends: untouched
                        'c': _cue('c2', 0.5, 3.0),     # 5.5–8.0 s around the 6–7 s window: split in two
                        'd': _cue('c2', 3.5, 3.7)}}    # short, but touches no window: untouched
    gave_way = arms.give_way(doc, NORM, [[1000, 3000], [6000, 7000]])
    assert gave_way == {'removed': ['b', 'e'], 'clipped': {'a': ['a'], 'c': ['c', 'c~2']}}
    assert {k: (v['clip_id'], v['start'], v['end']) for k, v in doc['captions'].items()} == {
        'a': ('c1', 0.5, 1.0), 'f': ('c1', 3.0, 4.0), 'c': ('c2', 0.5, 1.0), 'c~2': ('c2', 2.0, 3.0), 'd': ('c2', 3.5, 3.7)}
    assert all(v['text'] == '字幕' for v in doc['captions'].values())


def test_no_window_leaves_the_captions_alone():
    doc = {'captions': {'a': _cue('c1', 0.5, 2.0)}}
    assert arms.give_way(doc, NORM, []) == {'removed': [], 'clipped': {}}
    assert doc['captions'] == {'a': _cue('c1', 0.5, 2.0)}
