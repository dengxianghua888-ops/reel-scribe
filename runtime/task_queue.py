"""Global task queue for plan runs (roadmap batch 6, M5.7; gap G9).

Several plans share one machine through one ``scheduler.ResourceBroker``: every node asks the
broker for a slot of its resource class, fast-path tasks first, then interactive, then batch, first
come first served within a class. A slot is held for one node, so a long task yields between
nodes and a fast task waits at most for the nodes already running.

The queue is a SQLite file next to its lock, like the batch queue's store (``batch_ops``): one runner
at a time (``flock`` on ``queue.lock``), every state change committed. A task left RUNNING by a
runner that died is resumed from its run folder's checkpoint the next time the queue runs.
"""

from contextlib import closing, contextmanager
import concurrent.futures as futures
import fcntl
import json
import os
from pathlib import Path
import sqlite3
import threading
import time

from contract_core import ContractError, fingerprint
import store_core

SCHEMA = 'task-queue/1'
STATES = ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED')


def _now():
    from editing_runtime import _utc_now

    return _utc_now()


class TaskQueue:
    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        self.path = self.folder / 'queue.sqlite'
        self._lock = threading.Lock()
        with self._db() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY, ordinal INTEGER NOT NULL, priority TEXT NOT NULL, state TEXT NOT NULL,
                    plan TEXT NOT NULL, plan_sha256 TEXT NOT NULL, directory TEXT NOT NULL, sessions INTEGER NOT NULL,
                    submitted_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, wall_seconds REAL,
                    status TEXT, error TEXT);
                """
            )
            db.execute('INSERT OR IGNORE INTO meta VALUES (?, ?)', ('schema', SCHEMA))

    @contextmanager
    def _db(self):
        with self._lock, closing(store_core.connect(self.path, timeout=store_core.SHARED_TIMEOUT)) as db:
            with db:
                yield db

    def submit(self, task_id, plan, directory, priority='interactive'):
        from scheduler import PRIORITIES

        if priority not in PRIORITIES:
            raise ContractError('PRIORITY_UNKNOWN: ' + str(priority))
        with self._db() as db:
            ordinal = db.execute('SELECT COALESCE(MAX(ordinal), 0) + 1 FROM tasks').fetchone()[0]
            try:
                db.execute(
                    'INSERT INTO tasks (id, ordinal, priority, state, plan, plan_sha256, directory, sessions, '
                    'submitted_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)',
                    (
                        task_id,
                        ordinal,
                        priority,
                        'QUEUED',
                        json.dumps(plan, ensure_ascii=False),
                        fingerprint(plan),
                        str(Path(directory).resolve()),
                        _now(),
                    ),
                )
            except sqlite3.IntegrityError as exc:
                raise ContractError('TASK_ID_DUPLICATE: ' + task_id) from exc

    def tasks(self):
        with self._db() as db:
            rows = db.execute('SELECT * FROM tasks ORDER BY ordinal').fetchall()
        return [{k: row[k] for k in row.keys() if k != 'plan'} for row in rows]

    def _set(self, task_id, **fields):
        names = ', '.join(f'{k} = ?' for k in fields)
        with self._db() as db:
            db.execute(f'UPDATE tasks SET {names} WHERE id = ?', (*fields.values(), task_id))

    @contextmanager
    def _exclusive(self):
        fd = os.open(self.folder / 'queue.lock', os.O_CREAT | os.O_RDWR, 0o600)
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise ContractError('QUEUE_BUSY') from exc
            yield
        finally:
            os.close(fd)

    def run(self, tools, judge_for, *, workers=4, broker=None, memo=None):
        """Run every QUEUED task and resume every RUNNING one; returns the task rows.

        ``judge_for(task_id)`` returns the judge for that task's judgment nodes. Tasks start in priority
        order, then submission order; once started they share ``broker`` node by node.
        """
        import scheduler

        broker = broker or scheduler.ResourceBroker()
        rank = scheduler.PRIORITIES
        with self._exclusive():
            with self._db() as db:
                rows = db.execute("SELECT * FROM tasks WHERE state IN ('QUEUED', 'RUNNING')").fetchall()
            rows = sorted(rows, key=lambda r: (rank[r['priority']], r['ordinal']))

            def one(row):
                plan = json.loads(row['plan'])
                directory = Path(row['directory'])
                # a task that was RUNNING may have died before its first checkpoint: its folder is resumed too
                started_before = row['state'] == 'RUNNING' and directory.is_dir()
                saved = (directory / 'run-state.sqlite').is_file() and (directory / 'plan.json').is_file()
                resume = started_before or saved
                started = time.monotonic()
                self._set(row['id'], state='RUNNING', started_at=_now(), sessions=row['sessions'] + 1)
                try:
                    result = scheduler.execute(
                        plan,
                        directory,
                        tools,
                        judge=judge_for(row['id']),
                        memo=memo,
                        broker=broker,
                        priority=row['priority'],
                        resume=resume,
                        task=row['id'],
                    )
                except Exception as exc:  # noqa: BLE001 - the task fails; the queue goes on
                    self._set(
                        row['id'],
                        state='FAILED',
                        finished_at=_now(),
                        wall_seconds=round(time.monotonic() - started, 6),
                        status='ERROR',
                        error=type(exc).__name__ + ': ' + str(exc),
                    )
                    return
                self._set(
                    row['id'],
                    state='SUCCEEDED' if result['status'] == 'SUCCEEDED' else 'FAILED',
                    finished_at=_now(),
                    wall_seconds=round(time.monotonic() - started, 6),
                    status=result['status'],
                    error=None if result['status'] == 'SUCCEEDED' else str(result.get('failed_node')),
                )

            with futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
                list(pool.map(one, rows))
        return self.tasks()
