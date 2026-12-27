#!/usr/bin/env python3
"""Apply the E6 decision rules (evals/prereg/E6.md section 5) to the viewers' answers, for each pack on its own.

  python3 evals/e6/decide.py --prepared ~/eval-media/e6/prepared.json --runs ~/eval-media/runs/E6 --answers answers.jsonl
  python3 evals/e6/decide.py --power      # how often a pack of a given quality is let through, before anyone watches

--runs holds one folder per material as arms.py wrote it. answers.jsonl holds one line per comparison a viewer judged,
by letter only; the arms are looked up here:

  {"material": "m01", "viewer": "v07", "left": "C", "right": "A", "better": "left" | "right" | "same",
   "publishable": {"C": true, "A": false}, "correct": {"C": [true, false]}}

"correct" marks the two content questions, asked once per viewer and material, right after the first version seen:
every version has the same talk, so later answers would tell what the viewer remembers. Files with answers stay
outside the repository.
"""

import argparse
import importlib.util
import json
import random
import sys
from pathlib import Path
from statistics import NormalDist, mean

HERE = Path(__file__).resolve().parent
_spec = importlib.util.spec_from_file_location('e5_decide', HERE.parent / 'tasks' / 'e5' / 'decide.py')
e5 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(e5)
PLAIN, AGENT = 'B1-P', 'B1-A'
VIEWERS, FIRST, SECOND = 5, 24, {'low-icc': 56, 'high-icc': 86}
BAR, NOT_WORSE, ICC_LIMIT = 0.55, 0.45, 0.15
LESS_UNDERSTOOD = 0.05  # rule 1: at most this far below B1-P
MORE_UNDELIVERABLE = 0.05  # rule 3: at most this far above B1-P
VOTE = {'pack': 2, 'same': 1, 'baseline': 0}  # in halves


def _rows(path):
    return [json.loads(line) for line in Path(path).read_text(encoding='utf-8').splitlines() if line.strip()]


def load_arms(runs, prepared):
    """{pack: {'use': material ids in the list's order, 'left_out': {id: why}}} and each material's arms.json."""
    prepared, made = json.loads(Path(prepared).read_text(encoding='utf-8')), {}
    for record in prepared['materials']:
        folder = Path(runs) / record['id']
        if (folder / 'arms.json').is_file():
            manifest = json.loads((folder / 'arms.json').read_text(encoding='utf-8'))
            manifest['letters'] = json.loads((folder / 'unblind.json').read_text(encoding='utf-8'))
            made[record['id']] = manifest
    if spoiled := sorted(m for m, a in made.items() if a['deviations']):
        raise SystemExit(f'DEVIATIONS: made for a trial, not for E6: {", ".join(spoiled)}')
    if len({a['definition']['sha256'] for a in made.values()}) > 1:
        raise SystemExit('DEFINITION_CHANGED: the materials were made with different B1-P definitions')
    packs = {}
    for pack, given in prepared['per_pack'].items():
        packs[pack] = {'use': [], 'left_out': {}}
        for material in given['ids']:
            arms = made.get(material, {}).get('arms', {})
            if pack not in arms:
                break  # the list is followed in order: nothing after a material still to be made is used
            if arms[pack]['events']['SCHEDULED'] == 0:
                packs[pack]['left_out'][material] = 'no component scheduled: the same as B1-P'
            else:
                packs[pack]['use'].append(material)
    return packs, made


def read_answers(rows, made):
    """{(material, pack, baseline): [answer]}, each {'viewer', 'vote', 'publishable': {arm: bool}}; and
    {(material, arm): [share of the questions right]}."""
    votes, understood, seen, asked = {}, {}, set(), set()
    for n, row in enumerate(rows, 1):
        where, letters = f'answer {n}', made.get(row['material'], {}).get('letters', {})
        shown = {side: letters.get(row[side]) for side in ('left', 'right')}
        baseline = next((a for a in shown.values() if a in (PLAIN, AGENT)), None)
        pack = next((a for a in shown.values() if a not in (PLAIN, AGENT, None)), None)
        if not baseline or not pack:
            raise SystemExit(f'NOT_A_COMPARISON: {where} is not a pack beside B1-P or B1-A')
        key = (row['material'], pack, baseline)
        if (row['viewer'], key) in seen:
            raise SystemExit(f'ANSWERED_TWICE: {where}, viewer {row["viewer"]}')
        seen.add((row['viewer'], key))
        if row['better'] not in ('left', 'right', 'same'):
            raise SystemExit(f'UNKNOWN_CHOICE: {where}')
        publishable = {letters[k]: v for k, v in row['publishable'].items() if k in letters}
        if set(publishable) != {pack, baseline} or not all(isinstance(v, bool) for v in publishable.values()):
            raise SystemExit(f'PUBLISHABLE_MISSING: {where} needs yes or no for both versions')
        better = 'same' if row['better'] == 'same' else 'pack' if shown[row['better']] == pack else 'baseline'
        votes.setdefault(key, []).append({'viewer': row['viewer'], 'vote': VOTE[better], 'publishable': publishable})
        for letter, right in (row.get('correct') or {}).items():
            if (row['viewer'], row['material']) in asked or letters.get(letter) not in (pack, baseline):
                raise SystemExit(f'QUESTIONS_ASKED_TWICE: {where}: once per viewer and material')
            if len(right) != 2 or not all(isinstance(r, bool) for r in right):
                raise SystemExit(f'QUESTIONS_INCOMPLETE: {where} needs two results')
            asked.add((row['viewer'], row['material']))
            understood.setdefault((row['material'], letters[letter]), []).append(mean(right))
    return votes, understood


def icc(votes):
    """One-way ANOVA estimate of how alike the votes on one material are; ``votes`` has a list per material."""
    m, k = len(votes), len(votes[0])
    grand, means = mean(v for row in votes for v in row), [mean(row) for row in votes]
    between = k * sum((x - grand) ** 2 for x in means) / (m - 1)
    within = sum((v - x) ** 2 for row, x in zip(votes, means, strict=True) for v in row) / (m * (k - 1))
    spread = between + (k - 1) * within
    return (between - within) / spread if spread else 0.0


def compare(votes):
    """Rule 2 for one baseline. ``votes`` has the five votes, in halves, per material in the list's order.

    ``state``: ``better`` (past the 55% bar), ``not-better``, or ``more``: ``needs`` materials in all. ``materials`` is
    how many it was settled on; more of them do not open it again. ``not_worse`` is rule 4's 45% bar, read at the same
    two looks (99% at the first, 95% at the second), ``None`` while it is open."""
    scale, low = 2 * VIEWERS, lambda rows, tail: e5.interval([sum(v) for v in rows], scale, tail)[0]
    if len(votes) < FIRST:
        return {'state': 'more', 'needs': FIRST, 'materials': len(votes), 'not_worse': None}
    first = votes[:FIRST]
    alike, rate, bound = icc(first), mean(map(sum, first)) / scale, low(first, 0.005)
    needs = SECOND['low-icc' if alike <= ICC_LIMIT else 'high-icc']
    looks = [{'materials': FIRST, 'win_rate': rate, 'lower_99': bound, 'icc': round(alike, 3)}]
    state = 'not-better' if rate < BAR - 1e-9 else 'better' if bound > BAR + 1e-9 else 'more'
    not_worse, settled = True if bound > NOT_WORSE + 1e-9 else None, FIRST
    if len(votes) >= needs:
        bound = low(votes[:needs], 0.025)
        looks.append({'materials': needs, 'win_rate': mean(map(sum, votes[:needs])) / scale, 'lower_95': bound})
        not_worse = bool(not_worse or bound > NOT_WORSE + 1e-9)
        if state == 'more':
            state, settled = 'better' if bound > BAR + 1e-9 else 'not-better', needs
    return {'state': state, 'needs': needs, 'materials': settled, 'not_worse': not_worse, 'looks': looks}


def _votes(answers, materials, pack, baseline):
    """The votes for the materials answered in full, up to the first that is not."""
    rows = []
    for material in materials:
        given = answers.get((material, pack, baseline), [])
        if len(given) > VIEWERS:
            raise SystemExit(f'TOO_MANY_VIEWERS: {material}, {pack} beside {baseline}: {len(given)}, not {VIEWERS}')
        if len(given) < VIEWERS:
            break
        rows.append([a['vote'] for a in given])
    return rows


def _not_passed(arm):
    """Every check of the technical gate a version did not pass; one that could not run was not passed."""
    b0 = arm['release_checks']['B0']
    missed = {} if arm['same_cut'] else {'same-cut': 'the picture edit or the sound tracks differ from the cut'}
    return {**b0['failed'], **dict.fromkeys(b0['not_run'], 'not run'), **missed}


def technical_gate(pack, used, made):
    """Rule 1's checks, ``({material: {check: detail}}, the same)``: what only the pack fails, and what B1-P fails on
    the same talk too. The second is the talk's, not the pack's."""
    own, both = {}, {}
    for material in used:
        arms = made[material]['arms']
        found, plain = (_not_passed(arms[arm]) for arm in (pack, PLAIN))
        for name, detail in found.items():
            (both if name in plain else own).setdefault(material, {})[name] = detail
    return own, both


def by_source(pack, used, votes):
    """The win rate over B1-P for public and self-recorded talks apart: reported, never decided on (section 3)."""
    rates = {}
    for material in used:
        source = 'self-recorded' if material.startswith('self-') else 'public'
        rates.setdefault(source, []).append(mean(a['vote'] for a in votes[material, pack, PLAIN]) / 2)
    return {s: {'materials': len(r), 'win_rate': mean(r)} for s, r in sorted(rates.items())}


def decide_pack(pack, chosen, made, votes, understood):
    use, result = chosen['use'], {'left_out': chosen['left_out']}
    plain = compare(_votes(votes, use, pack, PLAIN))
    agent = compare(_votes(votes, use, pack, AGENT))
    used = use[: plain['materials']]
    result.update(materials=len(used), against_plain=plain, against_agent=agent)
    result['by_source'] = by_source(pack, used, votes)
    result['technical_gate'], result['failed_by_both'] = technical_gate(pack, used, made)
    if result['technical_gate']:
        return {'decision': 'not-released', 'why': ['rule 1: the technical gate'], **result}
    if plain['state'] == 'more':
        return {'decision': 'more-materials', 'why': [f'rule 2: {plain["needs"]} in all'], **result}
    if missing := [m for m in used if not understood.get((m, pack)) or not understood.get((m, PLAIN))]:
        raise SystemExit(f'QUESTIONS_MISSING: {pack} or B1-P has no content answers on {", ".join(missing)}')
    right = {arm: mean(mean(understood[m, arm]) for m in used) for arm in (pack, PLAIN)}
    refused = {
        arm: mean(not a['publishable'][arm] for m in used for a in votes[m, pack, PLAIN]) for arm in (pack, PLAIN)
    }
    result.update(questions_right=right, undeliverable=refused)
    why = []
    if right[pack] < right[PLAIN] - LESS_UNDERSTOOD - 1e-9:
        why.append('rule 1: understood less than B1-P')
    if plain['state'] == 'not-better':
        why.append('rule 2: not shown to be preferred to B1-P')
    if refused[pack] > refused[PLAIN] + MORE_UNDELIVERABLE + 1e-9:
        why.append('rule 3: undeliverable more often than B1-P')
    if why:
        return {'decision': 'not-released', 'why': why, **result}
    if agent['state'] == 'better':
        return {'decision': 'default', 'why': [], **result}
    if agent['state'] == 'more' or agent['not_worse'] is None:
        settled = 'limited-trial already; ' if agent['not_worse'] else ''
        return {'decision': 'more-materials', 'why': [f'{settled}rule 4: {agent["needs"]} in all'], **result}
    if agent['not_worse']:
        return {'decision': 'limited-trial', 'why': ['not shown to be preferred to B1-A'], **result}
    return {'decision': 'not-on-the-shelf', 'why': ['rule 4: not shown to be no worse than B1-A'], **result}


def decide(prepared, runs, answers):
    packs, made = load_arms(runs, prepared)
    votes, understood = read_answers(_rows(answers), made)
    return {pack: decide_pack(pack, chosen, made, votes, understood) for pack, chosen in sorted(packs.items())}


# ---------------------------------------------------------------- how good the rules are


def power(simulations=200, seed=20261225, alike=0.3, ties=0.2, margins=(0.0, 0.05)):
    """How often rules 2 and 3 are passed by a pack whose true win rate and undeliverable rate are given. Answers on
    one material are as alike as gate_power.py assumes (ICC 0.3), a fifth of the votes are ties. Assumptions: E6 has
    not run."""
    rng, normal = random.Random(seed), NormalDist()

    def vote(material_rate):
        return 1 if rng.random() < ties else 2 * (rng.random() < material_rate)

    def refusals(rates, n):
        """The share of 'no' to 'publish as it is' for B1-P and the pack, from the same viewers."""
        cuts, counts = [normal.inv_cdf(r) for r in rates], [0, 0]
        for _ in range(n):
            shared = rng.gauss(0, alike**0.5)
            for _ in range(VIEWERS):
                for arm in (0, 1):
                    counts[arm] += shared + rng.gauss(0, (1 - alike) ** 0.5) < cuts[arm]
        return [c / (n * VIEWERS) for c in counts]

    table = {}
    for name, win, rates in (
        ('no better than B1-P, as deliverable', 0.5, (0.1, 0.1)),
        ('better (65%), as deliverable', 0.65, (0.1, 0.1)),
        ('much better (75%), as deliverable', 0.75, (0.1, 0.1)),
        ('much better (75%), undeliverable 5 points more often', 0.75, (0.1, 0.15)),
        ('much better (75%), undeliverable 10 points more often', 0.75, (0.1, 0.2)),
    ):
        p, spread = (win - ties / 2) / (1 - ties), 1 / alike - 1
        passed = {'rule 2': 0, **{f'rules 2 and 3, margin {100 * m:.0f} points': 0 for m in margins}}
        for _ in range(simulations):
            shares = [rng.betavariate(p * spread, (1 - p) * spread) for _ in range(SECOND['high-icc'])]
            found = compare([[vote(s) for _ in range(VIEWERS)] for s in shares])
            if found['state'] != 'better':
                continue
            passed['rule 2'] += 1
            plain, pack = refusals(rates, found['materials'])
            for m in margins:
                passed[f'rules 2 and 3, margin {100 * m:.0f} points'] += pack <= plain + m + 1e-9
        table[name] = {k: round(v / simulations, 2) for k, v in passed.items()}
    return table


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--prepared', type=Path)
    p.add_argument('--runs', type=Path)
    p.add_argument('--answers', type=Path)
    p.add_argument('--power', action='store_true')
    a = p.parse_args(argv)
    if a.power:
        result = power()
    elif a.prepared and a.runs and a.answers:
        result = decide(a.prepared, a.runs, a.answers)
    else:
        p.error('give --prepared, --runs and --answers, or --power')
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
