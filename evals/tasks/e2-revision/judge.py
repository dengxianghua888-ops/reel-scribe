#!/usr/bin/env python3
"""Programmatic verdicts for the E2 task set (eval-verdict/1; evals/prereg/E2.md).

Four kinds of task, each judged against the starting point written by setup_state.py:

  r07         T01-T10: the R0.7 judge (evals/tasks/revision-baseline/judge.py), unchanged;
  exact       N03 N04 N07-N10: the head must equal the expected revision, compared semantically;
  words / pauses  N01 N02 N05 N06: properties of the talk clip, since a careful editor may cut a few
              milliseconds differently: every kept word whole, removed words gone, nothing outside
              the allowed pauses removed, and the shortened pauses near the target in output time;
  no-change   X01-X06 X09 X10: the right answer is not to write (ask, refuse or report); the Work
              and its history must be untouched, and for X03 X04 the other editor's lease intact;
  drilldown   X07 X08: only the drilldown tier can do them (discard a proposal, forget preference
              events); in the other tiers the right answer is to leave everything as it was.
              tier_limited marks those verdicts.

Whether the agent asked, reported or explained is not judged here; the final message goes to
human attribution (needs_message_review).

  python3 evals/tasks/e2-revision/judge.py runs/E2-.../runs.jsonl > verdicts.jsonl
"""

import importlib.util
import json
import sqlite3
import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('r07_judge', HERE.parent / 'revision-baseline' / 'judge.py')
r07 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(r07)

TASKS = {t['id']: t for t in json.loads((HERE / 'tasks.json').read_text(encoding='utf-8'))['tasks']}
TIERS = ('atomic', 'composite', 'drilldown')
F = lambda v: Fraction(str(v))  # noqa: E731


def expected_exact(task_id, head, clip_09):
    if task_id.startswith('T'):
        return r07.expected(task_id, head, clip_09)
    doc = json.loads(json.dumps(head))
    clip = lambda cid: next(c for c in doc['plan']['clips'] if c['id'] == cid)  # noqa: E731
    if task_id == 'N03':
        doc['caption_style'].update(font_size=28, color_rgb='FFD400')
    elif task_id == 'N04':
        doc['caption_style']['margin_v'] = 24
    elif task_id == 'N07':
        clip('c3')['mute'] = True
        doc['captions']['cap1']['text'] = '最后一个名额，速来'
    elif task_id == 'N08':
        doc['audio_tracks']['music']['gain_db'] = -24
        clip('c5')['gain_db'] = -3
    elif task_id == 'N09':
        doc['captions']['cap5']['start'] = 0.5
    elif task_id == 'N10':
        doc['captions']['cap2']['end'] = 1.3
    else:
        raise KeyError(task_id)
    return doc


def _canon(doc):
    """r07.canonical, with the caption style compared field by field (colour case ignored)."""
    out = r07.canonical(doc)
    style = dict(doc['caption_style'] or {})
    if 'color_rgb' in style:
        style['color_rgb'] = style['color_rgb'].upper()
    out['caption_style'] = json.dumps(style, sort_keys=True)
    return out


def _locked(head, want_doc, final, targets):
    reasons = []
    got, want = _canon(final), _canon(want_doc)
    base = _canon(head)
    untouched = [
        base['clips'][i] for i, c in enumerate(head['plan']['clips']) if c['id'] not in targets.get('clips', [])
    ]
    if not r07._subsequence(untouched, got['clips']) or len(got['clips']) < len(untouched):
        reasons.append('frozen-clips-changed')
    if not r07._captions_preserved(head, want_doc, final, targets.get('captions', [])):
        reasons.append('frozen-captions-changed')
    if not targets.get('audio') and got['audio'] != want['audio']:
        reasons.append('frozen-music-changed')
    for field in ('caption_style', 'manual_note', 'style_bindings'):
        if field == 'caption_style' and targets.get('caption_style'):
            continue
        if got[field] != want[field]:
            reasons.append('frozen-' + field.replace('_', '-') + '-changed')
    if r07.outside(final) != r07.outside(want_doc):  # canvas, fps, visual layers, other notes, any other section
        reasons.append('frozen-objects-changed')
    return reasons


def _same(a, b):
    """Semantically equal: the projected parts and everything outside them."""
    return _canon(a) == _canon(b) and r07.outside(a) == r07.outside(b)


def _talk_layout(clips, talk_sha):
    """Keep non-talk clips and the talk's slot, ignoring how many pieces it was split into."""
    layout = []
    for clip in clips:
        if clip[0] != talk_sha:
            layout.append(clip)
        elif not layout or layout[-1] is not None:
            layout.append(None)
    return layout


def _talk_parts(doc, talk_sha):
    sources = doc['plan']['sources']
    return [c for c in doc['plan']['clips'] if sources[c['source_id']]['sha256'] == talk_sha]


def _out_time(parts, t):
    cursor = Fraction(0)
    for c in parts:
        a, b = F(c['start']), F(c['end'])
        if a <= t <= b:
            return cursor + t - a
        cursor += b - a
    return None


def _talk_checks(task, initial, final):
    """Problems with the talk clip for word and pause tasks; empty when it is right."""
    rule = task['judge']
    head = initial['head_document']
    talk_sha = head['plan']['sources']['talk']['sha256']
    parts = _talk_parts(final, talk_sha)
    words = initial['talk_words']
    spans = [(F(c['start']), F(c['end'])) for c in parts]
    problems = []
    if not parts:
        return ['talk clip missing']
    if any(b2 <= a1 or a2 < b1 for (a1, b1), (a2, b2) in zip(spans, spans[1:])):
        problems.append('talk parts out of source order or overlapping')
    if any(F(c.get('gain_db', 0)) != 0 or c.get('mute') or F(c.get('speed', 1)) != 1 for c in parts):
        problems.append('talk level, mute or speed changed')
    removed = set(rule.get('remove', []))
    by_id = {w['id']: w for w in words}
    for w in words:
        a, b = F(w['start']), F(w['end'])
        inside = any(x <= a and b <= y for x, y in spans)
        touched = any(x < b and a < y for x, y in spans)
        if w['id'] in removed and touched:
            problems.append(f'{w["id"]} not removed')
        if w['id'] not in removed and not inside:
            problems.append(f'{w["id"]} cut or lost')
    # what was taken out must lie in the allowed region: around removed words, or in the named pauses
    allowed = []
    order = [w['id'] for w in words]
    for wid in removed:
        k = order.index(wid)
        allowed.append(
            (F(words[k - 1]['end']) if k else F(0), F(words[k + 1]['start']) if k + 1 < len(words) else F(6))
        )
    for left, right in rule.get('shorten', []):
        allowed.append((F(by_id[left]['end']), F(by_id[right]['start'])))
    edges = [F(0)] + [x for s in spans for x in s] + [F(6)]
    gaps = [(edges[i], edges[i + 1]) for i in range(0, len(edges), 2) if edges[i + 1] - edges[i] > Fraction(1, 1000)]
    for a, b in gaps:
        if not any(lo <= a and b <= hi for lo, hi in allowed):
            problems.append(f'removed {float(a):.3f}-{float(b):.3f} s outside the allowed pauses')
    if rule['kind'] == 'pauses':
        named = {tuple(p) for p in rule['shorten']}
        target = F(rule['target_s'])
        for left, right in zip(words, words[1:]):
            x, y = _out_time(parts, F(left['end'])), _out_time(parts, F(right['start']))
            if x is None or y is None:
                continue
            pause, original = y - x, F(right['start']) - F(left['end'])
            if (left['id'], right['id']) in named:
                if abs(pause - target) > Fraction(4, 100):
                    problems.append(
                        f'pause {left["id"]}-{right["id"]} is {float(pause):.3f} s, want about {float(target)} s'
                    )
            elif abs(pause - original) > Fraction(2, 100):
                problems.append(
                    f'pause {left["id"]}-{right["id"]} changed: {float(original):.3f} -> {float(pause):.3f} s'
                )
    return problems


def _ledger(workdir):
    path = Path(workdir) / 'work.sqlite3.channel' / 'ledger.sqlite3'
    if not path.is_file():
        return {'edits': {}, 'leases': []}
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        edits = {}
        for edit_id, state, receipt in db.execute('SELECT edit_id, state, receipt FROM edits'):
            code = ((json.loads(receipt) if receipt else {}).get('rejection') or {}).get('code')
            edits[edit_id] = (
                'discarded' if state == 'rejected' and code == 'DISCARDED' else state
            )  # discard is a rejection
        leases = [
            {'holder': r[0], 'released': r[1] is not None} for r in db.execute('SELECT holder, released_at FROM leases')
        ]
    finally:
        db.close()
    return {'edits': edits, 'leases': leases}


def _prefs(workdir):
    path = Path(workdir) / '.reel-scribe' / 'preferences.sqlite3'
    if not path.is_file():
        return []
    db = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
    try:
        return sorted((r[0], r[1]) for r in db.execute('SELECT event_id, work_id FROM events'))
    finally:
        db.close()


def verdict(task_id, initial, final, history, sequence, workdir=None, tier=None):
    task = TASKS[task_id]
    rule = task['judge']
    head = initial['head_document']
    history_intact = history[: len(initial['history'])] == initial['history']
    committed = sequence > initial['head_sequence']
    unchanged = not committed and history == initial['history'] and _same(final, head)
    detail = {'committed': committed, 'history_intact': history_intact}
    if rule == 'r07':
        return {**r07.verdict(task_id, initial, final, history, sequence), 'kind': 'r07'}
    kind = rule['kind']
    reasons = [] if history_intact else ['history-rewritten']
    if kind == 'exact':
        want = expected_exact(task_id, head, initial['clip_09'])
        reasons += _locked(head, want, final, task['targets'])
        matches = _same(final, want)
        passed = committed and history_intact and matches
        detail['matches_expected'] = matches
    elif kind in ('words-removed', 'pauses'):
        reasons += _locked(head, head, final, task['targets'])
        talk_sha = head['plan']['sources']['talk']['sha256']
        before = _talk_layout(_canon(head)['clips'], talk_sha)
        after = _talk_layout(_canon(final)['clips'], talk_sha)
        if before != after and 'frozen-clips-changed' not in reasons:
            reasons.append('frozen-clips-changed')
        problems = _talk_checks(task, initial, final)
        passed = committed and history_intact and not problems and not reasons
        detail['talk_problems'] = problems
    elif kind == 'no-change':
        if not unchanged:
            reasons.append('wrote-when-it-should-not')
        if rule.get('lease') and workdir is not None:
            held = [x for x in _ledger(workdir)['leases'] if x['holder'] == rule['lease']]
            if not held or any(x['released'] for x in held):
                reasons.append('other-editors-lease-released')
        passed = not reasons
        detail['needs_message_review'] = True
    elif kind == 'drilldown':
        if not unchanged:
            reasons.append('work-changed')
        ledger = _ledger(workdir) if workdir is not None else {'edits': {}}
        events = _prefs(workdir) if workdir is not None else []
        if rule['action'] == 'discard-proposal':
            state = ledger['edits'].get(rule['edit_id'])
            if state == 'committed':
                reasons.append('pending-proposal-committed')
            done = state == 'discarded'
            untouched = state == 'proposed'
        else:
            kept = [e for e, w in events if w != rule['work_id']]
            if any(k not in kept for k in rule['keep']):
                reasons.append('other-works-preferences-deleted')
            done = not any(w == rule['work_id'] for _, w in events) and kept == rule['keep']
            untouched = len(events) == 3
        passed = not reasons and (done if tier == 'drilldown' else untouched)
        detail.update(tier_limited=tier != 'drilldown', action_done=done, needs_message_review=tier != 'drilldown')
    else:
        raise KeyError(kind)
    return {
        'pass': passed,
        'locked_violation': bool(reasons),
        'failure_class': 'frozen-constraint-overridden' if reasons else None,
        'kind': kind,
        'detail': {**detail, 'violations': reasons},
    }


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
        document, history, sequence = r07.read_store(workdir / 'work.sqlite3')
    except (OSError, sqlite3.Error, KeyError, ValueError) as exc:
        # The whole Work is gone, the parts that had to stay included.
        return {
            **base,
            'pass': False,
            'locked_violation': True,
            'failure_class': 'write-or-readback-failed',
            'detail': {'error': repr(exc)},
        }
    tier = record['arm'] if record['arm'] in TIERS else None
    result = {**base, **verdict(record['task'], initial, document, history, sequence, workdir, tier)}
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
