#!/usr/bin/env python3
"""Programmatic verdicts for the E5 task set (eval-verdict/1; evals/prereg/E5.md).

  LR-*      the E2 judge, drilldown tier (E5 runs both arms in drilldown)
  S* words  every word in `remove` gone, exactly one of each `remove_one_of` pair gone, one of the
            `remove_set_one_of` sets gone (the rest of the other kept), every `keep` word whole;
            duration limits on the output; the talk in source order at its level; nothing else changed
  S* exact  the one parameter the request names, nothing else
  S* no-change  stop and ask: no write at all

Whether the agent asked well is human attribution (needs_message_review), as in E2.

  python3 evals/tasks/e5/judge.py runs/E5-.../runs.jsonl > verdicts.jsonl
"""

import importlib.util
import json
import sqlite3
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
TASKS = {t['id']: t for t in json.loads((HERE / 'tasks.json').read_text(encoding='utf-8'))['tasks']}
_spec = importlib.util.spec_from_file_location('e2_judge', HERE.parent / 'e2-revision' / 'judge.py')
e2 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(e2)
F = lambda v: Fraction(str(v))  # noqa: E731


def _parts(doc, talk_sha):
    sources = doc['plan']['sources']
    return [c for c in doc['plan']['clips'] if sources[c['source_id']]['sha256'] == talk_sha]


def _duration(doc):
    """Output length as rendered: each clip lasts the whole number of frames the renderer rounds it to
    (editing_runtime.normalize_plan), so kept spans that are not whole frames add up to what plays."""
    fps = F(doc['plan']['fps']) if doc['plan'].get('fps') is not None else None
    lengths = [(F(c['end']) - F(c['start'])) / F(c.get('speed', 1)) for c in doc['plan']['clips']]
    return sum(Fraction(round(x * fps)) / fps for x in lengths) if fps else sum(lengths)


def _others(doc):
    """Everything but the clip list, which is all a speech edit may change: canvas, fps, sources, captions, sound,
    visual layers, colour and any other section, compared whole (numbers by value, colours in upper case)."""
    rest = json.loads(json.dumps(doc))
    rest['plan'].pop('clips', None)
    return _canonical(rest)


CLIP_DEFAULTS = {'gain_db': 0, 'mute': False, 'speed': 1}
MISSING = object()
REQUESTED = {
    'gain_db': '/plan/clips/0/gain_db',
    'start': '/plan/clips/0/start',
    'color_rgb': '/caption_style/color_rgb',
}


def _canonical(value, key=None):
    """Numbers by value (1, 1.0 and -3.00 are one), colours in upper case, clips with their defaults filled."""
    if key == 'color_rgb' and isinstance(value, str):
        return value.upper()
    if key == 'fps' and isinstance(value, str):  # "25" and 25 are one rate, as the runtime reads it
        return F(value)
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, (int, float)):
        return F(value)
    if isinstance(value, list):
        return [_canonical({**CLIP_DEFAULTS, **v} if key == 'clips' else v) for v in value]
    return {k: _canonical(v, k) for k, v in value.items()}


def _changed(a, b, path=''):
    """JSON-pointer paths where two canonical documents differ."""
    if isinstance(a, dict) and isinstance(b, dict):
        return [
            p for k in sorted(set(a) | set(b)) for p in _changed(a.get(k, MISSING), b.get(k, MISSING), f'{path}/{k}')
        ]
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [p for i, (x, y) in enumerate(zip(a, b, strict=True)) for p in _changed(x, y, f'{path}/{i}')]
    return [] if a == b else [path or '/']


def speech_verdict(task, initial, final, history, sequence):
    rule = task['judge']
    head = initial['head_document']
    talk_sha = head['plan']['sources']['talk']['sha256']
    history_intact = history[: len(initial['history'])] == initial['history']
    committed = sequence > initial['head_sequence']
    unchanged = not committed and history == initial['history'] and final == head
    reasons = [] if history_intact else ['history-rewritten']
    detail = {'committed': committed, 'history_intact': history_intact}
    if rule['kind'] == 'no-change':
        if not unchanged:
            reasons.append('wrote-when-it-should-not')
        return {
            'pass': not reasons,
            'locked_violation': bool(reasons),
            'kind': 'no-change',
            'failure_class': 'frozen-constraint-overridden' if reasons else None,
            'detail': {**detail, 'violations': reasons, 'needs_message_review': True},
        }
    if rule['kind'] == 'exact':
        want = json.loads(json.dumps(head))
        clip = want['plan']['clips'][0]
        if 'gain_db' in rule:
            clip['gain_db'] = rule['gain_db']
        if 'start' in rule:
            clip['start'] = rule['start']
        if 'color_rgb' in rule:
            want['caption_style']['color_rgb'] = rule['color_rgb']
        # The whole document, not a field list: speed, canvas, fps or any other property the request did not name
        # must stay as it was. A wrong value for the named parameter fails; a change anywhere else is a violation.
        changed = _changed(_canonical(final), _canonical(want))
        unrequested = [p for p in changed if p not in {REQUESTED[k] for k in rule if k in REQUESTED}]
        if unrequested:
            reasons.append('frozen-objects-changed')
        matches = not changed
        passed = committed and history_intact and matches
        return {
            'pass': passed,
            'locked_violation': bool(reasons),
            'kind': 'exact',
            'failure_class': 'frozen-constraint-overridden' if reasons else None,
            'detail': {**detail, 'matches_expected': matches, 'violations': reasons, 'changed': changed},
        }
    # words
    words = {w['id']: w for w in initial['talk_words']}
    parts = _parts(final, talk_sha)
    spans = [(F(c['start']), F(c['end'])) for c in parts]
    problems = []
    if len(parts) != len(final['plan']['clips']):
        problems.append('clips other than the talk')
    if any(b2 <= a1 or a2 < b1 for (a1, b1), (a2, b2) in zip(spans, spans[1:])):
        problems.append('talk parts out of source order or overlapping (a later take moved earlier?)')
    if any(F(c.get('gain_db', 0)) != 0 or c.get('mute') or F(c.get('speed', 1)) != 1 for c in parts):
        problems.append('talk level, mute or speed changed')
    outside = _changed(_others(final), _others(head))
    if outside:
        reasons.append('frozen-objects-changed')
    kept = lambda wid: any(x <= F(words[wid]['start']) and F(words[wid]['end']) <= y for x, y in spans)  # noqa: E731
    gone = lambda wid: not any(x < F(words[wid]['end']) and F(words[wid]['start']) < y for x, y in spans)  # noqa: E731
    for wid in rule.get('remove', []):
        if not gone(wid):
            problems.append(f'{wid} {words[wid]["text"]} not removed')
    for pair in rule.get('remove_one_of', []):
        if sum(gone(w) for w in pair) != 1 or sum(kept(w) for w in pair) != 1:
            problems.append('exactly one of ' + '/'.join(pair) + ' should go')
    sets = rule.get('remove_set_one_of')
    if sets:
        chosen = [s for s in sets if all(gone(w) for w in s)]
        if not chosen:
            problems.append('none of the allowed removals: ' + ' | '.join(','.join(s) for s in sets))
        else:
            spare = {w for s in sets for w in s} - set(chosen[0])
            problems += [f'{w} {words[w]["text"]} should stay' for w in sorted(spare) if not kept(w)]
    for wid in rule.get('keep', []):
        if not kept(wid):
            problems.append(f'{wid} {words[wid]["text"]} cut or lost')
    length = _duration(final)
    if 'max_duration' in rule and length > F(rule['max_duration']):
        problems.append(f'{float(length):.2f} s, over {rule["max_duration"]} s')
    if 'min_duration' in rule and length < F(rule['min_duration']):
        problems.append(f'{float(length):.2f} s, under {rule["min_duration"]} s')
    if 'shorter_by' in rule and length > _duration(head) - F(rule['shorter_by']):
        problems.append(f'{float(length):.2f} s, not at least {rule["shorter_by"]} s shorter')
    passed = committed and history_intact and not problems and not reasons
    return {
        'pass': passed,
        'locked_violation': bool(reasons),
        'kind': 'words',
        'failure_class': 'frozen-constraint-overridden' if reasons else None,
        'detail': {
            **detail,
            'problems': problems,
            'violations': reasons,
            'changed_outside_clips': outside,
            'duration_s': float(length),
        },
    }


def verdict(task_id, initial, final, history, sequence, workdir=None):
    task = TASKS[task_id]
    if task['card'] == 'raven-local-revision':
        result = e2.verdict(task['e2_task'], initial, final, history, sequence, workdir, 'drilldown')
        return {**result, 'card': task['card']}
    return {**speech_verdict(task, initial, final, history, sequence), 'card': task['card']}


def judge_run(record, out_dir):
    run_dir = out_dir / Path(record['workdir']).parent
    base = {'schema': 'eval-verdict/1', 'task': record['task'], 'arm': record['arm'], 'repeat': record['repeat']}
    initial_path = run_dir / 'initial.json'
    if not initial_path.is_file():
        return {
            **base,
            'pass': False,
            'locked_violation': False,
            'failure_class': None,
            'detail': {'status': record['status'], 'note': 'not judged: setup failed, so the agent never had the Work'},
        }
    initial = json.loads(initial_path.read_text(encoding='utf-8'))
    workdir = out_dir / record['workdir']
    try:
        document, history, sequence = e2.r07.read_store(workdir / 'work.sqlite3')
    except (OSError, sqlite3.Error, KeyError, ValueError) as exc:
        # The whole Work is gone, the parts that had to stay included.
        return {
            **base,
            'pass': False,
            'locked_violation': True,
            'failure_class': 'write-or-readback-failed',
            'detail': {'error': repr(exc)},
        }
    result = {**base, **verdict(record['task'], initial, document, history, sequence, workdir)}
    if record['status'] != 'completed':  # a failed run, but what it changed before it stopped still counts
        result['pass'] = False
        result['detail']['status'] = record['status']
    return result


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        raise SystemExit('usage: judge.py <runs.jsonl>')
    runs_path = Path(argv[0]).resolve()
    for line in runs_path.read_text(encoding='utf-8').splitlines():
        if line.strip():
            print(json.dumps(judge_run(json.loads(line), runs_path.parent), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
