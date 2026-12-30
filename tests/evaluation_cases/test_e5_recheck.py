"""The recheck after E5: its two manifests and how its runs are read, on made-up batches."""

import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('e5_recheck', ROOT / 'evals/tasks/e5/recheck.py')
recheck = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(recheck)


def manifest(name):
    return json.loads((ROOT / f'evals/prereg/{name}.manifest.json').read_text(encoding='utf-8'))


@pytest.fixture
def batch(tmp_path):
    def build(name, arm, tasks, bad=(), used=500_000, model='m'):
        folder = tmp_path / name
        folder.mkdir()
        keys = [{'arm': arm, 'task': t, 'repeat': r} for t in tasks for r in (1, 2)]
        usage = {'input_tokens': used - 1000, 'output_tokens': 1000}
        runs = [{**k, 'status': 'completed', 'fixed': {'model': model}, 'usage': usage} for k in keys]
        verdicts = [{**k, 'pass': (k['task'], k['repeat']) not in bad, 'locked_violation': False} for k in keys]
        for kind, rows in (('runs', runs), ('verdicts', verdicts)):
            (folder / f'{kind}.jsonl').write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
        return folder

    return build


CARDS = (*recheck.FIXED, *recheck.KEPT)


def test_the_manifests_hold_the_runs_the_reader_expects_and_the_e5_tasks_unchanged():
    tasks = {t['id']: t for n in ('E5-speech', 'E5-local') for t in manifest(n)['tasks']}
    for name, arm, wanted in (('E5-recheck', 'with-card', CARDS), ('E5-recheck-entry', 'entry', ('LR-X06',))):
        m = manifest(name)
        assert [a['id'] for a in m['arms']] == [arm] and m['repeats'] == recheck.REPEATS
        assert {t['id'] for t in m['tasks']} == set(wanted)
        assert all(t == tasks[t['id']] for t in m['tasks'])
        assert ('--attach' in m['host']['command']) == (arm == 'with-card')
        assert m['host']['command'].count('--withhold') == 2


def test_the_limits_stay_inside_what_was_approved():
    """The runner stops after the run that passes the limit, so one more run comes on top of each batch."""
    cards, entry = (manifest(n)['stop']['max_tokens'] for n in ('E5-recheck', 'E5-recheck-entry'))
    rows = [
        json.loads(line)
        for part in ('speech', 'local')
        for line in (ROOT / f'evals/reports/e5-20261228/{part}/runs.jsonl').read_text(encoding='utf-8').splitlines()
    ]
    largest = max(recheck.e2.tokens(r) for r in rows if r['task'] in CARDS and r['arm'] == 'with-card')
    assert largest < 1_500_000 and entry == 1_500_000
    assert cards + 1_500_000 + entry <= 19_000_000
    text = (ROOT / 'evals/prereg/E5-recheck.md').read_text(encoding='utf-8')
    assert '总上限 1,900 万' in text and '正常入口设 150 万；改后的卡设 1,600 万' in text


def test_a_clean_recheck(batch):
    out = recheck.read(batch('c', 'with-card', CARDS), batch('e', 'entry', ('LR-X06',)))
    assert out['faults_gone'] and out['nothing_lost'] and out['entry_asks'] and out['cheaper']
    assert out['passed']['S05 with-card'] == '2/2' and out['speech_tokens']['now'] == 500_000


@pytest.mark.parametrize('task,lost', [('S19', 'faults_gone'), ('S16', 'nothing_lost')])
def test_one_failed_run_is_enough_to_say_no(batch, task, lost):
    out = recheck.read(batch('c', 'with-card', CARDS, bad={(task, 2)}), batch('e', 'entry', ('LR-X06',)))
    assert [k for k in ('faults_gone', 'nothing_lost', 'entry_asks') if not out[k]] == [lost]


def test_the_entry_is_read_apart_from_the_card_and_the_old_cost_is_no_saving(batch):
    cards = batch('c', 'with-card', CARDS, used=recheck.before())
    out = recheck.read(cards, batch('e', 'entry', ('LR-X06',), bad={('LR-X06', 1)}))
    assert out['faults_gone'] and not out['entry_asks'] and not out['cheaper']


def test_missing_runs_and_mixed_models_give_no_result(batch):
    entry = batch('e', 'entry', ('LR-X06',))
    with pytest.raises(SystemExit, match='RUNS_INCOMPLETE'):
        recheck.read(batch('c', 'with-card', CARDS[:-1]), entry)
    with pytest.raises(SystemExit, match='MODELS_MIXED'):
        recheck.read(batch('d', 'with-card', CARDS, model='other'), entry)
