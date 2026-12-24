#!/usr/bin/env python3
"""Shortlist talking-head candidates for E6 R0.11 from the licence-checked registry, and verify openings.

Two steps, both written before any outcome is seen:

1. `shortlist`, by the material rules of evals/resources.md §四: CC0, public domain or CC BY (not
   BY-SA: E6 versions are derivatives shown to raters, and resources.md lists CC0 / CC BY), video at
   least 640 px wide, 1 to 10 minutes, a title or description that names a person speaking
   (interview, talk, explainer), and none of the excluded topics (military, party and cross-strait
   politics, disasters with casualties, minors, officials: raters would judge the topic, and §四
   excludes minors and public figures without consent). Slices of one recording ("part 01",
   "（上）") count as one: only the first of a group is kept. At most `--per-source` candidates per
   source category so one channel does not dominate. Order is fixed by a seeded shuffle. Whether a
   speaker is a public figure, and the coverage tags (gender, age, topic, recording), stay with the
   organiser: each shortlisted entry gets `review: pending`.
2. `verify`: on a downloaded opening, a frontal face in at least 60% of sampled frames and voice-like
   activity in at least 60% of one-second windows (see `speech_share`). Openings that fail stay in the lock, marked, and are
   not used as E6 units.

  python3 evals/materials/select_materials.py shortlist --registry evals/materials/registry.json --tag E6-R0.11 --per-source 40
  python3 evals/materials/select_materials.py verify --lock evals/materials/materials.lock.json --cache ~/eval-media
"""

import argparse
import csv
import json
from pathlib import Path
import random
import re
import subprocess
import sys
import unicodedata

# words that mean one person talking to the camera, not a news package with narration
SPEAKING = re.compile(
    r'专访|專訪|访谈|訪談|东西问|東西問|对话|對話|演讲|演講|讲座|講座|分享会|分享|自述|口述|讲题|講題|'
    r'教学|教學|教程|课程|課程|讲解|講解|讲述|講述|洋腔队|'
    r'interview|talk|lecture|speech|presentation|tutorial|keynote',
    re.I,
)
EXCLUDED = re.compile(
    r'军|軍|解放军|海警|武警|仪仗|阅兵|閱兵|党|黨|台独|台獨|统一|統一|两岸|兩岸|立法会|立法會|选举|選舉|'
    r'总统|總統|主席|外交部|涉疆|涉港|涉台|示威|抗议|抗議|暴乱|遇难|罹难|死亡|地震|空难|'
    r'习近平|習近平|李克强|李克強|毛泽东|毛澤東|江泽民|江澤民|胡锦涛|胡錦濤|温家宝|溫家寶|专制|專制|政治|革命|天安门|天安門|宗教|伊斯兰|伊斯蘭|新疆|西藏|润者|潤者|家破人亡|'
    r'学生|學生|孩子|儿童|兒童|小学|小學|中学|中學|幼儿|幼兒|少年|'
    r'主任|部长|部長|省长|省長|市长|市長|书记|書記|大使|发言人|發言人|官员|官員|局长|局長|司长|司長|署长|署長|首相|总理|總理|'
    r'秘书长|秘書長|领事|領事|特首|行政长官|行政長官|特区|特區|议员|議員|会长|會長|理事长|理事長|国家安全|國家安全|'
    r'案|毒品|冰毒|逮捕|警|'
    r'military|army|navy|election|president|protest|riot|war\b|child|student',
    re.I,
)
E6_LICENCE = re.compile(r'^(cc0|cc-zero|public domain|pd\b.*|cc[ -]by[ -]\d(\.\d)?( [a-z]{2})?)$', re.I)
PART = re.compile(
    r'[\s_-]*(part\s*\d+|第?\s*[0-9一二三四五六七八九十]+\s*[集部讲講节節回]|[（(][上中下0-9一二三]+[）)]|\d{1,2})\s*$',
    re.I,
)


# a conference recording names its talk in the description; numbered talks of one track are different recordings
TALK = re.compile(r'(?:讲题|講題)\s*[:：]\s*([^\n]+)')
DATE = re.compile(r'^\s*(\d{4}年\d{1,2}月(\d{1,2}日)?|\d{8}|\d{4}[-./]\d{1,2}[-./]\d{1,2})\s*')


def recording(entry):
    """Group key for "the same recording": the title without extension, leading date, part number,
    punctuation and spacing, so re-uploads that differ only in quotes or date style fall together."""
    stem = unicodedata.normalize('NFKC', entry['title'].split(':', 1)[-1].rsplit('.', 1)[0]).replace('_', ' ')
    stem = PART.sub('', DATE.sub('', stem).strip())
    talk = TALK.search(entry.get('description') or '')
    if talk:
        stem += ' ' + unicodedata.normalize('NFKC', talk.group(1))
    return re.sub(r'[\W_]+', '', stem).lower()


def eligible(entry, min_width=640, min_s=60, max_s=600):
    """(ok, reason) for one registry entry."""
    licence, media = entry.get('licence', {}), entry.get('media', {})
    if not licence.get('allowed') or not E6_LICENCE.match(licence.get('short', '') or ''):
        return False, 'licence'
    if (media.get('width') or 0) < min_width:
        return False, 'resolution'
    if not (min_s <= (media.get('duration') or 0) <= max_s):
        return False, 'duration'
    text = entry['title'] + ' ' + entry.get('description', '')
    if EXCLUDED.search(text):
        return False, 'excluded-topic'
    if not SPEAKING.search(text):
        return False, 'not-a-speaker'
    return True, 'ok'


def shortlist(registry, tag='E6-R0.11', per_source=40, seed=11, max_s=600):
    """Mark entries with `shortlist` rank for tag; returns counts by reason."""
    reasons, by_source, groups = {}, {}, set()
    for entry in sorted(registry['candidates'], key=lambda e: e['id']):
        ok, reason = eligible(entry, max_s=max_s)
        entry.pop('shortlist', None)
        if ok and recording(entry) in groups:
            ok, reason = False, 'same-recording'
        reasons[reason] = reasons.get(reason, 0) + 1
        if ok:
            groups.add(recording(entry))
            by_source.setdefault(entry.get('found_in', ''), []).append(entry)
    rng = random.Random(seed)
    chosen = []
    for source in sorted(by_source):
        group = sorted(by_source[source], key=lambda e: e['id'])
        rng.shuffle(group)
        chosen += group[:per_source]
    rng.shuffle(chosen)
    for rank, entry in enumerate(chosen, 1):
        entry['shortlist'] = {
            'tag': tag,
            'rank': rank,
            'review': 'pending',
            'review_items': ['public figure without consent', 'minor', 'gender', 'age', 'topic', 'recording'],
        }
        if tag not in entry.get('use', []):
            entry.setdefault('use', []).append(tag)
    return {
        'reasons': reasons,
        'shortlisted': len(chosen),
        'by_source': {s: min(len(g), per_source) for s, g in by_source.items()},
    }


def extend(registry, tag='E6-R0.11', seed=11, max_s=600):
    """Append every eligible candidate not yet on the shortlist, after the existing ranks, which stay as they
    are (openings already fetched keep their place). Kept entries that turn out to repeat an earlier-ranked
    recording are marked `duplicate_of`. With `max_s` above 600 this is supplement channel 1 of resources.md §四
    (R0.17): longer talks, of which only the opening 60 s is used; entries longer than 600 s are marked
    `channel: long-talk-opening`."""
    kept = sorted(
        (e for e in registry['candidates'] if (e.get('shortlist') or {}).get('tag') == tag),
        key=lambda e: e['shortlist']['rank'],
    )
    groups = {}
    for entry in kept:
        key = recording(entry)
        if key in groups:
            entry['shortlist']['duplicate_of'] = groups[key]
        else:
            groups[key] = entry['id']
    reasons, pool = {}, []
    listed = {e['id'] for e in kept}
    for entry in sorted(registry['candidates'], key=lambda e: e['id']):
        if entry['id'] in listed:
            continue
        ok, reason = eligible(entry, max_s=max_s)
        if ok and recording(entry) in groups:
            ok, reason = False, 'same-recording'
        reasons[reason] = reasons.get(reason, 0) + 1
        if ok:
            groups[recording(entry)] = entry['id']
            pool.append(entry)
    pool.sort(key=lambda e: e['id'])
    random.Random(seed + len(kept)).shuffle(pool)
    for rank, entry in enumerate(pool, len(kept) + 1):
        entry['shortlist'] = {
            'tag': tag,
            'rank': rank,
            'review': 'pending',
            'extended': True,
            'review_items': ['public figure without consent', 'minor', 'gender', 'age', 'topic', 'recording'],
        }
        if (entry.get('media', {}).get('duration') or 0) > 600:
            entry['shortlist']['channel'] = 'long-talk-opening'

        if tag not in entry.get('use', []):
            entry.setdefault('use', []).append(tag)
    return {
        'kept': len(kept),
        'duplicates_marked': sum('duplicate_of' in e['shortlist'] for e in kept),
        'appended': len(pool),
        'long_talk_openings': sum(e['shortlist'].get('channel') == 'long-talk-opening' for e in pool),
        'reasons': reasons,
    }


# One organisation under several channel or language names (resources.md §四 counts by organisation).
ORGANISATIONS = {
    '中国新闻社': re.compile(
        r'中国新闻社|中國新聞社|中国新闻网|中國新聞網|中新社|中新网|中新網|\bchina news service\b|\bchinanews\b', re.I
    ),
    '美国之音': re.compile(r'美国之音|美國之音|\bvoice of america\b|^voa\b', re.I),
}


def organisation(item):
    """Publishing organisation from the licence author; without an author each file stands alone."""
    author = (item.get('licence', {}).get('author') or '').strip()
    if not author:
        return 'unknown:' + item['id']
    return next((name for name, pattern in ORGANISATIONS.items() if pattern.search(author)), author)


def units(lock):
    """E6 units from the lock, in shortlist order: verified, not excluded by the organiser's review, no burnt-in
    subtitles, one per recording, and no organisation above half of the units (resources.md §四, R0.17: when one is,
    its later files in rank order are held back). Writes `e6: {unit: n}` or `e6: {skip: reason}` on every file;
    returns the counts."""
    seen, picked = {}, []
    for item in sorted(lock['files'], key=lambda f: f['shortlist']['rank']):
        key = recording(item)
        if not item.get('verified', {}).get('ok'):
            item['e6'] = {'skip': 'verify failed'}
        elif item['shortlist'].get('review') == 'excluded':
            item['e6'] = {'skip': 'excluded by review: ' + item['shortlist'].get('review_note', '')}
        elif item['shortlist'].get('screen', {}).get('hard_subtitles') == 'yes':
            item['e6'] = {'skip': 'hard subtitles'}
        elif key in seen:
            item['e6'] = {'skip': 'same recording as ' + seen[key]}
        else:
            seen[key] = item['id']
            picked.append(item)
    counts = {}
    for item in picked:
        counts[organisation(item)] = counts.get(organisation(item), 0) + 1
    known = {name: c for name, c in counts.items() if not name.startswith('unknown:')}
    top = max(known, key=known.get) if known else None  # files without an author are never grouped
    room = len(picked) - counts.get(top, 0)  # the others; the top one may match them, not exceed them
    n, kept_top = 0, 0
    for item in picked:
        if top and organisation(item) == top and counts[top] > room:
            if kept_top >= room:
                item['e6'] = {'skip': 'publisher over half: ' + top}
                continue
            kept_top += 1
        n += 1
        item['e6'] = {'unit': n, 'review': item['shortlist'].get('review', 'pending')}
    skips, by_org = {}, {}
    for item in lock['files']:
        if 'skip' in item['e6']:
            reason = item['e6']['skip'].split(':')[0].split(' as ')[0]
            skips[reason] = skips.get(reason, 0) + 1
        else:
            by_org[organisation(item)] = by_org.get(organisation(item), 0) + 1
    return {
        'units': n,
        'units_review_pending': sum(f['e6'].get('review') == 'pending' for f in lock['files'] if 'unit' in f['e6']),
        'skipped': skips,
        'by_organisation': dict(sorted(by_org.items(), key=lambda kv: (-kv[1], kv[0]))),
    }


REVIEW_FIELDS = [
    'rank',
    'id',
    'title',
    'page',
    'sheet',
    'review',
    'review_note',
    'hard_subtitles',
    'station_logo',
    'interviewer_or_broll',
    'gender',
    'age',
    'topic',
    'recording',
]
# R0.18: what is on screen besides the speaker. yes / no (是 / 否); required on every row reviewed ok.
SCREEN_FIELDS = ('hard_subtitles', 'station_logo', 'interviewer_or_broll')
YES_NO = {
    'yes': 'yes',
    'y': 'yes',
    '是': 'yes',
    '有': 'yes',
    'no': 'no',
    'n': 'no',
    '否': 'no',
    '无': 'no',
    '無': 'no',
    '': '',
}


def review_sheet(lock, cache, out):
    """For people-level review: a five-frame contact sheet per verified opening and review.csv to fill in.
    `review` takes ok, excluded or pending; `review_note` says why. The three screen columns (burnt-in subtitles,
    station logo, interviewer questions or archive footage) take yes or no. Media stay in the cache."""
    out = Path(out).expanduser()
    out.mkdir(parents=True, exist_ok=True)
    cache = Path(cache).expanduser()
    rows = []
    for item in sorted(lock['files'], key=lambda f: f['shortlist']['rank']):
        if not item.get('verified', {}).get('ok'):
            continue
        sheet = out / f'{item["id"]}.jpg'
        if not sheet.is_file():
            subprocess.run(
                [
                    'ffmpeg',
                    '-nostdin',
                    '-v',
                    'error',
                    '-y',
                    '-i',
                    str(cache / item['segment']['file']),
                    '-vf',
                    'fps=1/12,scale=384:-2,tile=5x1',
                    '-frames:v',
                    '1',
                    str(sheet),
                ],
                check=True,
            )
        rows.append(
            {
                'rank': item['shortlist']['rank'],
                'id': item['id'],
                'title': item['title'].split(':', 1)[-1],
                'page': item['page'],
                'sheet': sheet.name,
                'review': item['shortlist'].get('review', 'pending'),
                'review_note': item['shortlist'].get('review_note', ''),
                **{k: item['shortlist'].get('screen', {}).get(k, '') for k in SCREEN_FIELDS},
                **{k: item['shortlist'].get('tags', {}).get(k, '') for k in ('gender', 'age', 'topic', 'recording')},
            }
        )
    with (out / 'review.csv').open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=REVIEW_FIELDS)
        writer.writeheader()
        writer.writerows(rows)
    return {'sheets': len(rows), 'csv': str(out / 'review.csv')}


def apply_review(lock, csv_path):
    """Read a filled review.csv back into the lock (shortlist.review, review_note, screen, tags). Unknown values are
    refused, and a row reviewed ok must say yes or no in all three screen columns."""
    by_id = {f['id']: f for f in lock['files']}
    changed = 0
    with Path(csv_path).expanduser().open(encoding='utf-8-sig', newline='') as handle:
        for row in csv.DictReader(handle):
            item = by_id.get(row['id'])
            if item is None:
                raise SystemExit('REVIEW_UNKNOWN_ID: ' + row['id'])
            review = (row.get('review') or 'pending').strip().lower()
            if review not in ('ok', 'excluded', 'pending'):
                raise SystemExit(f'REVIEW_VALUE_INVALID: {row["id"]}: {review} (use ok, excluded or pending)')
            if review == 'excluded' and not (row.get('review_note') or '').strip():
                raise SystemExit(f'REVIEW_NOTE_REQUIRED: {row["id"]}: say why it is excluded')
            screen = {}
            for key in SCREEN_FIELDS:
                value = (row.get(key) or '').strip().lower()
                if value not in YES_NO:
                    raise SystemExit(f'REVIEW_VALUE_INVALID: {row["id"]}: {key}={value} (use yes or no)')
                screen[key] = YES_NO[value]
            if review == 'ok' and not all(screen.values()):
                raise SystemExit(
                    f'REVIEW_SCREEN_REQUIRED: {row["id"]}: fill {", ".join(k for k, v in screen.items() if not v)}'
                )
            item['shortlist'].update(
                review=review,
                review_note=(row.get('review_note') or '').strip(),
                screen=screen,
                tags={k: (row.get(k) or '').strip() for k in ('gender', 'age', 'topic', 'recording')},
            )
            changed += 1
    return {
        'reviewed_rows': changed,
        'by_review': {
            v: sum(f['shortlist'].get('review') == v for f in lock['files']) for v in ('ok', 'excluded', 'pending')
        },
    }


def speech_share(path, window_s=1.0, frame_s=0.1):
    """Share of one-second windows with voice-like activity: at least 30% of their 100 ms frames above
    both -40 dBFS and three times the noise floor (5th percentile of frame RMS)."""
    import numpy as np

    raw = subprocess.run(
        ['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-f', 's16le', '-ac', '1', '-ar', '16000', '-'],
        capture_output=True,
        check=True,
    ).stdout
    x = np.frombuffer(raw, dtype='<i2').astype('float64') / 32768
    frame, per = int(16000 * frame_s), int(round(window_s / frame_s))
    count = len(x) // (frame * per)
    if count == 0:
        return 0.0
    rms = np.sqrt(np.mean(x[: count * frame * per].reshape(-1, frame) ** 2, axis=1))
    active = rms > max(0.01, float(np.percentile(rms, 5)) * 3)
    return float(np.mean(active.reshape(count, per).mean(axis=1) >= 0.3))


def verify(lock, cache, face_min=0.6, speech_min=0.6, samples=10):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'e7'))
    import clips

    try:
        import cv2
    except ImportError:
        raise SystemExit('verify needs opencv (pip install opencv-python-headless==4.10.0.84)')
    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + 'haarcascade_frontalface_default.xml')
    cache = Path(cache).expanduser()
    for entry in lock['files']:
        path = cache / entry['segment']['file']
        if not path.is_file():
            entry['verified'] = {'ok': False, 'reason': 'missing'}
            continue
        total = clips.duration(path)
        hits = frames = 0
        for _, height, gray in clips._frames(path, [total * (k + 0.5) / samples for k in range(samples)]):
            frames += 1
            hits += len(cascade.detectMultiScale(gray, 1.1, 6, minSize=(max(24, height // 20),) * 2)) > 0
        face, speech = hits / max(1, frames), speech_share(path)
        ok = face >= face_min and speech >= speech_min
        entry['verified'] = {
            'ok': ok,
            'face_share': round(face, 2),
            'speech_share': round(speech, 2),
            'rule': f'face>={face_min}, speech>={speech_min}',
            'method': 'haar frontal face; 100 ms RMS over -40 dBFS and 3x the 5th percentile',
        }
    return lock


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    s = sub.add_parser('shortlist')
    s.add_argument('--registry', required=True)
    s.add_argument('--tag', default='E6-R0.11')
    s.add_argument('--per-source', type=int, default=40)
    s.add_argument(
        '--extend', action='store_true', help='keep existing ranks and append the remaining eligible candidates'
    )
    s.add_argument(
        '--max-seconds',
        type=float,
        default=600,
        help='longest source to accept (resources.md §四 supplement channel 1: longer talks, opening 60 s only)',
    )
    v = sub.add_parser('verify')
    v.add_argument('--lock', required=True)
    v.add_argument('--cache', required=True)
    u = sub.add_parser('units')
    u.add_argument('--lock', required=True)
    r = sub.add_parser('review-sheet')
    r.add_argument('--lock', required=True)
    r.add_argument('--cache', required=True)
    r.add_argument('--out', required=True)
    a = sub.add_parser('apply-review')
    a.add_argument('--lock', required=True)
    a.add_argument('--csv', required=True)
    args = parser.parse_args(argv)
    if args.command == 'shortlist':
        path = Path(args.registry)
        registry = json.loads(path.read_text(encoding='utf-8'))
        report = (
            extend(registry, args.tag, max_s=args.max_seconds)
            if args.extend
            else shortlist(registry, args.tag, args.per_source, max_s=args.max_seconds)
        )
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from fetch import dump_registry

        path.write_text(dump_registry(registry), encoding='utf-8')
    elif args.command in ('units', 'apply-review'):
        path = Path(args.lock)
        lock = json.loads(path.read_text(encoding='utf-8'))
        report = units(lock) if args.command == 'units' else apply_review(lock, args.csv)
        if args.command == 'apply-review':
            report['units'] = units(lock)
        path.write_text(json.dumps(lock, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    elif args.command == 'review-sheet':
        report = review_sheet(json.loads(Path(args.lock).read_text(encoding='utf-8')), args.cache, args.out)
    else:
        path = Path(args.lock)
        lock = verify(json.loads(path.read_text(encoding='utf-8')), args.cache)
        path.write_text(json.dumps(lock, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        report = {
            'verified': sum(f.get('verified', {}).get('ok', False) for f in lock['files']),
            'files': len(lock['files']),
        }
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
