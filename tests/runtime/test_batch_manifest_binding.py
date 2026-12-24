"""Real SQLite, synthetic Work metadata; no provider or media quality claims."""

from contextlib import closing
import json
import sqlite3
import sys
from contextlib import closing, contextmanager
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_generation_intents as fixtures
import batch_ops


@pytest.fixture
def batch(tmp_path):
    contracts = fixtures.GenerationIntentContracts()
    contracts.setUp()
    try:
        work = contracts.work_fixture()
        work['tools'].doctor = lambda: {'synthetic': {'sha256': 'a' * 64}}
        folder = tmp_path / 'batch'
        output = tmp_path / 'prepare'
        output.mkdir()
        result = batch_ops.batch_render(
            {
                'operation': 'work-batch-render',
                'action': 'prepare',
                'batch_dir': str(folder),
                'batch_id': 'approved',
                'jobs': [{'id': 'one', 'store': str(work['store']), 'expected_version': work['state']['version']}],
            },
            output,
            work['tools'],
        )
        yield folder, result['manifest_sha256'], work, tmp_path
    finally:
        contracts.doCleanups()


def request(batch, action):
    folder, digest, _, _ = batch
    result = {'operation': 'work-batch-render', 'action': action, 'batch_dir': str(folder), 'manifest_sha256': digest}
    if action == 'run':
        result.update(job_ids=['one'], retry_failed=False)
    return result


def invoke(batch, action):
    _, _, work, root = batch
    output = root / action
    output.mkdir()
    return batch_ops.batch_render(request(batch, action), output, work['tools'])


def queue_state(folder):
    with closing(sqlite3.connect(folder / 'queue.sqlite')) as db, db:
        return [
            db.execute('SELECT * FROM ' + table + ' ORDER BY 1').fetchall()
            for table in ['metadata', 'jobs', 'attempts']
        ]


@pytest.mark.parametrize('action', ['status', 'run'])
def test_reject_manifest_bytes_different_from_approved_hash(batch, monkeypatch, action):
    folder, _, work, _ = batch
    manifest = folder / 'manifest.json'
    approved = manifest.read_bytes()
    replacement = json.loads(approved)
    replacement['batch_id'] = 'unapproved'
    replacement['jobs'][0]['store'] = '/unapproved/work.sqlite'
    changed = json.dumps(replacement).encode()
    before = queue_state(folder)
    parent = work['head']()
    read_bytes, read_text = Path.read_bytes, Path.read_text

    def swapped_bytes(path):
        if path != manifest:
            return read_bytes(path)
        # Model A -> B -> A between the path checksum and JSON consumption.
        path.write_bytes(changed)
        try:
            return read_bytes(path)
        finally:
            path.write_bytes(approved)

    def swapped_text(path, *args, **kwargs):
        if path != manifest:
            return read_text(path, *args, **kwargs)
        return swapped_bytes(path).decode('utf-8')

    monkeypatch.setattr(Path, 'read_bytes', swapped_bytes)
    monkeypatch.setattr(Path, 'read_text', swapped_text)
    with pytest.raises(ValueError, match='BATCH_MANIFEST_CHANGED'):
        invoke(batch, action)
    assert queue_state(folder) == before
    assert work['head']() == parent
    assert not (folder / 'jobs').exists()


@pytest.mark.parametrize('action', ['status', 'run'])
def test_reject_persistently_changed_manifest_without_queue_writes(batch, action):
    folder, _, _, _ = batch
    before = queue_state(folder)
    manifest = folder / 'manifest.json'
    manifest.write_bytes(manifest.read_bytes() + b' ')
    with pytest.raises(ValueError, match='BATCH_MANIFEST_CHANGED'):
        invoke(batch, action)
    assert queue_state(folder) == before


def test_recheck_manifest_after_worker_lock_before_queue_mutation(batch, monkeypatch):
    folder, _, _, _ = batch
    before = queue_state(folder)
    exclusive = batch_ops.exclusive

    @contextmanager
    def changed_at_lock(path):
        with exclusive(path):
            manifest = folder / 'manifest.json'
            manifest.write_bytes(manifest.read_bytes() + b' ')
            yield

    monkeypatch.setattr(batch_ops, 'exclusive', changed_at_lock)

    def unexpected_render(*args, **kwargs):
        raise AssertionError('Render started after the manifest changed')

    monkeypatch.setattr(fixtures.editing_runtime, 'run', unexpected_render)
    with pytest.raises(ValueError, match='BATCH_MANIFEST_CHANGED'):
        invoke(batch, 'run')
    assert queue_state(folder) == before
    assert not (folder / 'jobs').exists()


def test_unchanged_manifest_status_retains_contract(batch):
    folder, digest, _, _ = batch
    before = queue_state(folder)
    result = invoke(batch, 'status')
    assert result['batch_id'] == 'approved'
    assert result['jobs'][0]['status'] == 'PENDING'
    assert result['artifact_integrity'] == 'NOT_RECHECKED_STATUS_ONLY'
    assert fixtures.digest(folder / 'manifest.json') == digest
    assert queue_state(folder) == before


def test_a_job_ending_early_leaves_the_next_job_to_run(tmp_path, monkeypatch):
    """One job's store disappears and another's head moves: both are recorded, neither renders."""
    contracts = fixtures.GenerationIntentContracts()
    contracts.setUp()
    try:
        work = contracts.work_fixture()
        work['tools'].doctor = lambda: {'synthetic': {'sha256': 'a' * 64}}
        second = work['store'].with_name('second-work.sqlite3')
        second.write_bytes(work['store'].read_bytes())
        folder = tmp_path / 'batch'
        (tmp_path / 'prepare').mkdir()
        version = work['state']['version']
        prepared = batch_ops.batch_render(
            {
                'operation': 'work-batch-render',
                'action': 'prepare',
                'batch_dir': str(folder),
                'batch_id': 'two-jobs',
                'jobs': [
                    {'id': 'one', 'store': str(work['store']), 'expected_version': version},
                    {'id': 'two', 'store': str(second), 'expected_version': version},
                ],
            },
            tmp_path / 'prepare',
            work['tools'],
        )
        work['store'].unlink()
        second.unlink()
        document = dict(work['document'], notes={'manual-note': 'A different head.'})
        (tmp_path / 'reinit').mkdir()
        fixtures.work_ops.work_version(
            {
                'operation': 'work-version',
                'action': 'init',
                'store': str(second),
                'work_id': 'current-work',
                'document': document,
                'author': 'agent',
                'message': 'Head moved after the batch was approved',
            },
            tmp_path / 'reinit',
            work['tools'],
        )

        def unexpected_render(*args, **kwargs):
            raise AssertionError('No job should render')

        monkeypatch.setattr(fixtures.editing_runtime, 'run', unexpected_render)
        (tmp_path / 'run').mkdir()
        result = batch_ops.batch_render(
            {
                'operation': 'work-batch-render',
                'action': 'run',
                'batch_dir': str(folder),
                'manifest_sha256': prepared['manifest_sha256'],
                'job_ids': ['one', 'two'],
                'retry_failed': False,
            },
            tmp_path / 'run',
            work['tools'],
        )
        assert [(e['job_id'], e['action']) for e in result['events']] == [
            ('one', 'WORK_UNAVAILABLE'),
            ('two', 'VERSION_CONFLICT'),
        ]
        assert [(j['id'], j['status']) for j in result['jobs']] == [('one', 'FAILED'), ('two', 'FAILED')]
        assert not (folder / 'jobs').exists()
    finally:
        contracts.doCleanups()
