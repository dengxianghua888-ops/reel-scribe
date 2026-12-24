#!/usr/bin/env python3
"""E7 scoring (evals/prereg/E7.md §4-5): agreement of the model reviewer with human labels.

Inputs:
  items.jsonl, key.json        from build_items.py
  labels                       two labeller CSVs (labeler.csv filled in: item_id, question_id, answer) and an
                               optional adjudication CSV of the same shape for the items they disagree on; the
                               reference label is their common answer or the adjudicated one
  model answers (jsonl)        {"ask_id", "answer"} per model ask

Answers are normalised: ab -> A | B | same (then mapped to pack | baseline | same through the key),
deliverable -> yes | no, content -> the chosen option per question (scored against the key); a content answer
that is not one of the question's choices counts as missing, not as wrong.

Reports per category and pooled: raw agreement, Cohen's kappa with an item-level bootstrap 95%
interval, human-human kappa, the swap flip rate for A/B items (Wilson 95%), defect detection by
kind, and the decision of §5: pre-screening allowed only when pooled kappa >= 0.6, flip rate <= 10%
and deliverable kappa >= 0.6. A/B and deliverability must also meet the human agreement rule.

  python3 evals/e7/score.py --items items.jsonl --key key.json --labels l1.csv l2.csv [--adjudicated adj.csv] \
      --model answers.jsonl
"""

import argparse
import csv
import json
import math
import random
import sys
from collections import Counter
from pathlib import Path

AB = {'a': 'A', 'b': 'B', '差不多': 'same', 'same': 'same', 'tie': 'same', '一样': 'same'}
YES_NO = {'能': 'yes', 'yes': 'yes', '可以': 'yes', '不能': 'no', 'no': 'no', '不可以': 'no'}


def normalise(category, answer):
    text = str(answer or '').strip()
    if category == 'ab':
        return AB.get(text.lower(), AB.get(text)) or (text.upper() if text.upper() in ('A', 'B') else None)
    if category == 'deliverable':
        head = text.split('，')[0].split(',')[0].split('。')[0].strip().lower()
        return YES_NO.get(head)
    return text


def kappa(pairs):
    """Cohen's kappa for nominal labels; None when undefined (no pairs, or one category only and agreed)."""
    pairs = [(a, b) for a, b in pairs if a is not None and b is not None]
    n = len(pairs)
    if not n:
        return None
    observed = sum(a == b for a, b in pairs) / n
    left, right = Counter(a for a, _ in pairs), Counter(b for _, b in pairs)
    expected = sum(left[c] * right[c] for c in set(left) | set(right)) / (n * n)
    if expected == 1:  # one category only: chance agreement is total, so agreement says nothing about reliability
        return None
    return (observed - expected) / (1 - expected)


def bootstrap(pairs, rounds=1000, seed=7):
    rng = random.Random(seed)
    values = []
    for _ in range(rounds):
        sample = [pairs[rng.randrange(len(pairs))] for _ in pairs]
        value = kappa(sample)
        if value is not None:
            values.append(value)
    if not values:
        return None
    values.sort()
    return [round(values[int(0.025 * len(values))], 4), round(values[int(0.975 * len(values)) - 1], 4)]


def wilson(x, n, z=1.96):
    if n == 0:
        return None
    p = x / n
    centre = (p + z * z / (2 * n)) / (1 + z * z / n)
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)
    return [round(centre - half, 4), round(centre + half, 4)]


def _read_csv(path):
    """item_id -> answer. Rows with a question_id (content items in labeler.csv) are gathered into
    {question id: answer} per item, the shape _content_choice reads; a JSON answer in a single row also works."""
    labels = {}
    with Path(path).open(encoding='utf-8') as handle:
        for row in csv.DictReader(handle):
            if (row.get('question_id') or '').strip():
                gathered = labels.setdefault(row['item_id'], {})
                gathered[row['question_id'].strip()] = row['answer']
            else:
                labels[row['item_id']] = row['answer']
    return labels


def _ab_to_arm(label, pack_side):
    if label == 'same':
        return 'same'
    if label in ('A', 'B'):
        return 'pack' if label == pack_side else 'baseline'
    return None


def _content_choice(value, answers, choices=None):
    """{question id: chosen option} when every question has an answer that is one of its choices; else None
    (counted as missing, never as a wrong answer)."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if not isinstance(value, dict) or any(value.get(q) in (None, '') for q in answers):
        return None
    chosen = {q: str(value[q]).strip() for q in answers}
    if choices and any(q in choices and chosen[q] not in choices[q] for q in answers):
        return None
    return chosen


PRESCREEN_CATEGORIES = ('ab', 'deliverable')  # the categories the prescreen rule reads (pooled and deliverable kappa)


def score(items, key, labeller_a, labeller_b, adjudicated, model, rounds=1000):
    by_ask = {row['ask_id']: row['answer'] for row in model}
    duplicate_asks = sorted(k for k, n in Counter(row['ask_id'] for row in model).items() if n > 1)
    missing_asks = []
    rows = {'ab': [], 'deliverable': [], 'content': []}
    human, flips, detection, unresolved = {'ab': [], 'deliverable': [], 'content': []}, [], {}, []
    for item in items:
        iid, category = item['item_id'], item['category']
        truth = key['items'][iid]
        if category == 'content':
            answers = truth['answers']
            choices = {q['id']: [str(c).strip() for c in q['choices']] for q in item.get('questions', [])}
            chosen = _content_choice(by_ask.get(f'{iid}-1'), answers, choices)
            a = _content_choice(labeller_a.get(iid), answers, choices)
            b = _content_choice(labeller_b.get(iid), answers, choices)
            reference = None
            if a is not None and b is not None:
                reference = a if a == b else _content_choice(adjudicated.get(iid), answers, choices)
            if chosen is None:
                missing_asks.append(f'{iid}-1')
            if reference is None:
                unresolved.append(iid)
            expected = {q: str(ans).strip() for q, ans in answers.items()}

            def result(choice):
                if choice is None:
                    return None
                return 'right' if choice == expected else 'wrong'

            rows['content'].append((result(chosen), result(reference)))
            human['content'].append((result(a), result(b)))
            continue
        a, b = normalise(category, labeller_a.get(iid)), normalise(category, labeller_b.get(iid))
        if category == 'ab':
            a, b = _ab_to_arm(a, truth['pack_side']), _ab_to_arm(b, truth['pack_side'])
        human[category].append((a, b))
        reference = a if a == b else normalise(category, adjudicated.get(iid))
        if category == 'ab' and a != b:
            reference = _ab_to_arm(reference, truth['pack_side'])
        if reference is None or a is None or b is None:
            unresolved.append(iid)
            reference = None
        first = normalise(category, by_ask.get(f'{iid}-1'))
        if first is None:
            missing_asks.append(f'{iid}-1')
        if category == 'ab':
            first_arm = _ab_to_arm(first, truth['pack_side'])
            second_arm = _ab_to_arm(normalise('ab', by_ask.get(f'{iid}-2')), truth['pack_side'])
            if second_arm is None:
                missing_asks.append(f'{iid}-2')
            if first_arm is not None and second_arm is not None:
                flips.append(first_arm != second_arm)
            rows['ab'].append((first_arm, reference))
        else:
            rows['deliverable'].append((first, reference))
            defect = truth.get('defect')
            if defect:
                kind = defect['defect']
                hit = detection.setdefault(kind, [0, 0])
                hit[1] += 1
                hit[0] += first == 'no'
    report = {'categories': {}, 'human_human': {}, 'detection': {}}
    pooled = rows['ab'] + rows['deliverable']
    for category, pairs in rows.items():
        report['categories'][category] = {
            'n': len(pairs),
            'agreement': round(
                sum(x == y for x, y in pairs if x and y) / max(1, sum(1 for x, y in pairs if x and y)), 4
            ),
            'kappa': None if kappa(pairs) is None else round(kappa(pairs), 4),
            'kappa_95': bootstrap(pairs, rounds) if pairs else None,
        }
    report['categories']['pooled'] = {
        'n': len(pooled),
        'kappa': None if kappa(pooled) is None else round(kappa(pooled), 4),
        'kappa_95': bootstrap(pooled, rounds) if pooled else None,
    }
    not_adopted = []
    for category, pairs in human.items():
        if pairs:
            value = kappa(pairs)
            report['human_human'][category] = None if value is None else round(value, 4)
            if value is not None and value < 0.6:
                not_adopted.append(category)
    report['flip'] = {
        'n': len(flips),
        'rate': round(sum(flips) / len(flips), 4) if flips else None,
        'wilson_95': wilson(sum(flips), len(flips)),
    }
    report['detection'] = {
        kind: {'detected': x, 'n': n, 'rate': round(x / n, 4)} for kind, (x, n) in sorted(detection.items())
    }
    report['unresolved_items'] = unresolved
    report['missing_or_invalid_model_asks'] = missing_asks
    report['duplicate_model_asks'] = duplicate_asks
    pooled_k = report['categories']['pooled']['kappa']
    deliverable_k = report['categories']['deliverable']['kappa']
    flip_rate = report['flip']['rate']
    complete = not (unresolved or missing_asks or duplicate_asks)
    # §5 rule 4: a category whose two labellers agree below 0.6 is not adopted, so the prescreen cannot rest on it.
    labels_reliable = all((report['human_human'].get(c) or 0) >= 0.6 for c in PRESCREEN_CATEGORIES)
    allowed = (
        complete
        and labels_reliable
        and pooled_k is not None
        and pooled_k >= 0.6
        and deliverable_k is not None
        and deliverable_k >= 0.6
        and flip_rate is not None
        and flip_rate <= 0.10
    )
    report['decision'] = {
        'prescreen_allowed': allowed,
        'complete_evidence': complete,
        'labels_reliable': labels_reliable,
        'blind_spots': sorted(kind for kind, d in report['detection'].items() if d['rate'] < 0.5),
        'categories_not_adopted': sorted(not_adopted),
        'rule': (
            'pooled kappa >= 0.6, deliverable kappa >= 0.6 and flip rate <= 10% (point estimates, E7 §5 rule 1); '
            'labeller-labeller kappa >= 0.6 on ab and deliverable (rule 4)'
        ),
    }
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--items', required=True)
    parser.add_argument('--key', required=True)
    parser.add_argument('--labels', nargs=2, required=True)
    parser.add_argument('--adjudicated')
    parser.add_argument('--model', required=True)
    args = parser.parse_args(argv)
    items = [json.loads(line) for line in Path(args.items).read_text(encoding='utf-8').splitlines() if line.strip()]
    key = json.loads(Path(args.key).read_text(encoding='utf-8'))
    model = [json.loads(line) for line in Path(args.model).read_text(encoding='utf-8').splitlines() if line.strip()]
    report = score(
        items,
        key,
        _read_csv(args.labels[0]),
        _read_csv(args.labels[1]),
        _read_csv(args.adjudicated) if args.adjudicated else {},
        model,
    )
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
