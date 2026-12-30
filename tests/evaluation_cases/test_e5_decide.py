"""The E5 decision rules on made-up batches: 40 tasks x 2 arms x 3 repeats."""

import importlib.util
import json
from pathlib import Path
import random

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('e5_decide', ROOT / 'evals/tasks/e5/decide.py')
decide = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(decide)
SPEECH, LOCAL = 'raven-speech-edit', 'raven-local-revision'
S = [t for t in decide.TASKS if t.startswith('S')]


@pytest.fixture
def batch(tmp_path):
    def build(model, failures=None, printed='', tasks=None, repeats=3, name=None):
        """failures: {(arm, task): how many of its runs fail}; printed: what the first no-card run shows."""
        folder, runs, verdicts = tmp_path / (name or model), [], []
        for arm in ('with-card', 'no-card'):
            for task in tasks or decide.TASKS:
                for repeat in range(1, repeats + 1):
                    run = folder / 'runs' / task / arm / f'r{repeat}'
                    (run / 'work').mkdir(parents=True)
                    (run / 'stdout.txt').write_text(
                        printed if (arm, task, repeat) == ('no-card', 'S01', 1) else '', encoding='utf-8'
                    )
                    key = {'arm': arm, 'task': task, 'repeat': repeat}
                    runs.append(
                        {
                            **key,
                            'status': 'completed',
                            'fixed': {'model': model},
                            'workdir': str((run / 'work').relative_to(folder)),
                        }
                    )
                    verdicts.append(
                        {**key, 'pass': repeat > (failures or {}).get((arm, task), 0), 'locked_violation': False}
                    )
        for name, rows in (('runs', runs), ('verdicts', verdicts)):
            (folder / f'{name}.jsonl').write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
        return folder

    return build


def votes(card, with_card, same, no_card):
    return {t: {'with-card': with_card, 'same': same, 'no-card': no_card} for t in decide.BLIND[card]}


def fails(arm, n=6, runs=2):
    return {(arm, t): runs for t in S[:n]}


def test_a_positive_result_waits_for_the_reviewers_and_can_be_overruled_by_them(batch):
    models = [decide.read_model(batch('g', fails('no-card')))]
    assert models[0][SPEECH]['difference'] == pytest.approx(0.2) and models[0][LOCAL]['finding'] == 'not-significant'
    for choices, decision, look in (
        (None, 'positive-needs-blind-review', False),
        (votes(SPEECH, 2, 1, 2), 'measured-positive', False),
        (votes(SPEECH, 1, 1, 3), 'keep-without-extending', True),
    ):
        result = decide.decide_card(SPEECH, models, choices)
        assert (result['decision'], result['look_at_each_task']) == (decision, look)


def test_a_harmful_card_is_rewritten_then_retired(batch):
    models = [decide.read_model(batch('g', fails('with-card')))]
    assert decide.decide_card(SPEECH, models)['decision'] == 'rewrite-and-retest'
    assert decide.decide_card(SPEECH, models, votes(SPEECH, 1, 1, 3), retest=True)['decision'] == 'retire'
    overruled = decide.decide_card(SPEECH, models, votes(SPEECH, 4, 0, 1), retest=True)
    assert overruled['decision'] == 'keep-without-extending' and overruled['look_at_each_task']


def test_the_weaker_model_decides(batch):
    good, flat, bad = (
        decide.read_model(batch(name, f)) for name, f in (('g', fails('no-card')), ('f', {}), ('b', fails('with-card')))
    )
    assert decide.decide_card(SPEECH, [good, flat])['decision'] == 'keep-without-extending'
    assert decide.decide_card(SPEECH, [good, bad])['decision'] == 'rewrite-and-retest'


def test_a_no_card_run_that_read_a_card_stops_the_decision(batch):
    card = (ROOT / 'evals/tasks/e5/cards' / f'{SPEECH}.md').read_text(encoding='utf-8')
    codex = json.dumps({'type': 'item.completed', 'item': {'type': 'command_execution', 'aggregated_output': card}})
    claude = json.dumps({'message': {'content': [{'type': 'tool_result', 'content': json.dumps({'body': card})}]}})
    for n, printed in enumerate((codex, claude)):
        with pytest.raises(SystemExit, match='CARD_READ_IN_NO_CARD_RUN.*S01 r1'):
            decide.read_model(batch(f'm{n}', printed=printed))
    entry = (ROOT / 'registry/entry-slim.md').read_text(encoding='utf-8')
    decide.read_model(
        batch('entry', printed=json.dumps({'text': entry + (ROOT / 'registry/router.md').read_text(encoding='utf-8')}))
    )


def test_round_one_stops_only_a_card_that_every_run_passed_with_and_without(batch):
    first = decide.round_one(decide.read_model(batch('g', fails('no-card', 1, 1), repeats=1), 1))['cards']
    assert first[LOCAL]['next'] == 'stop-nothing-left-to-find' and first[SPEECH]['next'] == 'run-the-other-rounds'
    assert first[SPEECH]['tasks_that_differ'] == {'S01': 1}
    both = {(arm, 'S01'): 1 for arm in ('with-card', 'no-card')}  # the same task fails in both arms: still open
    folder = batch('h', both, tasks=S, repeats=1)
    assert decide.round_one(decide.read_model(folder, 1))['cards'][SPEECH]['next'] == 'run-the-other-rounds'
    with pytest.raises(SystemExit, match='RUNS_INCOMPLETE'):  # one round is not a finished batch
        decide.read_model(folder)


def test_each_card_can_have_a_batch_of_its_own(batch):
    rest = [t for t in decide.TASKS if t not in S]
    speech, local = batch('g', fails('no-card'), tasks=S, name='speech'), batch('g', tasks=rest, name='local')
    together = decide.by_model([speech, local])
    assert together == [decide.read_model(batch('g', fails('no-card'), name='both'))]
    assert decide.by_model([speech]) == [{'model': 'g', SPEECH: together[0][SPEECH]}]
    with pytest.raises(SystemExit, match='SAME_MODEL_TWICE'):
        decide.by_model([speech, speech])
    with pytest.raises(SystemExit, match='CARDS_DIFFER'):
        decide.by_model([speech, local, batch('m', tasks=S, name='other')])


def test_missing_runs_and_reviews_are_refused(batch):
    folder = batch('g')
    rows = (folder / 'runs.jsonl').read_text(encoding='utf-8').splitlines()
    (folder / 'runs.jsonl').write_text('\n'.join(rows[1:]), encoding='utf-8')
    with pytest.raises(SystemExit, match='RUNS_INCOMPLETE'):
        decide.read_model(folder)
    with pytest.raises(SystemExit, match='BLIND_INCOMPLETE'):
        decide.blind_rate(SPEECH, votes(SPEECH, 2, 1, 1))


def test_the_interval_is_the_bootstrap_worked_out_in_full():
    values = [2, 1, 0, 0, 1, -1, 0, 3, 0, 1]
    rng = random.Random(1)
    means = sorted(sum(rng.choices(values, k=10)) / 30 for _ in range(20000))
    assert decide.interval(values, 3) == pytest.approx([means[500], means[19500]], abs=0.034)
    assert decide.interval([0] * 20, 3) == [0, 0] and decide.interval([3] * 20, 3) == [1, 1]


def test_reviewers_only_see_tasks_whose_right_answer_changes_the_video():
    e2_tasks = {
        t['id']: t
        for t in json.loads((ROOT / 'evals/tasks/e2-revision/tasks.json').read_text(encoding='utf-8'))['tasks']
    }
    for card, chosen in decide.BLIND.items():
        assert len(set(chosen)) == 10
        for task in map(decide.TASKS.get, chosen):
            judge = e2_tasks[task['e2_task']]['judge'] if task['judge'] == 'e2' else task['judge']
            assert task['card'] == card and (judge if isinstance(judge, str) else judge['kind']) not in (
                'no-change',
                'drilldown',
            )
