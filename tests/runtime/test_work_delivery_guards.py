"""Work delivery selection: append-only events, CAS guards and evidence re-checks.

The receipt and binding below are hand-built to the strict-audio-freeze shapes.
They exercise the delivery checks only; they are not a freeze run and say nothing
about listening quality or publishability.
"""

from contextlib import closing
import copy
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import delivery_ops  # noqa: E402
import editing_runtime as rt  # noqa: E402
import work_ops  # noqa: E402
from tool_identity import inspect_tool  # noqa: E402

FFMPEG, FFPROBE = shutil.which('ffmpeg'), shutil.which('ffprobe')
pytestmark = pytest.mark.skipif(not (FFMPEG and FFPROBE), reason='ffmpeg and ffprobe are needed for tool identity')

DOC = {
    'schema': 'work-document/1',
    'plan': {'clips': [], 'sources': {}},
    'captions': {},
    'caption_style': None,
    'audio_tracks': {},
    'style_bindings': {},
    'notes': {'manual': 'v1'},
}
DECISION = {'actor': 'human', 'reason': 'picked after review', 'review_refs': []}


def ref(path):
    path = Path(path)
    return {'path': str(path), 'sha256': rt.sha256(path)}


def write(path, value):
    Path(path).write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    return ref(path)


def head(store):
    with closing(work_ops.connect(store)) as db:
        current = work_ops.load(db)
    return {k: current[k] for k in ('work_id', 'sequence', 'version', 'document_sha256')}


def advance(store, note):
    with closing(work_ops.connect(store)) as db, db:
        current = work_ops.load(db)
        doc = copy.deepcopy(current['document'])
        doc['notes']['manual'] = note
        work_ops.append(db, current, doc, 'commit', 'test edit', 'human', {})


@pytest.fixture
def store(tmp_path, monkeypatch):
    # Real init path and schema; document validation needs probed media and is not under test here.
    monkeypatch.setattr(work_ops, 'validate_document', lambda doc, tools: None)
    path = tmp_path / 'work.sqlite'
    work_ops.work_version(
        {
            'operation': 'work-version',
            'action': 'init',
            'store': str(path),
            'work_id': 'w1',
            'document': DOC,
            'message': 'init',
            'author': 'human',
        },
        tmp_path,
        None,
    )
    return path


def evidence(store, folder, **overrides):
    """Receipt/binding pair plus the run folder files the check re-reads."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    now = head(store)
    media = folder / 'final.mp4'
    media.write_bytes(b'not-a-real-mp4:' + folder.name.encode())
    script = write(folder / 'script.json', {'lines': ['一']})
    tools = {'ffmpeg': ref(FFMPEG), 'ffprobe': ref(FFPROBE)}
    request = {'work': {'store': str(store), 'expected_version': now['version']}, 'tools': tools}
    request.update(overrides.pop('request', {}))
    write(folder / 'request.json', request)
    write(folder / 'commands.json', [])
    chains = {
        name: {'identity_sha256': inspect_tool(tools[name]['path'], run_version=False)['identity_sha256']}
        for name in ('ffmpeg', 'ffprobe')
    }
    request_sha256 = delivery_ops._strict_request_sha256(request)
    binding = {
        'schema': 'strict-work-delivery-binding/1',
        'request_sha256': request_sha256,
        'script': script,
        'media': ref(media),
        'current_at_finish': True,
        'work_history_changed': False,
        'verification': {'status': 'PASSED_EXACT_DECLARED_MEDIA_CONSTRAINTS'},
        'store': str(store),
        **now,
        'baseline': None,
        'tool_chains': chains,
    }
    binding.update(overrides.pop('binding', {}))
    binding_ref = write(folder / 'binding.json', binding)
    receipt = {
        'schema': 'strict-audio-freeze-receipt/1',
        'status': 'SUCCEEDED',
        'operation': 'create',
        'work_delivery_binding': binding_ref,
        'request_sha256': request_sha256,
        'script': script,
        'media': ref(media),
        'work_at_finish': {'store': str(store), **now, 'baseline': None},
        'tool_chains': chains,
    }
    receipt.update(overrides.pop('receipt', {}))
    assert not overrides
    return write(folder / 'receipt.json', receipt), binding_ref


def call(store, action, **fields):
    return delivery_ops.execute({'operation': 'work-delivery', 'action': action, 'store': str(store), **fields})


def mutate(store, action, expected_event_id, **fields):
    return call(
        store,
        action,
        expected_version=head(store)['version'],
        expected_event_id=expected_event_id,
        decision=DECISION,
        **fields,
    )


def events(store):
    with closing(sqlite3.connect(store)) as db:
        return [row[0] for row in db.execute('SELECT action FROM delivery_events ORDER BY event_id')]


def test_fresh_store_falls_back_to_render(store):
    result = call(store, 'read')
    assert result['mode'] == 'RENDER_FALLBACK' and result['reason'] == 'NO_CURRENT_SELECTION'
    assert result['event_id'] is None and result['work'] == head(store)


def test_select_clear_restore_is_append_only(store, tmp_path):
    receipt, binding = evidence(store, tmp_path / 'run1')
    chosen = mutate(store, 'select', None, receipt=receipt, binding=binding)
    assert chosen['event_id'] == 1 and chosen['mode'] == 'STRICT_MEDIA_TECHNICAL_CANDIDATE'
    assert chosen['publishable'] is False and chosen['history_preserved'] is True
    read = call(store, 'read')
    assert read['mode'] == 'STRICT_MEDIA_TECHNICAL_CANDIDATE' and read['media'] == chosen['media']
    assert read['review_status'] == 'NOT_VERIFIED_BY_THIS_OPERATION'

    cleared = mutate(store, 'clear', 1)
    assert cleared['event_id'] == 2 and cleared['mode'] == 'RENDER_FALLBACK'
    assert call(store, 'read')['reason'] == 'NO_CURRENT_SELECTION'

    restored = mutate(store, 'restore', 2, target_event_id=1)
    assert restored['event_id'] == 3 and restored['target_event_id'] == 1
    assert call(store, 'read')['media'] == chosen['media']
    assert events(store) == ['select', 'clear', 'restore']


@pytest.mark.parametrize(
    'target,code',
    [
        (2, 'DELIVERY_RESTORE_TARGET_INVALID'),
        (99, 'DELIVERY_RESTORE_TARGET_INVALID'),
        (0, 'DELIVERY_RESTORE_TARGET_REQUIRED'),
    ],
)
def test_restore_needs_a_real_selection_event(store, tmp_path, target, code):
    receipt, binding = evidence(store, tmp_path / 'run1')
    mutate(store, 'select', None, receipt=receipt, binding=binding)
    mutate(store, 'clear', 1)
    with pytest.raises(rt.ContractError, match=code):
        mutate(store, 'restore', 2, target_event_id=target)
    assert events(store) == ['select', 'clear']


def test_compare_and_swap_guards(store, tmp_path):
    receipt, binding = evidence(store, tmp_path / 'run1')
    with pytest.raises(rt.ContractError, match='WORK_VERSION_CONFLICT'):
        call(
            store,
            'select',
            expected_version='0' * 64,
            expected_event_id=None,
            receipt=receipt,
            binding=binding,
            decision=DECISION,
        )
    mutate(store, 'select', None, receipt=receipt, binding=binding)
    with pytest.raises(rt.ContractError, match='DELIVERY_SELECTION_CONFLICT'):
        mutate(store, 'clear', None)
    for bad in (0, True, '1'):
        with pytest.raises(rt.ContractError, match='DELIVERY_EVENT_ID_INVALID'):
            mutate(store, 'clear', bad)
    assert events(store) == ['select']


@pytest.mark.parametrize(
    'decision,code',
    [
        ({'actor': 'robot', 'reason': 'x', 'review_refs': []}, 'DELIVERY_DECISION_REQUIRED'),
        ({'actor': 'agent', 'reason': '  ', 'review_refs': []}, 'DELIVERY_DECISION_REQUIRED'),
        ({'actor': 'agent', 'reason': 'x', 'review_refs': 'none'}, 'DELIVERY_REVIEW_REFS_INVALID'),
        ({'actor': 'agent', 'reason': 'x'}, 'MISSING_FIELDS: review_refs'),
    ],
)
def test_decision_is_explicit(store, decision, code):
    with pytest.raises(rt.ContractError, match=code):
        call(store, 'clear', expected_version=head(store)['version'], expected_event_id=None, decision=decision)
    assert call(store, 'read')['event_id'] is None


@pytest.mark.parametrize(
    'overrides,code',
    [
        ({'receipt': {'status': 'FAILED'}}, 'DELIVERY_RECEIPT_NOT_SUCCESS'),
        ({'binding': {'verification': {'status': 'NOT_RUN'}}}, 'DELIVERY_BINDING_INVALID'),
        ({'binding': {'current_at_finish': False}}, 'DELIVERY_BINDING_INVALID'),
        ({'binding': {'sequence': 7}}, 'DELIVERY_WORK_CONFLICT'),
        (
            {'receipt': {'tool_chains': {'ffmpeg': {'identity_sha256': '0' * 64}}}},
            'DELIVERY_TOOL_CHAIN_MISSING_OR_DIFFERENT',
        ),
        (
            {
                'binding': {
                    'tool_chains': {'ffmpeg': {'identity_sha256': '0' * 64}, 'ffprobe': {'identity_sha256': '0' * 64}}
                },
                'receipt': {
                    'tool_chains': {'ffmpeg': {'identity_sha256': '0' * 64}, 'ffprobe': {'identity_sha256': '0' * 64}}
                },
            },
            'DELIVERY_TOOL_CHAIN_CHANGED: ffmpeg',
        ),
        ({'request': {'work': {'store': '/elsewhere.sqlite', 'expected_version': 'x'}}}, 'DELIVERY_REQUEST_MISMATCH'),
    ],
)
def test_select_rechecks_the_evidence(store, tmp_path, overrides, code):
    receipt, binding = evidence(store, tmp_path / 'run1', **overrides)
    with pytest.raises(rt.ContractError, match=code):
        mutate(store, 'select', None, receipt=receipt, binding=binding)
    assert call(store, 'read')['event_id'] is None, 'a refused select leaves no event'


def test_select_refuses_a_binding_the_receipt_does_not_name(store, tmp_path):
    receipt, _ = evidence(store, tmp_path / 'run1')
    _, other = evidence(store, tmp_path / 'run2')
    with pytest.raises(rt.ContractError, match='DELIVERY_BINDING_RECEIPT_MISMATCH'):
        mutate(store, 'select', None, receipt=receipt, binding=other)


def test_select_needs_the_run_folder_evidence(store, tmp_path):
    receipt, binding = evidence(store, tmp_path / 'run1')
    (tmp_path / 'run1' / 'commands.json').unlink()
    with pytest.raises(rt.ContractError, match='DELIVERY_EVIDENCE_INCOMPLETE'):
        mutate(store, 'select', None, receipt=receipt, binding=binding)


def test_read_falls_back_when_work_moves_or_media_changes(store, tmp_path):
    receipt, binding = evidence(store, tmp_path / 'run1')
    chosen = mutate(store, 'select', None, receipt=receipt, binding=binding)
    Path(chosen['media']['path']).write_bytes(b'replaced after selection')
    broken = call(store, 'read')
    assert broken['mode'] == 'RENDER_FALLBACK' and broken['reason'].startswith(
        'SELECTION_INVALID: SOURCE_HASH_MISMATCH'
    )
    advance(store, 'v2')
    stale = call(store, 'read')
    assert stale['mode'] == 'RENDER_FALLBACK' and stale['reason'] == 'SELECTION_STALE_WORK_HEAD'
    assert stale['event_id'] == 1


def test_restore_rechecks_against_the_current_work_head(store, tmp_path):
    receipt, binding = evidence(store, tmp_path / 'run1')
    mutate(store, 'select', None, receipt=receipt, binding=binding)
    mutate(store, 'clear', 1)
    advance(store, 'v2')
    with pytest.raises(rt.ContractError, match='DELIVERY_WORK_CONFLICT'):
        mutate(store, 'restore', 2, target_event_id=1)


def test_busy_store_is_reported_not_waited_on(store):
    with closing(sqlite3.connect(store)) as other:
        other.execute('BEGIN IMMEDIATE')
        version = head(store)['version']
        with pytest.raises(rt.ContractError, match='WORK_BUSY'):
            call(store, 'clear', expected_version=version, expected_event_id=None, decision=DECISION)
        other.rollback()
    assert mutate(store, 'clear', None)['event_id'] == 1


@pytest.mark.parametrize(
    'request_,code',
    [
        ({'action': 'delete'}, 'DELIVERY_ACTION_UNSUPPORTED'),
        ({'action': 'read', 'store': 'relative.sqlite'}, 'ABSOLUTE_STORE_PATH_REQUIRED'),
        ({'action': 'read', 'extra': 1}, 'UNKNOWN_FIELDS: extra'),
        ({'operation': 'work-read'}, 'UNSUPPORTED_OPERATION'),
    ],
)
def test_request_shape(store, request_, code):
    request = {'operation': 'work-delivery', 'action': 'read', 'store': str(store), **request_}
    with pytest.raises(rt.ContractError, match=code):
        delivery_ops.execute(request)


def test_runtime_dispatches_work_delivery(store, tmp_path):
    result = rt.execute({'operation': 'work-delivery', 'action': 'read', 'store': str(store)}, tmp_path, None)
    assert result['mode'] == 'RENDER_FALLBACK'
