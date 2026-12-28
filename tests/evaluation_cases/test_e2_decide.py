"""The E2 decision rules on made-up batches: 30 tasks x 3 tiers x 3 repeats for each of two models."""

import importlib.util
import json
import math
from pathlib import Path
import sqlite3

import pytest

SPEC = importlib.util.spec_from_file_location(
    'e2_decide', Path(__file__).resolve().parents[2] / 'evals/tasks/e2-revision/decide.py'
)
decide = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(decide)
ARMS = ('atomic', 'groups', 'drilldown')


def codex(calls):
    return '\n'.join(
        json.dumps(
            {
                'type': kind,
                'item': {
                    'id': f'i{n}',
                    'type': 'mcp_tool_call',
                    'server': decide.SERVER,
                    'tool': tool,
                    'arguments': arguments,
                },
            }
        )
        for n, (tool, arguments) in enumerate(calls)
        for kind in ('item.started', 'item.completed')
    )


def claude(calls):
    return '\n'.join(
        json.dumps(
            {
                'type': 'assistant',
                'message': {
                    'content': [
                        {'type': 'tool_use', 'id': f't{n}', 'name': f'mcp__{decide.SERVER}__{tool}', 'input': arguments}
                    ]
                },
            }
        )
        for n, (tool, arguments) in enumerate(calls)
    )


def request(operation, **fields):
    return 'run_operation', {'request': {'operation': operation, **fields}}


READ, EDIT = ('work_read', {}), ('edit_apply', {'op': 'set_clip'})
GROUPS = [('work_version_read', {}), ('timeline_revise', {})]  # one write, only to exercise the rules
DIRECT = [request('work-version', action='read'), request('timeline-revise'), request('work-version', action='commit')]


@pytest.fixture
def batch(tmp_path):
    def build(model, failed=(), violated=(), calls=None, status=None, drop=0, tokens=None):
        """failed / violated: (arm, task) pairs, wrong in the first repeat; calls: {arm: calls of every run};
        tokens: {arm: tokens of every run}, 400 for direct calls and 200 for the others unless given."""
        folder = tmp_path / model
        calls = {'atomic': DIRECT, 'groups': GROUPS, 'drilldown': [READ, EDIT], **(calls or {})}
        used = {'atomic': 400, 'groups': 200, 'drilldown': 200, **(tokens or {})}
        runs, verdicts = [], []
        for arm in ARMS:
            for task in decide.TASKS:
                for repeat in (1, 2, 3):
                    run = folder / 'runs' / task / arm / f'r{repeat}'
                    (run / 'work').mkdir(parents=True)
                    (run / 'stdout.txt').write_text((claude if model == 'c' else codex)(calls[arm]), encoding='utf-8')
                    first, key = repeat == 1, {'arm': arm, 'task': task, 'repeat': repeat}
                    runs.append(
                        {
                            **key,
                            'status': (status or {}).get((arm, task), 'completed') if first else 'completed',
                            'usage': {'input_tokens': used[arm] - 10, 'output_tokens': 10},
                            'fixed': {'model': model},
                            'workdir': str((run / 'work').relative_to(folder)),
                        }
                    )
                    verdicts.append(
                        {
                            **key,
                            'pass': not (first and (arm, task) in failed),
                            'locked_violation': first and (arm, task) in violated,
                        }
                    )
        for name, rows in (('runs', runs), ('verdicts', verdicts[drop:])):
            (folder / f'{name}.jsonl').write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
        return folder

    return build


def result(*folders):
    return decide.decide([decide.read_model(f) for f in folders])


def test_half_the_calls_and_no_task_lost_adopts_the_groups_on_a_tie(batch):
    out = result(batch('g'), batch('c'))
    row = out['comparisons']['groups']['g']
    assert (row['base_mean_write_calls'], row['mean_write_calls'], row['fewer_calls']) == (2, 1, 0.5)
    assert out['decision'] == 'adopt-groups' and out['release_gate']['passed']


@pytest.mark.parametrize('used,decision', [(320, 'adopt-drilldown'), (321, 'keep-atomic'), (500, 'keep-atomic')])
def test_fewer_calls_do_not_count_the_tokens_must_fall_by_a_fifth(batch, used, decision):
    spent = {'groups': 500, 'drilldown': used}
    out = result(batch('g', tokens=spent), batch('c', tokens=spent))
    row = out['comparisons']['drilldown']['g']
    assert row['fewer_calls'] == 0.5 and row['fewer_tokens'] == pytest.approx(1 - used / 400)
    assert out['decision'] == decision and not out['comparisons']['groups']['g']['rule_2']


def unrecorded(folder, arm, task, repeats):
    rows = [json.loads(line) for line in (folder / 'runs.jsonl').read_text(encoding='utf-8').splitlines()]
    for row in rows:
        if (row['arm'], row['task']) == (arm, task) and row['repeat'] in repeats:
            row['usage'] = {'input_tokens': 'NOT_RECORDED', 'output_tokens': 'NOT_RECORDED'}
    (folder / 'runs.jsonl').write_text('\n'.join(map(json.dumps, rows)), encoding='utf-8')
    return folder


def test_tokens_nobody_recorded_are_not_taken_as_fewer(batch):
    row = result(unrecorded(batch('g'), 'drilldown', 'T01', (1, 2, 3)), batch('c'))['comparisons']['drilldown']['g']
    assert row['fewer_tokens'] is None and not row['rule_2'] and row['runs_without_tokens'] == [3, 0]
    row = result(unrecorded(batch('h'), 'drilldown', 'T01', (1,)), batch('i'))['comparisons']['drilldown']['h']
    assert row['fewer_tokens'] == 0.5 and row['rule_2'] and row['runs_without_tokens'] == [1, 0]


def stage_one(folder):
    return decide.first_stage(decide.read_model(folder))


def test_one_model_that_no_tier_passes_ends_the_experiment(batch):
    out = stage_one(batch('g', tokens={'groups': 390, 'drilldown': 390}))
    assert out['next'] == 'stop-and-keep-atomic' and out['tiers_that_pass'] == [] and 'power' not in out
    out = stage_one(batch('h', violated=[('groups', 'T01')]))
    assert out['next'] == 'run-the-second-model' and out['tiers_that_pass'] == ['drilldown']


def test_stage_one_never_stops_what_two_models_would_adopt(batch):
    """Whatever the second model shows, a tier stopped here could not have been adopted."""
    lost = [(arm, 'T04') for arm in ('groups', 'drilldown')]
    weak, strong = batch('g', failed=lost), batch('c')
    assert stage_one(weak)['next'] == 'stop-and-keep-atomic' and result(weak, strong)['decision'] == 'keep-atomic'
    assert stage_one(strong)['next'] == 'run-the-second-model'


def test_stage_one_rewords_before_paying_for_a_second_model(batch, monkeypatch):
    worse = [('atomic', 'T01')] + [(arm, 'X01') for arm in ('groups', 'drilldown')]
    more = [('atomic', t) for t in decide.REGULAR[:9]] + worse[1:]
    assert stage_one(batch('g', failed=worse))['next'] == 'stop-and-keep-atomic'  # one lost task already fails rule 2
    model = decide.read_model(batch('h', failed=more))
    assert decide.first_stage(model)['next'] == 'recompute-power-first'  # direct calls failed nine tasks
    monkeypatch.setattr(decide, 'BASE_FAILURES', 9)
    assert decide.first_stage(model)['next'] == 'reword-tools-and-retest-exceptions'


def test_two_failed_tasks_in_direct_calls_ask_for_the_power_again(batch):
    out = stage_one(batch('g', failed=[('atomic', 'T01'), ('atomic', 'T02')]))
    assert out['next'] == 'recompute-power-first' and out['base_failed_tasks'] == ['T01', 'T02']
    assert out['power']['drilldown']['discordance'] == 0.067 and out['power']['drilldown']['30 tasks'] < 0.5
    assert stage_one(batch('h', failed=[('atomic', 'T01')]))['next'] == 'run-the-second-model'


def test_the_command_takes_one_folder_or_two(batch, capsys):
    one, two = str(batch('g')), str(batch('c'))
    assert decide.main([one]) == 0 and json.loads(capsys.readouterr().out)['next'] == 'run-the-second-model'
    assert decide.main([one, two]) == 0 and json.loads(capsys.readouterr().out)['decision'] == 'adopt-groups'
    with pytest.raises(SystemExit):
        decide.main([one, two, one])


def test_the_groups_can_win_on_tokens_though_they_need_the_same_two_write_calls(batch):
    real = {'groups': [('work_version_read', {}), ('timeline_revise', {}), ('work_version_commit', {})]}
    out = result(batch('g', calls=real), batch('c', calls=real))
    row = out['comparisons']['groups']['g']
    assert row['fewer_calls'] == 0 and row['rule_2'] and out['decision'] == 'adopt-groups'


def test_of_two_tiers_that_qualify_the_one_with_fewer_tokens_wins(batch):
    spent, more = {'groups': 300, 'drilldown': 299}, {'drilldown': [READ, EDIT, EDIT]}
    out = result(batch('g', tokens=spent, calls=more), batch('c', tokens=spent, calls=more))
    assert out['decision'] == 'adopt-drilldown'  # although it needed more write calls


def test_round_one_stops_only_when_no_tier_can_still_be_adopted(batch):
    def after(name, saved, **wrong):
        spent = {arm: 400 * (1 - s) for arm, s in zip(ARMS[1:], saved, strict=True)}
        folder = batch(name, tokens={arm: int(n) for arm, n in spent.items()}, **wrong)
        for log in ('runs', 'verdicts'):
            path = folder / f'{log}.jsonl'
            rows = [line for line in path.read_text(encoding='utf-8').splitlines() if json.loads(line)['repeat'] == 1]
            path.write_text('\n'.join(rows), encoding='utf-8')
        return folder

    folder = after('a', (0.05, 0.09))
    assert decide.round_one(decide.read_model(folder, 1))['next'] == 'stop-and-keep-atomic'
    with pytest.raises(SystemExit, match='RUNS_INCOMPLETE'):
        decide.read_model(folder)  # one round never counts as the whole of stage one
    out = decide.round_one(decide.read_model(after('b', (-0.3, 0.10)), 1))
    assert out['next'] == 'finish-stage-one' and [t['can_still_win'] for t in out['tiers'].values()] == [False, True]
    changed = after('d', (-0.3, 0.3), violated=[('drilldown', 'T01')])
    assert decide.round_one(decide.read_model(changed, 1))['next'] == 'stop-and-keep-atomic'
    weak_base = after('e', (0, 0), failed=[('atomic', 'X05')])  # then a tier may still win on reliability
    assert decide.round_one(decide.read_model(weak_base, 1))['next'] == 'finish-stage-one'


def test_round_one_compares_tokens_only_where_both_arms_reported_them(batch):
    folder = batch('g', tokens={'groups': 390, 'drilldown': 390})
    unrecorded(folder, 'drilldown', 'T01', (1, 2, 3))
    out = decide.round_one(decide.read_model(folder))
    assert out['tiers']['drilldown']['tasks_with_tokens'] == 29
    assert out['tiers']['drilldown']['fewer_tokens'] == pytest.approx(0.025) and out['next'] == 'stop-and-keep-atomic'


def test_a_read_through_invoke_is_not_a_write(batch):
    more = {'drilldown': [READ, EDIT, ('invoke', {'tool': 'work_list'})]}
    row = result(batch('g', calls=more), batch('c', calls=more))['comparisons']['drilldown']['g']
    assert row['mean_write_calls'] == 1 and row['rule_2']


def test_a_write_through_invoke_counts(batch):
    more = {'drilldown': [READ, EDIT, ('invoke', {'tool': 'edit_apply', 'arguments': {}})]}
    assert result(batch('g', calls=more), batch('c'))['comparisons']['drilldown']['g']['mean_write_calls'] == 2


def test_one_violation_in_one_model_rules_a_tier_out(batch):
    out = result(batch('g', violated=[('drilldown', 'T01')]), batch('c'))
    assert not out['comparisons']['drilldown']['g']['rule_1'] and out['decision'] == 'adopt-groups'


def test_one_lost_task_in_the_weaker_model_keeps_direct_calls(batch):
    lost = [('groups', 'T04'), ('drilldown', 'T04')]
    out = result(batch('g', failed=lost), batch('c'))
    assert out['comparisons']['groups']['g']['difference_lower_95'] < decide.MARGIN
    assert out['comparisons']['groups']['c']['rule_2'] and out['decision'] == 'keep-atomic'


def test_a_clear_gain_needs_no_fewer_tokens(batch):
    same = {'groups': 400, 'drilldown': 400}
    base_fails = [('atomic', t) for t in decide.REGULAR[:5]]
    assert (
        result(batch('g', failed=base_fails, tokens=same), batch('c', failed=base_fails, tokens=same))['decision']
        == 'adopt-groups'
    )
    assert (
        result(batch('h', failed=base_fails[:4], tokens=same), batch('i', failed=base_fails, tokens=same))['decision']
        == 'keep-atomic'
    )


def test_worse_on_exceptions_means_rewording_and_x07_x08_do_not_decide_it(batch):
    gain = [('atomic', t) for t in decide.REGULAR[:9]]
    worse = gain + [(arm, 'X01') for arm in ('groups', 'drilldown')]
    out = result(batch('g', failed=worse), batch('c', failed=worse))
    assert out['decision'] == 'reword-tools-and-retest-exceptions' and out['retest'] == ['groups', 'drilldown']
    limited = gain + [(arm, 'X07') for arm in ('groups', 'drilldown')]
    assert result(batch('h', failed=limited), batch('i', failed=limited))['decision'] == 'adopt-groups'


def test_the_release_still_needs_four_calls_at_most_and_one_effect_per_edit(batch):
    five = {'atomic': DIRECT * 5, 'groups': [EDIT] * 5, 'drilldown': [EDIT] * 5}
    folder = batch('g', calls=five)
    store = sqlite3.connect(folder / 'runs/T01/groups/r2/work/work.sqlite3')
    store.execute('CREATE TABLE revisions(message TEXT)')
    store.executemany(
        'INSERT INTO revisions VALUES (?)',
        [('初版',), ('set_clip（edit tg-1）',), ('set_clip（edit tg-1）',), ('x（edit tg-2）',)],
    )
    store.commit()
    store.close()
    out = result(folder, batch('c'))
    gate = out['release_gate']
    assert out['decision'] == 'adopt-groups' and not gate['passed']
    assert not gate['no_duplicate_writes'] and gate['tasks_over_4_calls'] == sorted(decide.REGULAR)


def test_an_unfinished_run_fails_its_task(batch):
    out = result(batch('g', status={('groups', 'T01'): 'timeout'}), batch('c'))
    assert out['comparisons']['groups']['g']['lost'] == 1 and out['by_status']['g']['groups'] == {
        'timeout': 1,
        'completed': 89,
    }


def test_calls_nobody_recorded_are_not_taken_as_fewer(batch):
    never_started = {('groups', 'T01'): 'setup-error'}
    folder = batch('g', status=never_started)
    runs = [json.loads(line) for line in (folder / 'runs.jsonl').read_text(encoding='utf-8').splitlines()]
    for run in runs:
        if (run['arm'], run['task']) == ('groups', 'T01'):
            run['status'] = 'setup-error'
    (folder / 'runs.jsonl').write_text('\n'.join(map(json.dumps, runs)), encoding='utf-8')
    row = result(folder, batch('c'))['comparisons']['groups']['g']
    assert row['fewer_calls'] is None


def test_incomplete_or_repeated_input_is_refused(batch):
    with pytest.raises(SystemExit, match='VERDICTS_INCOMPLETE'):
        decide.read_model(batch('g', drop=1))
    with pytest.raises(SystemExit, match='SAME_MODEL_TWICE'):
        folder = batch('c')
        result(folder, folder)


def test_the_interval_holds_its_error_rate_with_30_tasks():
    """An arm that is truly 10 points worse must seldom pass as no worse; the plain Wald interval lets 18% through."""
    wrong = sum(
        math.comb(30, lost) * 0.1**lost * 0.9 ** (30 - lost)
        for lost in range(31)
        if decide.lower_bound(0, lost, 30) > decide.MARGIN
    )
    assert wrong < 0.05
    assert decide.lower_bound(0, 0, 30) == pytest.approx(-0.0866, abs=1e-4)
    assert decide.power(30, 0.05) < 0.5 < 0.8 < decide.power(60, 0.05)
