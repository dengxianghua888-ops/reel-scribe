"""Engineering review 1.4: a store that fails on its first statement is closed, not left to GC.

Each helper opens a connection and then runs a first statement (schema version
or table setup). A corrupt or locked file fails there; the connection must be
closed before the error propagates.
"""

from contextlib import closing
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import editing_runtime as rt  # noqa: E402
import preference_log  # noqa: E402
import work_ops  # noqa: E402
import write_channel  # noqa: E402


@pytest.fixture
def opened(monkeypatch):
    """Record every connection opened through sqlite3.connect and whether it was closed."""
    records = []
    real = sqlite3.connect

    class Tracked(sqlite3.Connection):
        def close(self):
            records[self._index]['closed'] = True
            super().close()

    def connect(*args, **kwargs):
        connection = real(*args, factory=Tracked, **kwargs)
        connection._index = len(records)
        records.append({'closed': False})
        return connection

    monkeypatch.setattr(sqlite3, 'connect', connect)
    return records


def corrupt(path):
    path.write_bytes(b'this is not an SQLite database' * 64)
    return path


def test_work_store_that_fails_its_first_read_is_closed(tmp_path, opened):
    store = corrupt(tmp_path / 'work.sqlite')
    with pytest.raises(rt.ContractError, match='WORK_STORE_ERROR'):
        work_ops.connect(store)  # raises
    assert opened == [{'closed': True}]


def test_work_store_with_another_schema_is_closed(tmp_path, opened):
    store = tmp_path / 'work.sqlite'
    with closing(sqlite3.connect(store)) as db:
        db.execute('PRAGMA user_version=7')
    opened.clear()
    with pytest.raises(rt.ContractError, match='WORK_STORE_SCHEMA_UNSUPPORTED'):
        work_ops.connect(store)  # raises
    assert opened == [{'closed': True}]


def test_preference_log_that_cannot_set_up_is_closed(tmp_path, opened):
    log = preference_log.PreferenceLog(corrupt(tmp_path / 'preferences.sqlite3'))
    with pytest.raises(sqlite3.DatabaseError):
        log._db()
    assert opened == [{'closed': True}]


def test_write_channel_ledger_that_cannot_set_up_is_closed(tmp_path, opened):
    store = tmp_path / 'work.sqlite'
    store.write_bytes(b'')
    folder = write_channel.channel_dir(store)
    folder.mkdir()
    corrupt(folder / 'ledger.sqlite3')
    with pytest.raises(sqlite3.DatabaseError):
        write_channel._open_ledger(store)
    assert opened == [{'closed': True}]


def test_a_healthy_store_stays_open_for_the_caller(tmp_path, opened):
    log = preference_log.PreferenceLog(tmp_path / 'preferences.sqlite3')
    db = log._db()
    try:
        assert opened == [{'closed': False}]
    finally:
        db.close()
    assert opened == [{'closed': True}]
