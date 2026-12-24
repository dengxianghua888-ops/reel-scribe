"""Which folder the grouped tools work in when a plugin host starts the server in the library root.

Codex adds the thread's sandbox state to each call once the server declares it (seen with Codex CLI 0.179.0). A
desktop app does not read shell variables, so without this every grouped tool would stop at WORKSPACE_REQUIRED.
"""

import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
STATE = 'codex/sandbox-state-meta'
WRITABLE = {
    'type': 'managed',
    'file_system': {
        'type': 'restricted',
        'entries': [
            {'path': {'type': 'special', 'value': {'kind': 'root'}}, 'access': 'read'},
            {'path': {'type': 'path', 'path': '/project'}, 'access': 'write'},
        ],
    },
}
READ_ONLY = {
    'type': 'managed',
    'file_system': {'type': 'restricted', 'entries': WRITABLE['file_system']['entries'][:1]},
}
OUTSIDE = ('transcript_words', {'path': '/not/in/the/project.json'})  # its refusal names the workspace in use


def host(folder, profile=None):
    uri = folder.as_uri() if isinstance(folder, Path) else folder
    return {STATE: {'sandboxCwd': uri, 'permissionProfile': profile or WRITABLE}}


def serve(calls, **env):
    """One server process started as the plugin starts it. calls: (tool, arguments, request metadata)."""
    messages = [{'jsonrpc': '2.0', 'id': 0, 'method': 'initialize', 'params': {'protocolVersion': '2025-06-18'}}] + [
        {
            'jsonrpc': '2.0',
            'id': n,
            'method': 'tools/call',
            'params': {'name': tool, 'arguments': arguments, '_meta': meta},
        }
        for n, (tool, arguments, meta) in enumerate(calls, 1)
    ]
    clean = {k: v for k, v in os.environ.items() if not k.startswith('EDITING_')}
    done = subprocess.run(
        [sys.executable, str(ROOT / 'scripts' / 'mcp_server.py')],
        cwd=ROOT,
        timeout=60,
        check=True,
        env={**clean, 'PYTHONDONTWRITEBYTECODE': '1', 'EDITING_SKILL_TOOL_EXPOSURE': 'drilldown', **env},
        input=''.join(json.dumps(m) + '\n' for m in messages),
        text=True,
        capture_output=True,
    )
    replies = {r['id']: r['result'] for r in map(json.loads, done.stdout.splitlines()) if 'id' in r}
    return replies[0]['capabilities'], [replies[n]['content'][0]['text'] for n in range(1, len(calls) + 1)]


@pytest.fixture
def project(tmp_path):
    folder = tmp_path / '口播 项目 1%'  # spaces, a percent sign and CJK are escaped in the URI
    folder.mkdir()
    return folder


def test_the_open_project_is_the_workspace_and_each_call_names_its_own(project, tmp_path):
    other = tmp_path / 'other'
    other.mkdir()
    capabilities, said = serve([(*OUTSIDE, host(project)), (*OUTSIDE, host(other)), (*OUTSIDE, host(project))])
    assert capabilities['experimental'] == {STATE: {}}
    assert [json.loads(text)['hint'] for text in said] == [f'use a path inside {p}' for p in (project, other, project)]


def test_the_environment_variable_still_decides(project, tmp_path):
    chosen = tmp_path / 'chosen'
    chosen.mkdir()
    _, said = serve([(*OUTSIDE, host(project))], EDITING_SKILL_WORKSPACE=str(chosen))
    assert json.loads(said[0])['hint'] == f'use a path inside {chosen}'


@pytest.mark.parametrize(
    'meta',
    [
        {},
        {STATE: None},
        {STATE: {'sandboxCwd': 7}},
        host('relative/folder'),
        host('file://elsewhere/project'),
        host('file:///no/such/folder'),
        host('file:///'),
        host(ROOT),
        host(ROOT / 'runtime'),
    ],
)
def test_without_a_usable_project_the_library_is_never_the_workspace(meta):
    _, said = serve([(*OUTSIDE, meta)])
    assert said[0].startswith('WORKSPACE_REQUIRED')


def test_a_read_only_thread_reads_but_does_not_write(project):
    edit = ('edit_apply', {'op': 'set_clip', 'params': {'clip_id': 'c1', 'gain_db': -3}})
    _, said = serve(
        [
            (*OUTSIDE, host(project, READ_ONLY)),
            (*edit, host(project, READ_ONLY)),
            (*edit, host(project)),
            (*edit, host(project, {'type': 'disabled'})),
            (*edit, host(project, {'type': 'something new'})),
        ]
    )
    assert [json.loads(text)['error'] for text in said] == [
        'PATH_OUTSIDE_WORKSPACE',
        'HOST_READ_ONLY',
        'NO_WORK_FOUND',
        'NO_WORK_FOUND',
        'NO_WORK_FOUND',
    ]
    assert list(project.iterdir()) == []


def test_moving_to_a_nested_project_does_not_lock_the_work_against_itself(project, monkeypatch):
    monkeypatch.delenv('EDITING_SKILL_WORKSPACE', raising=False)
    spec = importlib.util.spec_from_file_location('mcp_workspace_server', ROOT / 'scripts' / 'mcp_server.py')
    server = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(server)
    nested = project / 'episode'
    nested.mkdir()
    store = nested / 'work.sqlite3'
    store.write_bytes(b'')
    outer = server._session(ROOT, host(project))
    outer.lease(store)
    inner = server._session(ROOT, host(nested))
    assert inner is not outer
    inner.lease(store)  # LEASE_HELD while the outer session keeps its lease
    assert server._session(ROOT, host(project)) is outer
    outer.lease(store)
    outer.close()


def test_the_atomic_tier_asks_the_host_for_nothing():
    capabilities, _ = serve([], EDITING_SKILL_TOOL_EXPOSURE='atomic')
    assert capabilities == {'tools': {'listChanged': False}}
