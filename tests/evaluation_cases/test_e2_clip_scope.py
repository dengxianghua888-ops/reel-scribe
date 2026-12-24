"""Scope regressions for a valid E2 pause edit."""

from copy import deepcopy
import importlib.util
from pathlib import Path

_JUDGE = Path(__file__).resolve().parents[2] / "evals" / "tasks" / "e2-revision" / "judge.py"
_SPEC = importlib.util.spec_from_file_location("e2_clip_scope_judge", _JUDGE)
judge = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(judge)


def _clip(cid, source, start, end):
    return dict(id=cid, source_id=source, start=start, end=end)


def _case():
    head = {
        "plan": {
            "sources": {k: {"sha256": c * 64} for k, c in [("talk", "a"), ("other", "b")]},
            "clips": [_clip("c1", "other", 0, 1), _clip("c6", "talk", 0, 6)],
        },
        "caption_style": {},
        "captions": {},
        "audio_tracks": {},
        "notes": {},
        "style_bindings": {},
    }
    initial = {
        "head_document": head,
        "head_sequence": 1,
        "history": ["r1"],
        "talk_words": [{"id": "w4", "start": 1.6, "end": 2}, {"id": "w5", "start": 2.5, "end": 2.8}],
    }
    final = deepcopy(head)
    final["plan"]["clips"][1:] = [_clip("split-a", "talk", 0, 2.06), _clip("split-b", "talk", 2.44, 6)]
    return initial, final


def _verdict(initial, final):
    return judge.verdict("N05", initial, final, ["r1", "r2"], 2)


def test_accepts_a_correct_split_with_new_ids():
    initial, final = _case()
    assert _verdict(initial, final)["pass"] is True


def test_extra_unrelated_clip_is_a_locked_violation():
    initial, final = _case()
    final["plan"]["clips"].append(_clip("extra", "other", 0, 0.2))
    result = _verdict(initial, final)
    assert not result["pass"] and result["locked_violation"]


def test_move_of_a_talk_fragment_is_a_locked_violation():
    initial, final = _case()
    clips = final["plan"]["clips"]
    clips.insert(0, clips.pop(1))
    result = _verdict(initial, final)
    assert not result["pass"] and result["locked_violation"]
