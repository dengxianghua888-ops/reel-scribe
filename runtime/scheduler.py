"""Parallel scheduler for checked ``plan-graph/1`` plans (roadmap batch 6, M5.2 and M5.7).

It runs the serial executor's node runner (``plan_executor._run_node``), so receipts, trace events
and the ``plan-run/1`` record keep their shape, and adds:

- dependency-driven parallelism: a node starts once every node it depends on has finished;
- resource classes granted by a broker: ``media`` (FFmpeg work and gates), ``light`` (reads, edits,
  small runtime steps), ``model`` (judgments) and ``write:<store>`` (one writer per Work store). One
  broker can serve several plans (``task_queue``): fast path first, then interactive, then batch,
  first come first served within a class; a slot is held for one node, so a long plan yields
  between nodes;
- a durable checkpoint (``run-state.sqlite``) after every node, and resume: finished nodes and their
  answers are restored and never asked again; an interrupted node runs again in
  ``nodes/<id>~<attempt>``; an interrupted commit is decided by reading the store back (still at the
  base version: commit; at a version made from this candidate by one commit on the base: record it
  without writing again; anything else: conflict);
- reuse: render adoption (``render_reuse``) from renders executed in this run or remembered by the
  memo index, and exact-key reuse of produce nodes (``memo_cache``). Gates, observations and writes
  always run.
"""

from contextlib import contextmanager
import concurrent.futures as futures
import contextvars
import copy
import itertools
import json
import os
from pathlib import Path
import threading
import time

import editing_runtime as rt
import memo_cache
import plan_check
import plan_executor as pe
import render_reuse
import store_core

STATE_SCHEMA = 'run-state/1'
RECOVERED = 'recovered-commit-receipt/1'
PRIORITIES = {'fast': 0, 'interactive': 1, 'batch': 2}
LIGHT_OPS = frozenset(
    {'work-version', 'timeline-revise', 'timeline-patch', 'media-inspect', 'edit-propose', 'source-snapshot'}
)


class Interrupted(Exception):
    """Raised by a test hook to stop a run the way a crash would: the node stays RUNNING."""


def default_slots():
    cores = os.cpu_count() or 2
    return {'media': max(2, cores // 2), 'light': 8, 'model': 2}


class ResourceBroker:
    """Slots per resource class, granted by priority class, then arrival order."""

    def __init__(self, slots=None):
        self.slots = {**default_slots(), **(slots or {})}
        self.used = {}
        self.waiting = []
        self._seq = itertools.count()
        self._cv = threading.Condition()
        self.grants = []  # (resource, priority, task, waited seconds), for telemetry and tests

    def capacity(self, resource):
        if resource in self.slots:
            return self.slots[resource]
        return 1 if resource.startswith('write:') else self.slots['light']

    def acquire(self, resource, priority='interactive', task=None):
        ticket = (PRIORITIES[priority], next(self._seq), resource)
        started = time.monotonic()
        with self._cv:
            self.waiting.append(ticket)
            while True:
                first = min((t for t in self.waiting if t[2] == resource), default=None)
                if first == ticket and self.used.get(resource, 0) < self.capacity(resource):
                    break
                self._cv.wait()
            self.waiting.remove(ticket)
            self.used[resource] = self.used.get(resource, 0) + 1
            waited = round(time.monotonic() - started, 6)
            self.grants.append((resource, priority, task, waited))
        return waited

    def release(self, resource):
        with self._cv:
            self.used[resource] -= 1
            self._cv.notify_all()


def resource_of(node):
    if node['kind'] == 'judgment':
        return 'model'
    if node.get('effects') in ('work', 'paid'):
        store = (node.get('params') or {}).get('store')
        return 'write:' + (str(Path(store).resolve()) if store else node['op'])
    if node['op'] in LIGHT_OPS:
        return 'light'
    return 'media'


class Checkpoint:
    """Node states of one run, committed after every change (``synchronous=FULL``)."""

    def __init__(self, path):
        self.path = Path(path)
        self._lock = threading.Lock()
        with self._db() as db:
            db.executescript(
                """
                CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS nodes (
                    id TEXT PRIMARY KEY, status TEXT NOT NULL, attempt INTEGER NOT NULL,
                    folder TEXT NOT NULL, record TEXT, outputs TEXT, judgment TEXT, updated_at TEXT NOT NULL);
                """
            )
            db.execute('INSERT OR IGNORE INTO meta VALUES (?, ?)', ('schema', STATE_SCHEMA))

    @contextmanager
    def _db(self):
        with self._lock:
            db = store_core.connect(self.path, timeout=store_core.SHARED_TIMEOUT)
            try:
                db.execute('PRAGMA synchronous=FULL')
                yield db
                db.commit()
            except BaseException:
                db.rollback()
                raise
            finally:
                db.close()

    def set_meta(self, key, value):
        with self._db() as db:
            db.execute('INSERT OR REPLACE INTO meta VALUES (?, ?)', (key, json.dumps(value)))

    def meta(self):
        with self._db() as db:
            return {k: json.loads(v) for k, v in db.execute('SELECT key, value FROM meta') if k != 'schema'}

    def started(self, node_id, attempt, folder):
        with self._db() as db:
            db.execute(
                'INSERT OR REPLACE INTO nodes VALUES (?, ?, ?, ?, NULL, NULL, NULL, ?)',
                (node_id, 'RUNNING', attempt, str(folder), rt._utc_now()),
            )

    def finished(self, node_id, record, outputs, judgment):
        with self._db() as db:
            db.execute(
                'UPDATE nodes SET status = ?, record = ?, outputs = ?, judgment = ?, updated_at = ? WHERE id = ?',
                (
                    record['status'],
                    json.dumps(record, ensure_ascii=False),
                    json.dumps(outputs, ensure_ascii=False) if outputs is not None else None,
                    json.dumps(judgment, ensure_ascii=False) if judgment is not None else None,
                    rt._utc_now(),
                    node_id,
                ),
            )

    def load(self):
        with self._db() as db:
            rows = db.execute('SELECT id, status, attempt, folder, record, outputs, judgment FROM nodes').fetchall()
        return {
            r[0]: {
                'status': r[1],
                'attempt': r[2],
                'folder': r[3],
                'record': json.loads(r[4]) if r[4] else None,
                'outputs': json.loads(r[5]) if r[5] else None,
                'judgment': json.loads(r[6]) if r[6] else None,
            }
            for r in rows
        }


def _intact(ref):
    p = Path(ref['path'])
    return p.is_file() and rt.sha256(p) == ref['sha256']


def _last_seq(path):
    seq = 0
    if Path(path).is_file():
        for line in Path(path).read_text(encoding='utf-8').splitlines():
            try:
                seq = max(seq, json.loads(line)['seq'])
            except (ValueError, KeyError, TypeError):
                continue
    return seq


def _replace_json(path, value):
    tmp = Path(str(path) + '.tmp')
    tmp.unlink(missing_ok=True)
    rt.write_json(tmp, value)
    os.replace(tmp, path)


def _check_saved_plan(directory, plan, plan_sha):
    """Refuse to resume another plan's run; save the plan when the process died before it could.

    A run folder is made in this order: the folder, ``plan.json`` (put in place whole), the checkpoint. A
    folder that holds nothing yet therefore belongs to no run; one with other files in it is left alone.
    """
    saved = directory / 'plan.json'
    if directory.is_dir() and all(p.name == 'plan.json.tmp' for p in directory.iterdir()):
        _replace_json(saved, plan)
    if not saved.is_file() or rt.fingerprint(json.loads(saved.read_text(encoding='utf-8'))) != plan_sha:
        raise ValueError('RESUME_PLAN_MISMATCH')


def _descendants(deps, roots):
    found, changed = set(roots), True
    while changed:
        changed = False
        for node_id, wanted in deps.items():
            if node_id not in found and wanted & found:
                found.add(node_id)
                changed = True
    return found


class _Run:
    def __init__(self, plan, directory, tools, judge, gates, memo, broker, priority, interrupt, reuse_renders, task):
        self.plan, self.directory, self.tools, self.judge, self.gates = plan, directory, tools, judge, gates
        self.memo, self.broker, self.priority, self.interrupt = memo, broker, priority, interrupt
        self.reuse_renders, self.task = reuse_renders, task
        self.nodes = {n['id']: n for n in plan['nodes']}
        self.order = plan_check.order(plan)
        self.deps = plan_check.dependencies(plan)
        self.outputs, self.judgments, self.records = {}, [], {}
        self.attempts, self.recover = {}, set()
        self.donors = {}
        self._donor_lock = threading.Lock()
        self.env = memo_cache.environment(tools) if memo is not None else None
        self.checkpoint = Checkpoint(directory / 'run-state.sqlite')
        self.trace = pe.Trace(directory / 'trace.jsonl', plan['trace_id'])

    # ------------------------------------------------------------ resume

    def restore(self):
        state = self.checkpoint.load()
        self.attempts = {k: v['attempt'] for k, v in state.items()}
        good = {k for k, v in state.items() if v['status'] == 'SUCCEEDED'}
        broken = {
            k
            for k in good
            if not all(_intact(r) for r in memo_cache.file_refs(state[k]['outputs']))
            or (state[k]['record'].get('receipt') and not _intact(state[k]['record']['receipt']))
        }
        redo = _descendants(self.deps, broken) & good
        written = sorted(k for k in redo if memo_cache.policy(self.nodes[k]) == 'write')
        if written:
            raise ValueError('RESUME_OUTPUT_CHANGED_AFTER_WRITE: ' + ','.join(written))
        for node_id in self.order:
            row = state.get(node_id)
            if row is None:
                continue
            if node_id in good and node_id not in redo:
                self.outputs[node_id] = row['outputs'] or {}
                self.records[node_id] = {**row['record'], 'restored': True}
                if row['judgment'] is not None:
                    self.judgments.append(row['judgment'])
                if memo_cache.policy(self.nodes[node_id]) == 'render':
                    self._index_donor(Path(row['record']['receipt']['path']))
            elif row['status'] == 'RUNNING' and memo_cache.policy(self.nodes[node_id]) == 'write':
                self.recover.add(node_id)
        self.trace.seq = _last_seq(self.directory / 'trace.jsonl')
        return {'restored': sorted(self.records), 'invalidated': sorted(redo), 'recover': sorted(self.recover)}

    # ------------------------------------------------------------ one node

    def _provider(self, signature):
        key = rt.fingerprint(signature)
        with self._donor_lock:
            local = list(self.donors.get(key, ()))
        for ref in local + (self.memo.render_donors(key) if self.memo is not None else []):
            if _intact(ref):
                return ref
        return None

    def _payload(self, node):
        if node['op'] in plan_check.INTERNAL:
            return {
                'params': node.get('params'),
                'inputs': pe._resolve(node, self.outputs),
                'writes': pe._bind_writes(node, self.outputs),
                'frozen_targets': self.plan['frozen_targets'],
            }
        return pe.runtime_request(node, self.outputs, self.plan)

    def _base_record(self, node):
        record = {'id': node['id'], 'op': node['op'], 'kind': node['kind']}
        if node['op'] not in plan_check.INTERNAL:
            record['runtime_operation'] = True
        return record

    def _adopt_outputs(self, node, node_dir, result, record):
        try:
            values = {k: pe._extract(spec, result, node_dir) for k, spec in (node.get('outputs') or {}).items()}
            for k, spec in (node.get('outputs') or {}).items():
                pe._check_type(values[k], spec['type'], f'{node["id"]}.{k}')
            pe._check_expected(node, values)
        except (pe.NodeFailed, KeyError, IndexError, ValueError) as exc:
            return {**record, 'status': 'FAILED', 'error': str(exc)}
        self.outputs[node['id']] = values
        return {**record, 'status': 'SUCCEEDED'}

    def _memo_hit(self, node, node_dir, key, payload):
        entry = self.memo.find(key)
        if entry is None:
            return None
        context = {'trace_id': self.plan['trace_id'], 'node_id': node['id']}
        started, started_at = time.monotonic(), rt._utc_now()
        try:
            hit = memo_cache.materialize(
                entry, key, payload, node, node_dir, self.directory, context, self.tools, started, started_at
            )
        except (rt.ContractError, OSError) as exc:
            return {
                **self._base_record(node),
                'status': 'FAILED',
                'error': 'MEMO_SOURCE_CHANGED_DURING_COPY: ' + str(exc),
                'elapsed_seconds': round(time.monotonic() - started, 6),
            }
        if hit is None:
            return None
        record = {
            **self._base_record(node),
            'receipt': pe.file_ref(node_dir / 'receipt.json'),
            'elapsed_seconds': hit['elapsed_seconds'],
            'tool_calls': 0,
            'reuse': 'memo',
        }
        return self._adopt_outputs(node, node_dir, hit['result'], record)

    def run_node(self, node, node_dir):
        cls = memo_cache.policy(node)
        key = declined = None
        if self.memo is not None and cls == 'produce':
            try:
                payload = self._payload(node)
            except (pe.NodeFailed, KeyError):
                payload = None  # the node runner reports the binding error
            declined = memo_cache.unpinned(payload)
            if payload is not None and declined is None:
                key = rt.fingerprint(memo_cache.node_key(node, payload, self.directory, self.env))
                record = self._memo_hit(node, node_dir, key, payload)
                if record is not None:
                    return record
        token = render_reuse.PROVIDER.set(self._provider) if self.reuse_renders and cls == 'render' else None
        try:
            record = pe._run_node(
                node, node_dir, self.outputs, self.plan, self.tools, self.judge, self.gates, self.trace, self.judgments
            )
        finally:
            if token is not None:
                render_reuse.PROVIDER.reset(token)
        if record['status'] != 'SUCCEEDED':
            return record
        receipt_path = node_dir / 'receipt.json'
        if key is not None:
            receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
            why = memo_cache.unsuitable(node_dir, receipt.get('result'), self.directory)
            if why is None:
                self.memo.remember(key, node['op'], receipt_path, self.directory, node_dir)
            else:
                declined = why
        if declined is not None:
            record['memo_declined'] = declined
        if cls == 'render':
            if self._index_donor(receipt_path):
                record['reuse'] = 'render'
        return record

    def _index_donor(self, receipt_path):
        """Offer an executed render as a donor; True when the render was itself a reuse."""
        receipt = json.loads(receipt_path.read_text(encoding='utf-8'))
        signature = render_reuse.donor_signature(receipt)
        if signature is not None:
            key = rt.fingerprint(signature)
            with self._donor_lock:
                self.donors.setdefault(key, []).insert(0, pe.file_ref(receipt_path))
            if self.memo is not None:
                self.memo.remember_render(key, receipt_path)
        return bool((receipt.get('result') or {}).get('render_reuse'))

    def recover_write(self, node, node_dir):
        """An interrupted commit or init: read the store back and decide without writing twice."""
        started, started_at = time.monotonic(), rt._utc_now()
        record = self._base_record(node)

        def failed(error):
            return {
                **record,
                'status': 'FAILED',
                'error': error,
                'elapsed_seconds': round(time.monotonic() - started, 6),
            }

        def write_now():
            self.trace.emit('commit-recovery', node=node['id'], decision='not-committed: commit now')
            return pe._run_node(
                node, node_dir, self.outputs, self.plan, self.tools, self.judge, self.gates, self.trace, self.judgments
            )

        try:
            request = pe.runtime_request(node, self.outputs, self.plan)
        except (pe.NodeFailed, KeyError) as exc:
            return failed(str(exc))
        action = request.get('action')
        if node['op'] != 'work-version' or action not in ('commit', 'init'):
            return failed('WRITE_OUTCOME_UNKNOWN: ' + node['op'])
        if action == 'init' and not os.path.lexists(request['store']):
            return write_now()
        context = {'trace_id': self.plan['trace_id'], 'node_id': node['id']}
        read_dir = node_dir.with_name(node_dir.name + '-readback')
        token = rt.RUN_TRACE.set(context)
        try:
            read = rt.run(
                {'operation': 'work-version', 'action': 'read', 'store': request['store']}, read_dir, self.tools
            )
        finally:
            rt.RUN_TRACE.reset(token)
        if read['status'] != 'SUCCEEDED':
            # Includes a store file whose creation was cut short: it is reported, never deleted or overwritten.
            return failed(f'{action.upper()}_READBACK_FAILED: {read.get("error")}')
        head = read['result']
        if action == 'commit':
            if head['version'] == request['expected_version']:
                return write_now()
            landed = self._commit_landed(request, head)
            conflict = 'COMMIT_OUTCOME_CONFLICT: head is neither the base nor this candidate on the base'
            basis = {
                'base_version': request['expected_version'],
                'candidate': request['candidate'],
                'decision': 'the store holds exactly one commit of this candidate on the base; not written again',
            }
        else:
            document_sha256 = rt.fingerprint(request['document'])
            landed = (
                [row['action'] for row in head['history']] == ['init']
                and head['work_id'] == request['work_id']
                and head['document_sha256'] == document_sha256
            )
            conflict = 'INIT_OUTCOME_CONFLICT: the store exists and does not hold this document as its first revision'
            basis = {
                'work_id': request['work_id'],
                'document_sha256': document_sha256,
                'decision': 'the store holds exactly this document as its first revision; not written again',
            }
        if not landed:
            self.trace.emit('commit-recovery', node=node['id'], decision='conflict')
            return failed(conflict)
        self.trace.emit('commit-recovery', node=node['id'], decision='committed: recorded without writing')
        node_dir.mkdir(parents=True, exist_ok=False)
        receipt = {
            'schema': RECOVERED,
            'node_id': node['id'],
            'op': node['op'],
            'kind': node['kind'],
            'operation': 'work-version',
            'started_at': started_at,
            'trace': context,
            'execution': 'RECOVERED_FROM_READBACK',
            'recovery': {'action': action, 'readback_receipt': pe.file_ref(read_dir / 'receipt.json'), **basis},
            'tools': self.tools.doctor(),
            'result': head,
            'tool_calls': [],
            'status': 'SUCCEEDED',
            'finished_at': rt._utc_now(),
            'elapsed_seconds': round(time.monotonic() - started, 6),
        }
        rt.write_json(node_dir / 'receipt.json', receipt)
        record.update(
            receipt=pe.file_ref(node_dir / 'receipt.json'),
            elapsed_seconds=receipt['elapsed_seconds'],
            tool_calls=0,
            reuse='recovered',
        )
        return self._adopt_outputs(node, node_dir, head, record)

    @staticmethod
    def _commit_landed(request, head):
        """True when the head is exactly this candidate, committed once on the requested base."""
        if not _intact(request['candidate']):
            return False
        candidate = json.loads(Path(request['candidate']['path']).read_text(encoding='utf-8'))
        base = next((row for row in head['history'] if row['version'] == request['expected_version']), None)
        parent = next((row['parent'] for row in head['history'] if row['sequence'] == head['sequence']), None)
        return (
            base is not None
            and head['sequence'] == base['sequence'] + 1
            and parent == base['sequence']
            and head['document_sha256'] == rt.fingerprint(candidate['document'])
        )

    def work(self, node_id):
        node = self.nodes[node_id]
        attempt = self.attempts.get(node_id, 0) + 1
        self.attempts[node_id] = attempt
        node_dir = self.directory / 'nodes' / (node_id if attempt == 1 else f'{node_id}~{attempt}')
        resource = resource_of(node)
        waited = self.broker.acquire(resource, self.priority, self.task)
        try:
            self.checkpoint.started(node_id, attempt, node_dir)
            self.trace.emit(
                'node-started',
                node=node_id,
                op=node['op'],
                kind=node['kind'],
                attempt=attempt,
                resource=resource,
                queued_seconds=waited,
            )
            if self.interrupt is not None:
                self.interrupt(node_id, 'before')
            if node_id in self.recover:
                record = self.recover_write(node, node_dir)
            else:
                record = self.run_node(node, node_dir)
            if attempt > 1:
                record['attempt'] = attempt
            if self.interrupt is not None:
                self.interrupt(node_id, 'after')
        finally:
            self.broker.release(resource)
        judgment = next((j for j in reversed(self.judgments) if j['node'] == node_id), None)
        self.checkpoint.finished(node_id, record, self.outputs.get(node_id), judgment)
        self.trace.emit(
            'node-finished',
            node=node_id,
            status=record['status'],
            elapsed_seconds=record.get('elapsed_seconds'),
            receipt=record.get('receipt'),
            error=record.get('error'),
            reuse=record.get('reuse'),
        )
        return record

    # ------------------------------------------------------------ loop

    def loop(self):
        finished = {k for k, r in self.records.items() if r['status'] == 'SUCCEEDED'}
        failures, stopping, stopped, error = [], False, None, None
        running = {}
        with futures.ThreadPoolExecutor(max_workers=max(4, len(self.order))) as pool:
            while True:
                if not stopping:
                    busy = set(running.values())
                    for node_id in self.order:
                        if node_id in finished or node_id in busy:
                            continue
                        if self.deps[node_id] <= finished:
                            context = contextvars.copy_context()
                            running[pool.submit(context.run, self.work, node_id)] = node_id
                if not running:
                    break
                done, _ = futures.wait(running, return_when=futures.FIRST_COMPLETED)
                for future in done:
                    node_id = running.pop(future)
                    try:
                        record = future.result()
                    except Interrupted as exc:
                        stopped, stopping = stopped or exc, True
                        continue
                    except Exception as exc:  # noqa: BLE001 - drain the other nodes, then raise
                        error, stopping = error or exc, True
                        continue
                    self.records[node_id] = record
                    finished.add(node_id)
                    if record['status'] != 'SUCCEEDED':
                        failures.append(node_id)
                        stopping = True
        if error is not None:
            raise error
        if stopped is not None:
            raise stopped
        return [n for n in self.order if n in failures][:1]


def execute(
    plan,
    directory,
    tools,
    *,
    judge,
    gates=None,
    memo=None,
    broker=None,
    priority='interactive',
    resume=False,
    interrupt=None,
    reuse_renders=True,
    task=None,
):
    """Run a checked plan; same arguments and record as ``plan_executor.execute`` plus:

    ``memo`` a ``memo_cache.MemoIndex`` (None: reuse only renders executed in this run); ``broker`` a
    shared ``ResourceBroker`` (None: a private one); ``priority`` fast / interactive / batch;
    ``resume`` continue the run in ``directory`` from its checkpoint, or from the start when the process
    died before the first one; ``interrupt(node_id, phase)`` a test hook called before and after each node
    runs (raise ``Interrupted`` to simulate a crash).
    """
    errors = plan_check.check(plan)
    if errors:
        raise ValueError('PLAN_REJECTED: ' + errors[0]['code'])
    if priority not in PRIORITIES:
        raise ValueError('PRIORITY_UNKNOWN: ' + str(priority))
    if gates is None:
        import acceptance

        gates = acceptance.evaluate_gate
    directory = Path(directory).resolve()
    plan_sha = rt.fingerprint(plan)
    if resume:
        _check_saved_plan(directory, plan, plan_sha)
    else:
        directory.mkdir(parents=True, exist_ok=False)
        _replace_json(directory / 'plan.json', plan)
    run = _Run(
        plan, directory, tools, judge, gates, memo, broker or ResourceBroker(), priority, interrupt, reuse_renders, task
    )
    meta = run.checkpoint.meta()
    session = meta.get('sessions', 0) + 1
    run.checkpoint.set_meta('sessions', session)
    run.checkpoint.set_meta('plan_sha256', plan_sha)
    if resume:
        summary = run.restore()
        run.trace.emit('plan-resumed', session=session, **summary)
    else:
        run.trace.emit('plan-started', plan_sha256=plan_sha, template=plan['template'], scheduler='parallel')
    started = time.monotonic()
    failed = run.loop()
    failed = failed[0] if failed else None
    records = []
    for node_id in run.order:
        node = run.nodes[node_id]
        if node_id in run.records:
            records.append(run.records[node_id])
            continue
        reason = 'stopped after ' + failed if failed else 'not reached'
        records.append({'id': node_id, 'op': node['op'], 'kind': node['kind'], 'status': 'NOT_RUN', 'reason': reason})
        run.trace.emit('node-skipped', node=node_id, reason=reason)
    order_index = {n: i for i, n in enumerate(run.order)}
    judgments = sorted(run.judgments, key=lambda j: order_index.get(j['node'], 0))
    ran = [r for r in records if r['status'] != 'NOT_RUN']
    result = {
        'schema': pe.RUN_SCHEMA,
        'trace_id': plan['trace_id'],
        'plan_sha256': plan_sha,
        'template': plan['template'],
        'status': 'SUCCEEDED' if failed is None else 'FAILED',
        'failed_node': failed,
        'nodes': records,
        'outputs': {n: run.outputs[n] for n in run.order if n in run.outputs},
        'judgments': judgments,
        'wall_seconds': round(time.monotonic() - started, 6),
        'counts': {
            'nodes': len(records),
            'run': len(ran),
            'runtime_operations': sum(1 for r in ran if r.get('runtime_operation')),
            'judgments': len(judgments),
            'tool_calls': sum(r.get('tool_calls', 0) for r in ran),
            'reused': {k: sum(r.get('reuse') == k for r in ran) for k in ('memo', 'render', 'recovered')},
            'restored': sum(bool(r.get('restored')) for r in ran),
        },
        'scheduler': {
            'kind': 'parallel',
            'priority': priority,
            'slots': copy.deepcopy(run.broker.slots),
            'session': session,
            'memo': str(memo.path) if memo is not None else None,
        },
    }
    if (directory / 'plan-run.json').exists():
        _replace_json(directory / 'plan-run.json', result)
    else:
        rt.write_json(directory / 'plan-run.json', result)
    run.trace.emit('plan-finished', status=result['status'], wall_seconds=result['wall_seconds'], session=session)
    return result
