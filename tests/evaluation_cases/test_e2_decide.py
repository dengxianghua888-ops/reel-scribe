"""The E2 decision rules on made-up batches: 30 tasks x 3 tiers x 3 repeats for each of two models."""
import importlib.util
import json
import math
from pathlib import Path
import sqlite3

import pytest

SPEC = importlib.util.spec_from_file_location(
    'e2_decide', Path(__file__).resolve().parents[2] / 'evals/tasks/e2-revision/decide.py')
decide = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(decide)
ARMS = ('atomic', 'composite', 'drilldown')


def codex(calls):
    return '\n'.join(json.dumps({'type': kind, 'item': {'id': f'i{n}', 'type': 'mcp_tool_call', 'server': decide.SERVER,
                                                        'tool': tool, 'arguments': arguments}})
                     for n, (tool, arguments) in enumerate(calls) for kind in ('item.started', 'item.completed'))


def claude(calls):
    return '\n'.join(json.dumps({'type': 'assistant', 'message': {'content': [
        {'type': 'tool_use', 'id': f't{n}', 'name': f'mcp__{decide.SERVER}__{tool}', 'input': arguments}]}})
        for n, (tool, arguments) in enumerate(calls))


def request(operation, **fields):
    return 'run_operation', {'request': {'operation': operation, **fields}}


READ, EDIT = ('work_read', {}), ('edit_apply', {'op': 'set_clip'})
DIRECT = [request('work-version', action='read'), request('timeline-revise'), request('work-version', action='commit')]


@pytest.fixture
def batch(tmp_path):
    def build(model, failed=(), violated=(), calls=None, status=None, drop=0):
        """failed / violated: (arm, task) pairs, wrong in the first repeat; calls: {arm: calls of every run}."""
        folder = tmp_path / model
        calls = {'atomic': DIRECT, 'composite': [READ, EDIT], 'drilldown': [READ, EDIT], **(calls or {})}
        runs, verdicts = [], []
        for arm in ARMS:
            for task in decide.TASKS:
                for repeat in (1, 2, 3):
                    run = folder / 'runs' / task / arm / f'r{repeat}'
                    (run / 'work').mkdir(parents=True)
                    (run / 'stdout.txt').write_text((claude if model == 'c' else codex)(calls[arm]), encoding='utf-8')
                    first, key = repeat == 1, {'arm': arm, 'task': task, 'repeat': repeat}
                    runs.append({**key, 'status': (status or {}).get((arm, task), 'completed') if first else 'completed',
                                 'fixed': {'model': model}, 'workdir': str((run / 'work').relative_to(folder))})
                    verdicts.append({**key, 'pass': not (first and (arm, task) in failed),
                                     'locked_violation': first and (arm, task) in violated})
        for name, rows in (('runs', runs), ('verdicts', verdicts[drop:])):
            (folder / f'{name}.jsonl').write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
        return folder
    return build


def result(*folders):
    return decide.decide([decide.read_model(f) for f in folders])


def test_half_the_calls_and_no_task_lost_adopts_drilldown_on_a_tie(batch):
    out = result(batch('g'), batch('c'))
    row = out['comparisons']['composite']['g']
    assert (row['base_mean_write_calls'], row['mean_write_calls'], row['fewer_calls']) == (2, 1, 0.5)
    assert out['decision'] == 'adopt-drilldown' and out['release_gate']['passed']


def test_a_read_through_invoke_is_not_a_write(batch):
    more = {'drilldown': [READ, EDIT, ('invoke', {'tool': 'work_list'})]}
    assert result(batch('g', calls=more), batch('c', calls=more))['decision'] == 'adopt-drilldown'


def test_calls_through_invoke_count_and_can_cost_a_tier_its_place(batch):
    more = {'drilldown': [READ, EDIT, ('invoke', {'tool': 'edit_apply', 'arguments': {}})]}
    out = result(batch('g', calls=more), batch('c', calls=more))
    assert out['comparisons']['drilldown']['g']['mean_write_calls'] == 2 and out['decision'] == 'adopt-composite'


def test_one_violation_in_one_model_rules_a_tier_out(batch):
    out = result(batch('g', violated=[('drilldown', 'T01')]), batch('c'))
    assert not out['comparisons']['drilldown']['g']['rule_1'] and out['decision'] == 'adopt-composite'


def test_one_lost_task_in_the_weaker_model_keeps_direct_calls(batch):
    lost = [('composite', 'T04'), ('drilldown', 'T04')]
    out = result(batch('g', failed=lost), batch('c'))
    assert out['comparisons']['composite']['g']['difference_lower_95'] < decide.MARGIN
    assert out['comparisons']['composite']['c']['rule_2'] and out['decision'] == 'keep-atomic'


def test_a_clear_gain_needs_no_fewer_calls(batch):
    same = {'composite': [EDIT, EDIT], 'drilldown': [EDIT, EDIT]}
    base_fails = [('atomic', t) for t in decide.REGULAR[:5]]
    assert result(batch('g', failed=base_fails, calls=same), batch('c', failed=base_fails, calls=same))['decision'] == 'adopt-drilldown'
    assert result(batch('h', failed=base_fails[:4], calls=same), batch('i', failed=base_fails, calls=same))['decision'] == 'keep-atomic'


def test_worse_on_exceptions_means_rewording_and_x07_x08_do_not_decide_it(batch):
    gain = [('atomic', t) for t in decide.REGULAR[:9]]
    worse = gain + [(arm, 'X01') for arm in ('composite', 'drilldown')]
    out = result(batch('g', failed=worse), batch('c', failed=worse))
    assert out['decision'] == 'reword-tools-and-retest-exceptions' and out['retest'] == ['composite', 'drilldown']
    limited = gain + [(arm, 'X07') for arm in ('composite', 'drilldown')]
    assert result(batch('h', failed=limited), batch('i', failed=limited))['decision'] == 'adopt-drilldown'


def test_the_release_still_needs_four_calls_at_most_and_one_effect_per_edit(batch):
    five = {'atomic': DIRECT * 5, 'composite': [EDIT] * 5, 'drilldown': [EDIT] * 5}
    folder = batch('g', calls=five)
    store = sqlite3.connect(folder / 'runs/T01/drilldown/r2/work/work.sqlite3')
    store.execute('CREATE TABLE revisions(message TEXT)')
    store.executemany('INSERT INTO revisions VALUES (?)', [('初版',), ('set_clip（edit tg-1）',), ('set_clip（edit tg-1）',), ('x（edit tg-2）',)])
    store.commit()
    store.close()
    out = result(folder, batch('c'))
    gate = out['release_gate']
    assert out['decision'] == 'adopt-drilldown' and not gate['passed']
    assert not gate['no_duplicate_writes'] and gate['tasks_over_4_calls'] == sorted(decide.REGULAR)


def test_an_unfinished_run_fails_its_task(batch):
    out = result(batch('g', status={('composite', 'T01'): 'timeout'}), batch('c'))
    assert out['comparisons']['composite']['g']['lost'] == 1 and out['by_status']['g']['composite'] == {'timeout': 1, 'completed': 89}


def test_calls_nobody_recorded_are_not_taken_as_fewer(batch):
    never_started = {('composite', 'T01'): 'setup-error'}
    folder = batch('g', status=never_started)
    runs = [json.loads(line) for line in (folder / 'runs.jsonl').read_text(encoding='utf-8').splitlines()]
    for run in runs:
        if (run['arm'], run['task']) == ('composite', 'T01'):
            run['status'] = 'setup-error'
    (folder / 'runs.jsonl').write_text('\n'.join(map(json.dumps, runs)), encoding='utf-8')
    row = result(folder, batch('c'))['comparisons']['composite']['g']
    assert row['fewer_calls'] is None and not row['rule_2']


def test_incomplete_or_repeated_input_is_refused(batch):
    with pytest.raises(SystemExit, match='VERDICTS_INCOMPLETE'):
        decide.read_model(batch('g', drop=1))
    with pytest.raises(SystemExit, match='SAME_MODEL_TWICE'):
        folder = batch('c')
        result(folder, folder)


def test_the_interval_holds_its_error_rate_with_30_tasks():
    """An arm that is truly 10 points worse must seldom pass as no worse; the plain Wald interval lets 18% through."""
    wrong = sum(math.comb(30, lost) * 0.1 ** lost * 0.9 ** (30 - lost) for lost in range(31)
                if decide.lower_bound(0, lost, 30) > decide.MARGIN)
    assert wrong < 0.05
    assert decide.lower_bound(0, 0, 30) == pytest.approx(-0.0866, abs=1e-4)
    assert decide.power(30, 0.05) < 0.5 < 0.8 < decide.power(60, 0.05)
