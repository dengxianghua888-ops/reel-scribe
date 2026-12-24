"""What judgment nodes offer and which answers they accept (roadmap batch 7, K6)."""

import copy
from fractions import Fraction
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import judgments  # noqa: E402

MUSIC = {
    'source': {'path': '/m/a.mp3', 'sha256': 'c' * 64},
    'start': 0,
    'end': 4,
    'anchor_clip_id': 'c2',
    'offset': 0,
    'gain_db': -8,
}
DOCUMENT = {
    'schema': 'work-document/1',
    'plan': {
        'fps': '25',
        'sources': {'s1': {'path': '/m/a.mkv', 'sha256': 'a' * 64}, 's2': {'path': '/m/b.mkv', 'sha256': 'b' * 64}},
        'clips': [
            {'id': 'c1', 'source_id': 's1', 'start': 0, 'end': 2, 'gain_db': 0},
            {'id': 'c2', 'source_id': 's2', 'start': 1, 'end': 3.12, 'gain_db': -3},
            {'id': 'c3', 'source_id': 's1', 'start': 2, 'end': 5, 'gain_db': 0, 'speed': '3/2'},
        ],
    },
    'captions': {'k1': {'clip_id': 'c1', 'start': 0, 'end': 1, 'text': '你好'}},
    'audio_tracks': {'music': MUSIC},
}
MATERIALS = {'a.mkv': {'path': '/m/a.mkv', 'sha256': 'a' * 64}, 'd.mkv': {'path': '/m/d.mkv', 'sha256': 'd' * 64}}


def choose_node(**params):
    return {
        'id': 'choose',
        'op': 'choose',
        'params': {
            'question': '怎么改？',
            'request': '第二段换个镜头',
            'materials': MATERIALS,
            'material_seconds': {'a.mkv': 9.0, 'd.mkv': 4.0},
            'policy': 'same-length',
            **params,
        },
    }


def offered(clips=(), captions=(), audio=(), **params):
    targets = {'clip_ids': list(clips), 'caption_ids': list(captions), 'audio_ids': list(audio), 'tracks': []}
    return judgments.options(choose_node(**params), {'targets': targets, 'document': DOCUMENT})


def refused(answer, code, **kwargs):
    with pytest.raises(judgments.JudgmentError) as caught:
        judgments.validate('choose', offered(**kwargs), answer)
    assert caught.value.code == code, str(caught.value)
    assert caught.value.fix, 'an error must say how to fix the answer'
    return caught.value


def test_the_request_carries_the_users_words_the_limits_and_the_current_values():
    inputs = {'targets': {'clip_ids': ['c2'], 'caption_ids': [], 'audio_ids': []}, 'document': DOCUMENT}
    request = judgments.request(choose_node(), inputs)
    assert request['request'] == '第二段换个镜头' and request['limits'] == {}
    row = request['options']['target_details'][0]
    assert (row['position'], row['length_seconds'], row['gain_db'], row['speed']) == (2, 2.12, -3, '1')
    # both clips of a.mkv stay in the Work, so their ranges cannot be used again
    assert request['options']['material_info'] == {
        'a.mkv': {'duration_seconds': 9.0, 'used': [[0, 2], [2, 5]]},
        'd.mkv': {'duration_seconds': 4.0, 'used': []},
    }
    select = {'id': 's', 'op': 'select', 'params': {'min': 1, 'max': 1}}
    assert judgments.request(select, {'options': [{'id': 'x'}]})['limits'] == {'min': 1, 'max': 1}


def test_replacing_a_clip_with_the_same_length_is_accepted():
    answer = {'edits': [{'clip_id': 'c2', 'set': {'source': 'd.mkv', 'start': 0, 'end': 2.12}}]}
    assert judgments.validate('choose', offered(clips=['c2']), answer) == answer
    shifted = {'edits': [{'clip_id': 'c2', 'set': {'source': 'd.mkv', 'start': 1.5, 'end': 3.62}}]}
    assert judgments.validate('choose', offered(clips=['c2']), shifted) == shifted


@pytest.mark.parametrize(
    'change, code',
    [
        ({'source': 'd.mkv', 'start': 0, 'end': 2}, 'EDIT_LENGTH_CHANGED'),
        ({'source': 'd.mkv', 'start': 2, 'end': 4.12}, 'EDIT_OUTSIDE_MATERIAL'),
        ({'source': 'e.mkv', 'start': 0, 'end': 2.12}, 'EDIT_MATERIAL_UNKNOWN'),
        ({'source': 'd.mkv'}, 'EDIT_TIME_REQUIRED'),
        ({'source': 'a.mkv', 'start': 1, 'end': 3.12}, 'EDIT_MATERIAL_ALREADY_USED'),
        ({'start': -1, 'end': 1.12}, 'EDIT_TIME_INVALID'),
        ({'start': '0', 'end': 2.12}, 'EDIT_TIME_INVALID'),
        ({'gain_db': 40}, 'EDIT_GAIN_INVALID'),
        ({'gain_db': '6'}, 'EDIT_GAIN_INVALID'),
        ({'gain_db': float('nan')}, 'EDIT_GAIN_INVALID'),
        ({'gain_db': -3}, 'EDIT_CHANGES_NOTHING'),
        ({'speed': 1}, 'EDIT_CHANGES_NOTHING'),
        ({'speed': 1.5}, 'EDIT_LENGTH_CHANGED'),
        ({'speed': 3}, 'EDIT_SPEED_INVALID'),
        ({'mute': True}, 'EDIT_FIELD_UNSUPPORTED'),
    ],
)
def test_clip_edits_the_runtime_would_refuse_are_refused_with_a_way_out(change, code):
    refused({'edits': [{'clip_id': 'c2', 'set': change}]}, code, clips=['c2'])


def test_a_length_that_is_no_round_decimal_can_be_kept():
    document = copy.deepcopy(DOCUMENT)
    document['plan']['fps'] = '30000/1001'
    document['plan']['clips'][1].update(start=0, end=1001 / 300)  # 100 frames
    targets = {'clip_ids': ['c2'], 'caption_ids': [], 'audio_ids': [], 'tracks': []}
    options = judgments.options(
        choose_node(material_seconds={'a.mkv': 9.0, 'd.mkv': 20.0}), {'targets': targets, 'document': document}
    )

    def keeps(start, end):
        answer = {'edits': [{'clip_id': 'c2', 'set': {'source': 'd.mkv', 'start': start, 'end': end}}]}
        return judgments.validate('choose', options, answer) == answer

    assert keeps(0, 1001 / 300) and keeps(10, 13.336667) and keeps(1001 / 300, 2002 / 300)
    for end in (13.3366, 13.3367, 13.34):
        with pytest.raises(judgments.JudgmentError, match='EDIT_LENGTH_CHANGED'):
            keeps(10, end)


def test_the_same_length_is_as_many_output_frames():
    frame, half = Fraction(1, 30), Fraction(1, 60)
    assert judgments.same_length(2 * frame, 2 * frame + Fraction(1, 10**7), 30)
    assert not judgments.same_length(frame + half, frame + half - Fraction(1, 10**7), 30)  # 2 frames and 1
    assert not judgments.same_length(2 * frame, 3 * frame, 30) and not judgments.same_length(1, 1 + frame / 100, 30)


def test_same_length_counts_playing_time_at_the_clips_speed():
    good = {'edits': [{'clip_id': 'c3', 'set': {'source': 'd.mkv', 'start': 0, 'end': 3}}]}
    assert judgments.validate('choose', offered(clips=['c3']), good) == good
    refused(
        {'edits': [{'clip_id': 'c3', 'set': {'source': 'd.mkv', 'start': 0, 'end': 2}}]},
        'EDIT_LENGTH_CHANGED',
        clips=['c3'],
    )
    free = offered(clips=['c3'], policy=None)
    assert judgments.validate('choose', free, {'edits': [{'clip_id': 'c3', 'set': {'end': 4}}]})


@pytest.mark.parametrize(
    'edit, code',
    [
        ({'clip_id': 'c1', 'set': {'gain_db': 3}}, 'EDIT_OUTSIDE_AUTHORIZED_TARGETS'),
        ({'clip_id': 'c2', 'caption_id': 'k1', 'set': {'text': 'x'}}, 'JUDGMENT_ANSWER_INVALID'),
        ({'clip_id': 'c2', 'set': {}}, 'JUDGMENT_ANSWER_INVALID'),
        ({'clip_id': 'c2'}, 'JUDGMENT_ANSWER_INVALID'),
        ('c2', 'JUDGMENT_ANSWER_INVALID'),
        ({'caption_id': 'k1', 'set': {'text': ' '}}, 'EDIT_CAPTION_INVALID'),
        ({'caption_id': 'k1', 'set': {'text': '你好'}}, 'EDIT_CHANGES_NOTHING'),
        ({'caption_id': 'k1', 'set': {'text': '好', 'start': 1}}, 'EDIT_CAPTION_INVALID'),
        ({'audio_id': 'music', 'set': {'gain_db': -8}}, 'EDIT_CHANGES_NOTHING'),
        ({'audio_id': 'music', 'set': {'mute': True}}, 'EDIT_AUDIO_INVALID'),
    ],
)
def test_edits_outside_the_targets_or_the_shape_are_refused(edit, code):
    refused({'edits': [edit]}, code, clips=['c2'], captions=['k1'], audio=['music'])


def test_the_same_target_is_not_edited_twice():
    edit = {'audio_id': 'music', 'set': {'gain_db': -12}}
    refused({'edits': [edit, copy.deepcopy(edit)]}, 'EDIT_TARGET_REPEATED', audio=['music'])


@pytest.mark.parametrize('answer', [None, [], {}, {'edits': []}, {'edits': 'none'}])
def test_an_answer_without_edits_is_refused(answer):
    refused(answer, 'JUDGMENT_ANSWER_INVALID', clips=['c2'])


@pytest.mark.parametrize(
    'answer, code',
    [
        ({'clip_ids': ['c9']}, 'JUDGMENT_ANSWER_NOT_OFFERED'),
        ({'clip_ids': ['k1']}, 'JUDGMENT_ANSWER_NOT_OFFERED'),
        ({}, 'JUDGMENT_ANSWER_NOT_OFFERED'),
        ({'clip_ids': 'c1'}, 'JUDGMENT_ANSWER_INVALID'),
        ({'clip_ids': [2]}, 'JUDGMENT_ANSWER_INVALID'),
        ({'clips': ['c1']}, 'JUDGMENT_ANSWER_INVALID'),
        ('c1', 'JUDGMENT_ANSWER_INVALID'),
    ],
)
def test_locate_names_only_what_the_work_holds(answer, code):
    node = {'id': 'l', 'op': 'locate', 'params': {}}
    rows = judgments.options(node, {'document': DOCUMENT})
    with pytest.raises(judgments.JudgmentError) as caught:
        judgments.validate('locate', rows, answer)
    assert caught.value.code == code and caught.value.fix
    assert judgments.validate('locate', rows, {'audio_ids': ['music']}) == {
        'clip_ids': [],
        'caption_ids': [],
        'audio_ids': ['music'],
        'tracks': [],
    }


def test_locate_says_when_a_caption_is_seen_and_where_a_track_is_heard():
    captions = {
        'k1': {'clip_id': 'c1', 'start': 2.5, 'end': 3.5, 'text': '压在第二段上'},
        'k2': {'clip_id': 'c1', 'start': 1, 'end': 2.02, 'text': '第一段'},
    }
    rows = judgments.options(
        {'id': 'l', 'op': 'locate', 'params': {}}, {'document': {**DOCUMENT, 'captions': captions}}
    )
    assert [(r['id'], r['position']) for r in rows if r['kind'] == 'clip'] == [('c1', 1), ('c2', 2), ('c3', 3)]
    assert [r for r in rows if r['kind'] == 'caption'] == [
        {'id': 'k2', 'kind': 'caption', 'position': 1, 'from_seconds': 1.0, 'to_seconds': 2.02, 'text': '第一段'},
        {'id': 'k1', 'kind': 'caption', 'position': 2, 'from_seconds': 2.5, 'to_seconds': 3.5, 'text': '压在第二段上'},
    ]
    # c2 plays 2 to 4.12 s and the music 2 to 6 s
    assert rows[-1] == {'id': 'music', 'kind': 'audio', 'role': 'music', 'positions': [2, 3]}


def test_options_without_ids_and_unknown_judgments_are_refused():
    for rows in ([], ['a'], [{'name': 'x'}], None):
        with pytest.raises(judgments.JudgmentError, match='JUDGMENT_OPTIONS_INVALID'):
            judgments.options({'op': 'select'}, {'options': rows})
    with pytest.raises(judgments.JudgmentError, match='JUDGMENT_UNSUPPORTED'):
        judgments.validate('guess', [], {})


def test_one_answer_cannot_put_the_same_footage_into_two_segments():
    both = [{'clip_id': c, 'set': {'source': 'd.mkv', 'start': a, 'end': a + 2}} for c, a in (('c1', 0), ('c3', 1))]
    refused({'edits': both}, 'EDIT_MATERIAL_ALREADY_USED', clips=['c1', 'c3'], policy=None)
    both[1]['set'].update(start=2, end=4)
    options = offered(clips=['c1', 'c3'], policy=None)
    assert judgments.validate('choose', options, {'edits': both}) == {'edits': both}
    both[1]['set'].update(start=1, end=3)
    allowed = {**DOCUMENT, 'plan': {**DOCUMENT['plan'], 'allow_source_reuse': True}}
    targets = {'clip_ids': ['c1', 'c3'], 'caption_ids': [], 'audio_ids': [], 'tracks': []}
    options = judgments.options(choose_node(policy=None), {'targets': targets, 'document': allowed})
    assert judgments.validate('choose', options, {'edits': both}) == {'edits': both}
