"""The E6 decision rules on made-up answers: one pack, B1-P and B1-A on up to 90 talks."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('e6_decide', ROOT / 'evals/e6/decide.py')
decide = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(decide)
PACK, PLAIN, AGENT = 'speech-spec-redline@0.1.0', decide.PLAIN, decide.AGENT
LETTERS = {'A': PACK, 'B': AGENT, 'C': PLAIN}
LETTER = {arm: letter for letter, arm in LETTERS.items()}
SPLIT = ('pack', 'pack', 'pack', 'same', 'baseline')  # 70% on every talk: the votes are not alike, so 56 are enough


def arm(failed=None, not_run=(), scheduled=2, same_cut=True):
    checks = {'status': 'FAILED' if failed else 'PASSED', 'failed': failed or {}, 'not_run': list(not_run)}
    return {'events': {'SCHEDULED': scheduled}, 'same_cut': same_cut, 'release_checks': {'B0': checks}}


@pytest.fixture
def run(tmp_path):
    def go(plain, agent, *, right=None, refuse=None, made=None, deviations=(), extra=()):
        """plain, agent: the five choices per talk against each; right: {arm: the two results}; refuse: {(talk index,
        arm): how many of five say no}; made: {talk index: {arm: record}}; extra: more answer lines."""
        ids = [f'talk{n:02d}' for n in range(max(len(plain), len(agent)))]
        for n, talk in enumerate(ids):
            folder = tmp_path / 'runs' / talk
            folder.mkdir(parents=True, exist_ok=True)
            arms = {PACK: arm(), PLAIN: arm(), **(made or {}).get(n, {})}
            manifest = {'arms': arms, 'deviations': list(deviations), 'definition': {'sha256': 'd'}}
            (folder / 'arms.json').write_text(json.dumps(manifest), encoding='utf-8')
            (folder / 'unblind.json').write_text(json.dumps(LETTERS), encoding='utf-8')
        rows = []
        for baseline, talks in ((PLAIN, plain), (AGENT, agent)):
            for n, choices in enumerate(talks):
                for v, choice in enumerate(choices):
                    sides = [LETTER[PACK], LETTER[baseline]][:: 1 if (n + v) % 2 else -1]
                    better = choice if choice == 'same' else PACK if choice == 'pack' else baseline
                    first = PACK if v % 2 else baseline  # the first version seen: the questions are about that one
                    rows.append(
                        {
                            'material': ids[n],
                            'viewer': f'{baseline}-{v}',
                            'left': sides[0],
                            'right': sides[1],
                            'better': 'same'
                            if better == 'same'
                            else 'left'
                            if LETTERS[sides[0]] == better
                            else 'right',
                            'publishable': {LETTER[a]: v >= (refuse or {}).get((n, a), 0) for a in (PACK, baseline)},
                            'correct': {LETTER[first]: (right or {}).get(first, [True, True])},
                        }
                    )
        (tmp_path / 'answers.jsonl').write_text('\n'.join(map(json.dumps, [*rows, *extra])), encoding='utf-8')
        prepared = {'materials': [{'id': i} for i in ids], 'per_pack': {PACK: {'ids': ids}}}
        (tmp_path / 'prepared.json').write_text(json.dumps(prepared), encoding='utf-8')
        return decide.decide(tmp_path / 'prepared.json', tmp_path / 'runs', tmp_path / 'answers.jsonl')[PACK]

    return go


def talks(n, *choices):
    return [choices or SPLIT] * n


EVEN = ('pack', 'pack', 'same', 'baseline', 'baseline')


def test_a_pack_preferred_to_both_is_the_default_after_the_first_24(run):
    found = run(talks(24), talks(24))
    assert found['decision'] == 'default' and found['materials'] == 24
    assert found['against_plain']['looks'][0]['win_rate'] == pytest.approx(0.7)


def test_a_pack_as_good_as_the_agent_goes_on_the_shelf_and_one_worse_does_not(run):
    assert run(talks(24), talks(24, *EVEN))['decision'] == 'limited-trial'  # 50%, no spread: above 45% at once
    worse = run(talks(56), talks(56, 'pack', 'same', 'same', 'baseline', 'baseline'))
    assert worse['decision'] == 'not-on-the-shelf' and worse['against_agent']['not_worse'] is False


def test_below_55_percent_after_24_stops_and_more_talks_do_not_open_it_again(run):
    found = run(talks(24, *EVEN) + talks(62, *['pack'] * 5), talks(86))
    assert found['decision'] == 'not-released' and found['materials'] == 24
    assert found['why'] == ['rule 2: not shown to be preferred to B1-P']


def test_an_open_result_asks_for_56_or_86_talks_by_how_alike_the_votes_are(run):
    alike = [['pack'] * 5, ['pack'] * 5, ['baseline'] * 5] * 8  # 67%, everyone agrees on each talk
    found = run(alike, talks(24))
    assert found['decision'] == 'more-materials' and found['against_plain']['needs'] == 86
    mixed = [SPLIT, EVEN] * 12  # 60%, about as much disagreement on one talk as between talks
    found = run(mixed, talks(24))
    assert found['decision'] == 'more-materials' and found['against_plain']['needs'] == 56
    assert run(mixed + talks(31), talks(24))['decision'] == 'more-materials', '55 are not 56'
    assert run(mixed + talks(32), talks(56))['decision'] == 'default'


def test_fewer_than_24_talks_decide_nothing(run):
    assert run(talks(23), talks(23))['decision'] == 'more-materials'


def test_the_technical_gate_comes_before_any_preference(run):
    fast = {'caption-reading-speed': 'cap004 9.6 字/秒'}
    found = run(talks(24), talks(24), made={3: {PACK: arm(fast)}, 5: {PACK: arm(fast), PLAIN: arm(fast)}})
    assert found['decision'] == 'not-released' and found['why'] == ['rule 1: the technical gate']
    assert found['technical_gate'] == {'talk03': fast} and found['failed_by_both'] == {'talk05': fast}
    for record in (arm(not_run=['true-peak']), arm(same_cut=False)):
        assert run(talks(24), talks(24), made={0: {PACK: record}})['decision'] == 'not-released'


def test_what_b1p_fails_on_the_same_talk_does_not_hold_the_pack_back(run):
    """Every version shares the talk and its captions: a fast speaker fails the reading speed on all of them."""
    fast, loud = {'caption-reading-speed': 'cap004 9.6 字/秒'}, {'true-peak': '0.2 dBTP'}
    found = run(talks(24), talks(24), made={5: {PACK: arm(fast), PLAIN: arm(fast)}, 7: {PLAIN: arm(loud)}})
    assert found['decision'] == 'default' and found['failed_by_both'] == {'talk05': fast}
    found = run(talks(24), talks(24), made={5: {PACK: arm({**fast, **loud}), PLAIN: arm(fast)}})
    assert found['decision'] == 'not-released' and found['technical_gate'] == {'talk05': loud}


def test_understanding_may_fall_five_points_and_no_more(run):
    found = run(talks(24), talks(24), right={PACK: [True, False]})
    assert found['why'] == ['rule 1: understood less than B1-P']
    assert found['questions_right'] == {PACK: 0.5, PLAIN: 1.0}


def test_undeliverable_may_be_five_points_more_often_and_no_more(run):
    """24 talks x 5 viewers: 6 answers are 5 points."""
    plain = {(n, PLAIN): 1 for n in range(2)}
    assert run(talks(24), talks(24), refuse={**plain, **{(n, PACK): 1 for n in range(8)}})['decision'] == 'default'
    found = run(talks(24), talks(24), refuse={**plain, **{(n, PACK): 1 for n in range(9)}})
    assert found['decision'] == 'not-released' and found['why'] == ['rule 3: undeliverable more often than B1-P']


def test_a_talk_without_a_component_is_left_out_and_the_next_one_taken(run):
    found = run(talks(25), talks(25), made={2: {PACK: arm(scheduled=0)}})
    assert found['decision'] == 'default' and list(found['left_out']) == ['talk02'] and found['materials'] == 24


@pytest.mark.parametrize(
    'change, code',
    (
        ({'better': 'A'}, 'UNKNOWN_CHOICE'),
        ({'right': 'B', 'left': 'C'}, 'NOT_A_COMPARISON'),
        ({'publishable': {'A': True}}, 'PUBLISHABLE_MISSING'),
        ({'viewer': 'B1-P-0'}, 'ANSWERED_TWICE'),
        ({'correct': {'A': [True]}}, 'QUESTIONS_INCOMPLETE'),
        ({}, 'TOO_MANY_VIEWERS'),
    ),
)
def test_answers_that_cannot_be_read_stop_the_decision(run, change, code):
    row = {'material': 'talk00', 'viewer': 'new', 'left': 'A', 'right': 'C', 'better': 'left'}
    row['publishable'] = {'A': True, 'C': True}
    with pytest.raises(SystemExit, match=code):
        run(talks(24), talks(24), extra=[{**row, **change}])


def test_a_viewer_answers_the_questions_once_for_a_talk(run):
    row = {'material': 'talk00', 'viewer': 'B1-A-0', 'left': 'A', 'right': 'C', 'better': 'left'}
    row.update(publishable={'A': True, 'C': True}, correct={'A': [True, True]})
    with pytest.raises(SystemExit, match='QUESTIONS_ASKED_TWICE'):
        run(talks(24), talks(24), extra=[row])


def test_versions_made_for_a_trial_are_refused(run):
    with pytest.raises(SystemExit, match='DEVIATIONS'):
        run(talks(24), talks(24), deviations=['Regular 代替 Medium'])


def test_the_looks_are_at_99_and_then_95_percent():
    votes = [[2, 2, 2, 1, 0], [2, 2, 1, 0, 0]] * 12
    scores = [sum(v) for v in votes]
    low99, low95 = (decide.e5.interval(scores, 10, tail)[0] for tail in (0.005, 0.025))
    assert low99 < low95 and decide.compare(votes)['looks'][0]['lower_99'] == low99
    assert decide.e5.interval(scores, 10) == decide.e5.interval(scores, 10, 0.025)


def test_how_often_a_good_pack_is_let_through_is_reported():
    table = decide.power(simulations=6)
    assert {k for row in table.values() for k in row} == {
        'rule 2',
        'rules 2 and 3, margin 0 points',
        'rules 2 and 3, margin 5 points',
    }
    assert table['no better than B1-P, as deliverable']['rule 2'] <= 0.5
