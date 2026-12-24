"""Host-neutral bridge: mapping, patch preconditions and conflict refusal.

These are pure-function checks. No editor adapter exists yet, so nothing here
says a real host round trip works; it says the bridge keeps Work as the only
truth and refuses instead of guessing.
"""

import copy
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'runtime'))
import editing_runtime as rt  # noqa: E402
import host_bridge as hb  # noqa: E402
import work_ops  # noqa: E402


def document(**extra):
    doc = {
        'schema': 'work-document/1',
        'plan': {
            'fps': 30,
            'width': 1080,
            'height': 1920,
            'fit': 'pad',
            'sources': {
                'a': {'path': '/media/a.mp4', 'sha256': '0' * 64},
                'b': {'path': '/media/b.mp4', 'sha256': '1' * 64},
            },
            'clips': [
                {'id': 'c1', 'source_id': 'a', 'start': 0, 'end': 2},
                {'id': 'c2', 'source_id': 'b', 'start': 3, 'end': 5},
            ],
        },
        'captions': {'cap1': {'clip_id': 'c1', 'start': 0, 'end': 1, 'text': '第一句'}},
        'caption_style': {'font_size': 48},
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {'manual': 'keep'},
    }
    doc.update(extra)
    return doc


def state(doc, sequence=1, work_id='w1'):
    """A Work head hashed exactly the way work_ops stores it."""
    digest = rt.fingerprint(doc)
    return {
        'work_id': work_id,
        'sequence': sequence,
        'version': work_ops.token(work_id, sequence, digest),
        'document_sha256': digest,
        'document': copy.deepcopy(doc),
    }


def scope(**chosen):
    base = {key: [] for key in hb.SECTIONS + ('settings',)}
    base.update({key: False for key in hb.SINGLETONS})
    base.update(chosen)
    return base


def edited(doc, change):
    out = copy.deepcopy(doc)
    change(out)
    return out


def refused(code, fn, *args):
    with pytest.raises(hb.BridgeError) as error:
        fn(*args)
    assert str(error.value) == code
    return error


def test_bridge_hashes_agree_with_work_store():
    doc = document()
    assert hb._digest(doc) == rt.fingerprint(doc)
    head = state(doc)
    assert hb._work_ref(hb._work_state(head)) == {
        k: head[k] for k in ('work_id', 'sequence', 'version', 'document_sha256')
    }


@pytest.mark.parametrize(
    'extra', [{}, {'visual_layers': {'v1': {'kind': 'title'}}}, {'evidence_protection': {'mode': 'strict'}}]
)
def test_export_import_round_trip_is_exact(extra):
    doc = document(**extra)
    head = state(doc)
    snap = hb.export_snapshot(head, 'proj', 'r1')
    assert snap['sync_status'] == 'MATCHED_WORK' and snap['mapped']['clip_order'] == ['c1', 'c2']
    back = hb.import_snapshot(snap)
    assert back['document'] == doc
    assert back['document_sha256'] == head['document_sha256']
    assert back['complete_host_roundtrip'] is True and back['unsupported_host_fields'] == []
    assert set(back['document']) == set(doc)


def test_host_only_state_is_kept_and_reported_never_mapped():
    head = state(document())
    snap = hb.export_snapshot(head, 'proj', 'r1')
    snap['host_opaque'] = {'timeline_marker': 'red'}
    snap['host_opaque_entities'] = {'clips': {'c1': {'host_effect': 'blur'}}, 'notes': {}}
    back = hb.import_snapshot(snap)
    assert back['unsupported_host_fields'] == ['host_opaque', 'host_opaque_entities.clips']
    assert back['complete_host_roundtrip'] is False
    assert back['document'] == head['document']
    newer = state(edited(document(), lambda d: d['notes'].update(manual='newer')), sequence=2)
    again = hb.export_snapshot(newer, 'proj', 'r2', previous_snapshot=snap)
    assert again['host_opaque'] == snap['host_opaque']
    assert again['host_opaque_entities'] == snap['host_opaque_entities']


def test_export_refuses_to_overwrite_a_manual_host_edit():
    head = state(document())
    snap = hb.export_snapshot(head, 'proj', 'r1')
    snap['mapped']['captions']['cap1']['text'] = '宿主里手改'
    newer = state(edited(document(), lambda d: d['notes'].update(manual='newer')), sequence=2)
    refused('HOST_MANUAL_EDIT_REQUIRES_PATCH', hb.export_snapshot, newer, 'proj', 'r2', snap)
    clean = hb.export_snapshot(head, 'proj', 'r1')
    refused('HOST_PROJECT_CONFLICT', hb.export_snapshot, newer, 'other', 'r2', clean)
    refused('WORK_ID_CONFLICT', hb.export_snapshot, state(document(), work_id='w2'), 'proj', 'r2', clean)


@pytest.mark.parametrize(
    'mutate,code',
    [
        (lambda s: s['document']['notes'].update(manual='edited without rehash'), 'WORK_DOCUMENT_HASH_MISMATCH'),
        (lambda s: s.update(version='0' * 64), 'WORK_VERSION_HASH_MISMATCH'),
        (lambda s: s.update(sequence=0), 'WORK_SEQUENCE_INVALID'),
        (lambda s: s.pop('version'), 'WORK_STATE_INCOMPLETE'),
    ],
)
def test_work_state_must_be_a_verified_head(mutate, code):
    head = state(document())
    mutate(head)
    refused(code, hb.export_snapshot, head, 'proj', 'r1')


def test_fields_the_bridge_cannot_map_are_refused():
    # A Work document may carry a colour section; the bridge has no mapping for it
    # and must refuse rather than drop it on the way to a host.
    refused('WORK_FIELD_UNSUPPORTED', hb.export_snapshot, state(document(color={'lut': 'x'})), 'proj', 'r1')


def test_prepare_patch_carries_only_scoped_changes():
    base = state(document())
    snap = hb.export_snapshot(base, 'proj', 'r1')
    target = state(edited(document(), lambda d: d['captions']['cap1'].update(text='改后')), sequence=2)
    patch = hb.prepare_patch(snap, target, scope(captions=['cap1']))
    assert patch['host_write_status'] == 'PREPARED_ONLY_REQUIRES_ADAPTER_CAS'
    assert patch['expected_host_revision'] == 'r1' and patch['target_work_ref']['sequence'] == 2
    [op] = patch['operations']
    assert (op['section'], op['id'], op['before_exists'], op['after_exists']) == ('captions', 'cap1', True, True)
    assert op['before_sha256'] == hb._digest(base['document']['captions']['cap1'])
    refused('BRIDGE_OUTSIDE_SCOPE: captions', hb.prepare_patch, snap, target, scope())
    refused('WORK_TARGET_NOT_NEWER', hb.prepare_patch, snap, state(document()), scope())


@pytest.mark.parametrize(
    'change,chosen,code',
    [
        (lambda d: d['plan']['clips'].reverse(), {}, 'BRIDGE_OUTSIDE_SCOPE: clip_order'),
        (
            lambda d: d.update(evidence_protection={'mode': 'strict'}),
            {'evidence_protection': True},
            'BRIDGE_MEMBERSHIP_CHANGE_REQUIRES_EXPLICIT_WORK_OPERATION: evidence_protection_present',
        ),
        (lambda d: d['plan'].update(fps=25), {}, 'BRIDGE_OUTSIDE_SCOPE: settings'),
    ],
)
def test_prepare_patch_refusals(change, chosen, code):
    snap = hb.export_snapshot(state(document()), 'proj', 'r1')
    target = state(edited(document(), change), sequence=2)
    refused(code, hb.prepare_patch, snap, target, scope(**chosen))


@pytest.mark.parametrize(
    'bad,code',
    [
        ({'captions': ['cap1', 'cap1']}, 'BRIDGE_SCOPE_IDS_INVALID: captions'),
        ({'settings': ['codec']}, 'BRIDGE_SETTING_UNSUPPORTED'),
        ({'clip_order': 'yes'}, 'BRIDGE_SCOPE_FLAG_INVALID: clip_order'),
        ({'unknown': []}, 'BRIDGE_SCOPE_KEYS_INVALID'),
    ],
)
def test_scope_shape_is_exact(bad, code):
    snap = hb.export_snapshot(state(document()), 'proj', 'r1')
    target = state(edited(document(), lambda d: d['captions']['cap1'].update(text='改后')), sequence=2)
    refused(code, hb.prepare_patch, snap, target, scope(**bad))


def test_disjoint_host_edit_rebases_and_preview_flags_the_divergence():
    snap = hb.export_snapshot(state(document()), 'proj', 'r1')
    target = state(edited(document(), lambda d: d['captions']['cap1'].update(text='改后')), sequence=2)
    patch = hb.prepare_patch(snap, target, scope(captions=['cap1']))

    exact = hb.apply_patch_preview(snap, patch, 'r2')
    assert exact['sync_status'] == 'MATCHED_WORK' and exact['work_ref'] == patch['target_work_ref']
    assert snap['host_revision'] == 'r1', 'preview must not mutate its input'

    latest = copy.deepcopy(snap)
    latest['host_revision'] = 'r1b'
    latest['mapped']['notes']['host_note'] = 'added in the editor'
    refused('HOST_REVISION_CONFLICT', hb.apply_patch_preview, latest, patch, 'r2')
    rebased = hb.rebase_patch(patch, latest)
    assert rebased['expected_host_revision'] == 'r1b' and patch['expected_host_revision'] == 'r1'
    preview = hb.apply_patch_preview(latest, rebased, 'r2')
    assert preview['mapped']['notes']['host_note'] == 'added in the editor'
    assert preview['sync_status'] == 'HOST_DIVERGED_REVIEW_REQUIRED'
    refused('NEW_HOST_REVISION_REQUIRED', hb.apply_patch_preview, latest, rebased, 'r1b')


def test_host_edit_on_the_patched_entity_is_a_conflict():
    snap = hb.export_snapshot(state(document()), 'proj', 'r1')
    target = state(edited(document(), lambda d: d['captions']['cap1'].update(text='改后')), sequence=2)
    patch = hb.prepare_patch(snap, target, scope(captions=['cap1']))
    latest = copy.deepcopy(snap)
    latest['host_revision'] = 'r1b'
    latest['mapped']['captions']['cap1']['text'] = '宿主里也改了'
    refused('HOST_TARGET_MANUAL_EDIT_CONFLICT: captions.cap1', hb.rebase_patch, patch, latest)
    moved = copy.deepcopy(snap)
    moved['work_ref'] = hb._work_ref(target)
    refused('WORK_BASE_CONFLICT', hb.rebase_patch, patch, moved)


def test_prepare_import_offers_a_candidate_and_commits_nothing():
    head = state(document())
    snap = hb.export_snapshot(head, 'proj', 'r1')
    host = copy.deepcopy(snap)
    host['host_revision'] = 'r2'
    host['mapped']['captions']['cap1']['text'] = '宿主改字'
    host['mapped']['sources']['b']['sha256'] = '2' * 64
    proposal = hb.prepare_import(host, head)
    assert proposal['status'] == 'REVIEW_REQUIRED_NO_WORK_COMMIT'
    candidate = proposal['candidate']
    assert candidate['base_version'] == head['version']
    assert candidate['document']['captions']['cap1']['text'] == '宿主改字'
    assert candidate['scope']['caption_ids'] == ['cap1']
    assert candidate['scope']['source_ids'] == ['b'] and candidate['scope']['clip_ids'] == ['c2']
    assert proposal['changed']['clip_order'] is False


def test_prepare_import_clip_reorder_scopes_every_clip():
    head = state(document())
    host = hb.export_snapshot(head, 'proj', 'r1')
    host['mapped']['clip_order'].reverse()
    proposal = hb.prepare_import(host, head)
    assert proposal['changed']['clip_order'] is True
    assert proposal['candidate']['scope']['clip_ids'] == ['c1', 'c2']
    assert [c['id'] for c in proposal['candidate']['document']['plan']['clips']] == ['c2', 'c1']


def test_prepare_import_refusals():
    head = state(document(evidence_protection={'mode': 'strict'}))
    host = hb.export_snapshot(head, 'proj', 'r1')
    host['mapped']['evidence_protection'] = {'mode': 'off'}
    refused('PROTECTION_CHANGE_REQUIRES_SET_PROTECTION', hb.prepare_import, host, head)
    stale = hb.export_snapshot(state(document()), 'proj', 'r1')
    newer = state(edited(document(), lambda d: d['notes'].update(manual='newer')), sequence=2)
    refused('WORK_BASE_CONFLICT', hb.prepare_import, stale, newer)
    broken = hb.export_snapshot(state(document()), 'proj', 'r1')
    broken['mapped']['clip_order'] = ['c1']
    refused('HOST_CLIP_ORDER_CONFLICT', hb.import_snapshot, broken)


def test_runtime_dispatch_uses_the_exact_request_contract(tmp_path):
    head = state(document())
    snap = rt.execute(
        {
            'operation': 'host-bridge',
            'action': 'export',
            'work_state': head,
            'project_id': 'proj',
            'host_revision': 'r1',
        },
        tmp_path,
        None,
    )
    back = rt.execute({'operation': 'host-bridge', 'action': 'import', 'snapshot': snap}, tmp_path, None)
    assert back['document_sha256'] == head['document_sha256']
    with pytest.raises(rt.ContractError, match='HOST_BRIDGE_ACTION_UNSUPPORTED'):
        rt.execute({'operation': 'host-bridge', 'action': 'apply'}, tmp_path, None)
    with pytest.raises(rt.ContractError, match='UNKNOWN_FIELDS: previous_snapshot'):
        rt.execute(
            {'operation': 'host-bridge', 'action': 'import', 'snapshot': snap, 'previous_snapshot': snap},
            tmp_path,
            None,
        )
    assert list(tmp_path.iterdir()) == [], 'the bridge writes nothing'
