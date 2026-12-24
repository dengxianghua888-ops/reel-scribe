"""Content-addressed node reuse for plan runs (roadmap batch 6, M5.3).

The index stores references, not copies: a key maps to the receipt of a node that ran and succeeded,
in the run folder where it ran. A hit copies that node's files into the new node folder after
checking every byte against the hashes recorded when the entry was made, and writes its own receipt
(``cached-node-receipt/1``) with this run's trace and tool identities. A source that was moved,
deleted or changed is a miss, never an error.

What may be reused is decided per class (``POLICY``), not per run:

| class | nodes | reuse |
| --- | --- | --- |
| produce | the listed runtime operations, ``edit-propose`` | exact key: operation, request with every file input pinned by SHA-256, runtime files, tool identities |
| render | ``work-render`` | by rendered document, through ``render_reuse`` (the store's version is always read) |
| observe | ``source-snapshot``, Work reads | never: the state must be observed by this run |
| verify | acceptance gates | never: QA runs on every run |
| decide | judgments | never across runs; a resumed run restores its own answers from its checkpoint |
| write | commits and other store writes | never; one writer per store, readback decides an unknown outcome |

Anything not listed is not reused.
"""

from contextlib import contextmanager
import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
import time

from contract_core import fingerprint, sha256, write_json
import store_core

SCHEMA = 'memo-index/1'
RECEIPT = 'cached-node-receipt/1'
EXECUTION = 'REUSED_VERIFIED_NOT_EXECUTED'
PRODUCE = frozenset(
    {
        'media-inspect',
        'frame-extract',
        'audio-extract',
        'color-lut-apply',
        'timeline-patch',
        'timeline-revise',
        'edit-propose',
        'speech-plan-compile',
        # runtime/plan_material.py: pure functions of their params and inputs
        'speech-options',
        'speech-cut',
        'highlight-options',
        'highlight-cut',
        'caption-options',
        'document-assemble',
    }
)
OBSERVE = frozenset({'source-snapshot'})
DECIDE = frozenset({'locate', 'choose', 'resolve-scenario', 'select'})
_SHA = re.compile(r'^[0-9a-f]{64}$')


def policy(node):
    """The reuse class of a plan node (see the module table)."""
    op, kind = node['op'], node.get('kind')
    if kind == 'gate' or op == 'acceptance-gate':
        return 'verify'
    if kind == 'judgment' or op in DECIDE:
        return 'decide'
    if node.get('effects') in ('work', 'paid') or kind == 'commit':
        return 'write'
    if op in OBSERVE or node.get('effects') == 'read' and op not in PRODUCE:
        return 'observe'
    if op == 'work-render':
        return 'render'
    if op in PRODUCE:
        return 'produce'
    return 'uncached'


def _utc_now():
    return datetime.now(timezone.utc).isoformat(timespec='microseconds').replace('+00:00', 'Z')


def relocate(value, old, new):
    """Replace a leading folder in every string of a JSON value."""
    if isinstance(value, dict):
        return {k: relocate(v, old, new) for k, v in value.items()}
    if isinstance(value, list):
        return [relocate(v, old, new) for v in value]
    if isinstance(value, str) and (value == old or value.startswith(old + '/')):
        return new + value[len(old) :]
    return value


def file_refs(value):
    """Every ``{"path", "sha256"}`` in a JSON value."""
    found = []
    if isinstance(value, dict):
        if isinstance(value.get('path'), str) and isinstance(value.get('sha256'), str) and _SHA.match(value['sha256']):
            found.append({'path': value['path'], 'sha256': value['sha256']})
        for v in value.values():
            found += file_refs(v)
    elif isinstance(value, list):
        for v in value:
            found += file_refs(v)
    return found


def unpinned(value):
    """Why a request cannot be keyed: it names a file by path alone, so the key would not see it change."""
    if isinstance(value, dict):
        if isinstance(value.get('path'), str) and not file_refs(
            {k: value[k] for k in ('path', 'sha256') if k in value}
        ):
            return 'INPUT_WITHOUT_SHA256: ' + value['path']
        value = list(value.values())
    if isinstance(value, list):
        return next((why for why in map(unpinned, value) if why is not None), None)
    return None


def environment(tools):
    """Runtime files and tool identities, as receipts record them."""
    from render_reuse import runtime_files, tool_projection

    return {'runtime_files': runtime_files(), 'tools': tool_projection(tools.doctor())}


def node_key(node, payload, run_dir, env):
    """Key of a produce node: what it was asked (paths under the run folder made relative) and with what."""
    return {
        'schema': 'memo-key/1',
        'op': node['op'],
        'kind': node.get('kind'),
        'payload': relocate(copy.deepcopy(payload), str(run_dir), '@run'),
        'runtime_files_sha256': fingerprint(env['runtime_files']),
        'tools_sha256': fingerprint(env['tools']),
    }


def _artifacts(folder):
    rows = []
    for p in sorted(Path(folder).rglob('*')):
        if p.is_file() and p.name not in ('receipt.json', 'request.json'):
            rows.append({'path': str(p.relative_to(folder)), 'sha256': sha256(p), 'bytes': p.stat().st_size})
    return rows


def _holds(path, markers, chunk=1 << 20):
    """Whether a file holds any of these bytes, read a piece at a time: it can be hours of sound or picture."""
    keep = max(map(len, markers)) - 1
    with open(path, 'rb') as f:
        tail = b''
        while piece := f.read(chunk):
            piece = tail + piece
            if any(marker in piece for marker in markers):
                return True
            tail = piece[-keep:] if keep else b''
    return False


def unsuitable(node_dir, result, run_dir):
    """Why a finished node cannot be an entry, or None.

    A file is copied byte for byte, so one that names a path of its run (its own folder, or what another node
    made there) would lead the next run back into this one. Only the paths of the receipt's result are moved.
    """
    folder = Path(node_dir)
    nested = [p for p in folder.rglob('receipt.json') if p.parent != folder]
    if nested:
        return 'NESTED_RECEIPTS'
    run = str(run_dir)
    markers = {run.encode('utf-8'), json.dumps(run)[1:-1].encode('ascii')}  # as text, and as escaped in JSON
    for p in folder.rglob('*'):
        if p.is_file() and p.name not in ('receipt.json', 'request.json') and _holds(p, markers):
            return 'ARTIFACT_NAMES_ITS_RUN: ' + str(p.relative_to(folder))
    if run in json.dumps(relocate(result, run, '@run'), ensure_ascii=False):
        return 'RESULT_NAMES_ITS_RUN'
    for ref in file_refs(result):
        if Path(ref['path']).is_relative_to(folder) and not Path(ref['path']).is_file():
            return 'RESULT_NAMES_MISSING_FILE'
    return None


class MemoIndex:
    """SQLite index of reusable nodes and render donors; safe to share between threads and processes."""

    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        with self._connect() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS nodes (
                    key TEXT PRIMARY KEY, op TEXT NOT NULL, receipt_path TEXT NOT NULL,
                    receipt_sha256 TEXT NOT NULL, run_dir TEXT NOT NULL, artifacts TEXT NOT NULL,
                    created_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS renders (
                    signature TEXT NOT NULL, receipt_path TEXT NOT NULL, receipt_sha256 TEXT NOT NULL,
                    created_at TEXT NOT NULL, PRIMARY KEY (signature, receipt_path));
                """
            )
            db.execute('INSERT OR IGNORE INTO meta VALUES (?, ?)', ('schema', SCHEMA))

    @contextmanager
    def _connect(self):
        db = store_core.connect(self.path, timeout=store_core.SHARED_TIMEOUT)
        try:
            with db:  # commit or roll back
                yield db
        finally:
            db.close()

    def remember(self, key_sha, op, receipt_path, run_dir, node_dir):
        artifacts = _artifacts(node_dir)
        with self._lock, self._connect() as db:
            db.execute(
                'INSERT OR REPLACE INTO nodes VALUES (?, ?, ?, ?, ?, ?, ?)',
                (
                    key_sha,
                    op,
                    str(receipt_path),
                    sha256(receipt_path),
                    str(run_dir),
                    json.dumps(artifacts, sort_keys=True),
                    _utc_now(),
                ),
            )

    def find(self, key_sha):
        with self._lock, self._connect() as db:
            row = db.execute('SELECT * FROM nodes WHERE key = ?', (key_sha,)).fetchone()
        return dict(row) if row else None

    def remember_render(self, signature_sha, receipt_path):
        with self._lock, self._connect() as db:
            db.execute(
                'INSERT OR REPLACE INTO renders VALUES (?, ?, ?, ?)',
                (signature_sha, str(receipt_path), sha256(receipt_path), _utc_now()),
            )

    def render_donors(self, signature_sha):
        with self._lock, self._connect() as db:
            rows = db.execute(
                'SELECT receipt_path, receipt_sha256 FROM renders WHERE signature = ? ORDER BY created_at DESC',
                (signature_sha,),
            ).fetchall()
        return [{'path': r['receipt_path'], 'sha256': r['receipt_sha256']} for r in rows]

    def counts(self):
        with self._lock, self._connect() as db:
            return {
                'nodes': db.execute('SELECT COUNT(*) FROM nodes').fetchone()[0],
                'renders': db.execute('SELECT COUNT(*) FROM renders').fetchone()[0],
            }


def _intact(ref):
    p = Path(ref['path'])
    return p.is_file() and not p.is_symlink() and sha256(p) == ref['sha256']


def materialize(entry, key_sha, payload, node, node_dir, run_dir, context, tools, started, started_at):
    """Copy a verified entry into ``node_dir`` and write its receipt; None when the entry cannot be used.

    Nothing is written before every check that can fail without a race has passed; a file that changes
    while it is copied raises ``ContractError`` from the copy (the caller treats that as a node failure).
    """
    from shared_timeline import copy_bound

    source = Path(entry['receipt_path'])
    if not _intact({'path': str(source), 'sha256': entry['receipt_sha256']}):
        return None
    receipt = json.loads(source.read_text(encoding='utf-8'))
    if receipt.get('status') != 'SUCCEEDED':
        return None
    inputs = file_refs(payload)
    if not all(_intact(r) for r in inputs):
        return None
    artifacts = json.loads(entry['artifacts'])
    folder = source.parent
    for item in artifacts:
        relative = Path(item['path'])
        if relative.is_absolute() or '..' in relative.parts:
            return None
        if not _intact({'path': str(folder / relative), 'sha256': item['sha256']}):
            return None
    node_dir.mkdir(parents=True, exist_ok=False)
    for item in artifacts:
        target = node_dir / item['path']
        target.parent.mkdir(parents=True, exist_ok=True)
        copy_bound(folder / item['path'], target, item['sha256'], item['bytes'])
    result = relocate(copy.deepcopy(receipt.get('result')), str(folder), str(node_dir))
    result = relocate(result, entry['run_dir'], str(run_dir))
    hit = {
        'schema': RECEIPT,
        'node_id': node['id'],
        'op': node['op'],
        'kind': node.get('kind'),
        'started_at': started_at,
        'trace': dict(context),
        'execution': EXECUTION,
        'cache': {
            'policy': 'produce',
            'key_sha256': key_sha,
            'source_receipt': {'path': str(source), 'sha256': entry['receipt_sha256']},
            'source_trace': copy.deepcopy(receipt.get('trace')),
            'verified_inputs': inputs,
            'artifacts': artifacts,
        },
        'tools': tools.doctor(),
        'result': result,
        'tool_calls': [],
        'status': 'SUCCEEDED',
    }
    if receipt.get('schema') == 'operation-receipt/1':
        hit['operation'] = receipt.get('operation')
        hit['runtime_files'] = receipt.get('runtime_files')
    hit['finished_at'] = _utc_now()
    hit['elapsed_seconds'] = round(time.monotonic() - started, 6)
    write_json(node_dir / 'receipt.json', hit)
    return hit
