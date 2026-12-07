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

  python3 evals/materials/select.py shortlist --registry evals/materials/registry.json --tag E6-R0.11 --per-source 40
  python3 evals/materials/select.py verify --lock evals/materials/materials.lock.json --cache ~/eval-media
"""
import argparse
import json
from pathlib import Path
import random
import re
import subprocess
import sys

# words that mean one person talking to the camera, not a news package with narration
SPEAKING = re.compile(r'专访|專訪|访谈|訪談|东西问|東西問|对话|對話|演讲|演講|讲座|講座|分享会|分享|自述|口述|'
                      r'教学|教學|教程|课程|課程|讲解|講解|讲述|講述|洋腔队|'
                      r'interview|talk|lecture|speech|presentation|tutorial|keynote', re.I)
EXCLUDED = re.compile(r'军|軍|解放军|海警|武警|仪仗|阅兵|閱兵|党|黨|台独|台獨|统一|統一|两岸|兩岸|立法会|立法會|选举|選舉|'
                      r'总统|總統|主席|外交部|涉疆|涉港|涉台|示威|抗议|抗議|暴乱|遇难|罹难|死亡|地震|空难|'
                      r'习近平|習近平|李克强|李克強|毛泽东|毛澤東|革命|天安门|天安門|宗教|伊斯兰|伊斯蘭|新疆|西藏|润者|潤者|家破人亡|'
                      r'学生|學生|孩子|儿童|兒童|小学|小學|中学|中學|幼儿|幼兒|少年|'
                      r'主任|部长|部長|省长|省長|市长|市長|书记|書記|大使|发言人|發言人|官员|官員|局长|局長|司长|司長|署长|署長|首相|总理|總理|'
                      r'秘书长|秘書長|领事|領事|特首|行政长官|行政長官|特区|特區|议员|議員|会长|會長|理事长|理事長|国家安全|國家安全|'
                      r'案|毒品|冰毒|逮捕|警|'
                      r'military|army|navy|election|president|protest|riot|war\b|child|student', re.I)
E6_LICENCE = re.compile(r'^(cc0|cc-zero|public domain|pd\b.*|cc[ -]by[ -]\d(\.\d)?( [a-z]{2})?)$', re.I)
PART = re.compile(r'[\s_-]*(part\s*\d+|第?\s*[0-9一二三四五六七八九十]+\s*[集部讲講节節回]|[（(][上中下0-9一二三]+[）)]|\d{1,2})\s*$', re.I)


def recording(entry):
    """Group key: the title without its extension and any part number."""
    stem = entry['title'].split(':', 1)[-1].rsplit('.', 1)[0].replace('_', ' ').strip()
    return PART.sub('', stem).strip().lower()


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


def shortlist(registry, tag='E6-R0.11', per_source=40, seed=11):
    """Mark entries with `shortlist` rank for tag; returns counts by reason."""
    reasons, by_source, groups = {}, {}, set()
    for entry in sorted(registry['candidates'], key=lambda e: e['id']):
        ok, reason = eligible(entry)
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
        entry['shortlist'] = {'tag': tag, 'rank': rank, 'review': 'pending',
                              'review_items': ['public figure without consent', 'minor', 'gender', 'age', 'topic', 'recording']}
        if tag not in entry.get('use', []):
            entry.setdefault('use', []).append(tag)
    return {'reasons': reasons, 'shortlisted': len(chosen), 'by_source': {s: min(len(g), per_source) for s, g in by_source.items()}}


def speech_share(path, window_s=1.0, frame_s=0.1):
    """Share of one-second windows with voice-like activity: at least 30% of their 100 ms frames above
    both -40 dBFS and three times the noise floor (5th percentile of frame RMS)."""
    import numpy as np
    raw = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-f', 's16le', '-ac', '1', '-ar', '16000', '-'],
                         capture_output=True, check=True).stdout
    x = np.frombuffer(raw, dtype='<i2').astype('float64') / 32768
    frame, per = int(16000 * frame_s), int(round(window_s / frame_s))
    count = len(x) // (frame * per)
    if count == 0:
        return 0.0
    rms = np.sqrt(np.mean(x[:count * frame * per].reshape(-1, frame) ** 2, axis=1))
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
        entry['verified'] = {'ok': ok, 'face_share': round(face, 2), 'speech_share': round(speech, 2),
                             'rule': f'face>={face_min}, speech>={speech_min}', 'method': 'haar frontal face; 100 ms RMS over -40 dBFS and 3x the 5th percentile'}
    return lock


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    s = sub.add_parser('shortlist')
    s.add_argument('--registry', required=True)
    s.add_argument('--tag', default='E6-R0.11')
    s.add_argument('--per-source', type=int, default=40)
    v = sub.add_parser('verify')
    v.add_argument('--lock', required=True)
    v.add_argument('--cache', required=True)
    args = parser.parse_args(argv)
    if args.command == 'shortlist':
        path = Path(args.registry)
        registry = json.loads(path.read_text(encoding='utf-8'))
        report = shortlist(registry, args.tag, args.per_source)
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        from fetch import dump_registry
        path.write_text(dump_registry(registry), encoding='utf-8')
    else:
        path = Path(args.lock)
        lock = verify(json.loads(path.read_text(encoding='utf-8')), args.cache)
        path.write_text(json.dumps(lock, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        report = {'verified': sum(f.get('verified', {}).get('ok', False) for f in lock['files']), 'files': len(lock['files'])}
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == '__main__':
    sys.exit(main())
