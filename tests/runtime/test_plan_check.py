"""plan-graph/1 static checks: one passing plan, then each check made to fail on purpose."""

import copy
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import operations  # noqa: E402
import plan_check  # noqa: E402

STORE = '/tmp/never-opened.sqlite'


def node(node_id, op, kind='mechanical', **extra):
    params = extra.pop('params', {})
    n = {
        'id': node_id,
        'op': op,
        'kind': kind,
        'params': params,
        'inputs': extra.pop('inputs', {}),
        'outputs': extra.pop('outputs', {}),
        'effects': plan_check.effect_of(op, params),
        'on_fail': 'stop',
    }
    n.update(extra)
    return n


def gate(node_id, name, covers, **extra):
    return node(
        node_id,
        'acceptance-gate',
        'gate',
        gate=name,
        covers=covers,
        params={'checks': [], 'values': {}},
        outputs={'result': {'from': 'result', 'type': 'gate-result'}},
        **extra,
    )


def ref(path, kind):
    return {'ref': path, 'type': kind}


def work_plan():
    """The Work spine the compiler emits, reduced to what the checks look at."""
    return {
        'schema': 'plan-graph/1',
        'trace_id': 't-1',
        'task_spec_sha256': '0' * 64,
        'template': 'test',
        'delivery_mode': 'REVISION',
        'frozen_targets': {'clip_ids': ['a'], 'caption_ids': [], 'audio_ids': ['music'], 'tracks': []},
        'budget': None,
        'confirmations': [],
        'nodes': [
            node(
                'read',
                'work-version',
                params={'action': 'read', 'store': STORE},
                outputs={
                    'version': {'from': 'result.version', 'type': 'work-version'},
                    'document': {'from': 'result.document', 'type': 'work-document'},
                },
            ),
            node(
                'locate',
                'locate',
                'judgment',
                inputs={'document': ref('read.document', 'work-document')},
                outputs={'clip_ids': {'from': 'result.clip_ids', 'type': 'json'}},
            ),
            node(
                'propose',
                'edit-propose',
                inputs={'document': ref('read.document', 'work-document')},
                writes={'clip_ids': {'ref': 'locate.clip_ids'}},
                outputs={'candidate': {'from': 'result.candidate', 'type': 'work-document'}},
            ),
            gate('gate_a3', 'A3', ['propose'], inputs={'candidate': ref('propose.candidate', 'work-document')}),
            node(
                'commit',
                'work-version',
                'commit',
                after=['gate_a3'],
                writes={'clip_ids': ['b']},
                params={'action': 'commit', 'store': STORE, 'author': 'agent', 'message': 'm'},
                inputs={'expected_version': ref('read.version', 'work-version')},
                outputs={'version': {'from': 'result.version', 'type': 'work-version'}},
            ),
            node(
                'render',
                'work-render',
                role='deliverable',
                params={'store': STORE},
                inputs={'expected_version': ref('commit.version', 'work-version')},
                outputs={'video': {'from': 'result.video', 'type': 'media-ref'}},
            ),
            gate('gate_a4', 'A4', ['commit', 'render'], inputs={'video': ref('render.video', 'media-ref')}),
        ],
    }


def codes(plan):
    return [e['code'] for e in plan_check.check(plan)]


def find(plan, node_id):
    return next(n for n in plan['nodes'] if n['id'] == node_id)


def test_work_spine_passes_all_six_checks_and_orders_dependencies_first():
    plan = work_plan()
    assert plan_check.check(plan) == []
    order = plan_check.order(plan)
    assert order.index('locate') < order.index('propose') < order.index('gate_a3') < order.index('commit')
    assert order.index('commit') < order.index('render') < order.index('gate_a4')


def test_errors_name_check_node_code_and_fix():
    plan = work_plan()
    find(plan, 'commit')['writes'] = {'clip_ids': ['a']}
    [error] = plan_check.check(plan)
    assert error['check'] == 'frozen' and error['node'] == 'commit' and error['code'] == 'PLAN_FROZEN_TARGET_WRITTEN'
    assert error['message'] and error['fix']


@pytest.mark.parametrize('mode', ['ANALYZE', 'PLAN'])
def test_read_only_modes_hold_no_commit_or_render(mode):
    plan = work_plan()
    plan['delivery_mode'] = mode
    found = codes(plan)
    assert found.count('PLAN_WRITES_IN_READ_ONLY_MODE') == 2  # commit and render


def test_editable_mode_refuses_a_deliverable_render_but_allows_a_preview():
    plan = work_plan()
    plan['delivery_mode'] = 'EDITABLE'
    assert codes(plan) == ['PLAN_FINAL_EXPORT_IN_EDITABLE']
    find(plan, 'render')['role'] = 'preview'
    assert codes(plan) == []


@pytest.mark.parametrize('op', ['screen-focus', 'style-recipe-preview', 'audio-envelope', 'tts-macos'])
def test_every_operation_that_makes_something_to_watch_or_hear_is_a_render(op):
    def plan(mode, **extra):
        made = node('make', op, **extra)
        return {**work_plan(), 'delivery_mode': mode, 'frozen_targets': {}, 'nodes': [made]}

    for mode in ('ANALYZE', 'PLAN'):
        assert codes(plan(mode)) == ['PLAN_WRITES_IN_READ_ONLY_MODE']
    assert codes(plan('EDITABLE', role='preview')) == []
    assert 'PLAN_FINAL_EXPORT_IN_EDITABLE' in codes(plan('EDITABLE', role='deliverable'))
    assert codes(plan('PRODUCE', role='deliverable')) == ['PLAN_WRITE_NOT_GATED']


def test_a_deliverable_needs_a_gate_whatever_operation_makes_it():
    plan = {**work_plan(), 'frozen_targets': {}, 'nodes': [node('stills', 'frame-extract', role='deliverable')]}
    assert codes(plan) == ['PLAN_WRITE_NOT_GATED']


def test_the_render_set_names_real_operations_and_leaves_no_media_operation_unplaced():
    """A new operation that runs FFmpeg or writes pictures has to be placed on one side or the other."""
    evidence = {
        'audio-extract',
        'color-consistency-check',
        'color-profile-scan',
        'color-reference-fit',
        'frame-extract',
        'media-qc',
        'media-signal-scan',
        'speech-transcribe-local',
        'still-color-normalize',  # makes a still ready for a render
    }
    makes = {o.name for o in operations.OPERATIONS if {'ffmpeg', 'Pillow', 'say'} & set(o.requirements)}
    assert plan_check.RENDER_OPS <= plan_check.runtime_operations()
    assert makes - plan_check.RENDER_OPS == evidence


def test_commit_without_declared_writes_is_refused():
    plan = work_plan()
    del find(plan, 'commit')['writes']
    assert codes(plan) == ['PLAN_WRITE_SCOPE_REQUIRED']


def test_bound_writes_must_name_a_declared_output_and_count_as_dependencies():
    plan = work_plan()
    find(plan, 'propose')['writes'] = {'clip_ids': {'ref': 'locate.not_there'}}
    assert 'PLAN_WRITES_BINDING_INVALID' in codes(plan)
    plan = work_plan()
    find(plan, 'propose')['writes'] = {'clips': ['b']}
    assert 'PLAN_WRITES_INVALID' in codes(plan)
    plan = work_plan()
    find(plan, 'propose')['inputs'] = {}  # only the writes binding links propose to locate
    assert plan_check.check(plan) == []
    order = plan_check.order(plan)
    assert order.index('locate') < order.index('propose')


def test_type_flow_catches_missing_outputs_mismatched_types_and_unknown_nodes():
    plan = work_plan()
    find(plan, 'commit')['inputs']['expected_version'] = ref('read.versions', 'work-version')
    assert 'PLAN_INPUT_OUTPUT_MISSING' in codes(plan)
    plan = work_plan()
    find(plan, 'commit')['inputs']['expected_version'] = ref('read.document', 'work-version')
    assert 'PLAN_INPUT_TYPE_MISMATCH' in codes(plan)
    plan = work_plan()
    find(plan, 'commit')['inputs']['expected_version'] = ref('ghost.version', 'work-version')
    assert 'PLAN_DEPENDENCY_UNKNOWN' in codes(plan)
    plan = work_plan()
    find(plan, 'commit')['inputs']['expected_version'] = 'read.version'
    assert 'PLAN_INPUT_INVALID' in codes(plan)


def test_two_commits_must_lie_on_one_chain():
    plan = work_plan()
    second = copy.deepcopy(find(plan, 'commit'))
    second['id'] = 'commit_2'
    plan['nodes'].append(second)
    plan['nodes'].append(gate('gate_2', 'A4', ['commit_2'], after=['commit_2']))
    assert codes(plan) == ['PLAN_PARALLEL_WRITERS']
    second['after'] = ['commit']
    assert codes(plan) == []


def test_paid_node_needs_budget_confirmation_batch_rule_and_idempotency_key():
    plan = work_plan()
    plan['nodes'].append(node('generate', 'generation-task', params={'action': 'submit'}))
    plan['nodes'].append(gate('gate_paid', 'A4', ['generate'], after=['generate']))
    assert set(codes(plan)) == {'PLAN_PAID_WITHOUT_BUDGET', 'PLAN_PAID_NOT_CONFIRMED', 'PLAN_PAID_RULES_MISSING'}
    plan['budget'] = {'credits': 10}
    plan['confirmations'] = [plan_check.PAID_CONFIRMATION]
    find(plan, 'generate')['paid'] = {'batch_rule': 'two first', 'idempotency_key': 'k'}
    assert codes(plan) == []


def test_every_write_needs_a_later_gate_that_covers_it():
    plan = work_plan()
    find(plan, 'gate_a4')['covers'] = ['render']
    assert codes(plan) == ['PLAN_WRITE_NOT_GATED']
    plan = work_plan()
    find(plan, 'gate_a3')['covers'] = ['propose', 'commit']  # commit runs after this gate
    assert codes(plan) == ['PLAN_GATE_COVERS_NON_ANCESTOR']


def test_structure_errors_unknown_operation_effects_kind_and_cycle():
    plan = work_plan()
    find(plan, 'locate')['op'] = 'mind-reading'
    assert codes(plan) == ['PLAN_OPERATION_UNKNOWN']
    plan = work_plan()
    find(plan, 'read')['effects'] = 'work'
    assert codes(plan) == ['PLAN_EFFECT_MISMATCH']
    plan = work_plan()
    find(plan, 'commit')['kind'] = 'mechanical'
    assert 'PLAN_COMMIT_KIND_MISMATCH' in codes(plan)
    plan = work_plan()
    find(plan, 'read')['after'] = ['commit']
    assert 'PLAN_CYCLE' in codes(plan)
    with pytest.raises(ValueError):
        plan_check.order(plan)
    plan = work_plan()
    find(plan, 'read')['expect'] = {'nothing': 1}
    assert codes(plan) == ['PLAN_EXPECT_INVALID']
    for policy in ('retry', 'replan', 'escalate', 'degrade', 'ignore', None):
        plan = work_plan()
        find(plan, 'read')['on_fail'] = policy
        assert codes(plan) == ['PLAN_ON_FAIL_INVALID'], policy
    assert codes({'schema': 'plan-graph/0'}) == ['PLAN_SCHEMA_UNSUPPORTED']
    plan = work_plan()
    del plan['budget']
    assert codes(plan) == ['PLAN_FIELD_MISSING']


def test_effects_come_from_the_operation_not_from_the_plan():
    assert plan_check.effect_of('work-version', {'action': 'read'}) == 'read'
    assert plan_check.effect_of('work-version', {'action': 'commit'}) == 'work'
    assert plan_check.effect_of('work-delivery', {'action': 'select'}) == 'work'
    assert plan_check.effect_of('model-text', {'action': 'send-once'}) == 'paid'
    assert plan_check.effect_of('model-text-deepseek', {'action': 'send-once'}) == 'paid'
    assert plan_check.effect_of('work-variant-create', {}) == 'work'
    assert plan_check.effect_of('media-inspect', {}) == 'read'
    assert plan_check.effect_of('work-render', {}) == 'run-dir'
    assert plan_check.effect_of('edit-propose', {}) == 'run-dir'
    import plan_executor
    import plan_material

    # every executor node is one the executor implements: a judgment, a gate, edit-propose or a table entry
    assert plan_check.INTERNAL.keys() == (
        {'edit-propose', 'acceptance-gate', 'choose', 'locate', 'resolve-scenario', 'select'}
        | set(plan_executor.INTERNAL)
    )
    assert {op: plan_check.effect_of(op, {}) for op in plan_material.NODES} == plan_material.EFFECTS


def test_nothing_may_replace_what_the_checks_read():
    for change in (
        lambda n: n['params'].update(operation='work-delivery'),
        lambda n: n['inputs'].update(operation=ref('read.version', 'work-version')),
        lambda n: n['inputs'].update(action=ref('read.version', 'work-version')),
        lambda n: n['inputs'].update(store=ref('read.version', 'work-version')),  # the store was given literally
    ):
        plan = work_plan()
        change(find(plan, 'commit'))
        assert codes(plan) == ['PLAN_DISPATCH_REPLACED']


def test_every_operation_that_writes_a_store_or_costs_money_is_known_to_the_checks():
    import operations

    paid = {o.name for o in operations.OPERATIONS if 'paid-provider' in o.effects}
    assert paid == set(plan_check.PAID)
    # Batches and ledgers keep their own records; they never write a Work.
    ledgers = paid | {'work-batch-render'}
    stores = {o.name for o in operations.OPERATIONS if 'writes-store' in o.effects}
    assert stores - ledgers == set(plan_check.WORK_WRITES) | plan_check.NEW_WORKS


@pytest.mark.parametrize('mode', ['ANALYZE', 'PLAN', 'PRODUCE'])
@pytest.mark.parametrize(
    'op,action',
    [
        ('generation-task', action)
        for action in (
            'budget-create',
            'task-create',
            'task-read',
            'task-events',
            'billing-events',
            'billing-record',
            'output-attempts',
            'output-attempt-begin',
            'output-attempt-fail',
            'poll',
            'cancel',
            'result-record',
            'review-record',
            'adoption-gate',
        )
    ]
    + [
        (op, action)
        for op in ('model-text', 'model-text-deepseek')
        for action in ('budget-create', 'prepare', 'read', 'result', 'settle-cost')
    ],
)
def test_plan_rejects_nonpaid_ledger_actions(op, action, mode):
    plan = work_plan()
    plan['delivery_mode'] = mode
    plan['frozen_targets'] = {'clip_ids': [], 'caption_ids': [], 'audio_ids': [], 'tracks': []}
    plan['nodes'] = [node('ledger', op, params={'action': action, 'store': STORE})]
    assert codes(plan) == ['PLAN_LEDGER_ACTION_UNSUPPORTED']


def test_plan_allows_model_profile_listing_without_ledger():
    plan = work_plan()
    plan['delivery_mode'] = 'ANALYZE'
    plan['nodes'] = [node('profiles', 'model-text', params={'action': 'profile-list'})]
    assert codes(plan) == []
