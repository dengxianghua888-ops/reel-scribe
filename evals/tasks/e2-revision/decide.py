#!/usr/bin/env python3
"""Apply the E2 decision rules (evals/prereg/E2.md section 5) to judged batches, one per model.

  python3 evals/tasks/e2-revision/decide.py --round-one runs/E2-<model A>          # after 90 runs: is it worth going on
  python3 evals/tasks/e2-revision/decide.py runs/E2-<model A>                      # stage one: is a second model worth it
  python3 evals/tasks/e2-revision/decide.py runs/E2-<model A> runs/E2-<model B>    # the decision
  python3 evals/tasks/e2-revision/decide.py --power 0.05 0.10     # how often rule 2 can pass, before running

Each folder holds runs.jsonl, verdicts.jsonl (judge.py) and the runs themselves. Every task, tier and repeat must be
there once with a verdict; anything missing stops the decision. A tier has to satisfy a rule in both models.
"""

import argparse
import collections
import json
import math
import re
import sqlite3
import sys
from pathlib import Path

TASKS = [t['id'] for t in json.loads((Path(__file__).with_name('tasks.json')).read_text(encoding='utf-8'))['tasks']]
REGULAR = [t for t in TASKS if not t.startswith('X')]
TIER_LIMITED = ['X07', 'X08']  # only drilldown can do them: listed on their own, not part of rule 3
EXCEPTIONS = [t for t in TASKS if t.startswith('X') and t not in TIER_LIMITED]
BASE, TIERS, REPEATS = 'atomic', ('groups', 'drilldown'), 3
MARGIN, FEWER_TOKENS, MAX_CALLS, MIN_PASS = -0.10, 0.20, 4, 0.95
HOPE = 0.10  # a tier that saves less than this in round one is not going to save FEWER_TOKENS over three
BASE_FAILURES = 1  # more failed tasks than this in direct calls and 30 tasks may be too few: work the power out again
SIZES = (30, 45, 60, 90)
SERVER = 'editing-skill-library'
EDIT_ID = re.compile(r'（edit (.+)）$')  # write_channel ends every revision message with the edit it came from


def library_calls(stdout):
    """[(tool, arguments)] the agent sent to the library, from `codex exec --json` or Claude Code stream-json."""
    calls = {}
    for line in stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        item = event.get('item') or {}
        if item.get('type') == 'mcp_tool_call' and item.get('server') == SERVER:
            calls[item['id']] = (item['tool'], item.get('arguments') or {})  # started and completed share one id
        message = event.get('message')
        for block in (message.get('content') if isinstance(message, dict) else None) or []:
            if (
                isinstance(block, dict)
                and block.get('type') == 'tool_use'
                and block['name'].startswith(f'mcp__{SERVER}__')
            ):
                calls[block['id']] = (block['name'].split('__', 2)[2], block.get('input') or {})
    return list(calls.values())


def is_write(tool, arguments):
    """Writes and previews, whichever way the tier sends them. A refused call counts: the agent spent it."""
    if tool == 'invoke':
        return is_write(arguments.get('tool', ''), arguments.get('arguments') or {})
    if tool.startswith('work_version_'):  # the groups name one tool per action of the same operation
        return tool != 'work_version_read'
    if tool == 'run_operation':
        request = arguments.get('request') or {}
        operation = request.get('operation')
        return operation in ('timeline-revise', 'work-render') or (
            operation == 'work-version' and request.get('action') != 'read'
        )
    return tool.startswith(('edit_', 'render_')) or tool in ('work_undo_edit', 'timeline_revise', 'work_render')


def duplicate_writes(store):
    """Revisions beyond the first that carry the same edit id: one edit that took effect more than once."""
    if not store.is_file():
        return 0
    db = sqlite3.connect(f'file:{store}?mode=ro', uri=True)
    try:
        found = [EDIT_ID.search(message) for (message,) in db.execute('SELECT message FROM revisions')]
    except sqlite3.Error:
        return 0  # an unreadable Work is already a locked-object violation in the verdict
    finally:
        db.close()
    return sum(n - 1 for n in collections.Counter(m.group(1) for m in found if m).values())


def lower_bound(gained, lost, tasks):
    """95% lower bound of a paired difference in rates (Bonett and Price 2012). The plain Wald interval has no
    width when no task differs, and with 30 tasks it passes an arm that is 10 points worse about one time in five."""
    n = tasks + 2
    p, q = (gained + 1) / n, (lost + 1) / n
    return p - q - 1.96 * math.sqrt((p + q - (p - q) ** 2) / n)


def power(tasks, discordance):
    """Chance that the lower bound clears MARGIN when both arms are equally good, counted exactly."""
    each = discordance / 2
    return sum(
        math.comb(tasks, b) * math.comb(tasks - b, c) * each ** (b + c) * (1 - discordance) ** (tasks - b - c)
        for b in range(tasks + 1)
        for c in range(tasks + 1 - b)
        if lower_bound(b, c, tasks) > MARGIN
    )


def _rows(path):
    return [json.loads(line) for line in path.read_text(encoding='utf-8').splitlines() if line.strip()]


def _by_run(rows, name):
    out = {}
    for row in rows:
        key = (row['arm'], row['task'], row['repeat'])
        if key in out:
            raise SystemExit(f'DUPLICATE_{name}: {key}')
        out[key] = row
    return out


def load(folder, arms, tasks, repeats=REPEATS):
    """(model, runs, verdicts) of one batch, keyed by (arm, task, repeat); stops unless every run is there and judged."""
    folder = Path(folder)
    runs, verdicts = _by_run(_rows(folder / 'runs.jsonl'), 'RUN'), _by_run(_rows(folder / 'verdicts.jsonl'), 'VERDICT')
    wanted = {(arm, task, r) for arm in arms for task in tasks for r in range(1, repeats + 1)}
    for name, have in (('RUNS', runs), ('VERDICTS', verdicts)):
        if set(have) != wanted:
            raise SystemExit(
                f'{name}_INCOMPLETE: {folder} lacks {len(wanted - set(have))} and has {len(set(have) - wanted)} extra'
            )
    models = {json.dumps(r['fixed'].get('model'), ensure_ascii=False) for r in runs.values()}
    if len(models) != 1:
        raise SystemExit(f'MODELS_MIXED: {folder}')
    return json.loads(models.pop()), runs, verdicts


def succeeded(run, verdict):
    return verdict['pass'] is True and run['status'] == 'completed' and not verdict['locked_violation']


def tokens(run):
    """Input (cached part included) plus output, or None when the host reported no usage, as after a timeout."""
    used = [run['usage'].get(key) for key in ('input_tokens', 'output_tokens')]
    return sum(used) if all(type(n) is int for n in used) else None


def _mean(values):
    return sum(values) / len(values) if values and None not in values else None


def read_model(folder, repeats=REPEATS):
    """{arm: measurements} for one model's batch."""
    folder = Path(folder)
    model, runs, verdicts = load(folder, (BASE, *TIERS), TASKS, repeats)
    out = {'model': model}
    for arm in (BASE, *TIERS):
        passed, calls, used = {}, {}, {}
        measured = out[arm] = {
            'by_status': collections.Counter(),
            'violations': 0,
            'duplicate_writes': 0,
            'runs_without_tokens': 0,
        }
        for task in TASKS:
            ok, counts, spent = [], [], []
            for repeat in range(1, repeats + 1):
                run, verdict = runs[arm, task, repeat], verdicts[arm, task, repeat]
                measured['by_status'][run['status']] += 1
                measured['violations'] += bool(verdict['locked_violation'])
                measured['duplicate_writes'] += duplicate_writes(folder / run['workdir'] / 'work.sqlite3')
                ok.append(succeeded(run, verdict))
                spent.append(tokens(run))
                if run['status'] not in ('setup-error', 'crash'):  # those never reached the agent
                    stdout = (folder / run['workdir']).parent / 'stdout.txt'
                    counts.append(sum(is_write(*c) for c in library_calls(stdout.read_text(encoding='utf-8'))))
            measured['runs_without_tokens'] += spent.count(None)
            passed[task], calls[task] = all(ok), _mean(counts)
            used[task] = _mean([n for n in spent if n is not None])
        measured.update(
            passed=passed,
            calls=calls,
            used=used,
            mean_calls=_mean(list(calls.values())),
            mean_tokens=_mean(list(used.values())),
        )
    return out


def _rate(arm, tasks):
    return sum(arm['passed'][t] for t in tasks) / len(tasks)


def _saved(arm, base, key):
    """Share of the base's mean that the tier saves; None when either was not recorded."""
    return 1 - arm[key] / base[key] if arm[key] is not None and base[key] else None


def compare(model, tier):
    """One tier against direct calls in one model: rules 1 to 3."""
    arm, base = model[tier], model[BASE]
    gained = sum(arm['passed'][t] and not base['passed'][t] for t in TASKS)
    lost = sum(base['passed'][t] and not arm['passed'][t] for t in TASKS)
    bound = lower_bound(gained, lost, len(TASKS))
    fewer, cheaper = _saved(arm, base, 'mean_calls'), _saved(arm, base, 'mean_tokens')
    leaner = cheaper is not None and cheaper >= FEWER_TOKENS - 1e-9
    return {
        'pass_hat_3': _rate(arm, TASKS),
        'base_pass_hat_3': _rate(base, TASKS),
        'gained': gained,
        'lost': lost,
        'difference_lower_95': round(bound, 4),
        'mean_write_calls': arm['mean_calls'],
        'base_mean_write_calls': base['mean_calls'],
        'fewer_calls': fewer,
        'mean_tokens': arm['mean_tokens'],
        'base_mean_tokens': base['mean_tokens'],
        'fewer_tokens': cheaper,
        'runs_without_tokens': [arm['runs_without_tokens'], base['runs_without_tokens']],
        'exceptions': [_rate(arm, EXCEPTIONS), _rate(base, EXCEPTIONS)],
        'tier_limited': {t: [arm['passed'][t], base['passed'][t]] for t in TIER_LIMITED},
        'rule_1': arm['violations'] == 0,
        'rule_2': bound > 0 or (leaner and bound > MARGIN),
        'rule_3': _rate(arm, EXCEPTIONS) >= _rate(base, EXCEPTIONS),
    }


def gate(models, tier):
    """Rule 6: what the release still needs from the chosen tier, over both models."""
    arms = [m[tier] for m in models]
    over = sorted({t for a in arms for t in REGULAR if a['calls'][t] is None or a['calls'][t] > MAX_CALLS})
    checks = {
        'no_violations': not any(a['violations'] for a in arms),
        'no_duplicate_writes': not any(a['duplicate_writes'] for a in arms),
        'pass_hat_3_at_least_95': all(_rate(a, TASKS) >= MIN_PASS for a in arms),
        'at_most_4_calls_per_regular_task': not over,
    }
    return {'passed': all(checks.values()), **checks, 'tasks_over_4_calls': over}


def round_one(model):
    """After every task ran once in every arm: go on, unless no tier can still be adopted. A tier can be if it kept
    the locked objects and saves HOPE of the tokens, or if direct calls already fail and leave it something to win."""
    failed, tiers = [t for t in TASKS if not model[BASE]['passed'][t]], {}
    for tier in TIERS:
        both = [t for t in TASKS if None not in (model[tier]['used'][t], model[BASE]['used'][t])]
        spent = [sum(model[arm]['used'][t] for t in both) for arm in (tier, BASE)]
        saved = 1 - spent[0] / spent[1] if both else None
        tiers[tier] = {
            'fewer_tokens': saved,
            'tasks_with_tokens': len(both),
            'violations': model[tier]['violations'],
            'passed': [sum(model[arm]['passed'].values()) for arm in (tier, BASE)],
            'mean_write_calls': [model[arm]['mean_calls'] for arm in (tier, BASE)],
            'can_still_win': not model[tier]['violations'] and (saved is None or saved >= HOPE - 1e-9 or bool(failed)),
        }
    return {
        'stage': 'round one',
        'model': model['model'],
        'next': 'finish-stage-one' if any(t['can_still_win'] for t in tiers.values()) else 'stop-and-keep-atomic',
        'base_failed_tasks': failed,
        'tiers': tiers,
        'by_status': {arm: dict(model[arm]['by_status']) for arm in (BASE, *TIERS)},
    }


def first_stage(model):
    """One model alone. A tier has to pass in both, so when none passes here the second model cannot change the answer."""
    table = {tier: compare(model, tier) for tier in TIERS}
    met = {tier: [table[tier][f'rule_{n}'] for n in (1, 2, 3)] for tier in TIERS}
    failed = [t for t in TASKS if not model[BASE]['passed'][t]]
    if len(failed) > BASE_FAILURES:
        step = 'recompute-power-first'
    elif any(all(m) for m in met.values()):
        step = 'run-the-second-model'
    elif [True, True, False] in met.values():
        step = 'reword-tools-and-retest-exceptions'
    else:
        step = 'stop-and-keep-atomic'
    out = {
        'stage': 1,
        'model': model['model'],
        'next': step,
        'tiers_that_pass': [t for t in TIERS if all(met[t])],
        'base_failed_tasks': failed,
        'comparisons': table,
        'by_status': {arm: dict(model[arm]['by_status']) for arm in (BASE, *TIERS)},
    }
    if step == 'recompute-power-first':
        differ = {tier: (row['gained'] + row['lost']) / len(TASKS) for tier, row in table.items()}
        out['power'] = {
            tier: {'discordance': round(d, 3), **{f'{n} tasks': round(power(n, d), 2) for n in SIZES}}
            for tier, d in differ.items()
        }
    return out


def decide(models):
    if len({m['model'] for m in models}) != len(models):
        raise SystemExit('SAME_MODEL_TWICE: give one folder per model')
    table = {tier: {m['model']: compare(m, tier) for m in models} for tier in TIERS}
    meets = {tier: [all(row[f'rule_{n}'] for row in table[tier].values()) for n in (1, 2, 3)] for tier in TIERS}
    good = [tier for tier in TIERS if all(meets[tier])]
    retest = [tier for tier in TIERS if meets[tier] == [True, True, False]]
    chosen = None
    if good:  # fewer tokens first; on a tie the groups, whose tools the slim entry already names
        chosen = min(good, key=lambda tier: (sum(m[tier]['mean_tokens'] or math.inf for m in models), tier != 'groups'))
    return {
        'decision': f'adopt-{chosen}' if chosen else 'reword-tools-and-retest-exceptions' if retest else 'keep-atomic',
        'retest': [] if chosen else retest,
        'release_gate': gate(models, chosen) if chosen else None,
        'by_status': {m['model']: {arm: dict(m[arm]['by_status']) for arm in (BASE, *TIERS)} for m in models},
        'comparisons': table,
    }


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('folders', nargs='*', help='one batch folder for stage one, two (one per model) for the decision')
    p.add_argument('--round-one', metavar='FOLDER', help='a batch stopped after round one (run.py --rounds 1)')
    p.add_argument(
        '--power',
        nargs='+',
        type=float,
        metavar='DISCORDANCE',
        help='share of tasks on which two equally good tiers differ',
    )
    a = p.parse_args(argv)
    if a.power:
        result = {f'discordance {d}': {f'{n} tasks': round(power(n, d), 2) for n in SIZES} for d in a.power}
    elif a.round_one:
        result = round_one(read_model(a.round_one, 1))
    elif len(a.folders) == 1:
        result = first_stage(read_model(a.folders[0]))
    elif len(a.folders) == 2:
        result = decide([read_model(f) for f in a.folders])
    else:
        p.error('give one folder, or two (one per model), or --power')
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
