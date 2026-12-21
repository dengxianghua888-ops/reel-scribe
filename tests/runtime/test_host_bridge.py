"""host-bridge through the shared runtime: a pure mapping between Work states and a neutral host snapshot.

No editor is driven. The snapshots stand in for what a concrete adapter would
read; host writes stay PREPARED_ONLY until an adapter performs an atomic CAS.
"""

import copy

import pytest

import synthetic_media as sm
from host_bridge import _digest


def document(captions=None, clips=None):
    clips = clips or [
        {'id': 'one', 'source_id': 'main', 'start': 0, 'end': 2, 'gain_db': 0},
        {'id': 'two', 'source_id': 'main', 'start': 3, 'end': 4, 'gain_db': 0},
    ]
    return {
        'schema': 'work-document/1',
        'plan': {
            'schema': 'execution-plan/1',
            'fps': '25',
            'width': 64,
            'height': 36,
            'fit': 'contain',
            'sources': {'main': {'path': '/media/main.mkv', 'sha256': 'a' * 64}},
            'clips': clips,
        },
        'captions': captions or {},
        'caption_style': None,
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {},
    }


def state(doc, sequence=1, work_id='w1'):
    digest = _digest(doc)
    return {
        'work_id': work_id,
        'sequence': sequence,
        'document_sha256': digest,
        'document': doc,
        'version': _digest({'work_id': work_id, 'sequence': sequence, 'document_sha256': digest}),
    }


def scope(**granted):
    value = {
        'settings': [],
        'sources': [],
        'clips': [],
        'captions': [],
        'audio_tracks': [],
        'style_bindings': [],
        'notes': [],
        'visual_layers': [],
        'clip_order': False,
        'caption_style': False,
        'evidence_protection': False,
    }
    value.update(granted)
    return value


@pytest.fixture
def run(tmp_path):
    return sm.Runner(tmp_path, sm.tools())


def bridge(run, action, **fields):
    return run.ok({'operation': 'host-bridge', 'action': action, **fields})


def test_export_then_import_is_a_complete_roundtrip(run):
    base = state(document())
    snapshot = bridge(run, 'export', work_state=base, project_id='p1', host_revision='r1')
    assert snapshot['sync_status'] == 'MATCHED_WORK'
    assert snapshot['mapped']['clip_order'] == ['one', 'two']
    imported = bridge(run, 'import', snapshot=snapshot)
    assert imported['document'] == base['document'] and imported['document_sha256'] == base['document_sha256']
    assert imported['complete_host_roundtrip'] is True


def test_patch_preview_and_rebase_over_a_disjoint_host_edit(run):
    base = state(document())
    snapshot = bridge(run, 'export', work_state=base, project_id='p1', host_revision='r1')
    edited = document(captions={'c1': {'clip_id': 'one', 'start': 0, 'end': 1, 'text': 'Hello'}})
    target = state(edited, sequence=2)
    patch = bridge(run, 'prepare-patch', base_snapshot=snapshot, target_work_state=target, scope=scope(captions=['c1']))
    assert patch['host_write_status'] == 'PREPARED_ONLY_REQUIRES_ADAPTER_CAS'
    assert [(op['section'], op['id'], op['before_exists']) for op in patch['operations']] == [('captions', 'c1', False)]
    preview = bridge(run, 'preview-patch', current_snapshot=snapshot, patch=patch, new_host_revision='r2')
    assert preview['sync_status'] == 'MATCHED_WORK' and preview['work_ref'] == patch['target_work_ref']

    # A host-side note on an unrelated key advances the revision without touching the patched caption.
    host_edit = copy.deepcopy(snapshot)
    host_edit['host_revision'] = 'r1b'
    host_edit['mapped']['notes']['host'] = 'manual note'
    run.fails(
        {
            'operation': 'host-bridge',
            'action': 'preview-patch',
            'current_snapshot': host_edit,
            'patch': patch,
            'new_host_revision': 'r2',
        },
        'HOST_REVISION_CONFLICT',
    )
    rebased = bridge(run, 'rebase-patch', patch=patch, latest_snapshot=host_edit)
    assert rebased['expected_host_revision'] == 'r1b'
    preview = bridge(run, 'preview-patch', current_snapshot=host_edit, patch=rebased, new_host_revision='r2')
    assert preview['sync_status'] == 'HOST_DIVERGED_REVIEW_REQUIRED'
    assert preview['mapped']['notes'] == {'host': 'manual note'}


def test_host_edit_on_the_patched_entity_is_a_conflict(run):
    base = state(document(captions={'c1': {'clip_id': 'one', 'start': 0, 'end': 1, 'text': 'Hello'}}))
    snapshot = bridge(run, 'export', work_state=base, project_id='p1', host_revision='r1')
    target = state(
        document(captions={'c1': {'clip_id': 'one', 'start': 0, 'end': 1, 'text': 'Hello there'}}), sequence=2
    )
    patch = bridge(run, 'prepare-patch', base_snapshot=snapshot, target_work_state=target, scope=scope(captions=['c1']))
    host_edit = copy.deepcopy(snapshot)
    host_edit['host_revision'] = 'r1b'
    host_edit['mapped']['captions']['c1']['text'] = 'Hi'
    run.fails(
        {'operation': 'host-bridge', 'action': 'rebase-patch', 'patch': patch, 'latest_snapshot': host_edit},
        'HOST_TARGET_MANUAL_EDIT_CONFLICT: captions.c1',
    )


def test_patch_outside_the_granted_scope_is_refused(run):
    snapshot = bridge(run, 'export', work_state=state(document()), project_id='p1', host_revision='r1')
    target = state(document(captions={'c1': {'clip_id': 'one', 'start': 0, 'end': 1, 'text': 'Hello'}}), sequence=2)
    run.fails(
        {
            'operation': 'host-bridge',
            'action': 'prepare-patch',
            'base_snapshot': snapshot,
            'target_work_state': target,
            'scope': scope(),
        },
        'BRIDGE_OUTSIDE_SCOPE: captions',
    )
    reordered = document(clips=list(reversed(document()['plan']['clips'])))
    run.fails(
        {
            'operation': 'host-bridge',
            'action': 'prepare-patch',
            'base_snapshot': snapshot,
            'target_work_state': state(reordered, sequence=2),
            'scope': scope(clips=['one', 'two']),
        },
        'BRIDGE_OUTSIDE_SCOPE: clip_order',
    )
    run.fails(
        {
            'operation': 'host-bridge',
            'action': 'prepare-patch',
            'base_snapshot': snapshot,
            'target_work_state': state(document(), sequence=1),
            'scope': scope(),
        },
        'WORK_TARGET_NOT_NEWER',
    )


def test_prepare_import_exposes_host_edits_without_committing(run):
    base = state(document())
    snapshot = bridge(run, 'export', work_state=base, project_id='p1', host_revision='r1')
    host_edit = copy.deepcopy(snapshot)
    host_edit['host_revision'] = 'r2'
    host_edit['mapped']['clips']['two']['end'] = 3.5
    host_edit['host_opaque'] = {'marker_colour': 'red'}
    proposal = bridge(run, 'prepare-import', snapshot=host_edit, current_work_state=base)
    assert proposal['status'] == 'REVIEW_REQUIRED_NO_WORK_COMMIT'
    assert proposal['changed']['clips'] == ['two'] and proposal['candidate']['scope']['clip_ids'] == ['two']
    assert proposal['unsupported_host_fields'] == ['host_opaque']
    newer = state(document(), sequence=2)
    run.fails(
        {'operation': 'host-bridge', 'action': 'prepare-import', 'snapshot': host_edit, 'current_work_state': newer},
        'WORK_BASE_CONFLICT',
    )


def test_export_over_an_unreconciled_host_edit_requires_a_patch(run):
    base = state(document())
    snapshot = bridge(run, 'export', work_state=base, project_id='p1', host_revision='r1')
    host_edit = copy.deepcopy(snapshot)
    host_edit['mapped']['notes']['host'] = 'manual note'
    run.fails(
        {
            'operation': 'host-bridge',
            'action': 'export',
            'work_state': state(document(), sequence=2),
            'project_id': 'p1',
            'host_revision': 'r2',
            'previous_snapshot': host_edit,
        },
        'HOST_MANUAL_EDIT_REQUIRES_PATCH',
    )
    host_edit = copy.deepcopy(snapshot)
    host_edit['host_opaque'] = {'marker_colour': 'red'}
    carried = bridge(
        run,
        'export',
        work_state=state(document(), sequence=2),
        project_id='p1',
        host_revision='r2',
        previous_snapshot=host_edit,
    )
    assert carried['host_opaque'] == {'marker_colour': 'red'}


@pytest.mark.parametrize(
    'request_, code',
    [
        ({'action': 'push'}, 'HOST_BRIDGE_ACTION_UNSUPPORTED'),
        ({'action': 'import', 'snapshot': {'schema': 'other/1'}}, 'HOST_SNAPSHOT_SCHEMA_INVALID'),
    ],
)
def test_bridge_request_rejections(run, request_, code):
    run.fails({'operation': 'host-bridge', **request_}, code)


def test_tampered_work_state_is_rejected(run):
    tampered = state(document())
    tampered['document']['notes']['edit'] = 'after hashing'
    run.fails(
        {
            'operation': 'host-bridge',
            'action': 'export',
            'work_state': tampered,
            'project_id': 'p1',
            'host_revision': 'r1',
        },
        'WORK_DOCUMENT_HASH_MISMATCH',
    )
    forged = state(document())
    forged['sequence'] = 5
    run.fails(
        {
            'operation': 'host-bridge',
            'action': 'export',
            'work_state': forged,
            'project_id': 'p1',
            'host_revision': 'r1',
        },
        'WORK_VERSION_HASH_MISMATCH',
    )
