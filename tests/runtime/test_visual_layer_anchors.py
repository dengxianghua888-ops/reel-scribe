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
    return {
        'schema': 'work-document/1',
        'plan': {
            'fps': FPS,
            'width': 640,
            'height': 360,
            'sources': {'s1': {'sha256': '0' * 64}},
            'clips': [
                {'id': 'c1', 'source_id': 's1', 'start': 0, 'end': 4, 'gain_db': 0},
                {'id': 'c2', 'source_id': 's1', 'start': 4, 'end': 8, 'gain_db': 0},
            ],
        },
        'captions': {},
        'caption_style': {},
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {},
        'visual_layers': {
            'L': {
                'source': {'sha256': '1' * 64},
                'source_start_frame': 0,
                'anchor_clip_id': 'c1',
                'offset_frames': offset,
                'duration_frames': duration,
                'rect': [0, 0, 100, 50],
                'opacity': 1,
                'z': 1,
            }
        },
    }


def compile_op(doc, op, params):
    intent = {
        'schema': 'edit-intent/1',
        'edit_id': 'e1',
        'work_id': 'w',
        'base_version': 'v',
        'op': op,
        'params': params,
        'frozen': [],
    }
    candidate, _, _, extra = channel.compile_intent(intent, copy.deepcopy(doc), None, '0' * 64)
    return candidate, extra


def rejected(doc, op, params):
    with pytest.raises(channel.Rejection) as caught:
        compile_op(doc, op, params)
    return caught.value


def test_trimming_the_start_moves_the_layer_back_onto_its_picture():
    candidate, _ = compile_op(document(), 'trim_clip', {'clip_id': 'c1', 'start': 1})
    assert candidate['visual_layers']['L']['offset_frames'] == 25, (
        'frame 50 of the old clip is frame 25 of the trimmed one'
    )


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
    candidate, extra = compile_op(
        document(), 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 2.4, 'end': 2.6}]}
    )
    layer = candidate['visual_layers']['L']
    assert (layer['anchor_clip_id'], layer['offset_frames'], layer['duration_frames']) == ('c1', 50, 20)
    assert any(c['name'] == 'visual-layer-shortened:L' for c in extra['checks'])


def test_a_cut_in_a_later_clip_the_layer_runs_into_shortens_it_too():
    """A layer on c1 from 2 s for 100 frames runs on to 6 s, into c2. Cutting 4.4-5.0 s out of c2 removes 15 of its
    frames; the layer keeps its anchor and start and ends on the same picture, at 5.4 s on the new timeline."""
    candidate, extra = compile_op(
        document(duration=100), 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 4.4, 'end': 5.0}]}
    )
    layer = candidate['visual_layers']['L']
    assert (layer['anchor_clip_id'], layer['offset_frames'], layer['duration_frames']) == ('c1', 50, 85)
    assert any(c['name'] == 'visual-layer-shortened:L' for c in extra['checks'])
    untouched, _ = compile_op(
        document(duration=40), 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 4.4, 'end': 5.0}]}
    )
    assert untouched['visual_layers']['L']['duration_frames'] == 40, 'a layer that ends before the cut keeps its length'


def test_restoring_a_cut_brings_back_the_ends_that_ran_past_it():
    """Cut 0.75-1.35 s out of a 6 s clip, then restore the word in it. A caption over 0.3-2.4 s and a layer over
    0.4-2.6 s (55 frames) were shortened by the cut (to 1.81 s and 40 frames, still on their picture); the restore
    puts them back over the same picture, the caption to 2.4 s and the layer to 55 frames."""
    doc = document(offset=10, duration=55)
    doc['plan']['clips'] = [{'id': 'c1', 'source_id': 's1', 'start': 0, 'end': 6, 'gain_db': 0}]
    doc['captions'] = {'k': {'clip_id': 'c1', 'start': 0.3, 'end': 2.4, 'text': '一句话'}}
    cut, _ = compile_op(doc, 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 0.75, 'end': 1.35}]})
    assert (cut['captions']['k']['end'], cut['visual_layers']['L']['duration_frames']) == (1.81, 40)
    words = {
        'source': {'sha256': '0' * 64},
        'words': [
            {'id': 'w1', 'start': 0.1, 'end': 0.6, 'text': '一'},
            {'id': 'w2', 'start': 0.85, 'end': 1.25, 'text': '句'},
            {'id': 'w3', 'start': 1.5, 'end': 5.8, 'text': '话'},
        ],
    }
    intent = {
        'schema': 'edit-intent/1',
        'edit_id': 'e2',
        'work_id': 'w',
        'base_version': 'v',
        'op': 'restore_words',
        'params': {'transcript': 'talk.words.json', 'word_ids': ['w2']},
        'frozen': [],
    }
    restored = channel.compile_intent(intent, copy.deepcopy(cut), None, '0' * 64, None, words)[0]
    assert [c['id'] for c in restored['plan']['clips']] == ['c1']
    cue, layer = restored['captions']['k'], restored['visual_layers']['L']
    assert (cue['clip_id'], cue['start'], cue['end']) == ('c1', 0.3, 2.4)
    assert (layer['anchor_clip_id'], layer['offset_frames'], layer['duration_frames']) == ('c1', 10, 55)


def test_trimming_a_later_clip_moves_the_ends_that_run_into_it():
    """A layer on c1 from 2 s for 100 frames and a caption on c1 over 0.5-5 s both run into c2 (4-8 s). Trimming 0.6 s
    off c2's head keeps their starts and ends them on the same picture: the layer at 5.4 s (85 frames), the caption
    at 4.4 s. A caption that ended inside the trimmed head would lose its last picture, so that trim is refused."""
    doc = document(duration=100)
    doc['captions'] = {'k': {'clip_id': 'c1', 'start': 0.5, 'end': 5.0, 'text': '跨段'}}
    candidate, _ = compile_op(doc, 'trim_clip', {'clip_id': 'c2', 'start': 4.6})
    layer, cue = candidate['visual_layers']['L'], candidate['captions']['k']
    assert (layer['anchor_clip_id'], layer['offset_frames'], layer['duration_frames']) == ('c1', 50, 85)
    assert (cue['clip_id'], cue['start'], cue['end']) == ('c1', 0.5, 4.4)
    doc['captions']['k']['end'] = 4.3
    error = rejected(doc, 'trim_clip', {'clip_id': 'c2', 'start': 4.6})
    assert error.code == 'TRIM_UNCOVERS_ANCHORED' and error.conflicts == ['captions.k']


@pytest.mark.parametrize('params', [{'clip_id': 'c2', 'end': 7}, {'clip_id': 'c2', 'start': 4.5}])
def test_sound_that_starts_before_the_trimmed_clip_stays_where_it_starts(params):
    """Music anchored to c2 at -0.5 s starts on c1's picture; trimming c2's tail or head leaves that start alone."""
    doc = document()
    doc['audio_tracks'] = {
        'music': {'source': 's1', 'start': 0, 'end': 3, 'anchor_clip_id': 'c2', 'offset': -0.5, 'gain_db': 0}
    }
    candidate, _ = compile_op(doc, 'trim_clip', params)
    assert (candidate['audio_tracks']['music']['anchor_clip_id'], candidate['audio_tracks']['music']['offset']) == (
        'c2',
        -0.5,
    )
    doc['audio_tracks']['music']['offset'] = 0.2
    error = rejected(doc, 'trim_clip', {'clip_id': 'c2', 'start': 4.5})
    assert error.code == 'TRIM_UNCOVERS_ANCHORED' and error.conflicts == ['audio_tracks.music'], (
        'its picture is trimmed'
    )


def test_a_caption_that_runs_into_a_cut_clip_ends_on_the_same_picture():
    """A caption on c1 over 2-6 s runs into c2. Cutting 4.4-5.0 s out of c2 ends it at 5.4 s, on the picture it ended
    on before; a caption that ends before the cut keeps its times, and one whose first picture is cut is refused."""
    doc = document()
    doc['captions'] = {
        'a': {'clip_id': 'c1', 'start': 0.5, 'end': 1.5, 'text': '前一句'},
        'k': {'clip_id': 'c1', 'start': 2.0, 'end': 6.0, 'text': '跨段的一句'},
    }
    candidate, _ = compile_op(doc, 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 4.4, 'end': 5.0}]})
    cue, before = candidate['captions']['k'], candidate['captions']['a']
    assert (cue['clip_id'], cue['start'], cue['end']) == ('c1', 2.0, 5.4)
    assert (before['clip_id'], before['start'], before['end']) == ('c1', 0.5, 1.5)
    doc['captions']['k'].update(start=4.5, end=5.5)
    error = rejected(doc, 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 4.4, 'end': 5.0}]})
    assert error.code == 'CAPTION_IN_REMOVED_REGION' and error.conflicts == ['captions.k']


def test_removing_a_clip_ends_what_ran_into_it_where_it_began():
    """c1, c2, c3 are 4 s each. A caption on c1 over 2-6 s and a layer on c1 from 2 s for 100 frames run into c2.
    Removing c2 ends both at 4 s, where c2 began, instead of letting them run on over c3, which moves up."""
    doc = document(duration=100)
    doc['plan']['clips'].append({'id': 'c3', 'source_id': 's1', 'start': 8, 'end': 12, 'gain_db': 0})
    doc['captions'] = {'k': {'clip_id': 'c1', 'start': 2.0, 'end': 6.0, 'text': '跨段的一句'}}
    candidate, extra = compile_op(doc, 'remove', {'clip_ids': ['c2'], 'ripple': True})
    assert [c['id'] for c in candidate['plan']['clips']] == ['c1', 'c3']
    cue, layer = candidate['captions']['k'], candidate['visual_layers']['L']
    assert (cue['clip_id'], cue['start'], cue['end']) == ('c1', 2.0, 4.0)
    assert (layer['anchor_clip_id'], layer['offset_frames'], layer['duration_frames']) == ('c1', 50, 50)
    assert any(c['name'] == 'visual-layer-shortened:L' for c in extra['checks'])


def test_sound_that_starts_before_its_anchor_follows_a_cut_in_the_clip_it_starts_on():
    """Music anchored to c2 at -0.5 s starts at 3.5 s, on c1's picture. Cutting 3.72-3.92 s out of c1 moves c2 up by
    0.2 s but not that picture, so the offset becomes -0.3 s; a cut through 3.5 s itself is refused."""
    doc = document()
    doc['audio_tracks'] = {
        'music': {'source': 's1', 'start': 0, 'end': 3, 'anchor_clip_id': 'c2', 'offset': -0.5, 'gain_db': 0}
    }
    candidate, _ = compile_op(doc, 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 3.72, 'end': 3.92}]})
    assert (candidate['audio_tracks']['music']['anchor_clip_id'], candidate['audio_tracks']['music']['offset']) == (
        'c2',
        -0.3,
    )
    error = rejected(doc, 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 3.2, 'end': 3.8}]})
    assert error.code == 'AUDIO_ANCHOR_IN_REMOVED_REGION' and error.conflicts == ['audio_tracks.music']


def test_a_cut_through_the_layers_first_frame_is_refused():
    error = rejected(document(), 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 1.9, 'end': 2.1}]})
    assert error.code == 'VISUAL_LAYER_IN_REMOVED_REGION' and error.conflicts == ['visual_layers.L']


def test_a_layer_that_starts_outside_its_clip_is_not_guessed():
    error = rejected(document(offset=-10), 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 1.0, 'end': 1.6}]})
    assert error.code == 'VISUAL_LAYER_OUTSIDE_ANCHOR'


def test_restoring_a_cut_keeps_sound_that_started_before_the_right_part_on_its_picture():
    """Cutting 0.8-1.4 s out of a 6 s clip leaves parts [0, 0.8] and [1.4, 6]. Music anchored to the right part at
    -0.5 s starts at 0.3 s, on the left part's picture; restoring the word in the gap anchors it to the joined clip
    at 0.3 s, where that picture is, not at 0.9 s (the right part's source difference added on)."""
    doc = document()
    doc['plan']['clips'] = [{'id': 'c1', 'source_id': 's1', 'start': 0, 'end': 6, 'gain_db': 0}]
    doc['visual_layers'] = {}
    cut, _ = compile_op(doc, 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 0.8, 'end': 1.4}]})
    assert [c['id'] for c in cut['plan']['clips']] == ['c1', 'c1-2']
    cut['audio_tracks'] = {
        'music': {'source': 's1', 'start': 0, 'end': 3, 'anchor_clip_id': 'c1-2', 'offset': -0.5, 'gain_db': 0},
        'hit': {'source': 's1', 'start': 0, 'end': 1, 'anchor_clip_id': 'c1-2', 'offset': 0.4, 'gain_db': 0},
    }
    words = {
        'source': {'sha256': '0' * 64},
        'words': [
            {'id': 'w1', 'start': 0.1, 'end': 0.6, 'text': '一'},
            {'id': 'w2', 'start': 0.85, 'end': 1.25, 'text': '句'},
            {'id': 'w3', 'start': 1.5, 'end': 5.8, 'text': '话'},
        ],
    }
    intent = {
        'schema': 'edit-intent/1',
        'edit_id': 'e2',
        'work_id': 'w',
        'base_version': 'v',
        'op': 'restore_words',
        'params': {'transcript': 'talk.words.json', 'word_ids': ['w2']},
        'frozen': [],
    }
    restored = channel.compile_intent(intent, copy.deepcopy(cut), None, '0' * 64, None, words)[0]
    music, hit = restored['audio_tracks']['music'], restored['audio_tracks']['hit']
    assert (music['anchor_clip_id'], music['offset']) == ('c1', 0.3)
    assert (hit['anchor_clip_id'], hit['offset']) == ('c1', 1.8), 'sound on the right part still moves with it'


def test_trimming_a_clip_moves_sound_anchored_elsewhere_that_starts_on_it():
    """A short sound anchored to c1 at 5 s starts on c2's picture. Trimming 0.6 s off c2's head moves that picture to
    4.4 s, and the sound with it; one that started inside the trimmed head is refused."""
    doc = document()
    doc['audio_tracks'] = {
        'hit': {'source': 's1', 'start': 0, 'end': 1, 'anchor_clip_id': 'c1', 'offset': 5, 'gain_db': 0}
    }
    candidate, _ = compile_op(doc, 'trim_clip', {'clip_id': 'c2', 'start': 4.6})
    assert (candidate['audio_tracks']['hit']['anchor_clip_id'], candidate['audio_tracks']['hit']['offset']) == (
        'c1',
        4.4,
    )
    doc['audio_tracks']['hit']['offset'] = 4.3
    error = rejected(doc, 'trim_clip', {'clip_id': 'c2', 'start': 4.6})
    assert error.code == 'TRIM_UNCOVERS_ANCHORED' and error.conflicts == ['audio_tracks.hit']


def test_inserting_or_reordering_between_what_a_caption_spans_is_refused():
    """A caption on c1 over 2-6 s runs into c2. Inserting a clip between c1 and c2, or swapping them, would put its
    end on other picture, so both are refused; inserting after c2 leaves it where it was."""
    doc = document()
    doc['captions'] = {'k': {'clip_id': 'c1', 'start': 2.0, 'end': 6.0, 'text': '跨段的一句'}}
    insert = {'after_clip_id': 'c1', 'source': {'source_id': 's1', 'start': 0, 'end': 1}, 'audio_policy': 'take-new'}
    error = rejected(doc, 'insert', insert)
    assert error.code == 'INSERT_SPLITS_ANCHORED' and error.conflicts == ['captions.k'], (
        'the layer at 2-3 s stays inside c1'
    )
    after, _ = compile_op(doc, 'insert', dict(insert, after_clip_id='c2'))
    assert after['captions']['k'] == doc['captions']['k']
    error = rejected(doc, 'reorder', {'clip_ids': ['c2', 'c1']})
    assert error.code == 'REORDER_SPLITS_ANCHORED' and 'captions.k' in error.conflicts
    doc['captions']['k']['end'] = 3.0
    swapped, _ = compile_op(doc, 'reorder', {'clip_ids': ['c2', 'c1']})
    assert [c['id'] for c in swapped['plan']['clips']] == ['c2', 'c1'] and swapped['captions']['k'] == doc['captions'][
        'k'
    ]


@pytest.mark.parametrize('offset, expected', [(5, 4.4), (4, 3.4)])
def test_cutting_the_anchor_moves_sound_that_starts_past_its_end(offset, expected):
    """A short sound anchored to c1 at 5 s (or at 4 s, c1's end) starts on c2's picture. Cutting 0.4-1.0 s out of c1
    moves c2 up by 0.6 s, and the sound with it, on c1's first part; its picture survives, so the cut is not refused."""
    doc = document()
    doc['audio_tracks'] = {
        'hit': {'source': 's1', 'start': 0, 'end': 1, 'anchor_clip_id': 'c1', 'offset': offset, 'gain_db': 0}
    }
    candidate, _ = compile_op(doc, 'remove_ranges', {'ranges': [{'source_id': 's1', 'start': 0.4, 'end': 1.0}]})
    hit = candidate['audio_tracks']['hit']
    assert (hit['anchor_clip_id'], hit['offset']) == ('c1', expected)
