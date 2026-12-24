#!/usr/bin/env python3
"""Builds E7's clip-question set (evals/prereg/E7.md §3): 200 items by default.

  ab           80 pairs from E6 arms (a pack against B1-P), "which is better / about the same";
               the model is asked twice: the files keep their labels A and B, the second ask only
               shows them in the other order, so a reviewer that follows position flips its label
  deliverable  80 single clips, "can this be published as it is": half clean, half with a known
               defect from inject.py, the six defect kinds as evenly as the count allows. The two
               face defects (caption or component over the face) only go to clips with a detected
               face box: on a clip without one the "face" would be the injector's default box and
               the defect would not be what its name says. When there are too few such clips the
               remaining face defects become the least used other kinds, and the summary says so
  content      40 clips with two human-written content questions each, answer keys kept apart

Inputs, in a JSON config (e7-build/1):
  e6_arms        directories written by evals/e6/arms.py (arms.json, delivered files)
  material_locks material lock files that list every E6 material (the public lock and, with self-recordings,
                 the private copy outside Git); required with e6_arms. A material in no lock is refused; a
                 self-recorded one is skipped and counted, because its recording consent covers E6 only
                 (evals/resources.md, recording consent)
  approved_ab    operator-reviewed E7 approvals: {material: [delivered SHA-256, ...]}. A pair is used only when
                 both delivered files are listed for its material and still have those bytes (README, E7 approval)
  clean_clips    [{"path", "face_rect"?, "face_source"?}] clips that are fine as they are (evals/e7/clips.py cuts them)
  content        [{"path", "questions": [{"id", "q", "choices", "answer"}]}]
  counts         optional override of {"ab", "deliverable", "content"}
  seed           integer; every random choice comes from it

Outputs in --out:
  media/                  every clip the reviewers see, named by item only
  items.jsonl             what labellers and the model see: item, asks, files, question
  key.json                what nobody under review sees: arms behind A/B, defect records, answers
  labeler.csv             for each human labeller: one row per item (first-order ask), one per question for content
                          items (question_id and choices filled; the answer column takes one choice)
  model_requests.jsonl    one row per model ask (A/B items twice, swapped)
"""

import argparse
import csv
import hashlib
import json
import random
import re
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inject  # noqa: E402

DEFAULT_COUNTS = {'ab': 80, 'deliverable': 80, 'content': 40}
SELF_RECORDED = 'self-recorded'  # evals/materials/self_recorded.py CHANNEL
FACE_DEFECTS = ('caption-over-face', 'component-over-face')
QUESTIONS = {
    'ab': '看完两版，哪一版更好？回答 A、B 或“差不多”。',
    'deliverable': '这一版能否直接发布？回答“能”或“不能”；不能时写一句原因。',
    'content': '看完回答下面每一题：从该题的选项里照抄一个。',
}
CHOICES = {'ab': ['A', 'B', '差不多'], 'deliverable': ['能', '不能']}
# What score.py reads for a content ask: one object, every question id -> one of its choices copied exactly.
CONTENT_ANSWER_FORMAT = 'JSON object: {"<question id>": "<one of its choices, copied exactly>"} with every question id'
CHOICE_SEPARATOR = ' | '
LABELER_COLUMNS = ['item_id', 'category', 'files', 'question_id', 'question', 'choices', 'answer', 'note']
TYPOS = [
    ('这台手机续航很长', '这台手机续肮很长'),
    ('同价位里最轻的一台', '同价位里最经的一台'),
    ('先看续航再谈性能', '先看续航再谈姓能'),
    ('这个功能真的好用', '这个功能真的好甩'),
]


class BuildError(Exception):
    pass


def _approvals(config):
    """approved_ab from the config: material id -> list of SHA-256 digests (README, E7 approval)."""
    approved_ab = config.get('approved_ab', {})
    if not isinstance(approved_ab, dict) or any(
        not isinstance(hashes, list)
        or any(not isinstance(h, str) or not re.fullmatch(r'[0-9a-f]{64}', h) for h in hashes)
        for hashes in approved_ab.values()
    ):
        raise BuildError('E7_AB_INVALID_APPROVALS: expected material IDs mapped to lists of SHA-256 digests')
    return approved_ab


def _channels(lock_paths):
    """Material id -> channel over the given material locks."""
    channels = {}
    for path in lock_paths:
        for entry in json.loads(Path(path).expanduser().read_text(encoding='utf-8'))['files']:
            channels[entry['id']] = entry.get('channel', 'public')
    return channels


def _pairs(arms_dirs, channels, consent_skipped, approved_ab):
    pairs = []
    for folder in arms_dirs:
        manifest = json.loads((Path(folder) / 'arms.json').read_text(encoding='utf-8'))
        material = manifest['material']
        if material not in channels:
            raise BuildError(
                f'E7_MATERIAL_UNKNOWN: {material} is in no material lock, so its consent cannot be checked'
            )
        if channels[material] == SELF_RECORDED:
            consent_skipped.append(material)
            continue
        approved = approved_ab.get(material, [])
        if not approved:
            continue
        arms = manifest['arms']
        if 'B1-P' not in arms:
            continue
        for name, arm in sorted(arms.items()):
            if name != 'B1-P' and arm.get('events', {}).get('SCHEDULED', 0) > 0:
                pack, baseline = arm['delivered'], arms['B1-P']['delivered']
                if all(side.get('sha256') and side['sha256'] in approved for side in (pack, baseline)):
                    pairs.append({'material': material, 'pack': name, 'pack_file': pack, 'baseline_file': baseline})
    return pairs


def _assign_defects(clean, n_plain, kinds, shortfalls):
    """(clips left clean, [(clip, defect kind)]). Face defects take clips with a face box first, so the
    clean and injected halves are drawn from what is left in the shuffled order."""
    with_face = [c for c in clean if c.get('face_rect')]
    need = sum(k in FACE_DEFECTS for k in kinds)
    reserved = with_face[:need]
    if len(reserved) < need:
        kinds = list(kinds)
        others = [k for k in inject.DEFECTS if k not in FACE_DEFECTS]
        used = {k: kinds.count(k) for k in others}
        for i in [i for i, k in enumerate(kinds) if k in FACE_DEFECTS][len(reserved) :]:
            swap = min(others, key=lambda k: (used[k], others.index(k)))
            kinds[i], used[swap] = swap, used[swap] + 1
        shortfalls['face_defects'] = (
            f'{len(with_face)} clean clips with a face box, {need} face defects wanted; '
            f'{need - len(reserved)} became other kinds'
        )
    chosen = {id(c) for c in reserved}
    rest = [c for c in clean if id(c) not in chosen]
    plain, others_pool = rest[:n_plain], iter(rest[n_plain:])
    faces = iter(reserved)
    return plain, [(next(faces) if k in FACE_DEFECTS else next(others_pool), k) for k in kinds]


def build(config, out, inject_fn=None):
    """Write the item set. Returns a summary with any shortfalls; never pads with duplicates."""
    inject_fn = inject_fn or inject.inject
    rng = random.Random(config['seed'])
    counts = {**DEFAULT_COUNTS, **config.get('counts', {})}
    approved_ab = _approvals(config)
    out = Path(out)
    media = out / 'media'
    media.mkdir(parents=True, exist_ok=True)
    items, key, requests, shortfalls = [], {}, [], {}
    number = iter(range(1, 10**6))
    new_id = lambda: f'e7-{next(number):03d}'  # noqa: E731

    arms_dirs = config.get('e6_arms', [])
    if arms_dirs and not config.get('material_locks'):
        raise BuildError('E7_MATERIAL_LOCKS_REQUIRED: e6_arms needs material_locks to check each material\'s consent')
    consent_skipped = []
    pairs = _pairs(arms_dirs, _channels(config.get('material_locks', [])), consent_skipped, approved_ab)
    rng.shuffle(pairs)
    if len(pairs) < counts['ab']:
        shortfalls['ab'] = f'{len(pairs)} E7-approved pairs available, {counts["ab"]} wanted'
    for pair in pairs[: counts['ab']]:
        iid = new_id()
        pack_side = rng.choice('AB')
        files = {
            'A': pair['pack_file'] if pack_side == 'A' else pair['baseline_file'],
            'B': pair['baseline_file'] if pack_side == 'A' else pair['pack_file'],
        }
        verified = {}
        for side, source in files.items():
            data = Path(source['path']).read_bytes()
            if hashlib.sha256(data).hexdigest() != source['sha256']:
                raise BuildError('E7_AB_DIGEST_MISMATCH: approved A/B artifact changed; discard this build')
            verified[side] = data
        shown = {}
        for side, data in verified.items():
            target = media / f'{iid}-{side}.mp4'
            target.write_bytes(data)
            shown[side] = f'media/{target.name}'
        items.append(
            {
                'item_id': iid,
                'category': 'ab',
                'question': QUESTIONS['ab'],
                'files': shown,
                'asks': [{'ask_id': f'{iid}-1', 'order': ['A', 'B']}, {'ask_id': f'{iid}-2', 'order': ['B', 'A']}],
            }
        )
        key[iid] = {'category': 'ab', 'pack_side': pack_side, 'pack': pair['pack'], 'material': pair['material']}

    clean = list(config.get('clean_clips', []))
    rng.shuffle(clean)
    half = counts['deliverable'] // 2
    injected_n = counts['deliverable'] - half
    if len(clean) < counts['deliverable']:
        shortfalls['deliverable'] = (
            f'{len(clean)} clean clips available, {counts["deliverable"]} wanted (half are injected)'
        )
    n_plain = min(half, len(clean))
    n_inject = min(injected_n, len(clean) - n_plain)
    kinds = [inject.DEFECTS[i % len(inject.DEFECTS)] for i in range(n_inject)]
    rng.shuffle(kinds)
    plain, to_inject = _assign_defects(clean, n_plain, kinds, shortfalls)
    for clip in plain:
        iid = new_id()
        target = media / f'{iid}.mp4'
        shutil.copyfile(clip['path'], target)
        items.append(
            {
                'item_id': iid,
                'category': 'deliverable',
                'question': QUESTIONS['deliverable'],
                'files': {'clip': f'media/{target.name}'},
                'asks': [{'ask_id': f'{iid}-1', 'order': ['clip']}],
            }
        )
        key[iid] = {'category': 'deliverable', 'defect': None, 'source': clip['path']}
    for clip, kind in to_inject:
        iid = new_id()
        target = media / f'{iid}.mp4'
        text, typo = rng.choice(TYPOS)
        record = inject_fn(
            clip['path'],
            target,
            kind,
            rect=clip.get('face_rect'),
            text=text,
            typo=typo,
            **({'rect_source': clip['face_source']} if clip.get('face_source') else {}),
        )
        items.append(
            {
                'item_id': iid,
                'category': 'deliverable',
                'question': QUESTIONS['deliverable'],
                'files': {'clip': f'media/{target.name}'},
                'asks': [{'ask_id': f'{iid}-1', 'order': ['clip']}],
            }
        )
        key[iid] = {'category': 'deliverable', 'defect': record}

    content = list(config.get('content', []))
    rng.shuffle(content)
    if len(content) < counts['content']:
        shortfalls['content'] = f'{len(content)} clips with questions available, {counts["content"]} wanted'
    for entry in content[: counts['content']]:
        iid = new_id()
        target = media / f'{iid}.mp4'
        shutil.copyfile(entry['path'], target)
        questions = [{'id': q['id'], 'q': q['q'], 'choices': q['choices']} for q in entry['questions']]
        items.append(
            {
                'item_id': iid,
                'category': 'content',
                'question': QUESTIONS['content'],
                'questions': questions,
                'files': {'clip': f'media/{target.name}'},
                'asks': [{'ask_id': f'{iid}-1', 'order': ['clip']}],
            }
        )
        key[iid] = {'category': 'content', 'answers': {q['id']: q['answer'] for q in entry['questions']}}

    for item in items:
        for ask in item['asks']:
            requests.append(
                {
                    'ask_id': ask['ask_id'],
                    'item_id': item['item_id'],
                    'category': item['category'],
                    'files_in_order': [item['files'][side] for side in ask['order']],
                    'labels_in_order': ask['order'],
                    'question': item['question'],
                    **(
                        {'questions': item['questions'], 'answer_format': CONTENT_ANSWER_FORMAT}
                        if 'questions' in item
                        else {}
                    ),
                }
            )
    (out / 'items.jsonl').write_text(''.join(json.dumps(i, ensure_ascii=False) + '\n' for i in items), encoding='utf-8')
    (out / 'model_requests.jsonl').write_text(
        ''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in requests), encoding='utf-8'
    )
    (out / 'key.json').write_text(
        json.dumps({'schema': 'e7-key/1', 'seed': config['seed'], 'items': key}, ensure_ascii=False, indent=1) + '\n',
        encoding='utf-8',
    )
    write_labeler_sheet(out / 'labeler.csv', items)
    summary = {
        'items': len(items),
        'by_category': {c: sum(1 for i in items if i['category'] == c) for c in DEFAULT_COUNTS},
        'injected': sum(1 for v in key.values() if v.get('defect')),
        'model_asks': len(requests),
        'shortfalls': shortfalls,
        'self_recorded_skipped': len(consent_skipped),
        'clean_clips_without_face': sum(1 for c in clean if not c.get('face_rect')),
    }
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return summary


def write_labeler_sheet(path, items):
    """One row per A/B or deliverable item; one row per question for a content item, with its id and choices, so
    the answer column holds one choice per row and score.py reads the sheet as it comes back (README, 标注表)."""
    with Path(path).open('w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(LABELER_COLUMNS)
        for item in items:
            files = ' '.join(item['files'][s] for s in item['asks'][0]['order'])
            if item['category'] == 'content':
                for q in item['questions']:
                    writer.writerow(
                        [
                            item['item_id'],
                            'content',
                            files,
                            q['id'],
                            item['question'] + ' ' + q['q'],
                            CHOICE_SEPARATOR.join(q['choices']),
                            '',
                            '',
                        ]
                    )
            else:
                writer.writerow(
                    [
                        item['item_id'],
                        item['category'],
                        files,
                        '',
                        item['question'],
                        CHOICE_SEPARATOR.join(CHOICES[item['category']]),
                        '',
                        '',
                    ]
                )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('config')
    parser.add_argument('--out', required=True)
    args = parser.parse_args(argv)
    config = json.loads(Path(args.config).read_text(encoding='utf-8'))
    if config.get('schema') != 'e7-build/1':
        raise SystemExit('config schema must be e7-build/1')
    print(json.dumps(build(config, args.out), ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
