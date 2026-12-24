"""R1.14 preference events: consent, derivation from receipts and hand edits, privacy, deletion.

The log only writes kinds the user consented to; adopt and revert come from write receipts,
user-edit from revisions a person made during the session; content becomes counts and hashes.
"""

import copy
import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import preference_log as prefs  # noqa: E402
import tool_groups  # noqa: E402

TAKE = ROOT / 'docs' / 'multi-style' / 'examples' / 'preference-event.take-selection.json'
EVENT_SCHEMA = ROOT / 'docs' / 'multi-style' / 'schemas' / 'preference-event.schema.json'


def consent(ref='consent-test-001', scope=('adopt', 'revert', 'user-edit')):
    return {
        'schema': 'preference-consent/1',
        'consent_ref': ref,
        'granted_by': '测试用户',
        'granted_at': '2026-12-01',
        'scope': list(scope),
    }


def conforms(event):
    jsonschema = pytest.importorskip('jsonschema')
    schema = json.loads(EVENT_SCHEMA.read_text(encoding='utf-8'))
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(event))
    assert not errors, [e.message for e in errors[:3]]
    return True


def blind_pair(ref, event_id='bp-001'):
    return {
        'schema': 'preference-event/1',
        'event_id': event_id,
        'recorded_at': '2026-12-01T10:00:00+0800',
        'kind': 'blind-pair',
        'consent_ref': ref,
        'options': [
            {'id': 'pack-a', 'kind': 'pack', 'features': {'family': 'documentary', 'cuts_per_min': 11}},
            {'id': 'b1-p', 'kind': 'pack'},
        ],
        'choice': {
            'selected': ['pack-a'],
            'rejected': ['b1-p'],
            'order_shown': ['b1-p', 'pack-a'],
            'deliverable': {'pack-a': True, 'b1-p': True},
        },
    }


def test_nothing_is_written_without_consent_for_that_kind(tmp_path):
    log = prefs.PreferenceLog(tmp_path / 'prefs.sqlite3')
    assert log.active('adopt') is None and log.events() == []
    assert log.record(blind_pair('nobody'))['recorded'] is False
    ref = log.register_consent(consent())
    assert log.active('adopt') == ref and log.active('blind-pair') is None
    assert log.record(blind_pair(ref)) == {'recorded': False, 'event_id': 'bp-001', 'reason': 'NO_CONSENT_FOR_KIND'}
    wide = log.register_consent(consent('consent-test-002', ('blind-pair',)))
    event = blind_pair(wide)
    assert conforms(event) and log.record(event)['recorded'] is True
    assert log.record(copy.deepcopy(event))['replayed'] is True and len(log.events()) == 1
    changed = blind_pair(wide)
    changed['choice']['selected'], changed['choice']['rejected'] = ['b1-p'], ['pack-a']
    with pytest.raises(prefs.PreferenceError, match='EVENT_ID_CONFLICT'):
        log.record(changed)
    log.revoke(wide)
    assert log.record(blind_pair(wide, 'bp-002'))['recorded'] is False
    with pytest.raises(prefs.PreferenceError, match='CONSENT_REF_CONFLICT'):
        log.register_consent({**consent(), 'scope': ['take-selection']})
    with pytest.raises(prefs.PreferenceError, match='CONSENT_GRANTED_BY_REQUIRED'):
        log.register_consent({**consent('consent-test-003'), 'granted_by': ' '})


def test_privacy_rule_features_and_hashes_only(tmp_path):
    log = prefs.PreferenceLog(tmp_path / 'prefs.sqlite3')
    ref = log.register_consent(consent(scope=('blind-pair', 'take-selection')))
    pathy = blind_pair(ref)
    pathy['options'][0]['features']['source'] = '/Users/someone/footage/A001.mov'
    with pytest.raises(prefs.PreferenceError, match='PRIVACY_PATH'):
        log.record(pathy)
    wordy = blind_pair(ref)
    wordy['options'][0]['features']['transcript'] = '这是一段很长的原话转写' * 10
    with pytest.raises(prefs.PreferenceError, match='PRIVACY_TEXT_TOO_LONG'):
        log.record(wordy)
    long_ids = blind_pair(ref, 'user-edit:' + 'f' * 64)  # ids and versions are not content
    assert log.record(long_ids)['recorded'] is True
    quoted = blind_pair(ref, 'bp-quote')
    quoted['reason'] = '原话：' + '很长的台词' * 50
    with pytest.raises(prefs.PreferenceError, match='PRIVACY_TEXT_TOO_LONG: reason'):
        log.record(quoted)
    # The real take-selection from the first paid trial passes: its notes are short observations.
    take = json.loads(TAKE.read_text(encoding='utf-8'))
    take['consent_ref'], take['event_id'] = ref, take['event_id'] + '-under-test-consent'
    assert log.record(take)['recorded'] is True
    log.register_consent(consent('internal-trial-20261124', ('take-selection',)))
    assert log.record(json.loads(TAKE.read_text(encoding='utf-8')))['recorded'] is True


def test_the_same_edit_id_in_two_works_gives_two_events(tmp_path):
    """Write-channel edit ids are scoped to each Work's ledger; the workspace log keeps one event per Work."""
    log = prefs.PreferenceLog(tmp_path / 'prefs.sqlite3')
    ref = log.register_consent(consent())
    diff = {'clips': {'changed': ['c1'], 'added': [], 'removed': [], 'shifted': []}, 'captions': [], 'audio_tracks': []}
    intent = {'op': 'set_clip', 'edit_id': 'edit-0001', 'params': {'clip_id': 'c1', 'gain_db': -3}, 'frozen': []}
    recorded = []
    for work, outcome in (
        ('work-a', 'committed'),
        ('work-b', 'committed'),
        ('work-a', 'rejected'),
        ('work-b', 'rejected'),
    ):
        receipt = {
            'work_id': work,
            'outcome': outcome,
            'base_version': 'v1-' + work,
            'new_version': 'v2-' + work,
            'actual_diff': diff,
            **({'rejection': {'code': 'DISCARDED'}} if outcome == 'rejected' else {}),
        }
        event = prefs.from_receipt(receipt, intent, now='2026-12-21T10:00:00+0800')
        assert conforms({**event, 'consent_ref': ref})
        recorded.append(log.record({**event, 'consent_ref': ref}))
    assert all(r['recorded'] and not r.get('replayed') for r in recorded), recorded
    assert len({r['event_id'] for r in recorded}) == 4 and len(log.events()) == 4


def test_forget_deletes_by_filter(tmp_path):
    log = prefs.PreferenceLog(tmp_path / 'prefs.sqlite3')
    ref = log.register_consent(consent(scope=('blind-pair',)))
    for i in range(3):
        log.record(blind_pair(ref, f'bp-{i}'))
    with pytest.raises(prefs.PreferenceError, match='FORGET_FILTER_REQUIRED'):
        log.forget()
    assert log.forget(event_ids=['bp-0']) == 1
    assert log.forget(consent_ref=ref) == 2 and log.events() == []


# ---------------------------------------------------------------- derived through the tool groups


def _media_ready():
    spec = importlib.util.spec_from_file_location(
        'prefs_setup_state', ROOT / 'evals' / 'tasks' / 'revision-baseline' / 'setup_state.py'
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    try:
        module.find_font()
    except SystemExit:
        return None
    return module if shutil.which('ffmpeg') and shutil.which('ffprobe') else None


SETUP = _media_ready()


@pytest.mark.skipif(SETUP is None, reason='ffmpeg, ffprobe and fonts-noto-cjk are required (CI installs them)')
def test_a_broken_preference_store_never_blocks_a_work_read(tmp_path):
    """A person commits while the session is open, so the next read looks for hand edits; the preference store has
    gone corrupt meanwhile. The read still returns the current Work and says the store was unavailable."""
    (tmp_path / 'ws').mkdir()
    (tmp_path / 'run').mkdir()
    SETUP.build(tmp_path / 'ws', tmp_path / 'run')
    session = tool_groups.Session(workspace=tmp_path / 'ws')
    call = lambda name, **a: tool_groups.call(session, 'drilldown', name, a)  # noqa: E731
    call('work_read')
    store = tmp_path / 'ws' / 'work.sqlite3'
    head = SETUP.read_head(store)
    document = copy.deepcopy(head['document'])
    document['captions']['cap2']['text'] = '请在下午三点前到登记处'
    session.close()
    (tmp_path / 'hand').mkdir()
    SETUP.commit(store, session.tools, tmp_path / 'hand', document, 'human', '手改字幕')
    session.prefs.path.parent.mkdir(parents=True, exist_ok=True)
    session.prefs.path.write_bytes(b'not a database' * 100)
    read = call('work_read')
    assert read['sequence'] == head['sequence'] + 1 and read['version'] != head['version']
    assert read['preference_events'] == [{'recorded': False, 'reason': 'PREFERENCE_STORE_UNAVAILABLE: DatabaseError'}]


@pytest.mark.skipif(SETUP is None, reason='ffmpeg, ffprobe and fonts-noto-cjk are required (CI installs them)')
def test_adopt_revert_discard_and_hand_edits_are_derived(tmp_path):
    (tmp_path / 'ws').mkdir()
    (tmp_path / 'run').mkdir()
    SETUP.build(tmp_path / 'ws', tmp_path / 'run')
    session = tool_groups.Session(workspace=tmp_path / 'ws')
    call = lambda name, **a: tool_groups.call(session, 'drilldown', name, a)  # noqa: E731
    call('work_read')
    silent = call('edit_apply', op='set_clip', params={'clip_id': 'c2', 'gain_db': -3}, edit_id='pref-silent-01')
    assert silent['status'] == 'COMMITTED' and 'preference_event' not in silent, 'no consent, nothing recorded'
    (tmp_path / 'ws' / 'consent.json').write_text(json.dumps(consent(), ensure_ascii=False), encoding='utf-8')
    registered = call('invoke', tool='prefs_consent', arguments={'file': 'consent.json'})
    assert registered['consents'][0]['scope'] == ['adopt', 'revert', 'user-edit']
    adopted = call('edit_apply', op='mix_audio', params={'track_id': 'music', 'gain_db': -24}, edit_id='pref-music-01')
    assert adopted['preference_event'] == {'recorded': True, 'event_id': 'adopt:revision-baseline:pref-music-01'}
    undone = call('work_undo_edit', sequence=2, edit_id='pref-undo-01')  # revision 2 lowered clip 3
    assert undone['preference_event']['event_id'] == 'revert:revision-baseline:pref-undo-01'
    call('edit_propose', op='set_clip', params={'clip_id': 'c5', 'mute': True}, edit_id='pref-mute-01')
    dropped = call('invoke', tool='edit_discard', arguments={'edit_id': 'pref-mute-01'})
    assert dropped['preference_event']['event_id'] == 'discard:revision-baseline:pref-mute-01'
    # A person edits the caption while the session is open; the next read derives a user-edit.
    store = tmp_path / 'ws' / 'work.sqlite3'
    head = SETUP.read_head(store)
    document = copy.deepcopy(head['document'])
    document['captions']['cap2']['text'] = '请在下午三点前到登记处'
    document['audio_tracks']['music']['gain_db'] = -30
    session.close()
    (tmp_path / 'hand').mkdir()
    SETUP.commit(store, session.tools, tmp_path / 'hand', document, 'human', '手改字幕与音乐')
    read = call('work_read')
    assert [e['event_id'][:10] for e in read['preference_events']] == ['user-edit:']
    events = {e['kind']: e for e in session.prefs.events(work_id='revision-baseline')}
    assert set(events) == {'adopt', 'revert', 'user-edit'}
    for event in session.prefs.events():
        assert conforms(event)
    adopt = [e for e in session.prefs.events(kind='adopt') if e['event_id'] == 'adopt:revision-baseline:pref-music-01'][
        0
    ]
    assert adopt['options'][0]['features']['gain_db'] == -24 and adopt['options'][0]['features']['op'] == 'mix_audio'
    edit = events['user-edit']['options'][0]['features']
    assert edit == {'caption_text_changes': 1, 'audio_gain_changes': 1, 'audio_gain_delta_db': -6}
    stored = json.dumps(session.prefs.events(), ensure_ascii=False)
    assert '请在下午三点前到登记处' not in stored and str(tmp_path) not in stored, 'features and hashes only'
    with pytest.raises(tool_groups.ToolError, match='EVENT_KIND_DERIVED'):
        call('invoke', tool='prefs_record', arguments={'event': {'kind': 'adopt'}})
    forgotten = call('invoke', tool='prefs_forget', arguments={'work_id': 'revision-baseline'})
    assert forgotten['deleted'] == 4 and forgotten['events'] == {}
