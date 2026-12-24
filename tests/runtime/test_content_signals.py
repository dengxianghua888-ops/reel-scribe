"""runtime/content_signals.py: rule signals (numbers with units, spec pairs) and validated model observations."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import content_signals as cs  # noqa: E402


def transcript(text, per_char=0.2):
    """One word per character (as faster-whisper often splits Chinese), 0.2 s each."""
    return {
        'schema': 'word-transcript/1',
        'words': [
            {
                'id': f'w{i:03d}',
                'text': c,
                'start': round(i * per_char, 3),
                'end': round(i * per_char + per_char * 0.9, 3),
            }
            for i, c in enumerate(text)
        ],
    }


def rule(text):
    signals, report = cs.rule_signals(transcript(text), 'talk')
    return signals, report


@pytest.mark.parametrize(
    'text, value, unit, kind, approximate',
    [
        ('这台手机重187克', '187', '克', 'measure', False),
        ('电池5000毫安时', '5000', '毫安时', 'measure', False),
        ('售价3,999元', '3,999', '元', 'money', False),
        ('增长了15%', '15', '%', 'percent', False),
        ('百分之三十的人', '30', '%', 'percent', False),
        ('大约百分之十五左右', '15', '%', 'percent', True),
        ('百分之三十多的人', '三十多', '%', 'percent', True),
        ('跑了一百八十七公里', '187', '公里', 'measure', False),
        ('已经三十多年了', '三十多', '年', 'time', True),
        ('大约5公斤', '5', '公斤', 'measure', True),
        ('来了3万人', '3', '万人', 'count', False),
        ('融资5亿元', '5亿', '元', 'money', False),
        ('售价一点五万元', '15000', '元', 'money', False),
        ('售价一万五元', '15000', '元', 'money', False),
        ('三千五块钱', '3500', '块钱', 'money', False),
    ],
)
def test_numbers_with_units(text, value, unit, kind, approximate):
    signals, _ = rule(text)
    numeric = [s for s in signals if s['type'] == 'numeric']
    assert len(numeric) == 1
    fields = numeric[0]['fields']
    assert (fields['value'], fields['unit'], fields['kind'], fields['approximate']) == (value, unit, kind, approximate)
    assert numeric[0]['source'] == 'rule' and numeric[0]['confidence'] <= (0.7 if approximate else 1.0)


@pytest.mark.parametrize(
    'text, reason',
    [
        ('我2023年来到这里', 'date'),
        ('那是90年代的事', 'date'),
        ('第3个问题', 'ordinal'),
        ('一个人', 'generic-count'),
        ('有一天', 'generic-count'),
        ('一度很难', 'generic-count'),
        ('两个办法', 'generic-count'),
        ('七八个人', 'unparsed'),
    ],
)
def test_dates_ordinals_and_everyday_counts_are_not_figures(text, reason):
    signals, report = rule(text)
    assert not signals and report['skipped'][reason] == 1


def test_each_occurrence_is_its_own_signal_with_word_ids_and_source_times():
    signals, _ = rule('续航12小时，我再说一遍，续航12小时')
    numeric = [s for s in signals if s['type'] == 'numeric']
    assert [s['evidence']['word_ids'] for s in numeric] == [
        ['w002', 'w003', 'w004', 'w005'],
        ['w015', 'w016', 'w017', 'w018'],
    ]
    assert numeric[0]['evidence']['source_range_ms'] == [400, 1180] and numeric[0]['evidence']['source_id'] == 'talk'


def test_spec_pairs_need_a_known_attribute_and_read_from_to():
    signals, report = rule('重量187克，续航从8小时提升到12小时，价格是3999元，我买了3台')
    pairs = [s for s in signals if s['type'] == 'spec_pair']
    assert [(p['fields']['label'], p['fields']['value'], p['fields']['unit']) for p in pairs] == [
        ('重量', '187', '克'),
        ('续航', '8 → 12', '小时'),
        ('价格', '3999', '元'),
    ]
    assert [p['fields']['index'] for p in pairs] == [0, 1, 2] and report['spec_pair'] == 3
    assert pairs[1]['text'] == '续航从8小时提升到12小时'
    assert not any(s['type'] == 'spec_pair' and '台' in s['text'] for s in signals), 'a count is not a spec'


def test_a_range_across_two_units_keeps_each_unit():
    signals, _ = rule('重量从1公斤降到800克')
    pair = next(s for s in signals if s['type'] == 'spec_pair')
    assert (pair['fields']['value'], pair['fields']['unit']) == ('1公斤 → 800克', '')
    assert pair['text'] == '重量从1公斤降到800克'


@pytest.mark.parametrize(
    'text, value, shown',
    [
        ('温度-5摄氏度', '-5', '-5摄氏度'),
        ('今天零下5摄氏度', '-5', '零下5摄氏度'),
        ('收益为-15%', '-15', '-15%'),
        ('亏损负3%', '-3', '负3%'),
        ('零下十五度', '-15', '零下十五度'),
        ('利润负百分之十五', '-15', '负百分之十五'),
        ('增速为-百分之3', '-3', '-百分之3'),
    ],
)
def test_a_negative_quantity_keeps_its_sign(text, value, shown):
    numeric = next(s for s in rule(text)[0] if s['type'] == 'numeric')
    assert (numeric['fields']['value'], numeric['text']) == (value, shown) and numeric['fields']['number'] < 0


def test_a_dash_between_numbers_is_not_a_minus():
    assert [s['fields']['value'] for s in rule('温度5-10度')[0] if s['type'] == 'numeric'] == ['10']
    assert [s['fields']['value'] for s in rule('负责3个人')[0] if s['type'] == 'numeric'] == ['3']


def test_full_width_digits_are_read():
    signals, _ = rule('重量１８７克')
    assert signals[0]['fields']['value'] == '187'


@pytest.mark.parametrize(
    'text, value',
    [
        ('一百八十七', 187),
        ('三亿五千万', 350_000_000),
        ('一点五', 1.5),
        ('二零二三', 2023),
        ('十二', 12),
        ('一万两千', 12_000),
        ('七八', None),
        ('两百', 200),
        ('一点五万', 15_000),
        ('三点二亿', 320_000_000),
        ('一万五', 15_000),
        ('三千五', 3500),
        ('一千二百五', 1250),
        ('一万零五', 10_005),
        ('十五', 15),
    ],
)
def test_chinese_numerals(text, value):
    assert cs.cn_number(text) == value


@pytest.mark.parametrize('text', ['这个一点五百万元', '售价1点5万元'])
def test_the_tail_of_a_numeral_is_never_read_as_the_amount(text):
    """When the pattern cannot take a spoken amount whole, the match must not restart after 点 and report only the tail
    (五百万元 or 5万元): a figure on screen would then be wrong. It is skipped as unparsed instead."""
    signals, report = rule(text)
    assert not [s for s in signals if s['type'] == 'numeric'] and report['skipped']['unparsed'] == 1


def test_sentences_split_at_punctuation_and_pauses():
    words = [
        {'id': 'a', 'text': '我们', 'start': 0.0, 'end': 0.3},
        {'id': 'b', 'text': '开始。', 'start': 0.35, 'end': 0.7},
        {'id': 'c', 'text': '然后', 'start': 0.75, 'end': 1.0},
        {'id': 'd', 'text': '停', 'start': 1.8, 'end': 2.0},
    ]
    assert cs.sentences(words) == [(0, 1), (2, 2), (3, 3)]


# ---------------------------------------------------------------- model observations


def answer(observations, sha='0' * 64, identity='test-model 1'):
    return {
        'schema': 'content-observations/1',
        'transcript_sha256': sha,
        'model_identity': identity,
        'observations': observations,
    }


def test_observations_bind_to_contiguous_known_words():
    t = transcript('其实我觉得最重要的是不烫手')
    obs = [
        {'type': 'turn', 'word_ids': ['w000', 'w001'], 'confidence': 0.8},
        {'type': 'claim', 'word_ids': [f'w{i:03d}' for i in range(2, 13)], 'confidence': 0.75},
        {'type': 'claim', 'word_ids': ['w002', 'w004'], 'confidence': 0.9},
        {'type': 'emphasis_word', 'word_ids': ['w010', 'w011', 'w012'], 'confidence': 1.4},
        {'type': 'numeric', 'word_ids': ['w001'], 'confidence': 0.9},
        {'type': 'quote', 'word_ids': ['w999'], 'confidence': 0.9},
        {'type': 'turn', 'word_ids': ['w000', 'w001'], 'confidence': 0.6},
        {'type': 'emotion_peak', 'word_ids': ['w011', 'w012'], 'confidence': 0.7, 'fields': {'arousal': 0.8, 'x': [1]}},
    ]
    signals, issues = cs.validate_observations(answer(obs), t, '0' * 64, 'talk')
    assert [(s['id'], s['type'], s['text']) for s in signals] == [
        ('obs-001', 'turn', '其实'),
        ('obs-002', 'claim', '我觉得最重要的是不烫手'),
        ('obs-003', 'emotion_peak', '烫手'),
    ]
    assert all(s['source'] == 'model' and s['model_identity'] == 'test-model 1' for s in signals)
    assert signals[1]['evidence'] == {
        'source_id': 'talk',
        'word_ids': [f'w{i:03d}' for i in range(2, 13)],
        'source_range_ms': [400, 2580],
    }
    assert signals[2]['fields'] == {'arousal': 0.8}
    assert [i['problem'] for i in issues] == [
        'word IDs are not one contiguous run in transcript order',
        'confidence must be a number in 0..1',
        "type 'numeric' is not a model observation type",
        'unknown or missing word IDs',
        'duplicate',
    ]


@pytest.mark.parametrize(
    'doc, code',
    [
        ({'schema': 'other'}, 'OBSERVATIONS_SCHEMA'),
        (answer([], sha='1' * 64), 'OBSERVATIONS_TRANSCRIPT_MISMATCH'),
        (answer([], identity='<你的模型名与版本>'), 'OBSERVATIONS_MODEL_IDENTITY_REQUIRED'),
        (answer([], identity=''), 'OBSERVATIONS_MODEL_IDENTITY_REQUIRED'),
    ],
)
def test_answers_for_another_transcript_or_without_a_model_are_refused(doc, code):
    with pytest.raises(cs.SignalError, match=code):
        cs.validate_observations(doc, transcript('你好'), '0' * 64, 'talk')


def test_the_prompt_lists_every_word_id_and_the_transcript_hash():
    t = transcript('我们开始。然后讲参数')
    text = cs.observation_prompt(t, 'ab' * 32)
    assert all(f'[{w["id"]}]' in text for w in t['words']) and 'ab' * 32 in text
    assert '[w004]。' in text.splitlines()[-2] or '[w004]。' in text, 'sentence lines keep the word text'


@pytest.mark.parametrize(
    'stdout',
    [
        json.dumps(answer([])),
        json.dumps({'type': 'result', 'result': '好的：\n```json\n' + json.dumps(answer([])) + '\n```'}),
        '分析如下\n' + json.dumps(answer([])) + '\n',
    ],
)
def test_host_answers_are_found_in_plain_wrapped_or_chatty_output(stdout):
    assert cs.parse_answer(stdout)['schema'] == 'content-observations/1'


def test_extract_combines_rules_and_observations():
    t = transcript('重量187克其实很轻')
    signals, report = cs.extract(
        t, '0' * 64, 'talk', answer([{'type': 'turn', 'word_ids': ['w006', 'w007'], 'confidence': 0.7}])
    )
    assert {s['type'] for s in signals} == {'numeric', 'spec_pair', 'turn'}
    assert report['model']['kept'] == 1 and report['numeric'] == 1
    alone, report = cs.extract(t, '0' * 64, 'talk')
    assert {s['type'] for s in alone} == {'numeric', 'spec_pair'} and report['model']['model_identity'] is None
