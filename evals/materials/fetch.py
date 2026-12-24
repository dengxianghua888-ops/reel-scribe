#!/usr/bin/env python3
"""Public evaluation material from Wikimedia Commons, licence-checked (docs/multi-style/12-open-evaluation.md).

Media never enter the repository: this script keeps a registry of candidates, checks each file's
licence through the Commons API, downloads allowed files to a local cache, and writes a lock with
URL, licence, author, SHA-256 and the cut ranges each experiment uses.

Licences: CC0, public domain, CC BY and CC BY-SA (any version) are allowed; anything with NC or
ND, and anything unstated, is refused. Every allowed file gets an attribution line for its NOTICE.

Wikimedia's API etiquette: a User-Agent with a way to contact the operator is required (set
COMMONS_USER_AGENT, e.g. "EvalMaterialFetcher/0.1 (you@example.org)"), requests are serial and
paced (COMMONS_PAUSE_S, default 3 s), and a 429 is answered by waiting: Retry-After when the
server gives it, otherwise 60 s, doubling, at most three waits per request. After that the run
stops with RATE_LIMITED. The User-Agent never changes between attempts.

  python3 evals/materials/fetch.py discover "Category:COSCUP 2022" --use E6-R0.11 E7 --registry evals/materials/registry.json
  python3 evals/materials/fetch.py check --registry evals/materials/registry.json
  python3 evals/materials/fetch.py fetch --registry evals/materials/registry.json --cache ~/eval-media \
      --lock evals/materials/materials.lock.json
"""

import argparse
import hashlib
import json
import os
import re
import sys
import time
import urllib.parse
from pathlib import Path

API = 'https://commons.wikimedia.org/w/api.php'
VIDEO = re.compile(r'\.(webm|ogv|mp4)$', re.I)
ALLOWED = re.compile(r'^(cc0|cc-zero|public domain|pd\b.*|cc[ -]by(-sa)?[ -]\d(\.\d)?.*)$', re.I)
REFUSED = re.compile(r'\b(nc|nd|noncommercial|noderivs)\b', re.I)
PAUSE_S = float(os.environ.get('COMMONS_PAUSE_S', '3'))
BACKOFF_S = 60.0
MAX_WAITS = 3
LAST_HEADERS = {}


class FetchError(Exception):
    @property
    def code(self):
        return str(self).split(':')[0]


def _agent():
    agent = os.environ.get('COMMONS_USER_AGENT', '')
    if not re.search(r'\(.*(@|https?://).*\)', agent):
        raise FetchError(
            'USER_AGENT_REQUIRED: set COMMONS_USER_AGENT with a contact, e.g. "Fetcher/0.1 (you@example.org)"'
        )
    return agent


def http_get(url, headers):  # replaced in tests
    """(status, body) through curl: Commons answered Python's urllib with 429 where curl with the same
    User-Agent got 200 (2026-12-06), so the transport is curl. No retries here."""
    import subprocess
    import tempfile

    with tempfile.NamedTemporaryFile() as body, tempfile.NamedTemporaryFile() as head:
        command = [
            'curl',
            '-sS',
            '--compressed',
            '--max-time',
            '600',
            '-o',
            body.name,
            '-D',
            head.name,
            '-w',
            '%{http_code}',
        ]
        for name, value in headers.items():
            command += ['-A', value] if name.lower() == 'user-agent' else ['-H', f'{name}: {value}']
        done = subprocess.run(command + [url], capture_output=True, text=True)
        if done.returncode != 0:
            raise FetchError(f'NETWORK: curl exit {done.returncode}: {done.stderr.strip()[:200]}')
        LAST_HEADERS.clear()
        for line in Path(head.name).read_text(encoding='latin-1').splitlines():
            if ':' in line:
                name, value = line.split(':', 1)
                LAST_HEADERS[name.strip().lower()] = value.strip()
        return int(done.stdout.strip() or 0), Path(body.name).read_bytes()


def polite_get(url, headers, label):
    """GET with Wikimedia's 429 etiquette: wait as asked (Retry-After, else BACKOFF_S doubling), at most MAX_WAITS times."""
    wait = BACKOFF_S
    for attempt in range(MAX_WAITS + 1):
        status, body = http_get(url, headers)
        print(f'[commons] {status} {label}', file=sys.stderr)
        if status != 429:
            return status, body
        if b'noc@wikimedia.org' in body:
            # the media rate limit for this address: waiting does not lift it, and the page asks to talk to the operators
            raise FetchError(
                'MEDIA_BLOCKED: Wikimedia limits media downloads from this network address and asks to contact '
                'noc@wikimedia.org; run the download from another network or after agreeing an approach with them'
            )
        if attempt == MAX_WAITS:
            break
        asked = LAST_HEADERS.get('retry-after', '')
        pause = float(asked) if asked.isdigit() else wait
        print(f'[commons] waiting {pause:g} s as asked before trying again', file=sys.stderr)
        time.sleep(pause)
        wait *= 2
    raise FetchError(
        f'RATE_LIMITED: Commons still asks to slow down after {MAX_WAITS} waits; run again later: '
        + body[:160].decode('utf-8', 'replace')
    )


def api(params, _last=[0.0]):
    wait = PAUSE_S - (time.monotonic() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.monotonic()
    status, body = polite_get(
        API + '?' + urllib.parse.urlencode({**params, 'format': 'json', 'maxlag': 5}),
        {'User-Agent': _agent()},
        params.get('cmtitle') or str(params.get('titles', ''))[:60],
    )
    if status != 200:
        raise FetchError(f'HTTP_{status}')
    return json.loads(body)


def licence_of(meta):
    """(allowed, short name, reason) from Commons extmetadata."""
    short = (meta.get('LicenseShortName', {}) or {}).get('value', '').strip()
    terms = (meta.get('UsageTerms', {}) or {}).get('value', '')
    if not short:
        return False, short, 'licence not stated'
    if REFUSED.search(short) or REFUSED.search(terms):
        return False, short, 'non-commercial or no-derivatives terms'
    if not ALLOWED.match(short):
        return False, short, 'licence not on the allow list'
    return True, short, 'allowed'


def discover(category, depth=3, _seen=None):
    """Video files in a Commons category and its subcategories, down to `depth` levels."""
    seen = _seen if _seen is not None else set()
    if category in seen:
        return []
    seen.add(category)
    titles, subcats, cont = [], [], {}
    while True:
        data = api(
            {
                'action': 'query',
                'list': 'categorymembers',
                'cmtitle': category,
                'cmtype': 'file|subcat',
                'cmlimit': 200,
                **cont,
            }
        )
        for member in data.get('query', {}).get('categorymembers', []):
            if member['title'].startswith('Category:'):
                subcats.append(member['title'])
            elif VIDEO.search(member['title']):
                titles.append(member['title'])
        if 'continue' not in data:
            break
        cont = {'cmcontinue': data['continue']['cmcontinue']}
    if depth > 0:
        for sub in subcats:
            titles += [t for t in discover(sub, depth - 1, seen) if t not in titles]
    return titles


def info(title):
    data = api(
        {
            'action': 'query',
            'titles': title,
            'prop': 'imageinfo',
            'iiprop': 'url|size|mime|sha1|extmetadata',
            'iiextmetadatafilter': 'LicenseShortName|LicenseUrl|Artist|Credit|UsageTerms',
        }
    )
    page = next(iter(data.get('query', {}).get('pages', {}).values()), {})
    if 'imageinfo' not in page:
        raise FetchError('FILE_MISSING: ' + title)
    return page['imageinfo'][0]


def _norm(title):
    return title.replace('_', ' ').strip()


def _next_id(registry):
    numbers = [int(m.group(1)) for e in registry['candidates'] if (m := re.match(r'commons-(\d+)$', e['id']))]
    return max(numbers, default=0) + 1


def _strip(html):
    return re.sub(r'<[^>]+>', '', html or '').strip()


def _batches(titles, most=50, url_budget=6000):
    """Groups of at most `most` titles whose encoded list stays under `url_budget` characters (Commons answers 414 above ~8 KB)."""
    batch, size = [], 0
    for title in titles:
        cost = len(urllib.parse.quote(title, safe='')) + 3
        if batch and (len(batch) == most or size + cost > url_budget):
            yield batch
            batch, size = [], 0
        batch.append(title)
        size += cost
    if batch:
        yield batch


def infos(titles):
    """imageinfo for up to 50 titles per request, in URLs of bounded length."""
    found = {}
    for batch in _batches(titles):
        data = api(
            {
                'action': 'query',
                'titles': '|'.join(batch),
                'prop': 'imageinfo',
                'iiprop': 'url|size|mime|sha1|extmetadata',
                'iiextmetadatafilter': 'LicenseShortName|LicenseUrl|Artist|Credit|UsageTerms|ImageDescription',
            }
        )
        names = {n['to']: n['from'] for n in data.get('query', {}).get('normalized', [])}
        for page in data.get('query', {}).get('pages', {}).values():
            if 'imageinfo' in page:
                found[names.get(page['title'], page['title'])] = {**page['imageinfo'][0], '_title': page['title']}
    return found


def check(registry):
    """Licence decision for every candidate; writes it back into the registry entries."""
    found = infos([e['title'] for e in registry['candidates'] if 'licence' not in e])
    for entry in registry['candidates']:
        if 'licence' in entry:
            continue
        meta = found.get(entry['title']) or found.get(entry['title'].replace('_', ' '))
        if meta is None:
            entry['licence'] = {'allowed': False, 'short': '', 'reason': 'file not found on Commons'}
            continue
        allowed, short, reason = licence_of(meta.get('extmetadata', {}))
        entry['licence'] = {
            'allowed': allowed,
            'short': short,
            'reason': reason,
            'url': (meta.get('extmetadata', {}).get('LicenseUrl') or {}).get('value'),
            'author': _strip((meta.get('extmetadata', {}).get('Artist') or {}).get('value')),
        }
        entry['media'] = {
            'url': meta['url'],
            'size': meta.get('size'),
            'mime': meta.get('mime'),
            'sha1': meta.get('sha1'),
            'duration': meta.get('duration'),
            'width': meta.get('width'),
            'height': meta.get('height'),
        }
        description = _strip((meta.get('extmetadata', {}).get('ImageDescription') or {}).get('value'))
        if description:
            entry['description'] = description[:300]
    return registry


def encode_opening(source, out, seconds):
    """The first `seconds` of `source` as 25 fps H.264/AAC MP4: the one encoding every E6 opening gets."""
    import subprocess

    subprocess.run(
        [
            'ffmpeg',
            '-nostdin',
            '-v',
            'error',
            '-y',
            '-i',
            str(source),
            '-t',
            str(seconds),
            '-r',
            '25',
            '-c:v',
            'libx264',
            '-pix_fmt',
            'yuv420p',
            '-c:a',
            'aac',
            '-ar',
            '48000',
            '-ac',
            '2',
            '-movflags',
            '+faststart',
            str(out),
        ],
        check=True,
    )


def opening(entry, seconds, cache, chunk_mb=24, max_mb=200):
    """The first `seconds` of a candidate as an H.264/AAC MP4, from a ranged download of the file's start.
    Returns (path, bytes downloaded)."""
    import subprocess

    cache = Path(cache).expanduser()
    cache.mkdir(parents=True, exist_ok=True)
    stem = re.sub(r'[^\w.-]', '_', entry['title'].split(':', 1)[-1]).rsplit('.', 1)[0]
    head, out = cache / (stem + '.head'), cache / f'{stem}.open{int(seconds)}.mp4'
    if out.is_file():
        return out, head.stat().st_size if head.is_file() else None
    size = entry['media'].get('size') or max_mb * 2**20
    want = int(min(size, chunk_mb * 2**20))
    while True:
        time.sleep(PAUSE_S)
        status, body = polite_get(
            entry['media']['url'],
            {'User-Agent': _agent(), 'Range': f'bytes=0-{want - 1}'},
            f'{entry["title"]} bytes 0-{want - 1}',
        )
        if status not in (200, 206):
            raise FetchError(f'HTTP_{status}: ' + entry['title'])
        head.write_bytes(body)
        probe = subprocess.run(
            [
                'ffprobe',
                '-v',
                'error',
                '-show_entries',
                'packet=pts_time',
                '-select_streams',
                'v:0',
                '-of',
                'csv=p=0',
                str(head),
            ],
            capture_output=True,
            text=True,
        )
        times = [float(t) for t in probe.stdout.split() if t.replace('.', '', 1).isdigit()]
        if (times and max(times) >= seconds) or len(body) >= size:
            break
        if want >= max_mb * 2**20:
            raise FetchError(f'OPENING_TOO_LARGE: {entry["title"]} needs more than {max_mb} MB for {seconds} s')
        want = int(min(size, want * 2))
    encode_opening(head, out, seconds)
    return out, len(body)


def fetch(registry, cache, lock_path):
    cache = Path(cache).expanduser()
    cache.mkdir(parents=True, exist_ok=True)
    lock = {'schema': 'material-lock/1', 'files': []}
    for entry in registry['candidates']:
        if not entry.get('licence', {}).get('allowed'):
            continue
        name = re.sub(r'[^\w.-]', '_', entry['title'].split(':', 1)[-1])
        target = cache / name
        if not target.is_file():
            time.sleep(PAUSE_S)
            status, body = polite_get(entry['media']['url'], {'User-Agent': _agent()}, entry['title'])
            if status != 200:
                raise FetchError(f'HTTP_{status}: ' + entry['title'])
            target.write_bytes(body)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        lock['files'].append(
            {
                'id': entry['id'],
                'title': entry['title'],
                'page': 'https://commons.wikimedia.org/wiki/' + urllib.parse.quote(entry['title'].replace(' ', '_')),
                'url': entry['media']['url'],
                'licence': entry['licence'],
                'sha256': digest,
                'size': target.stat().st_size,
                'use': entry.get('use', []),
                'segments': entry.get('segments', []),
                'notice': f'“{entry["title"].split(":", 1)[-1]}” by {entry["licence"]["author"] or "unknown"}, '
                f'{entry["licence"]["short"]}, via Wikimedia Commons; cut and re-encoded for evaluation',
            }
        )
    Path(lock_path).write_text(json.dumps(lock, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return lock


def dump_registry(registry):
    """The registry as text: top-level fields indented, one candidate per line, so diffs stay one line per file."""
    head = {k: v for k, v in registry.items() if k != 'candidates'}
    text = json.dumps(head, ensure_ascii=False, indent=1)[:-2]
    rows = ',\n'.join('  ' + json.dumps(e, ensure_ascii=False, sort_keys=True) for e in registry['candidates'])
    return text + ',\n "candidates": [\n' + rows + '\n ]\n}\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    d = sub.add_parser('discover')
    d.add_argument('category')
    d.add_argument('--use', nargs='*', default=[])
    d.add_argument('--registry', required=True)
    d.add_argument('--depth', type=int, default=2, help='subcategory levels to follow')
    c = sub.add_parser('check')
    c.add_argument('--registry', required=True)
    o = sub.add_parser('openings')
    o.add_argument('--registry', required=True)
    o.add_argument('--cache', required=True)
    o.add_argument('--seconds', type=float, default=60)
    o.add_argument('--use', default='E6-R0.11')
    o.add_argument('--limit', type=int, default=30)
    o.add_argument('--lock', required=True)
    f = sub.add_parser('fetch')
    f.add_argument('--registry', required=True)
    f.add_argument('--cache', required=True)
    f.add_argument('--lock', required=True)
    args = parser.parse_args(argv)
    path = Path(args.registry)
    registry = json.loads(path.read_text(encoding='utf-8'))
    try:
        if args.command == 'discover':
            known = {_norm(e['title']) for e in registry['candidates']}
            for title in discover(args.category, depth=args.depth):
                if _norm(title) not in known:
                    known.add(_norm(title))
                    registry['candidates'].append(
                        {
                            'id': f'commons-{_next_id(registry):03d}',
                            'title': title,
                            'found_in': args.category,
                            'use': args.use,
                            'segments': [],
                        }
                    )
            path.write_text(dump_registry(registry), encoding='utf-8')
        elif args.command == 'check':
            path.write_text(dump_registry(check(registry)), encoding='utf-8')
        elif args.command == 'openings':
            lock_path = Path(args.lock)
            lock = (
                json.loads(lock_path.read_text(encoding='utf-8'))
                if lock_path.is_file()
                else {'schema': 'material-lock/1', 'files': []}
            )
            have = {f['id'] for f in lock['files']}
            # the shortlist (evals/materials/select_materials.py) decides which candidates and in what order
            chosen = sorted(
                (
                    e
                    for e in registry['candidates']
                    if e.get('licence', {}).get('allowed') and (e.get('shortlist') or {}).get('tag') == args.use
                ),
                key=lambda e: e['shortlist']['rank'],
            )
            for entry in chosen[: args.limit]:
                if entry['id'] in have:
                    continue
                out, fetched = opening(entry, args.seconds, args.cache)
                lock['files'].append(
                    {
                        'id': entry['id'],
                        'title': entry['title'],
                        'page': 'https://commons.wikimedia.org/wiki/'
                        + urllib.parse.quote(entry['title'].replace(' ', '_')),
                        'url': entry['media']['url'],
                        'full_file_sha1': entry['media'].get('sha1'),
                        'bytes_fetched_from_start': fetched,
                        'licence': entry['licence'],
                        'use': [args.use],
                        'shortlist': entry['shortlist'],
                        'source_duration_s': entry['media'].get('duration'),
                        'segment': {
                            'start': 0,
                            'end': args.seconds,
                            'file': out.name,
                            'sha256': hashlib.sha256(out.read_bytes()).hexdigest(),
                        },
                        'notice': f'“{entry["title"].split(":", 1)[-1]}” by {entry["licence"].get("author") or "unknown"}, '
                        f'{entry["licence"]["short"]}, via Wikimedia Commons; first {args.seconds:g} s, re-encoded',
                    }
                )
                lock_path.write_text(json.dumps(lock, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
            print(json.dumps({'status': 'OK', 'openings': len(lock['files'])}))
        else:
            lock = fetch(registry, args.cache, args.lock)
            print(json.dumps({'status': 'OK', 'files': len(lock['files'])}))
    except FetchError as exc:
        print(json.dumps({'status': 'STOPPED', 'error': str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
