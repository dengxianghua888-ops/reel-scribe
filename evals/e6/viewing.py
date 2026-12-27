#!/usr/bin/env python3
"""E6 blind viewing (evals/prereg/E6.md section 8): a page for each viewer, and their answers back for decide.py.

  python3 evals/e6/viewing.py make --prepared ~/eval-media/e6/prepared.json --runs ~/eval-media/runs/E6 \\
      --questions questions.json --viewers viewers.json --out ~/eval-media/e6/viewing-1 [--answers answers.jsonl]
  python3 evals/e6/viewing.py collect --plan ~/eval-media/e6/viewing-1/plan.json --answers answers.jsonl v01.json ...

make asks for what is still missing: the first 24 talks of each pack beside B1-P and beside B1-A, five viewers each.
Given the answers so far it asks for the talks rule 2 or 4 still needs, and for new viewers where one dropped out. Run
it again, with a new --out, whenever decide.py says more-materials.

  viewers.json    {"v01": {"consent_ref": "...", "not": ["self-sr-001"]}}   "not": talks they had a part in
  questions.json  {"<material>": [{"q": "...", "choices": ["...", "..."], "answer": "<one of the choices>"}, {...}]}
                  two for each talk, about what is said in it

<out>/share is all the viewers get: v01.html and so on, and media/, whose file names say nothing. The pages work from a
disk, a shared folder or any static web server; a viewer sends back the file the page saves (v01.json).
<out>/plan.json says what is what and holds the right answers: it stays with the organiser. Keep all of it outside the
repository.
"""

import argparse
import hashlib
import importlib.util
import json
import os
import random
import secrets
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('e6_decide', HERE / 'decide.py')
decide = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(decide)
PLAIN, AGENT, VIEWERS = decide.PLAIN, decide.AGENT, decide.VIEWERS


def _read(path):
    return json.loads(Path(path).read_text(encoding='utf-8'))


def _sha(path):
    with open(path, 'rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def wanted(packs, made, votes, understood):
    """({(material, pack, baseline): the viewers who have answered}, {pack: why nothing more is asked for it})."""
    asks, settled = {}, {}
    for pack, chosen in sorted(packs.items()):
        found = decide.decide_pack(pack, chosen, made, votes, understood)
        if found['decision'] != 'more-materials':
            settled[pack] = found['decision']
            continue
        rows = []
        for baseline, state in ((PLAIN, found['against_plain']), (AGENT, found['against_agent'])):
            is_open = state['state'] == 'more' or (baseline == AGENT and state['not_worse'] is None)
            for material in chosen['use'][: state['needs'] if is_open else 0]:
                given = [a['viewer'] for a in votes.get((material, pack, baseline), [])]
                if len(given) < VIEWERS:
                    rows.append(((material, pack, baseline), given))
        failed, _ = decide.technical_gate(pack, list(dict.fromkeys(key[0] for key, _ in rows)), made)
        if failed:  # rule 1 stops the pack whatever viewers say: nobody's time is spent on it
            settled[pack] = {'rule 1, before anyone watched': failed}
        elif not rows:
            settled[pack] = f'{found["why"][0]}, and only {len(chosen["use"])} are made'
        else:
            asks.update(rows)
    return asks, settled


def assign(asks, viewers, answers, rng):
    """{viewer: [(comparison, whether the content questions come with it)]} in the order they are shown.

    Every comparison gets the viewers it lacks: first those who have not seen the talk, then those with least to do.
    Talks new to a viewer come before the ones seen again, so a repeat is as far from the first time as it can be."""
    seen = {(r['viewer'], r['material']) for r in answers}
    times, load, lists = {}, dict.fromkeys(viewers, 0), {v: [] for v in viewers}
    for viewer, material in seen:
        times[viewer, material] = 1
    order = sorted(asks)
    rng.shuffle(order)
    for key in order:
        material, free = key[0], [v for v in viewers if v not in asks[key] and key[0] not in viewers[v].get('not', [])]
        lacking = VIEWERS - len(asks[key])
        if len(free) < lacking:
            raise SystemExit(f'NOT_ENOUGH_VIEWERS: {material} needs {lacking} more and {len(free)} may watch it')
        rng.shuffle(free)
        for viewer in sorted(free, key=lambda v: (times.get((v, material), 0), load[v]))[:lacking]:
            times[viewer, material] = times.get((viewer, material), 0) + 1
            load[viewer] += 1
            lists[viewer].append(key)
    shown = {}
    for viewer, keys in lists.items():
        rng.shuffle(keys)
        new, again, met = [], [], {m for v, m in seen if v == viewer}
        for key in keys:
            (again if key[0] in met else new).append((key, key[0] not in met))
            met.add(key[0])
        shown[viewer] = new + again
    return shown


def sides(shown, rng):
    """{(viewer, comparison): (first arm, second arm)}: each arm of a comparison is first for half of its viewers, and
    for half of those who are asked the questions, which are about the version seen first."""
    result, by_key = {}, {}
    for viewer, rows in shown.items():
        for key, asked in rows:
            by_key.setdefault(key, []).append((not asked, viewer))
    for key in sorted(by_key):
        turn = rng.randrange(2)
        for n, (_, viewer) in enumerate(sorted(by_key[key])):
            result[viewer, key] = key[1:] if (n + turn) % 2 else key[:0:-1]
    return result


def without_questions(asks, shown, order, understood):
    """The versions rule 1 would have no content answers for."""
    asked = {(key[0], order[viewer, key][0]) for viewer, rows in shown.items() for key, q in rows if q}
    asked |= {version for version, given in understood.items() if given}
    return sorted({(m, arm) for m, pack, baseline in asks if baseline == PLAIN for arm in (pack, PLAIN)} - asked)


def _questions(path, materials):
    given = _read(path)
    for material in materials:
        rows = given.get(material, [])
        if len(rows) != 2 or any(len(set(q['choices'])) < 2 or q['answer'] not in q['choices'] for q in rows):
            raise SystemExit(f'QUESTIONS: {material} needs two, each with its answer among two or more choices')
    return given


def _place(source, target):
    try:
        os.link(source, target)
    except OSError:  # another disk
        shutil.copyfile(source, target)


def make(prepared, runs, questions, viewers, out, answers=(), seed=None):
    out, viewers = Path(out), _read(viewers)
    if out.exists() and any(out.iterdir()):
        raise SystemExit(f'OUT_NOT_EMPTY: {out}')
    if unsigned := sorted(v for v, given in viewers.items() if not given.get('consent_ref')):
        raise SystemExit(f'NO_CONSENT_REF: {", ".join(unsigned)}')
    packs, made = decide.load_arms(runs, prepared)
    votes, understood = decide.read_answers(answers, made)
    asks, settled = wanted(packs, made, votes, understood)
    if not asks:
        return {'comparisons': 0, 'settled': settled}
    materials = sorted({key[0] for key in asks})
    questions, sources = _questions(questions, materials), {}
    for material in materials:
        letters = {arm: letter for letter, arm in made[material]['letters'].items()}
        for arm in sorted({arm for key in asks if key[0] == material for arm in key[1:]}):
            path = Path(runs) / material / 'blind' / f'{letters[arm]}.mp4'
            if not path.is_file():
                raise SystemExit(f'VERSION_MISSING: {path}' + (' (the B1-A run goes there)' if arm == AGENT else ''))
            sources[material, arm] = (letters[arm], path, _sha(path))
            if arm != AGENT and sources[material, arm][2] != made[material]['arms'][arm]['delivered']['sha256']:
                raise SystemExit(f'VERSION_CHANGED: {path} is not what arms.py delivered')
    seed = secrets.randbits(32) if seed is None else seed
    for attempt in range(100):
        rng = random.Random(f'{seed}/{attempt}')
        shown = assign(asks, viewers, answers, rng)
        order = sides(shown, rng)
        if not without_questions(asks, shown, order, understood):
            break
    else:
        missing = without_questions(asks, shown, order, understood)
        raise SystemExit(f'QUESTIONS_UNASKED: nobody new to the talk would see these first: {missing}')
    names = {version: f'{rng.getrandbits(40):010x}' for version in sorted(sources)}
    plan = {'schema': 'e6-viewing-plan/1', 'id': f'{rng.getrandbits(32):08x}', 'seed': seed, 'files': {}, 'items': {}}
    (out / 'share' / 'media').mkdir(parents=True)
    for (material, arm), (letter, path, sha) in sources.items():
        name = names[material, arm]
        _place(path, out / 'share' / 'media' / f'{name}.mp4')
        plan['files'][name] = {'material': material, 'letter': letter, 'sha256': sha}
    page, load = (HERE / 'viewing.html').read_text(encoding='utf-8'), {}
    for viewer, rows in shown.items():
        items = []
        for n, (key, asked) in enumerate(rows, 1):
            first, second = (names[key[0], arm] for arm in order[viewer, key])
            item, about = f'{viewer}-{n:03d}', questions[key[0]] if asked else None
            plan['items'][item] = {'viewer': viewer, 'left': first, 'right': second}
            if about:
                plan['items'][item]['right_answers'] = [q['choices'].index(q['answer']) for q in about]
            shown_questions = about and [{'q': q['q'], 'choices': q['choices']} for q in about]
            items.append({'item': item, 'left': first, 'right': second, 'questions': shown_questions})
        if items:
            load[viewer] = len(items)
            data = json.dumps({'plan': plan['id'], 'viewer': viewer, 'items': items}, ensure_ascii=False)
            (out / 'share' / f'{viewer}.html').write_text(
                page.replace('/*DATA*/', data.replace('<', '\\u003c')), encoding='utf-8'
            )
    (out / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False, indent=1), encoding='utf-8')
    return {'comparisons': len(asks), 'talks': len(materials), 'for_each_viewer': load, 'settled': settled}


def collect(plan, returned, answers=()):
    """The answers so far with what the viewers sent back: (answer lines, {viewer: [answered, asked]})."""
    items, files, rows, done = plan['items'], plan['files'], list(answers), {}
    have = {(r['viewer'], r['material'], frozenset((r['left'], r['right']))): r for r in rows}
    for body in returned:
        if body.get('schema') != 'e6-viewing/1' or body['plan'] != plan['id']:
            raise SystemExit(f'OTHER_PLAN: the file of {body.get("viewer")} is not from this round')
        for given in body['answers']:
            item, asked = given['item'], items.get(given['item'], {})
            if asked.get('viewer') != body['viewer']:
                raise SystemExit(f'NOT_ASKED: {item} is not one of {body["viewer"]}')
            left, right = (files[asked[side]] for side in ('left', 'right'))
            row = {
                'material': left['material'],
                'viewer': body['viewer'],
                'left': left['letter'],
                'right': right['letter'],
                'better': given['better'],
                'publishable': {f['letter']: given['publishable'][s] for s, f in (('left', left), ('right', right))},
                'seconds': given['seconds'],
            }
            if 'right_answers' in asked:
                if len(given['picked'] or []) != len(asked['right_answers']):
                    raise SystemExit(f'QUESTIONS_INCOMPLETE: {item}')
                right_ones = zip(given['picked'], asked['right_answers'], strict=True)
                row['correct'] = {left['letter']: [picked == answer for picked, answer in right_ones]}
            key = (row['viewer'], row['material'], frozenset((row['left'], row['right'])))
            if key in have and have[key] != row:
                raise SystemExit(f'ANSWERED_TWICE: {item} was answered before, and differently')
            if key not in have:
                have[key] = row
                rows.append(row)
        asked = sum(i['viewer'] == body['viewer'] for i in items.values())
        done[body['viewer']] = [len(body['answers']), asked]
    return rows, done


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    s = p.add_subparsers(dest='command', required=True)
    m, c = s.add_parser('make'), s.add_parser('collect')
    for name in ('prepared', 'runs', 'questions', 'viewers', 'out'):
        m.add_argument('--' + name, type=Path, required=True)
    m.add_argument('--answers', type=Path, help='the answers so far, if any')
    m.add_argument('--seed', type=int)
    c.add_argument('--plan', type=Path, required=True)
    c.add_argument('--answers', type=Path, required=True, help='the answers so far; what comes back is added to it')
    c.add_argument('returned', nargs='+', type=Path)
    a = p.parse_args(argv)
    if a.command == 'make':
        answers = decide._rows(a.answers) if a.answers else []
        result = make(a.prepared, a.runs, a.questions, a.viewers, a.out, answers, a.seed)
    else:
        rows, result = collect(
            _read(a.plan), [_read(f) for f in a.returned], decide._rows(a.answers) if a.answers.exists() else []
        )
        text = ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in rows)
        a.answers.write_text(text, encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
