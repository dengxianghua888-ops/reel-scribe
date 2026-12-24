"""Store layouts: opening, migration and one-step creation, on real SQLite files.

The v1 Work stores and the retired DeepSeek ledger are written here with the statements the earlier
code used, so the tests do not depend on that code still existing.
"""

from contextlib import closing
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import deepseek_dispatch  # noqa: E402
import deepseek_text  # noqa: E402
import delivery_ops  # noqa: E402
import dependency_discovery  # noqa: E402
import generation_tasks  # noqa: E402
import model_text_dispatch  # noqa: E402
import model_text_generic  # noqa: E402
import store_core  # noqa: E402
import work_ops  # noqa: E402
from contract_core import ContractError, fingerprint  # noqa: E402

V1_REVISIONS = (
    'CREATE TABLE revisions(sequence INTEGER PRIMARY KEY,parent INTEGER NOT NULL,version TEXT NOT NULL,'
    'digest TEXT NOT NULL,document TEXT NOT NULL,action TEXT NOT NULL,message TEXT NOT NULL,'
    'author TEXT NOT NULL,extra TEXT NOT NULL,reserved TEXT)'
)
V1_DELIVERY = '''CREATE TABLE IF NOT EXISTS delivery_events (
        event_id INTEGER PRIMARY KEY AUTOINCREMENT,
        action TEXT NOT NULL CHECK(action IN ('select','restore','clear')),
        work_id TEXT NOT NULL,
        work_version TEXT NOT NULL,
        document_sha256 TEXT NOT NULL,
        prior_event_id INTEGER,
        target_event_id INTEGER,
        receipt_ref TEXT,
        binding_ref TEXT,
        media_ref TEXT,
        decision TEXT NOT NULL,
        created_at TEXT NOT NULL
    )'''
DOCUMENT = {'schema': 'work-document/1', 'note': '合成文档，只测试存储'}
DECISION = {'actor': 'agent', 'reason': 'synthetic', 'review_refs': []}


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def v1_store(path, delivery=None):
    """A two-revision Work store as earlier versions wrote it; ``delivery`` is None or a list of actions."""
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('PRAGMA user_version=1')
        db.execute('CREATE TABLE metadata(key TEXT PRIMARY KEY,value TEXT NOT NULL)')
        db.execute(V1_REVISIONS)
        db.executemany('INSERT INTO metadata VALUES(?,?)', [('work_id', 'old-work'), ('head', '2')])
        for sequence in (1, 2):
            document = dict(DOCUMENT, revision=sequence)
            digest = fingerprint(document)
            version = work_ops.token('old-work', sequence, digest)
            db.execute(
                'INSERT INTO revisions VALUES(?,?,?,?,?,?,?,?,?,NULL)',
                (sequence, sequence - 1, version, digest, json.dumps(document), 'init', 'm', 'agent', '{}'),
            )
        if delivery is not None:
            db.execute(V1_DELIVERY)
            for action in delivery:
                db.execute(
                    'INSERT INTO delivery_events (action,work_id,work_version,document_sha256,decision,created_at) '
                    'VALUES(?,?,?,?,?,?)',
                    (action, 'old-work', version, digest, json.dumps(DECISION), '2026-01-01T00:00:00+00:00'),
                )
    return version


def work(store, action, **fields):
    folder = Path(store).parent / ('run-' + action + str(len(list(Path(store).parent.iterdir()))))
    folder.mkdir()
    return work_ops.work_version(
        {'operation': 'work-version', 'action': action, 'store': str(store), **fields}, folder, {}
    )


def rows(path, table):
    with closing(sqlite3.connect(path)) as db:
        return db.execute('SELECT * FROM ' + table).fetchall()


def layout_of(path):
    with closing(sqlite3.connect(path)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        return db.execute('PRAGMA user_version').fetchone()[0], tables - {'sqlite_sequence'}


# --- store_core itself -----------------------------------------------------


def test_a_failed_migration_step_leaves_the_file_as_it_was(tmp_path):
    path = tmp_path / 'store.sqlite'

    def broken(db):
        db.execute('ALTER TABLE t ADD COLUMN extra TEXT')
        raise RuntimeError('interrupted')

    with store_core.session(path, ValueError, 'E', timeout=1) as db:
        store_core.bring_to(db, store_core.Layout(1, 'CREATE TABLE t(a TEXT); CREATE TABLE u(b TEXT);', {}))
    before = path.read_bytes()
    with pytest.raises(RuntimeError):
        with store_core.session(path, ValueError, 'E', timeout=1) as db:
            store_core.bring_to(db, store_core.Layout(2, '', {1: broken}))
    assert path.read_bytes() == before
    assert layout_of(path) == (1, {'t', 'u'})


def test_an_interrupted_creation_leaves_no_tables(tmp_path):
    path = tmp_path / 'store.sqlite'
    with pytest.raises(ValueError, match='E: '):
        with store_core.session(path, ValueError, 'E', timeout=1) as db:
            store_core.bring_to(db, store_core.Layout(1, 'CREATE TABLE t(a TEXT); CREATE TABLE t(a TEXT);', {}))
    assert layout_of(path) == (0, set())


def test_opening_a_current_store_takes_no_write_lock(tmp_path):
    path = tmp_path / 'store.sqlite'
    layout = store_core.Layout(1, 'CREATE TABLE t(a TEXT);', {})
    with store_core.session(path, ValueError, 'E', timeout=0) as db:
        assert store_core.bring_to(db, layout) == 0
    with closing(sqlite3.connect(path, isolation_level=None)) as other:
        other.execute('BEGIN IMMEDIATE')
        with store_core.session(path, ValueError, 'E', timeout=0) as db:
            assert store_core.bring_to(db, layout) == 1


def test_statements_with_inner_semicolons_stay_whole(tmp_path):
    with store_core.session(tmp_path / 's.sqlite', ValueError, 'E', timeout=1) as db:
        store_core.run_statements(
            db,
            """CREATE TABLE t(a TEXT DEFAULT ';'); CREATE TABLE n(c INTEGER);
               CREATE TRIGGER g AFTER INSERT ON t BEGIN INSERT INTO n VALUES(1); INSERT INTO n VALUES(2); END;""",
        )
        db.execute('INSERT INTO t DEFAULT VALUES')
        assert [row['c'] for row in db.execute('SELECT c FROM n')] == [1, 2]


def test_readonly_neither_creates_nor_changes(tmp_path):
    with pytest.raises(ValueError, match='E: unable to open'):
        with store_core.session(tmp_path / 'missing.sqlite', ValueError, 'E', timeout=0, readonly=True):
            pass
    assert list(tmp_path.iterdir()) == []


# --- Work v1 -> v2 ---------------------------------------------------------


@pytest.mark.parametrize('delivery', (None, [], ['select', 'clear']))
def test_an_older_work_store_is_read_without_being_changed(tmp_path, delivery):
    store = tmp_path / 'work.sqlite'
    version = v1_store(store, delivery)
    before = sha(store)
    state = work(store, 'read')
    assert (state['version'], state['sequence'], state['store_layout']) == (version, 2, 1)
    result = delivery_ops.execute({'operation': 'work-delivery', 'action': 'read', 'store': str(store)})
    assert result['mode'] == 'RENDER_FALLBACK' and result['event_id'] == (2 if delivery else None)
    request = {'store': str(store), 'expected_version': version}
    assert dependency_discovery._stored_work_document(request)[0] == state['document']
    assert sha(store) == before


def test_changing_an_older_work_store_needs_the_explicit_migration(tmp_path):
    store = tmp_path / 'work.sqlite'
    version = v1_store(store, ['clear'])
    before = sha(store)
    shared = {'expected_version': version, 'message': 'm', 'author': 'agent'}
    attempts = (
        lambda: work(store, 'restore', target_sequence=1, **shared),
        lambda: work(store, 'set-protection', protection=None, change_basis='b', **shared),
        lambda: work(store, 'relink-style-resources', relocations=[], **shared),
        lambda: delivery_ops.execute(
            {
                'operation': 'work-delivery',
                'action': 'clear',
                'store': str(store),
                'expected_version': version,
                'expected_event_id': 1,
                'decision': DECISION,
            }
        ),
    )
    for attempt in attempts:
        with pytest.raises(ContractError, match='WORK_STORE_MIGRATION_REQUIRED: layout 1, current 2') as caught:
            attempt()
        assert 'migrate' in caught.value.hint and caught.value.retryable is False
    assert sha(store) == before


@pytest.mark.parametrize('delivery', (None, [], ['select', 'clear']))
def test_migration_keeps_every_revision_and_event(tmp_path, delivery):
    store = tmp_path / 'work.sqlite'
    version = v1_store(store, delivery)
    revisions = rows(store, 'revisions')
    events = rows(store, 'delivery_events') if delivery is not None else []
    state = work(store, 'migrate', expected_version=version)
    assert (state['version'], state['from_layout'], state['to_layout']) == (version, 1, 2)
    assert (state['revisions_unchanged'], state['delivery_events']) == (2, len(events))
    assert rows(store, 'revisions') == revisions and rows(store, 'delivery_events') == events
    assert layout_of(store) == (2, {'metadata', 'revisions', 'delivery_events'})
    # The store is writable now, and the head did not move.
    event = delivery_ops.execute(
        {
            'operation': 'work-delivery',
            'action': 'clear',
            'store': str(store),
            'expected_version': version,
            'expected_event_id': len(events) or None,
            'decision': DECISION,
        }
    )
    assert event['event_id'] == len(events) + 1
    with pytest.raises(ContractError, match='WORK_STORE_ALREADY_CURRENT'):
        work(store, 'migrate', expected_version=version)


def test_a_migration_with_a_stale_version_or_unknown_table_changes_nothing(tmp_path):
    store = tmp_path / 'work.sqlite'
    version = v1_store(store)
    before = sha(store)
    with pytest.raises(ContractError, match='WORK_VERSION_CONFLICT'):
        work(store, 'migrate', expected_version='0' * 64)
    assert sha(store) == before
    with closing(sqlite3.connect(store)) as db, db:
        db.execute('CREATE TABLE delivery_events(event_id INTEGER PRIMARY KEY, other TEXT)')
    before = sha(store)
    with pytest.raises(ContractError, match='WORK_STORE_MIGRATION_UNSAFE'):
        work(store, 'migrate', expected_version=version)
    assert sha(store) == before and layout_of(store)[0] == 1


def test_a_work_store_of_a_later_layout_is_refused(tmp_path):
    store = tmp_path / 'work.sqlite'
    v1_store(store)
    with closing(sqlite3.connect(store)) as db, db:
        db.execute('PRAGMA user_version=3')
    with pytest.raises(ContractError, match='WORK_STORE_SCHEMA_UNSUPPORTED'):
        work(store, 'read')


# --- one-step creation -----------------------------------------------------


def create(store, extra=None):
    request = {'work_id': 'new-work', 'document': DOCUMENT, 'message': 'm', 'author': 'agent'}
    return work_ops._create_store(store, request, extra or {})


def test_a_new_work_store_has_the_current_layout_and_private_permissions(tmp_path):
    store = tmp_path / 'work.sqlite'
    state = create(store)
    assert layout_of(store) == (2, {'metadata', 'revisions', 'delivery_events'})
    assert store.stat().st_mode & 0o777 == 0o600 and store.stat().st_nlink == 1
    assert [p.name for p in tmp_path.iterdir()] == ['work.sqlite']
    assert work(store, 'read')['version'] == state['version']


def test_an_interrupted_creation_leaves_no_store(tmp_path, monkeypatch):
    def interrupted(*args):
        raise KeyboardInterrupt

    monkeypatch.setattr(work_ops, 'append', interrupted)
    with pytest.raises(KeyboardInterrupt):
        create(tmp_path / 'work.sqlite')
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize('links', (True, False))
def test_creation_never_replaces_a_file_that_appears_meanwhile(tmp_path, monkeypatch, links):
    store = tmp_path / 'work.sqlite'
    append = work_ops.append

    def and_someone_else(*args):
        state = append(*args)
        store.write_text('another process')
        return state

    monkeypatch.setattr(work_ops, 'append', and_someone_else)
    if not links:
        monkeypatch.setattr(os, 'link', _no_links)
    with pytest.raises(FileExistsError):
        create(store)
    assert store.read_text() == 'another process' and len(list(tmp_path.iterdir())) == 1


def _no_links(source, target):
    raise PermissionError(1, 'hard links unsupported')


def test_creation_works_without_hard_links(tmp_path, monkeypatch):
    monkeypatch.setattr(os, 'link', _no_links)
    create(tmp_path / 'work.sqlite')
    assert layout_of(tmp_path / 'work.sqlite')[0] == 2 and len(list(tmp_path.iterdir())) == 1


# --- generation ledger -----------------------------------------------------


@pytest.mark.parametrize('version', (1, 2, 3))
def test_older_generation_ledgers_reach_the_current_columns(tmp_path, version):
    fresh, old = tmp_path / 'fresh.sqlite', tmp_path / 'old.sqlite'
    generation_tasks.GenerationStore(fresh)
    added = ('provider_response_path', 'provider_response_sha256', 'provider_output_id')
    added += ('provider_output_checksum_sha256', 'result_receipt_path', 'result_receipt_sha256', 'result_hash_source')
    added += ('hard_cost_cap',) if version == 1 else ()
    generation_tasks.GenerationStore(old)
    with closing(sqlite3.connect(old)) as db, db:
        db.execute('DROP TABLE output_attempts')
        for column in added:
            db.execute('ALTER TABLE tasks DROP COLUMN ' + column)
        db.execute('PRAGMA user_version=' + str(version))
    generation_tasks.GenerationStore(old)
    assert layout_of(old) == layout_of(fresh)

    def columns(path):
        with closing(sqlite3.connect(path)) as db:
            return {row[1] for row in db.execute('PRAGMA table_info(tasks)')}

    assert columns(old) == columns(fresh)


# --- text ledgers: one set of invariants for both entries ------------------

BODY = {'messages': [{'role': 'user', 'content': 'synthetic'}], 'max_tokens': 8}


class Client:
    """Counts sends and answers, fails or hangs up as told; no network."""

    base_url = 'https://api.deepseek.com'
    provider_id = 'deepseek'

    def __init__(self, failure=None):
        self.profile, self.failure, self.sent = model_text_generic.deepseek_profile(), failure, []

    def send(self, body):
        self.sent.append(body)
        if self.failure:
            raise self.failure
        return {'message': {'content': 'ok'}}


@pytest.fixture(params=['model-text', 'model-text-deepseek'])
def ledger(request, tmp_path, monkeypatch):
    """(operation, send request fields, client) with the HTTP client replaced on both entries."""
    module = model_text_dispatch if request.param == 'model-text' else deepseek_dispatch
    body = BODY if request.param == 'model-text' else dict(BODY, model='deepseek-flash')
    path = tmp_path / 'body.json'
    path.write_text(json.dumps(body))
    client = Client()
    name = 'OpenAICompatibleTextClient' if request.param == 'model-text' else 'DeepSeekTextClient'
    monkeypatch.setattr(module, name, lambda *args, **kwargs: client)
    monkeypatch.setenv('HTTPS_PROXY', 'http://127.0.0.1:9')

    def run(action, **fields):
        base = {'operation': request.param, 'action': action, 'store': str(tmp_path / 'ledger.sqlite')}
        return module.execute({**base, **fields})

    def prepare(intent, reservation):
        fields = {'intent_key': intent, 'body_path': str(path), 'body_sha256': sha(path)}
        if request.param == 'model-text':
            profile = model_text_generic.deepseek_profile()
            fields.update(profile_id=profile.profile_id, profile_sha256=profile.profile_sha256)
        return run('prepare', budget_key='b', reservation_micros=reservation, **fields)

    run('budget-create', budget_key='b', currency='USD', limit_micros=10)
    return run, prepare, client, tmp_path / 'ledger.sqlite'


def budget(path):
    with closing(sqlite3.connect(path)) as db:
        return db.execute('SELECT reserved_micros, spent_micros FROM budgets').fetchone()


def test_both_entries_write_the_same_layout(ledger):
    run, prepare, client, path = ledger
    prepare('one', 4)
    assert layout_of(path) == (1, {'budgets', 'calls', 'billing_events'})


def test_the_budget_is_held_before_the_one_attempt(ledger):
    run, prepare, client, path = ledger
    call = prepare('one', 6)
    assert budget(path) == (0, 0) and client.sent == []
    seen = []
    client.send = lambda body: seen.append((budget(path), run('read', call_id=call['call_id'])['state'])) or {'ok': 1}
    assert run('send-once', call_id=call['call_id'])['state'] == 'COMPLETE'
    assert seen == [((6, 0), 'UNKNOWN_SUBMISSION')]
    second = prepare('two', 6)
    with pytest.raises(ValueError, match='BUDGET_EXHAUSTED'):
        run('send-once', call_id=second['call_id'])
    assert run('read', call_id=second['call_id'])['attempt_count'] == 0 and len(seen) == 1


def test_an_unknown_call_is_never_sent_again(ledger):
    run, prepare, client, path = ledger
    client.failure = model_text_generic.OutcomeUnknown('OUTCOME_UNKNOWN_TimeoutError')
    call = prepare('one', 6)
    for _ in range(3):
        state = run('send-once', call_id=call['call_id'])
        assert (state['state'], state['attempt_count'], state['error_type']) == (
            'UNKNOWN_SUBMISSION',
            1,
            'OutcomeUnknown',
        )
    assert len(client.sent) == 1 and budget(path) == (6, 0)
    assert prepare('one', 6)['state'] == 'UNKNOWN_SUBMISSION'
    with pytest.raises(ValueError, match='RESULT_NOT_AVAILABLE'):
        run('result', call_id=call['call_id'])


def test_a_call_of_the_older_entry_is_known_to_the_general_one(tmp_path):
    store = deepseek_text.DeepSeekCallStore(tmp_path / 'ledger.sqlite')
    store.create_budget('b', 'USD', 10)
    call = store.prepare('one', dict(BODY, model='deepseek-reasoner'), 'b', 1)
    general = model_text_generic.TextCallStore(store.path).read(call['call_id'])
    assert general['profile_id'] == 'deepseek:deepseek-reasoner'
    profile = model_text_generic.ProfileRegistry().get(general['profile_id'], general['profile_sha256'])
    assert (profile.endpoint, profile.model) == (deepseek_text.API_BASE, 'deepseek-reasoner')


def test_the_older_entry_still_checks_its_body(tmp_path):
    store = deepseek_text.DeepSeekCallStore(tmp_path / 'ledger.sqlite')
    store.create_budget('b', 'USD', 10)
    for body, code in (
        ([], 'REQUEST_FIELDS_UNSUPPORTED'),
        (BODY, 'MODEL_REQUIRED'),
        (dict(BODY, model='m', max_tokens=393217), 'MAX_TOKENS_REQUIRED'),
        (dict(BODY, model='m', stream=True), 'MODEL_BODY_FIELDS_INVALID'),
        (dict(BODY, model='m', thinking='yes'), 'THINKING_INVALID'),
    ):
        with pytest.raises(deepseek_text.DeepSeekError, match=code):
            store.prepare('one', body, 'b', 1)


# --- the retired DeepSeek layout -------------------------------------------

RETIRED = """
    CREATE TABLE budget(
        budget_key TEXT PRIMARY KEY, currency TEXT NOT NULL,
        limit_micros INTEGER NOT NULL, reserved_micros INTEGER NOT NULL DEFAULT 0,
        spent_micros INTEGER NOT NULL DEFAULT 0);
    CREATE TABLE calls(
        call_id TEXT PRIMARY KEY, intent_key TEXT NOT NULL UNIQUE,
        provider_id TEXT NOT NULL, endpoint TEXT NOT NULL, model TEXT NOT NULL,
        body_json TEXT NOT NULL, body_sha256 TEXT NOT NULL,
        budget_key TEXT NOT NULL, reservation_micros INTEGER NOT NULL,
        state TEXT NOT NULL, attempt_count INTEGER NOT NULL DEFAULT 0,
        result_json TEXT, error_type TEXT,
        FOREIGN KEY(budget_key) REFERENCES budget(budget_key));
    CREATE TABLE billing_events(
        event_key TEXT PRIMARY KEY, call_id TEXT NOT NULL,
        evidence_path TEXT NOT NULL, evidence_sha256 TEXT NOT NULL,
        currency TEXT NOT NULL, actual_cost_micros INTEGER NOT NULL,
        recorded_at TEXT NOT NULL,
        FOREIGN KEY(call_id) REFERENCES calls(call_id));
"""
STATES = {
    'prepared': ('PREPARED', 0, None, None),
    'unknown': ('UNKNOWN_SUBMISSION', 1, None, 'OutcomeUnknown'),
    'complete': ('COMPLETE', 1, '{"message":{"content":"old answer"}}', None),
    'settled': ('COMPLETE', 1, '{"message":{"content":"billed"}}', None),
}


@pytest.fixture
def retired(tmp_path, monkeypatch):
    """A layout-2 ledger with one call in every state; building an HTTP client is an error."""
    path = tmp_path / 'old.sqlite'
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript(RETIRED)
        db.execute("INSERT INTO budget VALUES('b','USD',100,20,3)")
        for name, (state, attempts, result, error) in STATES.items():
            db.execute(
                'INSERT INTO calls VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (name, name, 'deepseek', deepseek_text.API_BASE, 'm', '{}', 'f' * 64, 'b', 10)
                + (state, attempts, result, error),
            )
        db.execute("INSERT INTO billing_events VALUES('e','settled','/bill','0','USD',3,'2026-01-01')")
        db.execute('PRAGMA user_version=2')

    def no_client(*args, **kwargs):
        raise AssertionError('a retired ledger must not reach an HTTP client')

    monkeypatch.setattr(deepseek_dispatch, 'DeepSeekTextClient', no_client)

    def run(action, **fields):
        return deepseek_dispatch.execute(
            {'operation': 'model-text-deepseek', 'action': action, 'store': str(path), **fields}
        )

    return run, path


@pytest.mark.parametrize('name', STATES)
def test_every_state_of_a_retired_ledger_can_be_read(retired, name):
    run, path = retired
    before = sha(path)
    state = run('read', call_id=name)
    assert (state['state'], state['attempt_count']) == STATES[name][:2]
    assert state['ledger'] == 'READ_ONLY_RETIRED_LAYOUT'
    if STATES[name][2]:
        assert run('result', call_id=name) == json.loads(STATES[name][2])
    else:
        with pytest.raises(deepseek_text.DeepSeekError, match='RESULT_NOT_AVAILABLE'):
            run('result', call_id=name)
    if name == 'prepared':
        with pytest.raises(deepseek_text.DeepSeekError, match='TEXT_LEDGER_READ_ONLY'):
            run('send-once', call_id=name)
    else:
        assert run('send-once', call_id=name) == state
    assert sha(path) == before


def test_a_retired_ledger_accepts_no_new_entries(retired, tmp_path):
    run, path = retired
    before = sha(path)
    body = tmp_path / 'body.json'
    body.write_text(json.dumps(dict(BODY, model='m')))
    for action, fields in (
        ('budget-create', {'budget_key': 'n', 'currency': 'USD', 'limit_micros': 1}),
        (
            'prepare',
            {
                'intent_key': 'i',
                'body_path': str(body),
                'body_sha256': sha(body),
                'budget_key': 'b',
                'reservation_micros': 1,
            },
        ),
        ('settle-cost', {'call_id': 'unknown', 'event_key': 'n', 'evidence_path': str(body), 'evidence_sha256': '0'}),
    ):
        with pytest.raises(deepseek_text.DeepSeekError, match='TEXT_LEDGER_READ_ONLY'):
            run(action, **fields)
    with pytest.raises(deepseek_text.DeepSeekError, match='CALL_NOT_FOUND'):
        run('read', call_id='missing')
    with pytest.raises(model_text_generic.ModelTextError, match='MODEL_TEXT_SCHEMA_UNSUPPORTED'):
        model_text_generic.TextCallStore(path)
    assert sha(path) == before
