"""evals/materials/fetch.py with the HTTP layer stubbed: licence rules, etiquette, lock contents."""

import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import subprocess

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('materials_fetch', ROOT / 'evals' / 'materials' / 'fetch.py')
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)


@pytest.mark.parametrize(
    'short, terms, allowed',
    [
        ('CC BY 4.0', '', True),
        ('CC BY-SA 3.0', '', True),
        ('CC0', '', True),
        ('Public domain', '', True),
        ('CC BY-NC 4.0', '', False),
        ('CC BY-ND 4.0', '', False),
        ('CC BY-SA 4.0', 'NonCommercial use only', False),
        ('', '', False),
        ('All rights reserved', '', False),
    ],
)
def test_licence_rules(short, terms, allowed):
    meta = {'LicenseShortName': {'value': short}, 'UsageTerms': {'value': terms}}
    assert fetch.licence_of(meta)[0] is allowed


def test_a_contact_user_agent_is_required(monkeypatch):
    monkeypatch.delenv('COMMONS_USER_AGENT', raising=False)
    with pytest.raises(fetch.FetchError, match='USER_AGENT_REQUIRED'):
        fetch._agent()
    monkeypatch.setenv('COMMONS_USER_AGENT', 'Fetcher/0.1')
    with pytest.raises(fetch.FetchError, match='USER_AGENT_REQUIRED'):
        fetch._agent()


def test_discover_check_and_fetch_with_a_stubbed_commons(monkeypatch, tmp_path):
    monkeypatch.setenv('COMMONS_USER_AGENT', 'Fetcher/0.1 (ops@example.org)')
    monkeypatch.setattr(fetch, 'PAUSE_S', 0)
    media = b'fake webm bytes'
    pages = {
        'File:Talk_a.webm': {
            'url': 'https://upload.wikimedia.org/a.webm',
            'size': len(media),
            'mime': 'video/webm',
            'extmetadata': {
                'LicenseShortName': {'value': 'CC BY-SA 4.0'},
                'Artist': {'value': '<a>Speaker A</a>'},
                'LicenseUrl': {'value': 'https://creativecommons.org/licenses/by-sa/4.0'},
            },
        },
        'File:Talk_b.webm': {
            'url': 'https://upload.wikimedia.org/b.webm',
            'size': 9,
            'mime': 'video/webm',
            'extmetadata': {'LicenseShortName': {'value': 'CC BY-NC 4.0'}},
        },
    }
    seen = []

    def stub(url, headers):
        assert '@' in headers['User-Agent']
        seen.append(url)
        if url.startswith('https://upload.'):
            return 200, media
        if 'categorymembers' in url and 'Day_1' in url.replace('+', '_').replace('%20', '_'):
            return 200, json.dumps(
                {'query': {'categorymembers': [{'title': 'File:Talk_b.webm'}, {'title': 'Category:Talks'}]}}
            ).encode()
        if 'categorymembers' in url and 'cmcontinue' not in url:
            return 200, json.dumps(
                {
                    'query': {'categorymembers': [{'title': 'File:Talk_a.webm'}, {'title': 'File:Slide.png'}]},
                    'continue': {'cmcontinue': 'next'},
                }
            ).encode()
        if 'categorymembers' in url:
            return 200, json.dumps({'query': {'categorymembers': [{'title': 'Category:Talks Day 1'}]}}).encode()
        query = fetch.urllib.parse.parse_qs(fetch.urllib.parse.urlsplit(url).query)
        asked = query['titles'][0].split('|')
        assert len(asked) <= 50, 'imageinfo is asked in batches of at most 50'
        found = {str(k): {'title': t.replace('_', ' '), 'imageinfo': [pages[t]]} for k, t in enumerate(asked)}
        return 200, json.dumps(
            {'query': {'normalized': [{'from': t, 'to': t.replace('_', ' ')} for t in asked], 'pages': found}}
        ).encode()

    monkeypatch.setattr(fetch, 'http_get', stub)
    # subcategories are followed; a category seen before (here a loop back to the parent) is not walked twice
    assert fetch.discover('Category:Talks') == ['File:Talk_a.webm', 'File:Talk_b.webm']
    assert sum('categorymembers' in u for u in seen) == 3
    registry = {
        'candidates': [
            {'id': 'c1', 'title': 'File:Talk_a.webm', 'use': ['E7'], 'segments': []},
            {'id': 'c2', 'title': 'File:Talk_b.webm', 'use': ['E7'], 'segments': []},
        ]
    }
    fetch.check(registry)
    assert [e['licence']['allowed'] for e in registry['candidates']] == [True, False]
    lock = fetch.fetch(registry, tmp_path / 'cache', tmp_path / 'lock.json')
    assert [f['id'] for f in lock['files']] == ['c1'], 'refused licences are never downloaded'
    entry = lock['files'][0]
    assert (
        entry['sha256'] == hashlib.sha256(media).hexdigest()
        and 'Speaker A' in entry['notice']
        and 'CC BY-SA 4.0' in entry['notice']
    )
    assert 'https://upload.wikimedia.org/b.webm' not in seen, 'the refused file is checked, never downloaded'


def test_rate_limits_are_waited_out_a_few_times_then_stop_the_run(monkeypatch):
    monkeypatch.setenv('COMMONS_USER_AGENT', 'Fetcher/0.1 (ops@example.org)')
    monkeypatch.setattr(fetch, 'PAUSE_S', 0)
    monkeypatch.setattr(fetch, 'BACKOFF_S', 5)
    slept, agents = [], []
    monkeypatch.setattr(fetch.time, 'sleep', slept.append)

    def always_429(url, headers):
        agents.append(headers['User-Agent'])
        fetch.LAST_HEADERS.clear()
        return 429, b'slow down'

    monkeypatch.setattr(fetch, 'http_get', always_429)
    with pytest.raises(fetch.FetchError, match='RATE_LIMITED'):
        fetch.discover('Category:Talks')
    assert len(agents) == fetch.MAX_WAITS + 1 and len(set(agents)) == 1, 'bounded attempts, same identified User-Agent'
    assert [s for s in slept if s] == [5, 10, 20], 'waits double'

    answers = iter([(429, b''), (200, json.dumps({'query': {'categorymembers': []}}).encode())])

    def retry_after(url, headers):
        status, body = next(answers)
        fetch.LAST_HEADERS.clear()
        fetch.LAST_HEADERS.update({'retry-after': '7'} if status == 429 else {})
        return status, body

    slept.clear()
    monkeypatch.setattr(fetch, 'http_get', retry_after)
    assert fetch.discover('Category:Empty') == [] and 7.0 in slept, 'Retry-After is honoured'


def test_the_registry_is_well_formed():
    registry = json.loads((ROOT / 'evals' / 'materials' / 'registry.json').read_text(encoding='utf-8'))
    assert registry['schema'] == 'material-registry/1'
    assert all(e['title'].startswith('File:') and e['id'] for e in registry['candidates'])
    assert all(d['category'].startswith('Category:') for d in registry['discover'])


@pytest.mark.skipif(not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg and ffprobe required')
def test_openings_come_from_a_ranged_download_of_the_start(monkeypatch, tmp_path):
    monkeypatch.setenv('COMMONS_USER_AGENT', 'Fetcher/0.1 (ops@example.org)')
    monkeypatch.setattr(fetch, 'PAUSE_S', 0)
    source = tmp_path / 'talk.webm'
    subprocess.run(
        [
            'ffmpeg',
            '-nostdin',
            '-v',
            'error',
            '-f',
            'lavfi',
            '-i',
            'testsrc=s=320x180:r=25:d=10',
            '-f',
            'lavfi',
            '-i',
            'sine=f=300:d=10',
            '-c:v',
            'libvpx',
            '-b:v',
            '300k',
            '-c:a',
            'libopus',
            str(source),
        ],
        check=True,
    )
    data = source.read_bytes()
    ranges = []

    def ranged(url, headers):
        first, last = (int(x) for x in headers['Range'].removeprefix('bytes=').split('-'))
        ranges.append((first, last))
        return 206, data[first : last + 1]

    monkeypatch.setattr(fetch, 'http_get', ranged)
    entry = {'title': 'File:Talk a.webm', 'media': {'url': 'https://upload.wikimedia.org/t.webm', 'size': len(data)}}
    out, fetched = fetch.opening(entry, 4, tmp_path / 'cache', chunk_mb=len(data) / 3 / 2**20)
    probe = subprocess.run(
        ['ffprobe', '-v', 'error', '-show_entries', 'format=duration', '-of', 'csv=p=0', str(out)],
        capture_output=True,
        text=True,
    ).stdout
    assert abs(float(probe) - 4) < 0.1 and out.suffix == '.mp4'
    assert all(first == 0 for first, _ in ranges) and fetched <= len(data), 'only the start of the file is fetched'


def test_batches_stay_under_the_url_budget():
    titles = [f'File:2020年{k}月 新发地市场全面复市：供应水平恢复至80% 菜价明显下降.webm' for k in range(120)]
    batches = list(fetch._batches(titles))
    assert sum(len(b) for b in batches) == 120 and all(len(b) <= 50 for b in batches)
    assert all(len(fetch.urllib.parse.quote('|'.join(b))) < 6200 for b in batches)


def test_openings_follow_the_shortlist_and_merge_into_the_lock(monkeypatch, tmp_path):
    def entry(eid, rank=None):
        e = {
            'id': eid,
            'title': f'File:{eid}.webm',
            'use': ['E6-R0.11'],
            'licence': {'allowed': True, 'short': 'CC BY 3.0', 'author': 'A'},
            'media': {'url': f'https://upload.wikimedia.org/{eid}.webm', 'sha1': 'x', 'duration': 120},
        }
        if rank:
            e['shortlist'] = {'tag': 'E6-R0.11', 'rank': rank, 'review': 'pending'}
        return e

    registry = tmp_path / 'registry.json'
    registry.write_text(
        json.dumps({'candidates': [entry('c1'), entry('c2', rank=2), entry('c3', rank=1)]}), encoding='utf-8'
    )
    made = []

    def fake_opening(e, seconds, cache):
        out = Path(cache) / f'{e["id"]}.mp4'
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_bytes(e['id'].encode())
        made.append(e['id'])
        return out, 10

    monkeypatch.setattr(fetch, 'opening', fake_opening)
    lock = tmp_path / 'lock.json'
    args = ['openings', '--registry', str(registry), '--cache', str(tmp_path / 'cache'), '--lock', str(lock)]
    assert fetch.main(args + ['--limit', '1']) == 0 and fetch.main(args) == 0
    files = json.loads(lock.read_text(encoding='utf-8'))['files']
    assert [f['id'] for f in files] == ['c3', 'c2'] and made == ['c3', 'c2'], (
        'rank order; unshortlisted never fetched; no repeats'
    )
    assert (
        files[0]['segment']['sha256'] == hashlib.sha256(b'c3').hexdigest()
        and files[0]['shortlist']['review'] == 'pending'
    )


def test_the_media_block_stops_at_once(monkeypatch, tmp_path):
    monkeypatch.setenv('COMMONS_USER_AGENT', 'Fetcher/0.1 (ops@example.org)')
    monkeypatch.setattr(fetch, 'PAUSE_S', 0)
    slept, calls = [], []
    monkeypatch.setattr(fetch.time, 'sleep', slept.append)

    def blocked(url, headers):
        calls.append(url)
        fetch.LAST_HEADERS.clear()
        fetch.LAST_HEADERS['retry-after'] = '600'
        return (
            429,
            b'<html>Too many requests - please contact noc@wikimedia.org to discuss a less disruptive approach</html>',
        )

    monkeypatch.setattr(fetch, 'http_get', blocked)
    entry = {'title': 'File:T.webm', 'media': {'url': 'https://upload.wikimedia.org/t.webm', 'size': 1000}}
    with pytest.raises(fetch.FetchError, match='MEDIA_BLOCKED'):
        fetch.opening(entry, 60, tmp_path / 'cache')
    assert len(calls) == 1 and 600 not in slept, 'no waiting out a block that waiting does not lift'


def test_the_registry_is_written_one_candidate_per_line():
    registry = {
        'schema': 'material-registry/1',
        'discover': [{'category': 'Category:A'}],
        'candidates': [{'id': 'c1', 'title': 'File:讲座.webm'}, {'id': 'c2', 'title': 'File:B.webm'}],
    }
    text = fetch.dump_registry(registry)
    assert json.loads(text) == registry and sum('"id": "c' in line for line in text.splitlines()) == 2
