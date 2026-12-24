"""SQLite access shared by the local stores: connection, transactions, versions and migrations.

Every store file is one SQLite database whose layout is numbered by ``PRAGMA user_version``. This
module fixes how such a file is opened, locked and brought to a newer layout; what the tables mean
stays with the module that owns the store. It imports no operation module and holds no store's rules.

Lock policy
  ``timeout=0``   authoritative Work stores and render queues: a second writer is told at once
  ``timeout=5``   call ledgers: short waits between processes of one user
  ``timeout=30``  caches, checkpoints and queues shared by worker threads

A migration step runs with its layout number in one ``BEGIN IMMEDIATE`` transaction, so an
interrupted migration leaves the file as it was.
"""

from collections import namedtuple
from contextlib import contextmanager
from pathlib import Path
import sqlite3

WORK_TIMEOUT, LEDGER_TIMEOUT, SHARED_TIMEOUT = 0, 5, 30

# version: the current number; create: SQL of a new file; steps: {number: function(db) to the next one}
Layout = namedtuple('Layout', ('version', 'create', 'steps'))


def connect(path, *, timeout, existing=False, readonly=False, foreign_keys=False):
    """Open one store file with named-column rows; ``existing`` and ``readonly`` never create it."""
    if existing or readonly:
        uri = Path(path).resolve().as_uri() + ('?mode=ro' if readonly else '?mode=rw')
        db = sqlite3.connect(uri, uri=True, timeout=timeout)
    else:
        db = sqlite3.connect(str(path), timeout=timeout)
    db.row_factory = sqlite3.Row
    if foreign_keys:
        db.execute('PRAGMA foreign_keys=ON')
    return db


@contextmanager
def session(path, error, label, **options):
    """One connection: commit at the end, roll back on any exception, report SQLite errors as ``error``."""
    db = None
    try:
        db = connect(path, **options)
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
    except sqlite3.Error as exc:
        raise error(label + ': ' + str(exc)) from exc
    finally:
        if db is not None:
            db.close()


def begin(db, write):
    """Take the write lock now for a change, or a read snapshot."""
    db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')


def version_of(db):
    return db.execute('PRAGMA user_version').fetchone()[0]


def has_table(db, name):
    return db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def run_statements(db, sql):
    """Several statements inside the open transaction (``executescript`` would commit it first)."""
    pending = ''
    for part in sql.split(';')[:-1]:
        pending += part + ';'
        if sqlite3.complete_statement(pending):
            db.execute(pending)
            pending = ''


def set_version(db, number):
    db.execute('PRAGMA user_version=' + str(int(number)))


def bring_to(db, layout):
    """Create the tables of a new file, or run the steps from its number to the current one.

    Returns the number found. The caller has refused numbers it does not know. Nothing is written when
    the file is current, and the number is read again under the write lock before anything is.
    """
    if version_of(db) == layout.version:
        return layout.version
    begin(db, True)
    found = version_of(db)
    if found == 0:
        run_statements(db, layout.create)
    else:
        for number in range(found, layout.version):
            layout.steps[number](db)
    set_version(db, layout.version)
    db.commit()
    return found
