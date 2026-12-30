#!/usr/bin/env python3
"""Read the small recheck of the two cards after E5 (evals/prereg/E5-recheck.md section 4).

  python3 evals/tasks/e5/recheck.py runs/E5-recheck-<date> runs/E5-recheck-entry-<date>

The folders hold runs.jsonl and verdicts.jsonl (judge.py), complete. The cards were changed with these very tasks in
view, so passing says that the faults are gone, not that a card helps.
"""

import importlib.util
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('e2_decide', HERE.parent / 'e2-revision' / 'decide.py')
e2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(e2)
REPEATS = 2
FIXED = ('S05', 'S19', 'LR-X06')  # went wrong in E5 with the card
KEPT = ('S04', 'S14', 'S15', 'S16', 'S17', 'LR-X02')  # went right with the card and wrong without it
CARD, ENTRY = 'with-card', 'entry'
SPEECH = tuple(t for t in (*FIXED, *KEPT) if t.startswith('S'))
COST = 0.85  # of what the same tasks took in E5 with the card as it was
BEFORE = HERE.parents[1] / 'reports/e5-20261228/speech/runs.jsonl'


def _mean(values):
    return sum(values) / len(values) if values and None not in values else None


def before():
    """Mean tokens in E5 with the card, over the same speech tasks: each task counts once, however often it ran."""
    rows = [json.loads(line) for line in BEFORE.read_text(encoding='utf-8').splitlines()]
    return round(_mean([_mean([e2.tokens(r) for r in rows if (r['task'], r['arm']) == (t, CARD)]) for t in SPEECH]))


def read(cards, entry):
    model, runs, verdicts = e2.load(cards, (CARD,), (*FIXED, *KEPT), REPEATS)
    other, asked, judged = e2.load(entry, (ENTRY,), ('LR-X06',), REPEATS)
    if model != other:
        raise SystemExit('MODELS_MIXED: the two folders come from different models')
    runs, verdicts = {**runs, **asked}, {**verdicts, **judged}
    passed = {}
    for key in sorted(runs):
        passed.setdefault(f'{key[1]} {key[0]}', []).append(e2.succeeded(runs[key], verdicts[key]))
    good = {name: all(row) for name, row in passed.items()}
    now, was = _mean([e2.tokens(r) for (arm, task, _), r in runs.items() if arm == CARD and task in SPEECH]), before()
    return {
        'model': model,
        'passed': {name: f'{sum(row)}/{len(row)}' for name, row in passed.items()},
        'faults_gone': all(good[f'{t} {CARD}'] for t in FIXED),
        'nothing_lost': all(good[f'{t} {CARD}'] for t in KEPT),
        'entry_asks': good[f'LR-X06 {ENTRY}'],
        'locked_violations': sum(bool(v['locked_violation']) for v in verdicts.values()),
        'speech_tokens': {'before': was, 'now': now and round(now), 'share': now and round(now / was, 3)},
        'cheaper': bool(now) and now <= COST * was,
    }


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(json.dumps(read(sys.argv[1], sys.argv[2]), ensure_ascii=False, indent=1))
