"""Serial executor for checked ``plan-graph/1`` plans (roadmap batch 3, the end-to-end vertical slice).

Runs nodes one at a time in dependency order, single-threaded and uncached. The batch-6 scheduler
(``scheduler.py``) runs the same node runner in parallel with resource classes, reuse and resume;
this executor stays as its baseline for the X4 wall-clock comparison.

- runtime operations run through ``editing_runtime.run`` and keep their own receipts;
- executor nodes (``edit-propose``, ``source-snapshot``, judgment and gate nodes) write an
  ``executor-node-receipt/1`` with the same timing fields, so every node leaves a receipt;
- judgment nodes ask the ``judge`` callback (a scripted agent here, a model later) and validate
  the answer against the options the program offered;
- writes bound from a judgment are checked against the plan's frozen targets before they run;
- every receipt and every trace event carries the plan's ``trace_id``.
"""

from __future__ import annotations

import copy
import json
import re
import threading
import time
from fractions import Fraction
from pathlib import Path

import editing_runtime as rt
import judgments as judgment_contract
import plan_check
import plan_material

RUN_SCHEMA = 'plan-run/1'
NODE_RECEIPT = 'executor-node-receipt/1'


class NodeFailed(Exception):
    pass


class Trace:
    """Append-only ``trace.jsonl``: one line per event, all with the plan's trace id."""

    def __init__(self, path, trace_id):
        self.path, self.trace_id, self.seq, self.start = Path(path), trace_id, 0, time.monotonic()
        self.lock = threading.Lock()  # the batch-6 scheduler emits from worker threads

    def emit(self, event, **fields):
        with self.lock:
            return self._emit(event, fields)

    def _emit(self, event, fields):
        self.seq += 1
        row = {
            'trace_id': self.trace_id,
            'seq': self.seq,
            'at': rt._utc_now(),
            'offset_seconds': round(time.monotonic() - self.start, 6),
            'event': event,
            **fields,
        }
        with self.path.open('a', encoding='utf-8') as handle:
            handle.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + '\n')
        return row


def file_ref(path):
    return {'path': str(Path(path).resolve()), 'sha256': rt.sha256(path)}


def _get(value, dotted):
    for part in [p for p in dotted.split('.') if p]:
        if isinstance(value, list):
            value = value[int(part)]
        elif isinstance(value, dict) and part in value:
            value = value[part]
        else:
            raise NodeFailed('OUTPUT_PATH_MISSING: ' + dotted)
    return value


def _extract(spec, result, node_dir):
    source = spec['from']
    if source == 'result':
        return copy.deepcopy(result)
    if source.startswith('result.'):
        return copy.deepcopy(_get(result, source[len('result.') :]))
    if source.startswith('artifact:'):
        path = node_dir / source[len('artifact:') :]
        if not path.is_file():
            raise NodeFailed('OUTPUT_ARTIFACT_MISSING: ' + source)
        return file_ref(path)
    if source.startswith('artifact-json:'):
        path = node_dir / source[len('artifact-json:') :]
        if not path.is_file():
            raise NodeFailed('OUTPUT_ARTIFACT_MISSING: ' + source)
        return json.loads(path.read_text(encoding='utf-8'))
    if source.startswith('artifact-glob:'):
        found = sorted(p for p in node_dir.glob(source[len('artifact-glob:') :]) if p.is_file())
        if not found:
            raise NodeFailed('OUTPUT_ARTIFACT_MISSING: ' + source)
        return [file_ref(p) for p in found]
    raise NodeFailed('OUTPUT_SOURCE_UNSUPPORTED: ' + source)


def _is_ref(value):
    return isinstance(value, dict) and isinstance(value.get('path'), str) and isinstance(value.get('sha256'), str)


TYPE_TESTS = {
    'json': lambda v: True,
    'number': lambda v: isinstance(v, (int, float)) and not isinstance(v, bool),
    'text': lambda v: isinstance(v, str),
    'media-ref': _is_ref,
    'file-ref': _is_ref,
    'file-refs': lambda v: isinstance(v, list) and all(_is_ref(x) for x in v),
    'work-state': lambda v: isinstance(v, dict) and 'version' in v and 'document' in v,
    'work-version': lambda v: isinstance(v, str) and re.fullmatch('[0-9a-f]{64}', v) is not None,
    'work-document': lambda v: isinstance(v, dict) and v.get('schema') == 'work-document/1',
    'work-candidate': _is_ref,
    'revision-diff': lambda v: isinstance(v, dict) and 'changed_clip_ids' in v,
    'execution-plan': lambda v: isinstance(v, dict) and v.get('schema') == 'execution-plan/1',
    'choice': lambda v: v is not None,
    'gate-result': lambda v: isinstance(v, dict) and 'status' in v,
}


def _check_type(value, kind, where):
    if not TYPE_TESTS[kind](value):
        raise NodeFailed(f'TYPE_MISMATCH: {where} is not {kind}')


def _resolve(node, outputs):
    values = {}
    for name, binding in (node.get('inputs') or {}).items():
        source, key = binding['ref'].split('.', 1)
        value = outputs[source][key]
        _check_type(value, binding['type'], f'{node["id"]}.{name}')
        values[name] = value
    return values


def _bind_writes(node, outputs):
    writes = node.get('writes')
    if writes is None:
        return None
    bound = {}
    for key in plan_check.SCOPE_KEYS:
        value = writes.get(key, [])
        if isinstance(value, dict):
            source, out = value['ref'].split('.', 1)
            value = outputs[source][out]
        bound[key] = sorted(set(value))
    return bound


def frozen_violations(writes, frozen):
    hits = {}
    for key in plan_check.SCOPE_KEYS:
        both = sorted(set(writes.get(key, ())) & set((frozen or {}).get(key, ())))
        if both:
            hits[key] = both
    return hits


# ---------------------------------------------------------------- executor nodes


def _source_snapshot(node, inputs):
    """The sources as the plan pinned them; bytes that differ by now stop the run instead of becoming the baseline.

    So it does not matter when this node runs: steps that read a source need not wait for it.
    """
    files = {}
    for ref in node['params']['sources']:
        files[str(Path(ref['path']))] = rt.source({'path': ref['path'], 'sha256': ref['sha256']})['sha256']
    return {'files': files}


def _review_scope(base, candidate, touched_clips, tools):
    """``{scope field: ids}`` of the captions, tracks, layers and grades over what a change to clips affects.

    The runtime refuses a revision whose scope leaves one of them out (``*_REVIEW_SCOPE_REQUIRED``). The scope
    only allows review: they stay as they are, and A3 checks what actually changed.
    """
    import work_ops

    if not touched_clips:
        return {}
    before, after = (work_ops.validate_document(copy.deepcopy(doc), tools) for doc in (base, candidate))
    return work_ops.review_needed(base, candidate, before, after, tools)


def _declare_colour(doc, touched_clips, tools):
    """Declare the colour space of new footage under a grade when its own tags prove it; whether any was.

    Footage without complete tags stays undeclared, and the runtime then says that a declaration is needed.
    """
    import work_color

    inputs = (doc.get('color') or {}).get('inputs')
    new = {c['source_id'] for c in doc['plan']['clips'] if c['id'] in touched_clips} if inputs else set()
    found = {}
    for sid in sorted(new - set(inputs or ())):
        found[sid] = work_color.verified_input(sid, tools.probe(doc['plan']['sources'][sid]['path']))
    proved = {sid: row for sid, row in found.items() if row}
    if proved:
        inputs.update(proved)
    return bool(proved)


def _material_source_id(name, source, sources):
    """The document's id for a replacement file: named after the file, one id per content.

    A readable id is reused only for the same bytes; two files whose names reduce to the same letters
    (or to none, as a Chinese name does) are told apart by their hash.
    """
    stem = re.sub(r'[^A-Za-z0-9]+', '-', Path(name).stem).strip('-').lower()
    digest = source['sha256']
    for sid in (['m-' + stem] if stem else []) + ['-'.join(filter(None, ('m', stem, digest[:12]))), 'm-' + digest]:
        if sid not in sources or sources[sid].get('sha256') == digest:
            return sid
    raise NodeFailed('EDIT_MATERIAL_ID_TAKEN: ' + name)


# What an edit may not touch in a clip when the request says to leave it alone (``keep``).
KEPT = {
    'sound': ('source_id', 'start', 'end', 'speed', 'gain_db', 'mute'),
    'picture': ('source_id', 'start', 'end', 'speed'),
    'recording': ('source_id', 'start', 'end'),
}


def _check_kept(keep, before, after):
    old = {c['id']: c for c in before['plan']['clips']}
    for clip in after['plan']['clips']:
        for what in keep:
            if clip['id'] in old and any(clip.get(k) != old[clip['id']].get(k) for k in KEPT[what]):
                raise NodeFailed(f'EDIT_CHANGES_KEPT: {what} of {clip["id"]}')


def _edit_propose(node, inputs, writes, tools):
    """Apply explicit edits (from a judgment, or fixed in the plan) or a patched plan; never decide anything."""
    doc = copy.deepcopy(inputs['document'])
    params = node['params']
    materials = params.get('materials', {})
    clips = {c['id']: c for c in doc['plan']['clips']}
    touched = {'clip_ids': set(), 'caption_ids': set(), 'audio_ids': set()}
    new_sources = []
    if 'plan' in inputs:
        before = {c['id']: c for c in inputs['document']['plan']['clips']}
        doc['plan'] = copy.deepcopy(inputs['plan'])
        touched['clip_ids'] = {c['id'] for c in doc['plan']['clips'] if before.get(c['id']) != c}
    for edit in params.get('edits', []) + inputs.get('edits', {}).get('edits', []):
        if 'clip_id' in edit:
            clip = clips.get(edit['clip_id'])
            if clip is None:
                raise NodeFailed('EDIT_TARGET_UNKNOWN: ' + str(edit['clip_id']))
            change = dict(edit['set'])
            if 'source' in change:
                name = change.pop('source')
                if name not in materials:
                    raise NodeFailed('EDIT_MATERIAL_UNKNOWN: ' + str(name))
                sid = _material_source_id(name, materials[name], doc['plan']['sources'])
                if sid not in doc['plan']['sources']:
                    doc['plan']['sources'][sid] = copy.deepcopy(materials[name])
                    new_sources.append(sid)
                change['source_id'] = sid
            if set(change) - {'source_id', 'start', 'end', 'gain_db', 'speed'}:
                raise NodeFailed('EDIT_FIELD_UNSUPPORTED: ' + ','.join(sorted(change)))
            old_length = judgment_contract.clip_length(clip)
            clip.update(change)
            new_length = judgment_contract.clip_length(clip)
            fps = Fraction(str(doc['plan']['fps']))
            if params.get('policy') == 'same-length' and not judgment_contract.same_length(old_length, new_length, fps):
                raise NodeFailed(f'EDIT_LENGTH_CHANGED: {clip["id"]} {float(old_length)}s -> {float(new_length)}s')
            touched['clip_ids'].add(clip['id'])
        elif 'caption_id' in edit:
            cue = doc['captions'].get(edit['caption_id'])
            if cue is None or set(edit['set']) - {'text'}:
                raise NodeFailed('EDIT_CAPTION_INVALID: ' + str(edit['caption_id']))
            cue.update(edit['set'])
            touched['caption_ids'].add(edit['caption_id'])
        elif 'audio_id' in edit:
            track = doc['audio_tracks'].get(edit['audio_id'])
            if track is None or set(edit['set']) - {'gain_db'}:
                raise NodeFailed('EDIT_AUDIO_INVALID: ' + str(edit['audio_id']))
            track.update(edit['set'])
            touched['audio_ids'].add(edit['audio_id'])
        else:
            raise NodeFailed('EDIT_KIND_UNSUPPORTED')
    _check_kept(params.get('keep', []), inputs['document'], doc)
    for key, ids in touched.items():
        outside = sorted(ids - set(writes.get(key, [])))
        if outside:
            raise NodeFailed(f'EDIT_OUTSIDE_AUTHORIZED_TARGETS: {key} {outside}')
    declared = _declare_colour(doc, touched['clip_ids'], tools)
    review = _review_scope(inputs['document'], doc, touched['clip_ids'], tools)
    others = [c['id'] for c in doc['plan']['clips'] if c['id'] not in writes['clip_ids']]
    fixed = params.get('freeze') == 'others'
    scope = {
        'clip_ids': list(writes['clip_ids']),
        'source_ids': sorted(new_sources),
        'caption_ids': sorted({*writes['caption_ids'], *review.get('caption_ids', ())}),
        'audio_ids': sorted({*writes['audio_ids'], *review.get('audio_ids', ())}),
        'visual_ids': review.get('visual_ids', []),
        'grade_ids': review.get('grade_ids', []),
        'color_inputs': declared,
        'style_keys': [],
        'note_keys': [],
        'output_fields': [],
        'caption_style': False,
        'freeze_positions': others if fixed else [],
        'freeze_duration': fixed,
    }
    return {
        'candidate': doc,
        'scope': scope,
        'touched': {k: sorted(v) for k, v in touched.items()},
        'document_sha256': rt.fingerprint(doc),
    }


INTERNAL = {'source-snapshot': _source_snapshot, **plan_material.NODES}


# ---------------------------------------------------------------- run


def execute(plan, directory, tools, *, judge, gates=None):
    """Run a checked plan. ``judge(request) -> answer`` answers judgment nodes.

    ``gates(node, inputs, node_dir, tools) -> gate result`` evaluates gate nodes; it defaults to
    ``acceptance.evaluate_gate``. Returns the ``plan-run/1`` record, also written to the directory.
    """
    errors = plan_check.check(plan)
    if errors:
        raise ValueError('PLAN_REJECTED: ' + errors[0]['code'])
    if gates is None:
        import acceptance

        gates = acceptance.evaluate_gate
    directory = Path(directory).resolve()
    directory.mkdir(parents=True, exist_ok=False)
    rt.write_json(directory / 'plan.json', plan)
    trace = Trace(directory / 'trace.jsonl', plan['trace_id'])
    started = time.monotonic()
    trace.emit('plan-started', plan_sha256=rt.fingerprint(plan), template=plan['template'])
    nodes = {n['id']: n for n in plan['nodes']}
    outputs, records, judgments = {}, [], []
    failed = None
    for node_id in plan_check.order(plan):
        node = nodes[node_id]
        if failed is not None:
            records.append(
                {
                    'id': node_id,
                    'op': node['op'],
                    'kind': node['kind'],
                    'status': 'NOT_RUN',
                    'reason': 'stopped after ' + failed,
                }
            )
            trace.emit('node-skipped', node=node_id, reason='stopped after ' + failed)
            continue
        node_dir = directory / 'nodes' / node_id
        trace.emit('node-started', node=node_id, op=node['op'], kind=node['kind'])
        record = _run_node(node, node_dir, outputs, plan, tools, judge, gates, trace, judgments)
        records.append(record)
        trace.emit(
            'node-finished',
            node=node_id,
            status=record['status'],
            elapsed_seconds=record['elapsed_seconds'],
            receipt=record.get('receipt'),
            error=record.get('error'),
        )
        if record['status'] != 'SUCCEEDED':
            failed = node_id
    run = {
        'schema': RUN_SCHEMA,
        'trace_id': plan['trace_id'],
        'plan_sha256': rt.fingerprint(plan),
        'template': plan['template'],
        'status': 'SUCCEEDED' if failed is None else 'FAILED',
        'failed_node': failed,
        'nodes': records,
        'outputs': outputs,
        'judgments': judgments,
        'wall_seconds': round(time.monotonic() - started, 6),
        'counts': {
            'nodes': len(records),
            'run': sum(r['status'] != 'NOT_RUN' for r in records),
            'runtime_operations': sum(1 for r in records if r.get('runtime_operation') and r['status'] != 'NOT_RUN'),
            'judgments': len(judgments),
            'tool_calls': sum(r.get('tool_calls', 0) for r in records),
        },
    }
    rt.write_json(directory / 'plan-run.json', run)
    trace.emit('plan-finished', status=run['status'], wall_seconds=run['wall_seconds'])
    return run


def runtime_request(node, outputs, plan):
    """The request a runtime-operation node sends: its params and bound inputs, writes checked against frozen targets."""
    inputs = _resolve(node, outputs)
    writes = _bind_writes(node, outputs)
    if writes is not None and frozen_violations(writes, plan['frozen_targets']):
        raise NodeFailed('PLAN_FROZEN_TARGET_WRITTEN: ' + json.dumps(frozen_violations(writes, plan['frozen_targets'])))
    request = {**copy.deepcopy(node.get('params') or {}), **inputs, 'operation': node['op']}
    if plan_check.effect_of(node['op'], request) != node['effects']:
        raise NodeFailed('PLAN_EFFECT_CHANGED: ' + node['id'])
    return request


def _check_expected(node, values):
    """A node's ``expect``: outputs that must equal what the plan was compiled from."""
    changed = [k for k, v in (node.get('expect') or {}).items() if values[k] != v]
    if changed:
        raise NodeFailed(
            f'PLAN_BASE_CHANGED: {node["id"]}.{", ".join(changed)} is not what the plan was made for; compile a new plan'
        )


def _run_node(node, node_dir, outputs, plan, tools, judge, gates, trace, judgments):
    started = time.monotonic()
    started_at = rt._utc_now()
    context = {'trace_id': plan['trace_id'], 'node_id': node['id']}
    record = {'id': node['id'], 'op': node['op'], 'kind': node['kind']}
    if node['op'] not in plan_check.INTERNAL:
        record['runtime_operation'] = True
        try:
            request = runtime_request(node, outputs, plan)
        except (NodeFailed, KeyError) as exc:
            return {
                **record,
                'status': 'FAILED',
                'error': str(exc),
                'elapsed_seconds': round(time.monotonic() - started, 6),
            }
        token = rt.RUN_TRACE.set(context)
        try:
            receipt = rt.run(request, node_dir, tools)
        finally:
            rt.RUN_TRACE.reset(token)
        record.update(
            receipt=file_ref(node_dir / 'receipt.json'),
            elapsed_seconds=receipt['elapsed_seconds'],
            tool_calls=len(receipt.get('tool_calls', [])),
        )
        if receipt['status'] != 'SUCCEEDED':
            return {**record, 'status': 'FAILED', 'error': receipt.get('error')}
        try:
            outputs[node['id']] = {
                k: _extract(spec, receipt['result'], node_dir) for k, spec in (node.get('outputs') or {}).items()
            }
            for k, spec in (node.get('outputs') or {}).items():
                _check_type(outputs[node['id']][k], spec['type'], f'{node["id"]}.{k}')
            _check_expected(node, outputs[node['id']])
        except (NodeFailed, KeyError, IndexError, ValueError) as exc:
            return {**record, 'status': 'FAILED', 'error': str(exc)}
        return {**record, 'status': 'SUCCEEDED'}

    # executor node: same receipt fields as a runtime receipt, written by the executor
    node_dir.mkdir(parents=True, exist_ok=False)
    receipt = {
        'schema': NODE_RECEIPT,
        'node_id': node['id'],
        'op': node['op'],
        'kind': node['kind'],
        'started_at': started_at,
        'trace': context,
    }
    calls_token = rt.TOOL_CALLS.set({'calls': [], 'omitted': 0})
    dir_token = rt.RUN_DIRECTORY.set(node_dir)
    trace_token = rt.RUN_TRACE.set(context)
    result = None
    try:
        inputs = _resolve(node, outputs)
        writes = _bind_writes(node, outputs)
        if writes is not None and frozen_violations(writes, plan['frozen_targets']):
            raise NodeFailed(
                'PLAN_FROZEN_TARGET_WRITTEN: ' + json.dumps(frozen_violations(writes, plan['frozen_targets']))
            )
        if node['kind'] == 'judgment':
            request = judgment_contract.request(node, inputs)
            answer = judge(copy.deepcopy(request))
            by = judge.by(node['id']) if hasattr(judge, 'by') else getattr(judge, 'name', 'judge')
            result = judgment_contract.validate(node['op'], request['options'], answer, request['limits'])
            judgments.append(
                {
                    'node': node['id'],
                    'op': node['op'],
                    'options': request['options'],
                    'answer': answer,
                    'by': by,
                }
            )
            trace.emit('judgment', node=node['id'], answer=answer, by=by)
        elif node['op'] == 'edit-propose':
            result = _edit_propose(node, inputs, writes or {k: [] for k in plan_check.SCOPE_KEYS}, tools)
            rt.write_json(node_dir / 'candidate-document.json', result['candidate'])
        elif node['kind'] == 'gate':
            result = gates(node, inputs, node_dir, tools)
            rt.write_json(node_dir / 'gate-result.json', result)
            # An A5 gate where no check applied reports not_applicable; it is not a failure.
            if result['status'] not in ('passed', 'not_applicable'):
                raise NodeFailed(
                    'GATE_FAILED: '
                    + node['gate']
                    + ': '
                    + ', '.join(
                        c['id'] for c in result['checks'] if c['status'] in ('failed', 'contradiction', 'unverified')
                    )
                )
        else:
            result = INTERNAL[node['op']](node, inputs)
        outputs[node['id']] = {k: _extract(spec, result, node_dir) for k, spec in (node.get('outputs') or {}).items()}
        for k, spec in (node.get('outputs') or {}).items():
            _check_type(outputs[node['id']][k], spec['type'], f'{node["id"]}.{k}')
        receipt['status'] = 'SUCCEEDED'
    except (NodeFailed, rt.ContractError, KeyError, ValueError, TypeError, OSError) as exc:
        receipt['status'] = 'FAILED'
        receipt['error'] = str(exc)
    finally:
        traced = rt.TOOL_CALLS.get()
        rt.RUN_TRACE.reset(trace_token)
        rt.RUN_DIRECTORY.reset(dir_token)
        rt.TOOL_CALLS.reset(calls_token)
    receipt['result'] = result
    receipt['tool_calls'] = traced['calls']
    if traced['omitted']:
        receipt['tool_calls_omitted'] = traced['omitted']
    receipt['finished_at'] = rt._utc_now()
    receipt['elapsed_seconds'] = round(time.monotonic() - started, 6)
    rt.write_json(node_dir / 'receipt.json', receipt)
    record.update(
        receipt=file_ref(node_dir / 'receipt.json'),
        elapsed_seconds=receipt['elapsed_seconds'],
        tool_calls=len(traced['calls']) + traced['omitted'],
        status=receipt['status'],
    )
    if receipt['status'] != 'SUCCEEDED':
        record['error'] = receipt['error']
    return record
