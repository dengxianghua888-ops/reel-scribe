"""Static checks for ``plan-graph/1`` (architecture v3, M5.1). Standard library only.

A plan is checked before anything runs. Six checks from docs/architecture-v3/04 §一:

1. delivery mode: ANALYZE/PLAN plans hold no commit or render node; EDITABLE holds no deliverable render;
2. frozen targets: no writing node's declared scope meets the plan's frozen targets;
3. type flow: every input names an upstream node's declared output of the same type;
4. single writer: all commit nodes lie on one dependency chain;
5. paid nodes: a budget, the paid confirmation, a batch rule and an idempotency key;
6. gate coverage: every writing node has a later gate node that covers it.

Structural errors (unknown operation, cycle, effects that differ from what the operation does) are
reported under the check ``structure``. Errors follow the agent-computer-interface style: which
check, which node, what is wrong and how to fix it. A plan with any error is not executed.
"""

from __future__ import annotations

import re

SCHEMA = 'plan-graph/1'
KINDS = ('mechanical', 'judgment', 'gate', 'commit')
EFFECTS = ('read', 'run-dir', 'work', 'paid')
ON_FAIL = ('stop',)  # the only policy the executors carry out; any other would let a failed node pass as done
GATES = ('A0', 'A1', 'A2', 'A3', 'A4', 'A5', 'A6')
MODES = ('ANALYZE', 'PLAN', 'EDITABLE', 'PRODUCE', 'REVISION')
SCOPE_KEYS = ('clip_ids', 'caption_ids', 'audio_ids', 'tracks')
TYPES = (
    'json',
    'number',
    'text',
    'media-ref',
    'file-ref',
    'file-refs',
    'work-state',
    'work-version',
    'work-document',
    'work-candidate',
    'revision-diff',
    'execution-plan',
    'choice',
    'gate-result',
)
# Operations whose product is picture or sound for someone to watch or hear. Frames and audio taken out as
# evidence, and a still made ready for a render, are not: a plan that only analyses may hold them.
RENDER_OPS = frozenset(
    {
        'timeline-render',
        'work-render',
        'work-batch-render',
        'caption-burn',
        'color-lut-apply',
        'film-texture-apply',
        'still-image-render',
        'video-reframe',
        'visual-layer-render',
        'audio-mix',
        'color-log-transform',
        'color-input-transform',
        'color-grade-adjust',
        'result-preview-compile',
        'style-recipe-preview',
        'screen-focus',
        'audio-envelope',
        'tts-macos',
    }
)
WORK_WRITES = {
    'work-version': {'init', 'commit', 'set-protection', 'restore', 'relink-style-resources', 'migrate'},
    'work-delivery': {'select', 'restore', 'clear'},
}
NEW_WORKS = {'work-variant-create'}  # makes a Work of its own; takes no action
PAID = {'generation-task': {'submit'}, 'model-text': {'send-once'}, 'model-text-deepseek': {'send-once'}}
READ_ONLY = {'media-inspect', 'diagnose'}
READ_ACTIONS = {'work-version': {'read'}, 'work-delivery': {'read'}}
# Executor-provided nodes that are not runtime operations (runtime/plan_executor.py).
INTERNAL = {
    'edit-propose': 'run-dir',
    'acceptance-gate': 'read',
    'choose': 'read',
    'locate': 'read',
    'resolve-scenario': 'read',
    'select': 'read',
    'source-snapshot': 'read',
    # runtime/plan_material.py: material -> options, chosen options -> document (batch 6 templates)
    'json-read': 'read',
    'speech-options': 'run-dir',
    'speech-cut': 'run-dir',
    'highlight-options': 'run-dir',
    'highlight-cut': 'run-dir',
    'caption-options': 'run-dir',
    'document-assemble': 'run-dir',
}
PAID_CONFIRMATION = 'cf.paid-generation'
_REF = re.compile(r'^([A-Za-z0-9_-]+)\.([A-Za-z0-9_-]+)$')


def runtime_operations():
    import dependency_discovery

    return set(dependency_discovery.ATOMIC_REQUIREMENTS) | set(dependency_discovery.SUPPORTING_REQUIREMENTS)


def effect_of(op, params):
    """What an operation does to state outside its run directory, from the operation itself."""
    if op in INTERNAL:
        return INTERNAL[op]
    action = (params or {}).get('action')
    if op in NEW_WORKS or action in WORK_WRITES.get(op, ()):
        return 'work'
    if action in PAID.get(op, ()):
        return 'paid'
    if op in READ_ONLY or action in READ_ACTIONS.get(op, ()):
        return 'read'
    return 'run-dir'


def _error(check, node, code, message, fix):
    return {'check': check, 'node': node, 'code': code, 'message': message, 'fix': fix}


def _scope(value):
    """Literal ids per scope key; a bound value (``{"ref": ...}``) is checked when it binds, at run time."""
    value = value or {}
    return {k: set(value[k]) if isinstance(value.get(k), list) else set() for k in SCOPE_KEYS}


def _bound_writes(node):
    """``(key, ref)`` for write scopes bound to an upstream output (a located target)."""
    writes = node.get('writes') or {}
    return [(k, writes[k]['ref']) for k in SCOPE_KEYS if isinstance(writes.get(k), dict) and 'ref' in writes[k]]


def _order(nodes, errors):
    """Topological order by list position; reports unknown dependencies and cycles."""
    ids = [n['id'] for n in nodes]
    deps = {}
    for n in nodes:
        found = set(n.get('after', ()))
        for binding in (n.get('inputs') or {}).values():
            m = _REF.match(binding.get('ref', '')) if isinstance(binding, dict) else None
            if m:
                found.add(m.group(1))
        for _, ref in _bound_writes(n):
            m = _REF.match(ref)
            if m:
                found.add(m.group(1))
        unknown = sorted(found - set(ids))
        for missing in unknown:
            errors.append(
                _error(
                    'type-flow',
                    n['id'],
                    'PLAN_DEPENDENCY_UNKNOWN',
                    f'depends on node {missing!r}, which is not in the plan',
                    'add that node or remove the reference',
                )
            )
        deps[n['id']] = found & set(ids)
    order, done, visiting = [], set(), set()

    def visit(node_id, path):
        if node_id in done:
            return
        if node_id in visiting:
            errors.append(
                _error(
                    'structure',
                    node_id,
                    'PLAN_CYCLE',
                    'dependency cycle: ' + ' -> '.join(path + [node_id]),
                    'remove one dependency so the graph is acyclic',
                )
            )
            return
        visiting.add(node_id)
        for dep in sorted(deps[node_id], key=ids.index):
            visit(dep, path + [node_id])
        visiting.discard(node_id)
        done.add(node_id)
        order.append(node_id)

    for node_id in ids:
        visit(node_id, [])
    return order, deps


def ancestors(deps):
    memo = {}

    def up(node_id, seen=()):
        if node_id not in memo:
            out = set()
            for dep in deps.get(node_id, ()):
                if dep in seen:
                    continue
                out |= {dep} | up(dep, seen + (node_id,))
            memo[node_id] = out
        return memo[node_id]

    return {node_id: up(node_id) for node_id in deps}


def _structure(plan, errors):
    if not isinstance(plan, dict) or plan.get('schema') != SCHEMA:
        errors.append(
            _error(
                'structure',
                None,
                'PLAN_SCHEMA_UNSUPPORTED',
                'schema must be plan-graph/1',
                'build the plan with the plan compiler',
            )
        )
        return False
    for key in (
        'trace_id',
        'task_spec_sha256',
        'template',
        'delivery_mode',
        'frozen_targets',
        'budget',
        'confirmations',
        'nodes',
    ):
        if key not in plan:
            errors.append(
                _error(
                    'structure',
                    None,
                    'PLAN_FIELD_MISSING',
                    f'plan field {key!r} is missing',
                    'add the field; use null or [] when it does not apply',
                )
            )
    if errors:
        return False
    if plan['delivery_mode'] not in MODES:
        errors.append(
            _error(
                'structure',
                None,
                'PLAN_DELIVERY_MODE_INVALID',
                'unknown delivery mode',
                'use the task spec delivery_mode',
            )
        )
    if not isinstance(plan['nodes'], list) or not plan['nodes']:
        errors.append(
            _error(
                'structure',
                None,
                'PLAN_NODES_REQUIRED',
                'a plan needs at least one node',
                'compile the plan from a template',
            )
        )
        return False
    known = runtime_operations()
    seen = set()
    for n in plan['nodes']:
        node_id = n.get('id') if isinstance(n, dict) else None
        if not isinstance(node_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]+', node_id) or node_id in seen:
            errors.append(
                _error('structure', node_id, 'PLAN_NODE_ID_INVALID', 'node ids must be unique words', 'rename the node')
            )
            continue
        seen.add(node_id)
        if n.get('kind') not in KINDS:
            errors.append(
                _error('structure', node_id, 'PLAN_NODE_KIND_INVALID', f'kind must be one of {KINDS}', 'set kind')
            )
        op = n.get('op')
        if op not in known and op not in INTERNAL:
            errors.append(
                _error(
                    'structure',
                    node_id,
                    'PLAN_OPERATION_UNKNOWN',
                    f'operation {op!r} does not exist',
                    'use a runtime operation or an executor node',
                )
            )
            continue
        # The plan graph has no persistent ledger effect. Non-paid ledger actions
        # can create or mutate a database outside the run directory even when
        # their names sound read-only. Keep them off this surface.
        action = (n.get('params') or {}).get('action')
        if op in PAID and action not in PAID[op] and (op, action) != ('model-text', 'profile-list'):
            errors.append(
                _error(
                    'structure',
                    node_id,
                    'PLAN_LEDGER_ACTION_UNSUPPORTED',
                    'this ledger action may access persistent state outside the run directory',
                    'use the explicitly authorized runtime operation outside the plan',
                )
            )
            continue
        params, bound = set(n.get('params') or ()), set(n.get('inputs') or ())
        replaced = sorted((params | bound) & {'operation'} | bound & ({'action'} | params))
        if op not in INTERNAL and replaced:
            errors.append(
                _error(
                    'structure',
                    node_id,
                    'PLAN_DISPATCH_REPLACED',
                    f'{replaced} would replace what these checks read: the operation, its action or a literal param',
                    'name the operation in op and its action in params, and bind only params the node leaves out',
                )
            )
        actual = effect_of(op, n.get('params'))
        if n.get('effects') != actual:
            errors.append(
                _error(
                    'structure',
                    node_id,
                    'PLAN_EFFECT_MISMATCH',
                    f'declared effects {n.get("effects")!r}, but {op} has effect {actual!r}',
                    f'declare effects {actual!r}',
                )
            )
        if (n.get('kind') == 'commit') != (actual == 'work'):
            errors.append(
                _error(
                    'structure',
                    node_id,
                    'PLAN_COMMIT_KIND_MISMATCH',
                    'only nodes that write the Work are commit nodes, and every such node is one',
                    'set kind to commit exactly when the operation writes the Work',
                )
            )
        if n.get('on_fail', 'stop') not in ON_FAIL:
            errors.append(
                _error(
                    'structure',
                    node_id,
                    'PLAN_ON_FAIL_INVALID',
                    f'on_fail {n["on_fail"]!r} is not carried out by any executor',
                    'set on_fail to stop: a failed node ends the run',
                )
            )
        if n.get('kind') == 'gate' and (n.get('gate') not in GATES or op != 'acceptance-gate'):
            errors.append(
                _error(
                    'structure',
                    node_id,
                    'PLAN_GATE_INVALID',
                    'a gate node runs acceptance-gate with gate A0-A6',
                    'set op and gate',
                )
            )
        expected = n.get('expect')
        if expected is not None and (
            op in INTERNAL or not isinstance(expected, dict) or set(expected) - set(n.get('outputs') or {})
        ):
            errors.append(
                _error(
                    'structure',
                    node_id,
                    'PLAN_EXPECT_INVALID',
                    'expect names declared outputs of a runtime operation',
                    'list only declared outputs in expect',
                )
            )
        for key, spec in (n.get('outputs') or {}).items():
            if not isinstance(spec, dict) or spec.get('type') not in TYPES:
                errors.append(
                    _error(
                        'type-flow',
                        node_id,
                        'PLAN_OUTPUT_TYPE_INVALID',
                        f'output {key!r} needs a type from {TYPES}',
                        'declare the output type',
                    )
                )
    return not errors


def check(plan):
    """Return a list of errors; an empty list means the plan may run."""
    errors = []
    if not _structure(plan, errors):
        return errors
    nodes = {n['id']: n for n in plan['nodes']}
    order, deps = _order(plan['nodes'], errors)
    if any(e['code'] == 'PLAN_CYCLE' for e in errors):
        return errors
    up = ancestors(deps)
    mode = plan['delivery_mode']

    # 1. delivery mode
    for n in plan['nodes']:
        render = n['op'] in RENDER_OPS
        if mode in ('ANALYZE', 'PLAN') and (n['kind'] == 'commit' or n['effects'] in ('work', 'paid') or render):
            errors.append(
                _error(
                    'delivery-mode',
                    n['id'],
                    'PLAN_WRITES_IN_READ_ONLY_MODE',
                    f'{mode} delivers an analysis or a plan, but {n["op"]} writes or renders',
                    'remove the node, or change the delivery mode only if the user asked for output',
                )
            )
        if mode == 'EDITABLE' and render and n.get('role') == 'deliverable':
            errors.append(
                _error(
                    'delivery-mode',
                    n['id'],
                    'PLAN_FINAL_EXPORT_IN_EDITABLE',
                    'EDITABLE delivers an editable project, not a final export',
                    'mark the render as a preview or remove it',
                )
            )

    # 2. frozen targets
    frozen = _scope(plan['frozen_targets'])
    for n in plan['nodes']:
        if n['effects'] not in ('work', 'run-dir', 'paid') or n.get('writes') is None:
            continue
        writes = _scope(n['writes'])
        for key in SCOPE_KEYS:
            hit = sorted(writes[key] & frozen[key])
            if hit:
                errors.append(
                    _error(
                        'frozen',
                        n['id'],
                        'PLAN_FROZEN_TARGET_WRITTEN',
                        f'writes frozen {key} {hit}',
                        'narrow the write scope to targets the user allowed',
                    )
                )
    for n in plan['nodes']:
        if n['kind'] == 'commit' and n.get('writes') is None:
            errors.append(
                _error(
                    'frozen',
                    n['id'],
                    'PLAN_WRITE_SCOPE_REQUIRED',
                    'a commit must declare what it writes',
                    'add writes with the authorized ids',
                )
            )

    # 3. type flow
    for n in plan['nodes']:
        for name, binding in (n.get('inputs') or {}).items():
            if (
                not isinstance(binding, dict)
                or not _REF.match(binding.get('ref', ''))
                or binding.get('type') not in TYPES
            ):
                errors.append(
                    _error(
                        'type-flow',
                        n['id'],
                        'PLAN_INPUT_INVALID',
                        f'input {name!r} needs {{"ref": "node.output", "type": ...}}',
                        'fix the binding',
                    )
                )
                continue
            source, key = _REF.match(binding['ref']).groups()
            if source not in nodes:
                continue
            declared = (nodes[source].get('outputs') or {}).get(key)
            if declared is None:
                errors.append(
                    _error(
                        'type-flow',
                        n['id'],
                        'PLAN_INPUT_OUTPUT_MISSING',
                        f'{binding["ref"]} is not an output of {source}',
                        'reference a declared output',
                    )
                )
            elif declared['type'] != binding['type']:
                errors.append(
                    _error(
                        'type-flow',
                        n['id'],
                        'PLAN_INPUT_TYPE_MISMATCH',
                        f'{name} expects {binding["type"]}, {binding["ref"]} is {declared["type"]}',
                        'connect an output of the expected type',
                    )
                )

        for key, ref in _bound_writes(n):
            m = _REF.match(ref)
            if not m or m.group(1) not in nodes or m.group(2) not in (nodes[m.group(1)].get('outputs') or {}):
                errors.append(
                    _error(
                        'type-flow',
                        n['id'],
                        'PLAN_WRITES_BINDING_INVALID',
                        f'writes.{key} is bound to {ref!r}, which is not a declared output',
                        'bind the write scope to the output of the node that located the target',
                    )
                )
        for key, value in (n.get('writes') or {}).items():
            if key not in SCOPE_KEYS or not (isinstance(value, list) or (isinstance(value, dict) and 'ref' in value)):
                errors.append(
                    _error(
                        'frozen',
                        n['id'],
                        'PLAN_WRITES_INVALID',
                        f'writes.{key} must be a list of ids or {{"ref": "node.output"}}',
                        f'use the keys {SCOPE_KEYS}',
                    )
                )

    # 4. single writer
    commits = [n['id'] for n in plan['nodes'] if n['kind'] == 'commit']
    for i, a in enumerate(commits):
        for b in commits[i + 1 :]:
            if a not in up[b] and b not in up[a]:
                errors.append(
                    _error(
                        'single-writer',
                        b,
                        'PLAN_PARALLEL_WRITERS',
                        f'commits {a} and {b} could run in parallel',
                        f'make {b} depend on {a}',
                    )
                )

    # 5. paid nodes
    for n in plan['nodes']:
        if n['effects'] != 'paid':
            continue
        paid = n.get('paid') or {}
        if not plan['budget']:
            errors.append(
                _error(
                    'paid',
                    n['id'],
                    'PLAN_PAID_WITHOUT_BUDGET',
                    'a paid node needs a plan budget',
                    'set budget from the confirmed request',
                )
            )
        if PAID_CONFIRMATION not in plan['confirmations']:
            errors.append(
                _error(
                    'paid',
                    n['id'],
                    'PLAN_PAID_NOT_CONFIRMED',
                    'paid generation was not confirmed',
                    'ask the user to confirm the cost first',
                )
            )
        if not paid.get('batch_rule') or not paid.get('idempotency_key'):
            errors.append(
                _error(
                    'paid',
                    n['id'],
                    'PLAN_PAID_RULES_MISSING',
                    'a paid node needs a batch rule and an idempotency key',
                    'submit two first and review them; key the request by its content',
                )
            )

    # 6. gate coverage
    gates = [n for n in plan['nodes'] if n['kind'] == 'gate']
    for n in plan['nodes']:
        writing = n['effects'] in ('work', 'paid') or n.get('role') == 'deliverable'  # whatever makes it
        if not writing:
            continue
        if not any(n['id'] in g.get('covers', ()) and n['id'] in up[g['id']] for g in gates):
            errors.append(
                _error(
                    'gate-coverage',
                    n['id'],
                    'PLAN_WRITE_NOT_GATED',
                    'no later gate node covers this write',
                    'add a gate that depends on it and lists it in covers',
                )
            )
    for g in gates:
        for covered in g.get('covers', ()):
            if covered not in nodes or covered not in up[g['id']]:
                errors.append(
                    _error(
                        'gate-coverage',
                        g['id'],
                        'PLAN_GATE_COVERS_NON_ANCESTOR',
                        f'covers {covered!r}, which does not run before it',
                        'depend on the covered node',
                    )
                )
    return errors


def order(plan):
    """Execution order of a checked plan (dependencies first, then list order)."""
    errors = []
    result, _ = _order(plan['nodes'], errors)
    if errors:
        raise ValueError(errors[0]['code'])
    return result


def dependencies(plan):
    """``{node id: set of node ids it waits for}`` of a checked plan (inputs, bound writes, ``after``)."""
    errors = []
    _, deps = _order(plan['nodes'], errors)
    if errors:
        raise ValueError(errors[0]['code'])
    return deps
