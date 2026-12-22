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


# ---------------------------------------------------------------- judgment nodes


def _options(node, inputs):
    kind = node['op']
    if kind == 'locate':
        doc = inputs['document']
        clips = [
            {'id': c['id'], 'kind': 'clip', 'position': i + 1, 'source_id': c['source_id']}
            for i, c in enumerate(doc['plan']['clips'])
        ]
        captions = [
            {'id': cid, 'kind': 'caption', 'clip_id': c['clip_id'], 'text': c['text']}
            for cid, c in sorted(doc['captions'].items(), key=lambda kv: (kv[1]['clip_id'], kv[1]['start']))
        ]
        audio = [{'id': aid, 'kind': 'audio'} for aid in sorted(doc['audio_tracks'])]
        return clips + captions + audio
    if kind == 'choose':
        return {
            'targets': inputs['targets'],
            'materials': sorted(node['params'].get('materials', {})),
            'policy': node['params'].get('policy'),
        }
    if kind == 'select':
        options = inputs['options']
        if not isinstance(options, list) or not options or not all(isinstance(o, dict) and 'id' in o for o in options):
            raise NodeFailed('JUDGMENT_OPTIONS_INVALID: select needs a list of options with ids')
        return copy.deepcopy(options)
    raise NodeFailed('JUDGMENT_UNSUPPORTED: ' + kind)


def _validate_answer(node, options, answer):
    if node['op'] == 'locate':
        if not isinstance(answer, dict) or set(answer) - {'clip_ids', 'caption_ids', 'audio_ids'}:
            raise NodeFailed('JUDGMENT_ANSWER_INVALID: locate answers {clip_ids, caption_ids, audio_ids}')
        offered = {(o['kind'], o['id']) for o in options}
        picked = (
            [('clip', x) for x in answer.get('clip_ids', [])]
            + [('caption', x) for x in answer.get('caption_ids', [])]
            + [('audio', x) for x in answer.get('audio_ids', [])]
        )
        if not picked or not set(picked) <= offered:
            raise NodeFailed('JUDGMENT_ANSWER_NOT_OFFERED: ' + json.dumps(answer, ensure_ascii=False))
        return {
            'clip_ids': list(answer.get('clip_ids', [])),
            'caption_ids': list(answer.get('caption_ids', [])),
            'audio_ids': list(answer.get('audio_ids', [])),
            'tracks': [],
        }
    if node['op'] == 'choose':
        if not isinstance(answer, dict) or not isinstance(answer.get('edits'), list) or not answer['edits']:
            raise NodeFailed('JUDGMENT_ANSWER_INVALID: choose answers {edits: [...]}')
        return answer
    if node['op'] == 'select':
        ids = answer.get('ids') if isinstance(answer, dict) else None
        low, high = node['params'].get('min', 1), node['params'].get('max', len(options))
        if not isinstance(ids, list) or len(ids) != len(set(map(str, ids))) or not low <= len(ids) <= high:
            raise NodeFailed(
                f'JUDGMENT_ANSWER_INVALID: select answers {{ids: [...]}} with {low} to {high} distinct ids'
            )
        offered = [o['id'] for o in options]
        if not set(ids) <= set(offered):
            raise NodeFailed('JUDGMENT_ANSWER_NOT_OFFERED: ' + json.dumps(answer, ensure_ascii=False))
        # in the order offered (time order): a pick never reorders the material
        return {'ids': [i for i in offered if i in ids], 'chosen': [o for o in options if o['id'] in ids]}
    raise NodeFailed('JUDGMENT_UNSUPPORTED: ' + node['op'])


# ---------------------------------------------------------------- executor nodes


def _source_snapshot(node, inputs):
    files = {}
    for ref in node['params']['sources']:
        path = Path(ref['path'])
        files[str(path)] = rt.sha256(path) if path.is_file() else None
    return {'files': files}


def _review_scope(base, candidate, touched_clips, tools):
    """Captions and tracks that play over a touched clip, in the base or the candidate.

    The runtime requires every caption and track whose source coverage a change affects to be in the
    revision scope for review (CAPTION/AUDIO_REVIEW_SCOPE_REQUIRED). Overlap with a touched clip is a
    superset of that; scope only allows review, and A3 still checks what actually changed.
    """
    import work_ops

    cues_hit, tracks_hit = set(), set()
    if not touched_clips:
        return cues_hit, tracks_hit
    for doc in (base, candidate):
        norm, cues, tracks = work_ops.validate_document(copy.deepcopy(doc), tools)
        spans = [
            (c['output_start'], c['output_start'] + c['frames'] / float(Fraction(norm['fps'])))
            for c in norm['clips']
            if c['id'] in touched_clips
        ]

        def over(a, b, spans=spans):
            return any(a < y - 1e-9 and x < b - 1e-9 for x, y in spans)

        cues_hit |= {c['id'] for c in cues if over(c['start'], c['end'])}
        tracks_hit |= {
            aid
            for aid, t in zip(doc['audio_tracks'], tracks, strict=True)
            if over(t['output_start'], t['output_start'] + t['end'] - t['start'])
        }
    return cues_hit, tracks_hit


def _edit_propose(node, inputs, writes, tools):
    """Apply explicit edits (from a judgment) or a patched plan to the document; never decide anything."""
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
    for edit in inputs.get('edits', {}).get('edits', []):
        if 'clip_id' in edit:
            clip = clips.get(edit['clip_id'])
            if clip is None:
                raise NodeFailed('EDIT_TARGET_UNKNOWN: ' + str(edit['clip_id']))
            change = dict(edit['set'])
            if 'source' in change:
                name = change.pop('source')
                if name not in materials:
                    raise NodeFailed('EDIT_MATERIAL_UNKNOWN: ' + str(name))
                sid = 'm-' + re.sub(r'[^A-Za-z0-9]+', '-', Path(name).stem).strip('-').lower()
                if sid not in doc['plan']['sources']:
                    doc['plan']['sources'][sid] = copy.deepcopy(materials[name])
                    new_sources.append(sid)
                change['source_id'] = sid
            if set(change) - {'source_id', 'start', 'end', 'gain_db', 'speed'}:
                raise NodeFailed('EDIT_FIELD_UNSUPPORTED: ' + ','.join(sorted(change)))
            old_length = (Fraction(str(clip['end'])) - Fraction(str(clip['start']))) / Fraction(
                str(clip.get('speed', '1'))
            )
            clip.update(change)
            new_length = (Fraction(str(clip['end'])) - Fraction(str(clip['start']))) / Fraction(
                str(clip.get('speed', '1'))
            )
            if params.get('policy') == 'same-length' and new_length != old_length:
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
    for key, ids in touched.items():
        outside = sorted(ids - set(writes.get(key, [])))
        if outside:
            raise NodeFailed(f'EDIT_OUTSIDE_AUTHORIZED_TARGETS: {key} {outside}')
    # Captions and tracks over a changed clip need review scope; they stay unchanged unless edited.
    anchored_captions, anchored_audio = _review_scope(inputs['document'], doc, touched['clip_ids'], tools)
    others = [c['id'] for c in doc['plan']['clips'] if c['id'] not in writes['clip_ids']]
    fixed = params.get('freeze') == 'others'
    scope = {
        'clip_ids': list(writes['clip_ids']),
        'source_ids': sorted(new_sources),
        'caption_ids': sorted(set(writes['caption_ids']) | anchored_captions),
        'audio_ids': sorted(set(writes['audio_ids']) | anchored_audio),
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
        if record['status'] != 'SUCCEEDED' and node.get('on_fail', 'stop') == 'stop':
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
    return {'operation': node['op'], **copy.deepcopy(node.get('params') or {}), **inputs}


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
    calls_token = rt.TOOL_CALLS.set([])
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
            options = _options(node, inputs)
            request = {
                'node_id': node['id'],
                'op': node['op'],
                'question': node['params'].get('question'),
                'options': options,
            }
            answer = judge(copy.deepcopy(request))
            result = _validate_answer(node, options, answer)
            judgments.append(
                {
                    'node': node['id'],
                    'op': node['op'],
                    'options': options,
                    'answer': answer,
                    'by': getattr(judge, 'name', 'judge'),
                }
            )
            trace.emit('judgment', node=node['id'], answer=answer, by=getattr(judge, 'name', 'judge'))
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
        calls = rt.TOOL_CALLS.get()
        rt.RUN_TRACE.reset(trace_token)
        rt.RUN_DIRECTORY.reset(dir_token)
        rt.TOOL_CALLS.reset(calls_token)
    receipt['result'] = result
    receipt['tool_calls'] = calls
    receipt['finished_at'] = rt._utc_now()
    receipt['elapsed_seconds'] = round(time.monotonic() - started, 6)
    rt.write_json(node_dir / 'receipt.json', receipt)
    record.update(
        receipt=file_ref(node_dir / 'receipt.json'),
        elapsed_seconds=receipt['elapsed_seconds'],
        tool_calls=len(calls),
        status=receipt['status'],
    )
    if receipt['status'] != 'SUCCEEDED':
        record['error'] = receipt['error']
    return record
