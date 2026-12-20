"""Visual layers stay on the picture they were placed on (PR #45 review, 2026-12-17).

Style components and other visual layers are anchored to a clip by `anchor_clip_id` and `offset_frames`.
trim_clip, remove and the range/word cuts used to move captions and anchored sound but leave layers alone,
so a trimmed clip showed its layer over different picture and the candidate still committed. The write
channel now treats layers like captions: shifted with a trim, re-anchored to the part they start in after
a cut (shortened when a cut falls inside them), refused when their picture is removed.
"""
import copy
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import write_channel as channel  # noqa: E402

FPS = 25


def document(offset=50, duration=25):
    """Two 4 s clips at 25 fps; one layer on c1 at `offset` frames for `duration` frames."""
    return {'schema': 'work-document/1', 'plan': {
        'fps': FPS, 'width': 640, 'height': 360, 'sources': {'s1': {'sha256': '0' * 64}},
        'clips': [{'id': 'c1', 'source_id': 's1', 'start': 0, 'end': 4, 'gain_db': 0},
                  {'id': 'c2', 'source_id': 's1', 'start': 4, 'end': 8, 'gain_db': 0}]},
        'captions': {}, 'caption_style': {}, 'audio_tracks': {}, 'style_bindings': {}, 'notes': {},
        'visual_layers': {'L': {'source': {'sha256': '1' * 64}, 'source_start_frame': 0, 'anchor_clip_id': 'c1',
                                'offset_frames': offset, 'duration_frames': duration, 'rect': [0, 0, 100, 50],
                                'opacity': 1, 'z': 1}}}


def compile_op(doc, op, params):
    intent = {'schema': 'edit-intent/1', 'edit_id': 'e1', 'work_id': 'w', 'base_version': 'v', 'op': op,
              'params': params, 'frozen': []}
    candidate, _, _, extra = channel.compile_intent(intent, copy.deepcopy(doc), None, '0' * 64)
    return candidate, extra


def rejected(doc, op, params):
    with pytest.raises(channel.Rejection) as caught:
        compile_op(doc, op, params)
    return caught.value


def test_trimming_the_start_moves_the_layer_back_onto_its_picture():
    candidate, _ = compile_op(document(), 'trim_clip', {'clip_id': 'c1', 'start': 1})
    assert candidate['visual_layers']['L']['offset_frames'] == 25, 'frame 50 of the old clip is frame 25 of the trimmed one'


@pytest.mark.parametrize('params', [{'clip_id': 'c1', 'start': 2.5}, {'clip_id': 'c1', 'end': 2.5}])
def test_a_trim_that_cuts_the_layers_picture_is_refused(params):
    error = rejected(document(), 'trim_clip', params)
    assert error.code == 'TRIM_UNCOVERS_ANCHORED' and 'visual_layers.L' in error.conflicts


def test_removing_the_anchor_clip_is_refused():
    error = rejected(document(), 'remove', {'clip_ids': ['c1'], 'ripple': True})
    assert error.code == 'ANCHORED_TO_REMOVED' and error.conflicts == ['visual_layers.L']


def test_a_cut_before_the_layer_re_anchors_it_to_the_part_it_starts_in():
    candidate, _ = compile_op(document(), 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 1.0, 'end': 1.6}]})
    layer = candidate['visual_layers']['L']
    assert (layer['anchor_clip_id'], layer['offset_frames'], layer['duration_frames']) == ('c1-2', 10, 25)


def test_a_cut_inside_the_layer_shortens_it_and_says_so():
    candidate, extra = compile_op(document(), 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 2.4, 'end': 2.6}]})
    layer = candidate['visual_layers']['L']
    assert (layer['anchor_clip_id'], layer['offset_frames'], layer['duration_frames']) == ('c1', 50, 20)
    assert any(c['name'] == 'visual-layer-shortened:L' for c in extra['checks'])


def test_a_cut_through_the_layers_first_frame_is_refused():
    error = rejected(document(), 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 1.9, 'end': 2.1}]})
    assert error.code == 'VISUAL_LAYER_IN_REMOVED_REGION' and error.conflicts == ['visual_layers.L']


def test_a_layer_that_starts_outside_its_clip_is_not_guessed():
    error = rejected(document(offset=-10), 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 1.0, 'end': 1.6}]})
    assert error.code == 'VISUAL_LAYER_OUTSIDE_ANCHOR'
