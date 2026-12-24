#!/usr/bin/env python3
"""Scenario and method cards for retrieval (architecture v2, chapter 02 §四; work package R1.4).

The v2 entry keeps only hard rules and the tool-group summary resident. Everything else is
found on demand: each registry entry becomes one card, made of its registry description, the
full text of its own SKILL.md, and every note in registry/router.md that names it (router.md
stays a source; it is no longer read whole). A note that names no entry belongs to its section's main scenario; sections
that name no entry at all (the general routing rules) are carried by the entry instead.

search() returns 3-7 candidates with the lines that matched, so the model reads only the
hits and decides whether to open a card in full (the gate). Scenario cards carry their
status from chapter 03 §三; dormant cards are returned and labelled, not dropped, so E3 can
compare against the long router on the same labels.

  python3 runtime/card_index.py search "口播剪紧一点" [--k 5]
  python3 runtime/card_index.py tokens skills-v2/editing-skill-library/SKILL.md
  python3 runtime/card_index.py evaluate sheet.csv [--split dev]   # Recall@k against routing labels
"""

import csv
import argparse
import hashlib
import json
import math
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCENARIO_STATUS = {  # chapter 03 §三; every other workflow is dormant
    'raven-speech-edit': 'active',
    'raven-local-revision': 'active',
    'raven-commerce-story': 'dormant (active from stage 2)',
    'raven-drama-production': 'dormant (merged)',
    'raven-film-recap': 'isolated',
}
CJK = re.compile(r'[㐀-䶿一-鿿豈-﫿]+')
WORD = re.compile(r'[a-z0-9]+(?:[.-][a-z0-9]+)*')
K_MIN, K_MAX = 3, 7
FIELD_WEIGHTS = {'description': 2.0, 'router': 1.0, 'body': 0.4}
# Everyday wording -> the terms the cards use. Query-side only; tune on the dev split, never on test.
SYNONYMS = {
    '分辨率': '规格',
    '帧率': '规格',
    '码率': '规格',
    '编码': '规格',
    '多大': '规格',
    '截图': '截图 画面',
    '截一张': '截图',
    '慢放': '速度 恒定',
    '快放': '速度 恒定',
    '倍速': '速度',
    '音量': '增益',
    '声音小': '增益',
    '声音大': '增益',
    '降': '增益',
    'db': '增益',
    '换掉': '替换 局部 修改',
    '换成': '替换',
    '别动': '冻结 保持',
    '不要动': '冻结 保持',
    '保留': '保持',
    '字号': '字幕 样式 烧录',
    '白色': '颜色',
    '字体': '字幕 样式',
    '剪紧': '精剪 节奏',
    '重复': 'take 取舍',
    '口误': '口播 精剪',
    '风格': '风格',
    '裁成': '裁切 画幅',
    '竖版': '画幅',
    '横版': '画幅',
    '撤销': '恢复 回退',
    '撤掉': '恢复 回退',
    '改回': '恢复',
}
_CACHE = {}


def expand(query):
    """The query plus the card terms its everyday words stand for."""
    lowered = query.lower()
    return query + ' ' + ' '.join(v for k, v in SYNONYMS.items() if k in lowered)


def tokens(text):
    """CJK character bigrams (a lone character stands alone) and lowercase ASCII words,
    with hyphenated ids also split into their parts."""
    text = text.lower()
    out = []
    for run in CJK.findall(text):
        out += [run] if len(run) == 1 else [run[i : i + 2] for i in range(len(run) - 1)]
    for word in WORD.findall(text):
        out.append(word)
        if '-' in word or '.' in word:
            out += [w for w in re.split(r'[.-]', word) if w]
    return out


def estimate_tokens(text):
    """A deliberately high estimate of model tokens for budget checks (no tokenizer offline):
    1.6 per CJK character plus one per 3.2 other characters. E0 records the host's real count."""
    cjk = sum(len(run) for run in CJK.findall(text))
    return math.ceil(cjk * 1.6 + (len(text) - cjk) / 3.2)


def _paragraphs(markdown):
    """Body paragraphs and bullets of a SKILL.md, without frontmatter, headings or code."""
    text = re.sub(r'^---\n.*?\n---\n', '', markdown, flags=re.S)
    text = re.sub(r'```.*?```', '', text, flags=re.S)
    rows, current = [], []
    for line in text.splitlines():
        if line.startswith('#') or not line.strip() or line.startswith('- ') or re.match(r'\d+\. ', line):
            if current:
                rows.append(' '.join(current))
            current = [] if line.startswith('#') or not line.strip() else [line.lstrip('- ').strip()]
        else:
            current.append(line.strip())
    if current:
        rows.append(' '.join(current))
    return [r for r in rows if len(r) > 8]


def _notes(router_text, ids):
    """(section, note text, ids named) for each bullet or paragraph of router.md."""
    pattern = re.compile(
        r'(?<![a-z0-9-])(' + '|'.join(sorted(map(re.escape, ids), key=len, reverse=True)) + r')(?![a-z0-9-])'
    )
    rows = []
    for block in re.split(r'\n(?=## )', router_text):
        lines = block.strip().splitlines()
        if not lines or not lines[0].startswith('## '):
            continue
        section = lines[0][3:].strip()
        paragraphs, current = [], []
        for line in lines[1:]:
            if line.startswith('- ') or re.match(r'\d+\. ', line) or not line.strip():
                if current:
                    paragraphs.append(' '.join(current))
                current = [line] if line.strip() else []
            else:
                current.append(line)
        if current:
            paragraphs.append(' '.join(current))
        main = []
        for text in paragraphs:
            named = list(dict.fromkeys(pattern.findall(text)))
            if named and not main:
                main = named[:1]
            bullet = text.startswith('- ')
            if named:
                rows.append((section, text, named))
            elif bullet and main:
                rows.append((section, text, main))
    return rows


def build(root=ROOT):
    root = Path(root)
    registry_path, router_path = root / 'registry' / 'skills.json', root / 'registry' / 'router.md'
    key = (str(root), registry_path.stat().st_mtime_ns, router_path.stat().st_mtime_ns)
    if key in _CACHE:
        return _CACHE[key]
    registry = json.loads(registry_path.read_text(encoding='utf-8'))
    router = router_path.read_text(encoding='utf-8')
    cards = {}
    for row in registry['entries']:
        kind = {'complex': 'scenario', 'atomic': 'method'}.get(row['layer'], 'adapter')
        cards[row['id']] = {
            'id': row['id'],
            'kind': kind,
            'layer': row['layer'],
            'entry': row['entry'],
            'description': row['description'],
            'status': row.get('status'),
            'notes': [],
            **({'scenario_status': SCENARIO_STATUS.get(row['id'], 'dormant')} if kind == 'scenario' else {}),
        }
    for section, text, named in _notes(router, list(cards)):
        for cid in named:
            cards[cid]['notes'].append({'section': 'router.md · ' + section, 'text': text.lstrip('- ').strip()})
    for cid, card in cards.items():
        entry = root / card['entry']
        if entry.is_file():
            card['notes'] += [
                {'section': card['entry'], 'text': text} for text in _paragraphs(entry.read_text(encoding='utf-8'))
            ]
    fields = {}
    for cid, card in cards.items():
        router_text = ' '.join(n['text'] for n in card['notes'] if n['section'].startswith('router.md'))
        body_text = ' '.join(n['text'] for n in card['notes'] if not n['section'].startswith('router.md'))
        fields[cid] = {
            'description': tokens(cid.replace('-', ' ') + ' ' + card['description']),
            'router': tokens(router_text),
            'body': tokens(body_text),
        }
    frequency = {}
    for cid, parts in fields.items():
        for tok in set().union(*map(set, parts.values())):
            frequency[tok] = frequency.get(tok, 0) + 1
    averages = {f: sum(len(parts[f]) for parts in fields.values()) / max(1, len(fields)) for f in FIELD_WEIGHTS}
    index = {
        'cards': cards,
        'fields': fields,
        'averages': averages,
        'df': frequency,
        'n': len(fields),
        'sources': {
            'registry_sha256': hashlib.sha256(registry_path.read_bytes()).hexdigest(),
            'router_sha256': hashlib.sha256(router.encode('utf-8')).hexdigest(),
        },
    }
    _CACHE.clear()
    _CACHE[key] = index
    return index


def _bm25(query_tokens, cid, index, k1=1.2, b=0.75):
    """BM25 per field, combined with FIELD_WEIGHTS; document frequency is shared across fields."""
    score = 0.0
    for field, weight in FIELD_WEIGHTS.items():
        doc = index['fields'][cid][field]
        if not doc:
            continue
        counts = {}
        for tok in doc:
            counts[tok] = counts.get(tok, 0) + 1
        length, average = len(doc), index['averages'][field] or 1
        for tok in set(query_tokens):
            if tok in counts:
                df = index['df'][tok]
                idf = math.log(1 + (index['n'] - df + 0.5) / (df + 0.5))
                tf = counts[tok]
                score += weight * idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / average))
    return score


def search(query, root=ROOT, k=5):
    """Top-k cards for a request, each with the description and at most two matching notes."""
    if not isinstance(query, str) or not query.strip():
        raise ValueError('QUERY_REQUIRED')
    if type(k) is not int or not K_MIN <= k <= K_MAX:
        raise ValueError(f'K_OUT_OF_RANGE: {K_MIN}-{K_MAX}')
    index = build(root)
    wanted = tokens(expand(query))
    weight = {tok: math.log(1 + index['n'] / (index['df'][tok] + 0.5)) for tok in set(wanted) if tok in index['df']}
    ranked = sorted(((_bm25(wanted, cid, index), cid) for cid in index['fields']), key=lambda pair: (-pair[0], pair[1]))
    candidates = []
    for score, cid in ranked[:k]:
        card = index['cards'][cid]
        overlap = [
            (sum(weight.get(t, 0) for t in set(tokens(n['text'])) & set(wanted)), i)
            for i, n in enumerate(card['notes'])
        ]
        best = [card['notes'][i] for w, i in sorted(overlap, key=lambda pair: (-pair[0], pair[1])) if w > 0][:2]
        hits = [
            {'section': n['section'], 'text': n['text'][:240] + ('…' if len(n['text']) > 240 else '')} for n in best
        ]
        candidates.append(
            {
                'id': cid,
                'kind': card['kind'],
                'score': round(score, 3),
                'entry': card['entry'],
                'description': card['description'],
                'hits': hits,
                **({'scenario_status': card['scenario_status']} if 'scenario_status' in card else {}),
            }
        )
    return {
        'query': query,
        'candidates': candidates,
        'index': {'cards': index['n'], **index['sources']},
        'gate': 'Read only these hits. Open a card in full (its entry) only when the task needs judgment, '
        'several steps, or a rule shown in its hits; explicit parameter edits need no card.',
    }


def evaluate(labels_path, cases_path=None, root=ROOT, split='dev'):
    """Recall@1/3/5/7 of the labelled scenario and skills among the candidates, per category.

    labels_path is an annotation sheet (evals/routing/ANNOTATION.md): id, scenario, skills.
    A case counts as a hit at k when any labelled card id is in the top k. Cases labelled
    atomic-only, adhoc or none with no skills are left out: retrieval has nothing to find."""
    cases_path = Path(cases_path or Path(root) / 'evals' / 'query-cases.jsonl')
    cases = {
        c['id']: c
        for c in map(json.loads, cases_path.read_text(encoding='utf-8').splitlines())
        if c.get('split') == split
    }
    known = set(build(root)['cards'])
    rows = {}
    with open(labels_path, encoding='utf-8', newline='') as handle:
        for row in csv.DictReader(handle):
            gold = {x.strip() for x in (row.get('skills') or '').split(';') if x.strip()}
            if row.get('scenario') in known:
                gold.add(row['scenario'])
            if row['id'] in cases and gold & known:
                rows[row['id']] = gold & known
    totals, by_category = {k: 0 for k in (1, 3, 5, 7)}, {}
    for cid, gold in sorted(rows.items()):
        found = [c['id'] for c in search(cases[cid]['query'], root, k=K_MAX)['candidates']]
        bucket = by_category.setdefault(cases[cid].get('category', '?'), {'n': 0, **{k: 0 for k in totals}})
        bucket['n'] += 1
        for k in totals:
            hit = bool(gold & set(found[:k]))
            totals[k] += hit
            bucket[k] += hit
    n = len(rows)
    return {
        'split': split,
        'cases': n,
        'recall': {f'@{k}': round(v / n, 3) if n else None for k, v in totals.items()},
        'by_category': {
            cat: {'n': b['n'], **{f'@{k}': round(b[k] / b['n'], 3) for k in totals}}
            for cat, b in sorted(by_category.items())
        },
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    find = sub.add_parser('search')
    find.add_argument('query')
    find.add_argument('--k', type=int, default=5)
    count = sub.add_parser('tokens')
    count.add_argument('path')
    score = sub.add_parser('evaluate')
    score.add_argument('labels')
    score.add_argument('--split', default='dev')
    args = parser.parse_args(argv)
    if args.command == 'search':
        try:
            result = search(args.query, k=args.k)
        except ValueError as exc:
            print(json.dumps({'status': 'FAILED', 'error': str(exc)}, ensure_ascii=False))
            return 1
    elif args.command == 'evaluate':
        result = evaluate(args.labels, split=args.split)
    else:
        text = Path(args.path).read_text(encoding='utf-8')
        result = {'path': args.path, 'bytes': len(text.encode('utf-8')), 'estimated_tokens': estimate_tokens(text)}
    print(json.dumps(result, ensure_ascii=False, indent=1))
    return 0


if __name__ == '__main__':
    sys.exit(main())
