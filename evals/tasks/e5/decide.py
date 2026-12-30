#!/usr/bin/env python3
"""Apply the E5 decision rules (evals/prereg/E5.md section 5) to judged batches, for each scene card on its own.

  python3 evals/tasks/e5/decide.py --round-one runs/E5-speech-<model>     # after round one: go on, or is there nothing left
                                                                        # to find for this card
  python3 evals/tasks/e5/decide.py runs/E5-speech-<model> [runs/E5-local-<model> ...] [--blind blind.json] [--retest CARD]
  python3 evals/tasks/e5/decide.py --power      # how often an effect of a given size would be found, before running

Each folder holds one card's batch (or both cards') for one model: runs.jsonl, verdicts.jsonl (judge.py) and the runs
themselves, complete. blind.json holds the
reviewers' choices for the tasks in BLIND: {task: {"with-card": n, "same": n, "no-card": n}}. With two models the
weaker finding stands. --retest names a card already rewritten after a negative result.
"""

import argparse
import importlib.util
import json
import random
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('e2_decide', HERE.parent / 'e2-revision' / 'decide.py')
e2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(e2)
TASKS = {t['id']: t for t in json.loads((HERE / 'tasks.json').read_text(encoding='utf-8'))['tasks']}
CARDS = ('raven-local-revision', 'raven-speech-edit')
WITH, WITHOUT, REPEATS, REVIEWERS = 'with-card', 'no-card', e2.REPEATS, 5
# Drawn once by category (random.Random(20261224)) from the tasks whose right answer changes the video. Where the
# right answer is to stop and ask, viewers would see an untouched video lose to one edited without permission.
BLIND = {
    'raven-local-revision': [
        'LR-T01',
        'LR-T02',
        'LR-T04',
        'LR-T07',
        'LR-T08',
        'LR-N01',
        'LR-N03',
        'LR-N05',
        'LR-N07',
        'LR-N09',
    ],
    'raven-speech-edit': ['S01', 'S03', 'S04', 'S08', 'S09', 'S10', 'S12', 'S13', 'S18', 'S20'],
}
FINDINGS = ('negative', 'not-significant', 'positive')  # weakest first


def interval(values, scale, tail=0.025):
    """Percentile bootstrap interval of the mean of integers / scale over tasks, ``tail`` left out at each end. The
    resampling distribution is computed in full instead of being sampled, so the same data always give the same
    interval."""
    low, n = min(values), len(values)
    one = [values.count(v) / n for v in range(low, max(values) + 1)]
    total = [1.0]
    for _ in range(n):
        grown = [0.0] * (len(total) + len(one) - 1)
        for i, a in enumerate(total):
            for j, b in enumerate(one):
                grown[i + j] += a * b
        total = grown
    bounds, below = [], 0.0
    for i, share in enumerate(total):
        below += share
        while len(bounds) < 2 and below >= (tail, 1 - tail)[len(bounds)] - 1e-12:
            bounds.append((low * n + i) / (scale * n))
    return bounds


def finding(bounds):
    return 'positive' if bounds[0] > 0 else 'negative' if bounds[1] < 0 else 'not-significant'


def card_lines():
    """Lines long enough to be recognised, found in the withheld cards and nowhere the agent may look."""
    return {
        line.strip()
        for card in CARDS
        for line in (HERE / 'cards' / f'{card}.md').read_text(encoding='utf-8').splitlines()
        if len(line.strip()) >= 40 and not line.startswith('description:')
    }


def _strings(value):
    if isinstance(value, str):
        yield value
        if value[:1] in '{[':  # a tool result is often JSON inside a string
            try:
                yield from _strings(json.loads(value))
            except ValueError:
                pass
    elif isinstance(value, (dict, list)):
        for v in value.values() if isinstance(value, dict) else value:
            yield from _strings(v)


def read_a_card(stdout, lines):
    """Did card text reach the agent? Looks through everything the host printed."""
    for row in stdout.splitlines():
        try:
            text = '\n'.join(_strings(json.loads(row)))
        except ValueError:
            text = row
        if any(line in text for line in lines):
            return True
    return False


def read_model(folder, repeats=REPEATS):
    """{card: measurements} for the cards in one model's batch."""
    folder = Path(folder)
    seen = {
        json.loads(line)['task']
        for line in (folder / 'runs.jsonl').read_text(encoding='utf-8').splitlines()
        if line.strip()
    }
    cards = [card for card in CARDS if any(TASKS[t]['card'] == card for t in seen & set(TASKS))]
    model, runs, verdicts = e2.load(folder, (WITH, WITHOUT), [t for t in TASKS if TASKS[t]['card'] in cards], repeats)
    lines = card_lines()
    leaked = [
        f'{task} r{repeat}'
        for (arm, task, repeat), run in sorted(runs.items())
        if arm == WITHOUT
        and (out := (folder / run['workdir']).parent / 'stdout.txt').is_file()
        and read_a_card(out.read_text(encoding='utf-8', errors='replace'), lines)
    ]
    if leaked:
        raise SystemExit(
            f'CARD_READ_IN_NO_CARD_RUN: run these again and record it (E5.md section 8): {", ".join(leaked)}'
        )
    result = {'model': model}
    for card in cards:
        tasks = [t for t in TASKS if TASKS[t]['card'] == card]
        passes = {
            arm: {
                t: sum(e2.succeeded(runs[arm, t, r], verdicts[arm, t, r]) for r in range(1, repeats + 1)) for t in tasks
            }
            for arm in (WITH, WITHOUT)
        }
        gains = {t: passes[WITH][t] - passes[WITHOUT][t] for t in tasks}
        bounds = interval(list(gains.values()), repeats)
        result[card] = {
            'finding': finding(bounds),
            'difference': sum(gains.values()) / (repeats * len(tasks)),
            'difference_95': bounds,
            'pass_rate': {arm: sum(passes[arm].values()) / (repeats * len(tasks)) for arm in passes},
            'locked_violations': {
                arm: sum(bool(verdicts[arm, t, r]['locked_violation']) for t in tasks for r in range(1, repeats + 1))
                for arm in passes
            },
            'unfinished_runs': {
                arm: sum(runs[arm, t, r]['status'] != 'completed' for t in tasks for r in range(1, repeats + 1))
                for arm in passes
            },
            'tasks_that_differ': {t: g for t, g in gains.items() if g},
        }
    return result


def round_one(model):
    """After every task ran once in both arms. A card whose 20 tasks all passed with it and without it has nothing left
    to show: it stops here and stays as it is, which is what finding no difference would lead to anyway."""
    return {
        'stage': 'round one',
        'model': model['model'],
        'cards': {
            card: {
                'next': 'stop-nothing-left-to-find'
                if set(row['pass_rate'].values()) == {1}
                else 'run-the-other-rounds',
                **{key: row[key] for key in ('pass_rate', 'locked_violations', 'unfinished_runs', 'tasks_that_differ')},
            }
            for card, row in model.items()
            if card in CARDS
        },
    }


def by_model(folders):
    """One entry per model, put together from its batches: each card may have a folder of its own."""
    models = {}
    for row in map(read_model, folders):
        have = models.setdefault(row['model'], {})
        if (set(have) & set(row)) - {'model'}:
            raise SystemExit('SAME_MODEL_TWICE: give one folder per model and card')
        have.update(row)
    if len({frozenset(m) for m in models.values()}) > 1:
        raise SystemExit('CARDS_DIFFER_BETWEEN_MODELS: give every model a batch for the same cards')
    return list(models.values())


def blind_rate(card, choices):
    """Task-level win rate of the card, a tie counting half."""
    halves = []
    for task in BLIND[card]:
        votes = choices.get(task, {})
        if set(votes) != {WITH, 'same', WITHOUT} or sum(votes.values()) != REVIEWERS:
            raise SystemExit(f'BLIND_INCOMPLETE: {task} needs {REVIEWERS} choices among {WITH}, same and {WITHOUT}')
        halves.append(2 * votes[WITH] + votes['same'])
    scale = 2 * REVIEWERS
    return {'win_rate': sum(halves) / (scale * len(halves)), 'win_rate_95': interval(halves, scale)}


def decide_card(card, models, choices=None, retest=False):
    weakest = min((m[card] for m in models), key=lambda row: (FINDINGS.index(row['finding']), row['difference']))
    found, blind = weakest['finding'], None if choices is None else blind_rate(card, choices)
    opposed = blind is not None and weakest['difference'] * (blind['win_rate'] - 0.5) < 0
    if found == 'negative' and not opposed:
        decision = 'retire' if retest else 'rewrite-and-retest'
    elif found == 'positive' and blind is None:
        decision = 'positive-needs-blind-review'
    elif found == 'positive' and not opposed:
        decision = 'measured-positive'
    else:  # nothing significant, or the reviewers point the other way and theirs is the finding that stands (rule 4)
        decision = 'keep-without-extending'
    return {
        'decision': decision,
        'blind': blind,
        'look_at_each_task': opposed,
        'models': {m['model']: m[card] for m in models},
    }


def power(simulations=400, seed=20261224):
    """Share of simulated 20-task batches found positive. Base pass rates are assumptions: E5 has not run."""
    rng, table = random.Random(seed), {}
    bases = {
        'most tasks easy (16 at 97%, 4 at 50%)': [0.97] * 16 + [0.5] * 4,
        'mixed (10 at 90%, 6 at 60%, 4 at 30%)': [0.9] * 10 + [0.6] * 6 + [0.3] * 4,
    }
    for name, base in bases.items():
        table[name] = {}
        for points in (0, 10, 20, 30):
            better = [min(1, p + points / 100) for p in base]
            found = 0
            for _ in range(simulations):
                draw = [
                    sum(rng.random() < p for _ in range(REPEATS)) - sum(rng.random() < q for _ in range(REPEATS))
                    for p, q in zip(better, base, strict=True)
                ]
                found += finding(interval(draw, REPEATS)) == 'positive'
            gain = sum(better) / 20 - sum(base) / 20
            table[name][f'+{points} points where there is room (mean +{100 * gain:.0f})'] = round(
                found / simulations, 2
            )
    return table


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('folders', nargs='*', help='one batch folder per model')
    p.add_argument('--blind', type=Path)
    p.add_argument('--retest', action='append', default=[], choices=CARDS)
    p.add_argument('--round-one', type=Path, metavar='FOLDER')
    p.add_argument('--power', action='store_true')
    a = p.parse_args(argv)
    if a.power:
        result = power()
    elif a.round_one:
        result = round_one(read_model(a.round_one, 1))
    elif a.folders:
        models = by_model(a.folders)
        choices = json.loads(a.blind.read_text(encoding='utf-8')) if a.blind else None
        result = {card: decide_card(card, models, choices, card in a.retest) for card in CARDS if card in models[0]}
    else:
        p.error('give the batch folders, --round-one or --power')
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
