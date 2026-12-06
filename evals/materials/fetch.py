#!/usr/bin/env python3
"""Public evaluation material from Wikimedia Commons, licence-checked (docs/multi-style/12-open-evaluation.md).

Media never enter the repository: this script keeps a registry of candidates, checks each file's
licence through the Commons API, downloads allowed files to a local cache, and writes a lock with
URL, licence, author, SHA-256 and the cut ranges each experiment uses.

Licences: CC0, public domain, CC BY and CC BY-SA (any version) are allowed; anything with NC or
ND, and anything unstated, is refused. Every allowed file gets an attribution line for its NOTICE.

Wikimedia's API etiquette: a User-Agent with a way to contact the operator is required (set
COMMONS_USER_AGENT, e.g. "EvalMaterialFetcher/0.1 (you@example.org)"), one request per second,
and a 429 stops the run with a message to try later; it is not retried here.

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
import urllib.request
from pathlib import Path

API = 'https://commons.wikimedia.org/w/api.php'
VIDEO = re.compile(r'\.(webm|ogv|mp4)$', re.I)
ALLOWED = re.compile(r'^(cc0|cc-zero|public domain|pd\b.*|cc[ -]by(-sa)?[ -]\d(\.\d)?.*)$', re.I)
REFUSED = re.compile(r'\b(nc|nd|noncommercial|noderivs)\b', re.I)
PAUSE_S = 1.0


class FetchError(Exception):
    @property
    def code(self):
        return str(self).split(':')[0]


def _agent():
    agent = os.environ.get('COMMONS_USER_AGENT', '')
    if not re.search(r'\(.*(@|https?://).*\)', agent):
        raise FetchError('USER_AGENT_REQUIRED: set COMMONS_USER_AGENT with a contact, e.g. "Fetcher/0.1 (you@example.org)"')
    return agent


def http_get(url, headers):  # replaced in tests
    request = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(request, timeout=60) as response:
        return response.status, response.read()


def api(params, _last=[0.0]):
    wait = PAUSE_S - (time.monotonic() - _last[0])
    if wait > 0:
        time.sleep(wait)
    _last[0] = time.monotonic()
    status, body = http_get(API + '?' + urllib.parse.urlencode({**params, 'format': 'json', 'maxlag': 5}),
                            {'User-Agent': _agent()})
    if status == 429:
        raise FetchError('RATE_LIMITED: Commons asked to slow down; run again later')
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


def discover(category):
    """Video files directly in a Commons category."""
    titles, cont = [], {}
    while True:
        data = api({'action': 'query', 'list': 'categorymembers', 'cmtitle': category, 'cmtype': 'file', 'cmlimit': 200, **cont})
        titles += [m['title'] for m in data.get('query', {}).get('categorymembers', []) if VIDEO.search(m['title'])]
        if 'continue' not in data:
            return titles
        cont = {'cmcontinue': data['continue']['cmcontinue']}


def info(title):
    data = api({'action': 'query', 'titles': title, 'prop': 'imageinfo',
                'iiprop': 'url|size|mime|sha1|extmetadata', 'iiextmetadatafilter': 'LicenseShortName|LicenseUrl|Artist|Credit|UsageTerms'})
    page = next(iter(data.get('query', {}).get('pages', {}).values()), {})
    if 'imageinfo' not in page:
        raise FetchError('FILE_MISSING: ' + title)
    return page['imageinfo'][0]


def _strip(html):
    return re.sub(r'<[^>]+>', '', html or '').strip()


def check(registry):
    """Licence decision for every candidate; writes it back into the registry entries."""
    for entry in registry['candidates']:
        meta = info(entry['title'])
        allowed, short, reason = licence_of(meta.get('extmetadata', {}))
        entry['licence'] = {'allowed': allowed, 'short': short, 'reason': reason,
                            'url': (meta.get('extmetadata', {}).get('LicenseUrl') or {}).get('value'),
                            'author': _strip((meta.get('extmetadata', {}).get('Artist') or {}).get('value'))}
        entry['media'] = {'url': meta['url'], 'size': meta.get('size'), 'mime': meta.get('mime'), 'sha1': meta.get('sha1')}
    return registry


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
            status, body = http_get(entry['media']['url'], {'User-Agent': _agent()})
            if status == 429:
                raise FetchError('RATE_LIMITED: Commons asked to slow down; run again later')
            if status != 200:
                raise FetchError(f'HTTP_{status}: ' + entry['title'])
            target.write_bytes(body)
        digest = hashlib.sha256(target.read_bytes()).hexdigest()
        lock['files'].append({'id': entry['id'], 'title': entry['title'], 'page': 'https://commons.wikimedia.org/wiki/' +
                              urllib.parse.quote(entry['title'].replace(' ', '_')), 'url': entry['media']['url'],
                              'licence': entry['licence'], 'sha256': digest, 'size': target.stat().st_size,
                              'use': entry.get('use', []), 'segments': entry.get('segments', []),
                              'notice': f'“{entry["title"].split(":", 1)[-1]}” by {entry["licence"]["author"] or "unknown"}, '
                                        f'{entry["licence"]["short"]}, via Wikimedia Commons; cut and re-encoded for evaluation'})
    Path(lock_path).write_text(json.dumps(lock, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    return lock


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest='command', required=True)
    d = sub.add_parser('discover')
    d.add_argument('category')
    d.add_argument('--use', nargs='*', default=[])
    d.add_argument('--registry', required=True)
    c = sub.add_parser('check')
    c.add_argument('--registry', required=True)
    f = sub.add_parser('fetch')
    f.add_argument('--registry', required=True)
    f.add_argument('--cache', required=True)
    f.add_argument('--lock', required=True)
    args = parser.parse_args(argv)
    path = Path(args.registry)
    registry = json.loads(path.read_text(encoding='utf-8'))
    try:
        if args.command == 'discover':
            known = {e['title'] for e in registry['candidates']}
            for title in discover(args.category):
                if title not in known:
                    registry['candidates'].append({'id': f'commons-{len(registry["candidates"]) + 1:03d}', 'title': title,
                                                   'found_in': args.category, 'use': args.use, 'segments': []})
            path.write_text(json.dumps(registry, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        elif args.command == 'check':
            path.write_text(json.dumps(check(registry), ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
        else:
            lock = fetch(registry, args.cache, args.lock)
            print(json.dumps({'status': 'OK', 'files': len(lock['files'])}))
    except FetchError as exc:
        print(json.dumps({'status': 'STOPPED', 'error': str(exc)}, ensure_ascii=False))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
