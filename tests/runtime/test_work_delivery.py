"""work-delivery: append-only selection of a verified strict-media delivery for a Work head.

The strict-audio-freeze receipt and binding here are synthetic but
self-consistent fixtures, built the way that helper writes them. They prove
the selection ledger's checks and fallbacks; no media was rendered or
listened to, and a selection is never publication approval.
"""

import json
import shutil

import pytest

import synthetic_media as sm
from delivery_ops import _strict_request_sha256
from tool_identity import inspect_tool

DECISION = {'actor': 'agent', 'reason': 'synthetic technical candidate', 'review_refs': []}


@pytest.fixture
def run(tmp_path):
    return sm.Runner(tmp_path, sm.tools())


@pytest.fixture
def work(tmp_path, run):
    video = sm.colour_video(tmp_path / 'main.mkv', 2, audio='sine')
    store = tmp_path / 'work.sqlite'
    run.ok(
        {
            'operation': 'work-version',
            'action': 'init',
            'store': str(store),
            'work_id': 'w1',
            'document': sm.work_document(video),
            'message': 'synthetic',
            'author': 'agent',
        }
    )
    head = run.ok({'operation': 'work-delivery', 'action': 'read', 'store': str(store)})['work']
    return {'folder': tmp_path, 'store': store, 'head': head}


def strict_evidence(work, name='delivery', verification='PASSED_EXACT_DECLARED_MEDIA_CONSTRAINTS', chains=None):
    folder = work['folder'] / name
    folder.mkdir()
    head, store = work['head'], str(work['store'])
    tools = {tool: sm.ref(shutil.which(tool)) for tool in ('ffmpeg', 'ffprobe')}
    chains = chains or {
        tool: {'identity_sha256': inspect_tool(tools[tool]['path'], run_version=False)['identity_sha256']}
        for tool in tools
    }
    request = {'work': {'store': store, 'expected_version': head['version']}, 'tools': tools}
    (folder / 'request.json').write_text(json.dumps(request), encoding='utf-8')
    (folder / 'commands.json').write_text('[]', encoding='utf-8')
    media = sm.colour_video(folder / 'delivery.mkv', 1, colour='green', audio='sine')
    script = sm.write_json(folder / 'script.json', {'note': 'synthetic declared script'})
    baseline = {'note': 'synthetic baseline'}
    binding = sm.write_json(
        folder / 'binding.json',
        {
            'schema': 'strict-work-delivery-binding/1',
            'request_sha256': _strict_request_sha256(request),
            'script': script,
            'media': sm.ref(media),
            'current_at_finish': True,
            'work_history_changed': False,
            'verification': {'status': verification},
            'store': store,
            'baseline': baseline,
            'tool_chains': chains,
            **{key: head[key] for key in ('work_id', 'sequence', 'version', 'document_sha256')},
        },
    )
    receipt = sm.write_json(
        folder / 'receipt.json',
        {
            'schema': 'strict-audio-freeze-receipt/1',
            'status': 'SUCCEEDED',
            'operation': 'create',
            'work_delivery_binding': binding,
            'request_sha256': _strict_request_sha256(request),
            'script': script,
            'media': sm.ref(media),
            'tool_chains': chains,
            'work_at_finish': {**head, 'store': store, 'baseline': baseline},
        },
    )
    return {'receipt': receipt, 'binding': binding, 'media': media}


def select(work, evidence, expected_event_id=None, expected_version=None):
    return {
        'operation': 'work-delivery',
        'action': 'select',
        'store': str(work['store']),
        'expected_version': expected_version or work['head']['version'],
        'expected_event_id': expected_event_id,
        'receipt': evidence['receipt'],
        'binding': evidence['binding'],
        'decision': DECISION,
    }


def read(run, work):
    return run.ok({'operation': 'work-delivery', 'action': 'read', 'store': str(work['store'])})


def test_no_selection_falls_back_to_render(work, run):
    state = read(run, work)
    assert state['mode'] == 'RENDER_FALLBACK' and state['reason'] == 'NO_CURRENT_SELECTION'
    assert state['event_id'] is None and state['work']['sequence'] == 1


def test_select_clear_and_restore_keep_history(work, run):
    evidence = strict_evidence(work)
    selected = run.ok(select(work, evidence))
    assert selected['event_id'] == 1 and selected['mode'] == 'STRICT_MEDIA_TECHNICAL_CANDIDATE'
    assert selected['publishable'] is False and selected['history_preserved'] is True
    state = read(run, work)
    assert state['mode'] == 'STRICT_MEDIA_TECHNICAL_CANDIDATE' and state['media'] == sm.ref(evidence['media'])
    assert state['review_status'] == 'NOT_VERIFIED_BY_THIS_OPERATION'

    cleared = run.ok(
        {
            'operation': 'work-delivery',
            'action': 'clear',
            'store': str(work['store']),
            'expected_version': work['head']['version'],
            'expected_event_id': 1,
            'decision': DECISION,
        }
    )
    assert cleared['event_id'] == 2 and cleared['mode'] == 'RENDER_FALLBACK'
    assert read(run, work)['reason'] == 'NO_CURRENT_SELECTION'

    restored = run.ok(
        {
            'operation': 'work-delivery',
            'action': 'restore',
            'store': str(work['store']),
            'expected_version': work['head']['version'],
            'expected_event_id': 2,
            'target_event_id': 1,
            'decision': DECISION,
        }
    )
    assert restored['event_id'] == 3 and restored['target_event_id'] == 1
    assert read(run, work)['mode'] == 'STRICT_MEDIA_TECHNICAL_CANDIDATE'


def test_changed_media_after_selection_falls_back(work, run):
    evidence = strict_evidence(work)
    run.ok(select(work, evidence))
    evidence['media'].write_bytes(evidence['media'].read_bytes() + b'\0')
    state = read(run, work)
    assert state['mode'] == 'RENDER_FALLBACK' and state['reason'].startswith('SELECTION_INVALID: SOURCE_HASH_MISMATCH')


def test_select_rejections(work, run):
    evidence = strict_evidence(work)
    run.fails(select(work, evidence, expected_version='0' * 64), 'WORK_VERSION_CONFLICT')
    run.fails(select(work, evidence, expected_event_id=4), 'DELIVERY_SELECTION_CONFLICT')
    failing = strict_evidence(work, name='unverified', verification='FAILED')
    run.fails(select(work, failing), 'DELIVERY_BINDING_INVALID')
    other = strict_evidence(work, name='other-binding')
    mixed = dict(evidence, binding=other['binding'])
    run.fails(select(work, mixed), 'DELIVERY_BINDING_RECEIPT_MISMATCH')
    changed = strict_evidence(
        work,
        name='other-tools',
        chains={'ffmpeg': {'identity_sha256': '0' * 64}, 'ffprobe': {'identity_sha256': '0' * 64}},
    )
    run.fails(select(work, changed), 'DELIVERY_TOOL_CHAIN_CHANGED: ffmpeg')
    request = select(work, evidence)
    request['decision'] = {'actor': 'robot', 'reason': 'x', 'review_refs': []}
    run.fails(request, 'DELIVERY_DECISION_REQUIRED')
    # No rejected request appended an event.
    assert read(run, work)['event_id'] is None


def test_restore_and_action_rejections(work, run):
    restore = {
        'operation': 'work-delivery',
        'action': 'restore',
        'store': str(work['store']),
        'expected_version': work['head']['version'],
        'expected_event_id': None,
        'target_event_id': 1,
        'decision': DECISION,
    }
    run.fails(restore, 'DELIVERY_RESTORE_TARGET_REQUIRED')
    run.fails(
        {'operation': 'work-delivery', 'action': 'publish', 'store': str(work['store'])}, 'DELIVERY_ACTION_UNSUPPORTED'
    )
    run.fails(
        {'operation': 'work-delivery', 'action': 'read', 'store': 'relative.sqlite'}, 'ABSOLUTE_STORE_PATH_REQUIRED'
    )
