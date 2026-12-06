#!/usr/bin/env python3
"""Builds E7's clip-question set (evals/prereg/E7.md §3): 200 items by default.

  ab           80 pairs from E6 arms (a pack against B1-P), "which is better / about the same";
               the model is asked twice: the files keep their labels A and B, the second ask only
               shows them in the other order, so a reviewer that follows position flips its label
  deliverable  80 single clips, "can this be published as it is": half clean, half with a known
               defect from inject.py, the six defect kinds as evenly as the count allows
  content      40 clips with two human-written content questions each, answer keys kept apart

Inputs, in a JSON config (e7-build/1):
  e6_arms        directories written by evals/e6/arms.py (arms.json, delivered files)
  clean_clips    [{"path", "face_rect"?, "face_source"?}] clips that are fine as they are (evals/e7/clips.py cuts them)
  content        [{"path", "questions": [{"id", "q", "choices", "answer"}]}]
  counts         optional override of {"ab", "deliverable", "content"}
  seed           integer; every random choice comes from it

Outputs in --out:
  media/                  every clip the reviewers see, named by item only
  items.jsonl             what labellers and the model see: item, asks, files, question
  key.json                what nobody under review sees: arms behind A/B, defect records, answers
  labeler.csv             one row per item for each human labeller (first-order ask)
  model_requests.jsonl    one row per model ask (A/B items twice, swapped)
"""
import argparse
import csv
import json
import random
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import inject  # noqa: E402

DEFAULT_COUNTS = {'ab': 80, 'deliverable': 80, 'content': 40}
QUESTIONS = {
    'ab': '看完两版，哪一版更好？回答 A、B 或“差不多”。',
    'deliverable': '这一版能否直接发布？回答“能”或“不能”；不能时写一句原因。',
}
TYPOS = [('这台手机续航很长', '这台手机续肮很长'), ('同价位里最轻的一台', '同价位里最经的一台'),
         ('先看续航再谈性能', '先看续航再谈姓能'), ('这个功能真的好用', '这个功能真的好甩')]


class BuildError(Exception):
    pass


def _pairs(arms_dirs):
    pairs = []
    for folder in arms_dirs:
        manifest = json.loads((Path(folder) / 'arms.json').read_text(encoding='utf-8'))
        arms = manifest['arms']
        if 'B1-P' not in arms:
            continue
        for name, arm in sorted(arms.items()):
            if name != 'B1-P' and arm.get('events', {}).get('SCHEDULED', 0) > 0:
                pairs.append({'material': manifest['material'], 'pack': name, 'pack_file': arm['delivered']['path'],
                              'baseline_file': arms['B1-P']['delivered']['path']})
    return pairs


def build(config, out, inject_fn=None):
    """Write the item set. Returns a summary with any shortfalls; never pads with duplicates."""
    inject_fn = inject_fn or inject.inject
    rng = random.Random(config['seed'])
    counts = {**DEFAULT_COUNTS, **config.get('counts', {})}
    out = Path(out)
    media = out / 'media'
    media.mkdir(parents=True, exist_ok=True)
    items, key, requests, shortfalls = [], {}, [], {}
    number = iter(range(1, 10 ** 6))
    new_id = lambda: f'e7-{next(number):03d}'  # noqa: E731

    pairs = _pairs(config.get('e6_arms', []))
    rng.shuffle(pairs)
    if len(pairs) < counts['ab']:
        shortfalls['ab'] = f'{len(pairs)} pairs available, {counts["ab"]} wanted'
    for pair in pairs[:counts['ab']]:
        iid = new_id()
        pack_side = rng.choice('AB')
        files = {'A': pair['pack_file'] if pack_side == 'A' else pair['baseline_file'],
                 'B': pair['baseline_file'] if pack_side == 'A' else pair['pack_file']}
        shown = {}
        for side, source in files.items():
            target = media / f'{iid}-{side}.mp4'
            shutil.copyfile(source, target)
            shown[side] = f'media/{target.name}'
        items.append({'item_id': iid, 'category': 'ab', 'question': QUESTIONS['ab'], 'files': shown,
                      'asks': [{'ask_id': f'{iid}-1', 'order': ['A', 'B']}, {'ask_id': f'{iid}-2', 'order': ['B', 'A']}]})
        key[iid] = {'category': 'ab', 'pack_side': pack_side, 'pack': pair['pack'], 'material': pair['material']}

    clean = list(config.get('clean_clips', []))
    rng.shuffle(clean)
    half = counts['deliverable'] // 2
    injected_n = counts['deliverable'] - half
    if len(clean) < counts['deliverable']:
        shortfalls['deliverable'] = f'{len(clean)} clean clips available, {counts["deliverable"]} wanted (half are injected)'
    plain, sources = clean[:half], clean[half:half + injected_n]
    kinds = [inject.DEFECTS[i % len(inject.DEFECTS)] for i in range(len(sources))]
    rng.shuffle(kinds)
    for clip in plain:
        iid = new_id()
        target = media / f'{iid}.mp4'
        shutil.copyfile(clip['path'], target)
        items.append({'item_id': iid, 'category': 'deliverable', 'question': QUESTIONS['deliverable'],
                      'files': {'clip': f'media/{target.name}'}, 'asks': [{'ask_id': f'{iid}-1', 'order': ['clip']}]})
        key[iid] = {'category': 'deliverable', 'defect': None, 'source': clip['path']}
    for clip, kind in zip(sources, kinds):
        iid = new_id()
        target = media / f'{iid}.mp4'
        text, typo = rng.choice(TYPOS)
        record = inject_fn(clip['path'], target, kind, rect=clip.get('face_rect'), text=text, typo=typo,
                           **({'rect_source': clip['face_source']} if clip.get('face_source') else {}))
        items.append({'item_id': iid, 'category': 'deliverable', 'question': QUESTIONS['deliverable'],
                      'files': {'clip': f'media/{target.name}'}, 'asks': [{'ask_id': f'{iid}-1', 'order': ['clip']}]})
        key[iid] = {'category': 'deliverable', 'defect': record}

    content = list(config.get('content', []))
    rng.shuffle(content)
    if len(content) < counts['content']:
        shortfalls['content'] = f'{len(content)} clips with questions available, {counts["content"]} wanted'
    for entry in content[:counts['content']]:
        iid = new_id()
        target = media / f'{iid}.mp4'
        shutil.copyfile(entry['path'], target)
        questions = [{'id': q['id'], 'q': q['q'], 'choices': q['choices']} for q in entry['questions']]
        items.append({'item_id': iid, 'category': 'content', 'question': '看完回答下面的问题。', 'questions': questions,
                      'files': {'clip': f'media/{target.name}'}, 'asks': [{'ask_id': f'{iid}-1', 'order': ['clip']}]})
        key[iid] = {'category': 'content', 'answers': {q['id']: q['answer'] for q in entry['questions']}}

    for item in items:
        for ask in item['asks']:
            requests.append({'ask_id': ask['ask_id'], 'item_id': item['item_id'], 'category': item['category'],
                             'files_in_order': [item['files'][side] for side in ask['order']],
                             'labels_in_order': ask['order'], 'question': item['question'],
                             **({'questions': item['questions']} if 'questions' in item else {})})
    (out / 'items.jsonl').write_text(''.join(json.dumps(i, ensure_ascii=False) + '\n' for i in items), encoding='utf-8')
    (out / 'model_requests.jsonl').write_text(''.join(json.dumps(r, ensure_ascii=False) + '\n' for r in requests), encoding='utf-8')
    (out / 'key.json').write_text(json.dumps({'schema': 'e7-key/1', 'seed': config['seed'], 'items': key},
                                             ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    with (out / 'labeler.csv').open('w', newline='', encoding='utf-8') as handle:
        writer = csv.writer(handle)
        writer.writerow(['item_id', 'category', 'files', 'question', 'answer', 'note'])
        for item in items:
            question = item['question'] + (' ' + ' / '.join(q['q'] for q in item['questions']) if 'questions' in item else '')
            writer.writerow([item['item_id'], item['category'], ' '.join(item['files'][s] for s in item['asks'][0]['order']),
                             question, '', ''])
    summary = {'items': len(items), 'by_category': {c: sum(1 for i in items if i['category'] == c) for c in DEFAULT_COUNTS},
               'injected': sum(1 for v in key.values() if v.get('defect')), 'model_asks': len(requests), 'shortfalls': shortfalls}
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return summary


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
