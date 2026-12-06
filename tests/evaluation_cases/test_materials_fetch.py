"""evals/materials/fetch.py with the HTTP layer stubbed: licence rules, etiquette, lock contents."""
import hashlib
import importlib.util
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('materials_fetch', ROOT / 'evals' / 'materials' / 'fetch.py')
fetch = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fetch)


@pytest.mark.parametrize('short, terms, allowed', [
    ('CC BY 4.0', '', True), ('CC BY-SA 3.0', '', True), ('CC0', '', True), ('Public domain', '', True),
    ('CC BY-NC 4.0', '', False), ('CC BY-ND 4.0', '', False), ('CC BY-SA 4.0', 'NonCommercial use only', False),
    ('', '', False), ('All rights reserved', '', False),
])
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
        'File:Talk_a.webm': {'url': 'https://upload.wikimedia.org/a.webm', 'size': len(media), 'mime': 'video/webm',
                             'extmetadata': {'LicenseShortName': {'value': 'CC BY-SA 4.0'}, 'Artist': {'value': '<a>Speaker A</a>'},
                                             'LicenseUrl': {'value': 'https://creativecommons.org/licenses/by-sa/4.0'}}},
        'File:Talk_b.webm': {'url': 'https://upload.wikimedia.org/b.webm', 'size': 9, 'mime': 'video/webm',
                             'extmetadata': {'LicenseShortName': {'value': 'CC BY-NC 4.0'}}},
    }
    seen = []

    def stub(url, headers):
        assert '@' in headers['User-Agent']
        seen.append(url)
        if url.startswith('https://upload.'):
            return 200, media
        if 'categorymembers' in url and 'cmcontinue' not in url:
            return 200, json.dumps({'query': {'categorymembers': [{'title': 'File:Talk_a.webm'}, {'title': 'File:Slide.png'}]},
                                    'continue': {'cmcontinue': 'next'}}).encode()
        if 'categorymembers' in url:
            return 200, json.dumps({'query': {'categorymembers': [{'title': 'File:Talk_b.webm'}]}}).encode()
        title = next(t for t in pages if fetch.urllib.parse.quote_plus(t) in url or t in fetch.urllib.parse.unquote_plus(url))
        return 200, json.dumps({'query': {'pages': {'1': {'imageinfo': [pages[title]]}}}}).encode()

    monkeypatch.setattr(fetch, 'http_get', stub)
    assert fetch.discover('Category:Talks') == ['File:Talk_a.webm', 'File:Talk_b.webm']
    registry = {'candidates': [{'id': 'c1', 'title': 'File:Talk_a.webm', 'use': ['E7'], 'segments': []},
                               {'id': 'c2', 'title': 'File:Talk_b.webm', 'use': ['E7'], 'segments': []}]}
    fetch.check(registry)
    assert [e['licence']['allowed'] for e in registry['candidates']] == [True, False]
    lock = fetch.fetch(registry, tmp_path / 'cache', tmp_path / 'lock.json')
    assert [f['id'] for f in lock['files']] == ['c1'], 'refused licences are never downloaded'
    entry = lock['files'][0]
    assert entry['sha256'] == hashlib.sha256(media).hexdigest() and 'Speaker A' in entry['notice'] and 'CC BY-SA 4.0' in entry['notice']
    assert 'https://upload.wikimedia.org/b.webm' not in seen, 'the refused file is checked, never downloaded'


def test_rate_limits_stop_the_run(monkeypatch):
    monkeypatch.setenv('COMMONS_USER_AGENT', 'Fetcher/0.1 (ops@example.org)')
    monkeypatch.setattr(fetch, 'PAUSE_S', 0)
    monkeypatch.setattr(fetch, 'http_get', lambda url, headers: (429, b'slow down'))
    with pytest.raises(fetch.FetchError, match='RATE_LIMITED'):
        fetch.discover('Category:Talks')


def test_the_registry_is_well_formed():
    registry = json.loads((ROOT / 'evals' / 'materials' / 'registry.json').read_text(encoding='utf-8'))
    assert registry['schema'] == 'material-registry/1'
    assert all(e['title'].startswith('File:') and e['id'] for e in registry['candidates'])
    assert all(d['category'].startswith('Category:') for d in registry['discover'])
