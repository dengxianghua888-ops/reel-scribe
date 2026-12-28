"""R1.2 write channel: lease, propose, commit, replay and three-level readback.

The R0.7 revision baseline runs through the channel as edit intents and is judged by the
same judge.py that grades hosts, so "the channel can express the baseline" is checked the
way E2 will check it. Real Work SQLite and FFmpeg media; no model is called.
"""

import copy
import hashlib
import importlib.util
import json
from fractions import Fraction
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TASKDIR = ROOT / 'evals' / 'tasks' / 'revision-baseline'
sys.path.insert(0, str(ROOT / 'runtime'))
import editing_runtime as runtime  # noqa: E402
import work_ops  # noqa: E402
import write_channel as channel  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup_state = _load('channel_setup_state', TASKDIR / 'setup_state.py')
judge = _load('channel_judge', TASKDIR / 'judge.py')


def _font_available():
    try:
        setup_state.find_font()
        return True
    except SystemExit:
        return False


pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe') and _font_available()),
    reason='ffmpeg, ffprobe and fonts-noto-cjk are required (CI installs them)',
)

try:
    import jsonschema
except ImportError:  # CI installs it; locally the contract checks are skipped
    jsonschema = None


def conforms(name, doc):
    if jsonschema is None:
        return True
    schema = json.loads((ROOT / 'contracts' / 'schemas' / (name + '.schema.json')).read_text(encoding='utf-8'))
    errors = list(jsonschema.Draft202012Validator(schema).iter_errors(doc))
    assert not errors, [e.message for e in errors[:3]]
    return True


@pytest.fixture(scope='module')
def baseline(tmp_path_factory):
    root = tmp_path_factory.mktemp('channel-baseline')
    (root / 'work').mkdir()
    (root / 'run').mkdir()
    setup_state.build(root / 'work', root / 'run')
    return root, json.loads((root / 'run' / 'initial.json').read_text(encoding='utf-8'))


@pytest.fixture
def work(baseline, tmp_path):
    """A fresh copy of the v2 store; media stay shared and read-only."""
    root, initial = baseline
    store = tmp_path / 'work.sqlite3'
    shutil.copyfile(root / 'work' / 'work.sqlite3', store)
    return store, initial


TOOLS = runtime.Tools()


def frozen_for(task_id, head):
    targets = judge.TARGETS[task_id]
    clips = [c['id'] for c in head['plan']['clips'] if c['id'] not in targets.get('clips', [])]
    refs = ['clips:' + ','.join(clips)] if clips else []
    refs += ['captions.' + cid for cid in sorted(head['captions']) if cid not in targets.get('captions', [])]
    refs += [] if targets.get('audio') else ['audio_tracks']
    return refs + ['caption_style', 'notes']


def intent_for(task_id, initial, base_version=None, edit_id=None):
    clip_09 = initial['clip_09']
    ops = {
        'T01': ('set_clip', {'clip_id': 'c2', 'gain_db': -3}),
        'T02': (
            'replace_same_length',
            {'target_clip_id': 'c2', 'source': {'file': clip_09, 'start': 2, 'end': 4}, 'audio_policy': 'take-new'},
        ),
        'T03': ('mix_audio', {'track_id': 'music', 'gain_db': -24}),
        'T04': ('remove', {'clip_ids': ['c4'], 'ripple': True}),
        'T05': ('trim_clip', {'clip_id': 'c1', 'end': 1.8}),
        'T06': ('set_clip', {'clip_id': 'c5', 'mute': True}),
        'T07': ('edit_caption', {'caption_id': 'cap2', 'text': '三点之前提交'}),
        'T08': ('undo_edit', {'sequence': 2}),  # revision 2 lowered clip 3; revision 3 is the hand edit to keep
        'T09': ('reorder', {'clip_ids': ['c4', 'c3']}),
        'T10': (
            'replace_same_length',
            {'target_clip_id': 'c1', 'source': {'file': clip_09, 'start': 0, 'end': 2}, 'audio_policy': 'take-new'},
        ),
    }
    op, params = ops[task_id]
    return {
        'schema': 'edit-intent/1',
        'edit_id': edit_id or ('baseline-' + task_id + '-01'),
        'work_id': initial['work_id'],
        'base_version': base_version or initial['head_version'],
        'task_id': task_id,
        'op': op,
        'params': params,
        'frozen': frozen_for(task_id, initial['head_document']),
        'note': 'R0.7 ' + task_id,
    }


def intent(initial, op, params, frozen=(), edit_id='edit-test-0001', base_version=None):
    return {
        'schema': 'edit-intent/1',
        'edit_id': edit_id,
        'work_id': initial['work_id'],
        'base_version': base_version or initial['head_version'],
        'op': op,
        'params': params,
        'frozen': list(frozen),
    }


def sequence(store):
    return judge.read_store(store)[2]


@pytest.mark.parametrize('task_id', [t['id'] for t in judge.TASKS])
def test_baseline_task_through_the_channel(work, task_id):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')
    want = intent_for(task_id, initial)
    assert conforms('edit-intent', want)
    receipt = channel.submit(store, want, lease['lease_id'], TOOLS)
    assert conforms('write-receipt', receipt)
    assert (receipt['outcome'], receipt['readback']['status']) == ('committed', 'verified'), receipt
    assert receipt['intent_digest'] == runtime.fingerprint(want)
    assert all(c['status'] != 'fail' for c in receipt['checks'])
    document, history, head = judge.read_store(store)
    assert receipt['new_version'] == history[-1]
    result = judge.verdict(task_id, initial, document, history, head)
    assert (result['pass'], result['locked_violation']) == (True, False), result['detail']


def test_receipts_describe_what_moved(work):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    removed = channel.submit(store, intent_for('T04', initial), lease, TOOLS)
    assert removed['actual_diff']['clips'] == {'changed': [], 'shifted': ['c5'], 'added': [], 'removed': ['c4']}
    head = judge.read_store(store)
    swapped = channel.submit(
        store,
        intent_for('T09', initial, base_version=head[1][-1], edit_id='baseline-T09-02')
        | {'params': {'clip_ids': ['c5', 'c3']}, 'frozen': ['clips:c1,c2', 'captions', 'notes']},
        lease,
        TOOLS,
    )
    assert swapped['outcome'] == 'committed', swapped
    assert swapped['actual_diff']['clips']['shifted'] == ['c3', 'c5']
    # The music bed now plays over different picture: declared for review, not claimed as checked.
    assert {
        'name': 'revalidate:audio_tracks.music',
        'status': 'not-run',
        'detail': '内容未改，覆盖的画面变了；需看预览复核',
    } in swapped['checks']


def test_replay_returns_the_same_receipt_without_a_second_write(work):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    want = intent_for('T01', initial)
    first = channel.submit(store, want, lease, TOOLS)
    again = channel.submit(store, copy.deepcopy(want), lease, TOOLS)
    assert again['outcome'] == 'replayed' and conforms('write-receipt', again)
    assert {k: v for k, v in again.items() if k != 'outcome'} == {k: v for k, v in first.items() if k != 'outcome'}
    assert channel.commit(store, want['edit_id'], lease, TOOLS)['outcome'] == 'replayed'
    assert sequence(store) == initial['head_sequence'] + 1


class CountingTools(runtime.Tools):
    """Real ffprobe, with a list of the decoded scans it was asked for."""

    def __init__(self):
        super().__init__()
        self.scans = []

    def selected_video_clock(self, path, media, start, end):
        self.scans.append(('video', Path(path).name, start, end))
        return super().selected_video_clock(path, media, start, end)

    def selected_audio_clock(self, path, media, start, end, **options):
        self.scans.append(('audio', Path(path).name, start, end))
        return super().selected_audio_clock(path, media, start, end, **options)


def test_one_edit_scans_each_source_window_once(work):
    # One edit validates the head and the candidate three times over. Each validation decoded every clip's
    # window again, so the wait grew sixfold with the number of cuts.
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    tools = CountingTools()
    want = intent_for('T05', initial)  # moves one cut: the head's windows and one new one
    assert channel.submit(store, want, lease, tools)['outcome'] == 'committed'
    assert tools.scans and len(tools.scans) == len(set(tools.scans)), tools.scans
    assert len([s for s in tools.scans if s[0] == 'video']) == len(initial['head_document']['plan']['clips']) + 1

    # Proposed and committed apart (two calls of a host), each one scans once.
    head = judge.read_store(store)[1][-1]
    tools = CountingTools()
    want = intent(initial, 'set_clip', {'clip_id': 'c2', 'gain_db': -5}, edit_id='edit-scan-0002', base_version=head)
    assert channel.propose(store, want, lease, tools)['outcome'] == 'proposed'
    assert tools.scans and len(tools.scans) == len(set(tools.scans)), tools.scans
    tools.scans.clear()
    assert channel.commit(store, want['edit_id'], lease, tools)['outcome'] == 'committed'
    assert tools.scans and len(tools.scans) == len(set(tools.scans)), tools.scans


def test_same_edit_id_with_another_intent_is_refused(work):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    first = channel.submit(store, intent_for('T01', initial), lease, TOOLS)
    other = intent_for('T01', initial)
    other['params']['gain_db'] = -9
    refused = channel.submit(store, other, lease, TOOLS)
    assert refused['rejection']['code'] == 'EDIT_ID_INTENT_MISMATCH' and conforms('write-receipt', refused)
    assert refused['intent_digest'] == runtime.fingerprint(other) != first['intent_digest']
    assert judge.read_store(store)[1][-1] == first['new_version']
    # The original edit still replays as itself.
    assert channel.submit(store, intent_for('T01', initial), lease, TOOLS)['outcome'] == 'replayed'


def test_stale_base_version_is_refused_at_propose_and_at_commit(work):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    early = channel.propose(store, intent_for('T03', initial), lease, TOOLS)
    assert early['outcome'] == 'proposed'
    channel.submit(store, intent_for('T01', initial), lease, TOOLS)
    late = channel.commit(store, early['edit_id'], lease, TOOLS)
    assert late['outcome'] == 'rejected' and late['rejection']['code'] == 'WORK_VERSION_CONFLICT'
    assert late['readback']['status'] == 'verified' and conforms('write-receipt', late)
    stale = channel.submit(store, intent_for('T06', initial), lease, TOOLS)
    assert stale['rejection']['code'] == 'WORK_VERSION_CONFLICT'
    assert stale['rejection']['relaxable'] == ['重读作品，基于新版本用新的 edit_id 重提']
    assert sequence(store) == initial['head_sequence'] + 1
    # A rejection is final for that intent: committing it again returns the same receipt.
    assert channel.commit(store, early['edit_id'], lease, TOOLS)['rejection'] == late['rejection']


def test_lease_rules(work, tmp_path):
    store, initial = work
    want = intent_for('T01', initial)
    for bad in (None, ''):
        with pytest.raises(channel.ChannelError, match='LEASE_REQUIRED'):
            channel.propose(store, want, bad, TOOLS)
    first = channel.open_lease(store, 'host-a', ttl_s=60, now=1000)
    with pytest.raises(channel.ChannelError, match='LEASE_HELD: host-a'):
        channel.open_lease(store, 'host-b', now=1010)
    with pytest.raises(channel.ChannelError, match='LEASE_NOT_ACTIVE'):
        channel.propose(store, want, 'not-a-lease', TOOLS, now=1010)
    # Expired leases free the pen; the old holder can no longer write.
    second = channel.open_lease(store, 'host-b', now=1061)
    with pytest.raises(channel.ChannelError, match='LEASE_NOT_ACTIVE'):
        channel.renew_lease(store, first['lease_id'], now=1062)
    channel.release_lease(store, second['lease_id'], now=1063)
    third = channel.open_lease(store, 'host-c')
    # While a lease is active, work-version refuses mutating writes that do not carry it.
    head = setup_state.read_head(store)
    document = judge.expected('T03', head['document'], initial['clip_09'])
    out = tmp_path / 'revise'
    out.mkdir()
    work_ops.timeline_revise(
        {
            'operation': 'timeline-revise',
            'base_version': head['version'],
            'document': head['document'],
            'expected_document_sha256': head['document_sha256'],
            'candidate': document,
            'scope': setup_state.permissive_scope(head['document'], document),
        },
        out,
        TOOLS,
    )
    request = {
        'operation': 'work-version',
        'action': 'commit',
        'store': str(store),
        'expected_version': head['version'],
        'candidate': {'path': str(out / 'candidate.json'), 'sha256': runtime.sha256(out / 'candidate.json')},
        'author': 'agent',
        'message': 'direct write',
    }
    for n, (lease, code) in enumerate(((None, 'WORK_LEASE_HELD: host-c'), ('wrong', 'WORK_LEASE_HELD: host-c'))):
        folder = tmp_path / f'direct-{n}'
        folder.mkdir()
        with pytest.raises(runtime.ContractError, match=code):
            work_ops.work_version({**request, **({'write_lease': lease} if lease else {})}, folder, TOOLS)
    (tmp_path / 'direct-ok').mkdir()
    assert (
        work_ops.work_version({**request, 'write_lease': third['lease_id']}, tmp_path / 'direct-ok', TOOLS)['sequence']
        == 4
    )
    channel.release_lease(store, third['lease_id'])
    (tmp_path / 'direct-stale').mkdir()
    with pytest.raises(runtime.ContractError, match='WORK_LEASE_NOT_ACTIVE'):
        work_ops.work_version(
            {**request, 'expected_version': judge.read_store(store)[1][-1], 'write_lease': third['lease_id']},
            tmp_path / 'direct-stale',
            TOOLS,
        )


def test_frozen_objects_are_enforced_with_field_level_conflicts(work):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    louder = channel.submit(
        store,
        intent(initial, 'mix_audio', {'track_id': 'music', 'gain_db': -15}, frozen=['audio_tracks.music']),
        lease,
        TOOLS,
    )
    assert louder['rejection'] == {
        'code': 'FROZEN_TARGET_CHANGED',
        'conflicts': ['audio_tracks.music.gain_db'],
        'relaxable': ['移除对 audio_tracks.music 的改动', '请用户解除对应的冻结'],
    }
    assert {'name': 'frozen:audio_tracks.music', 'status': 'fail', 'detail': 'audio_tracks.music.gain_db'} in louder[
        'checks'
    ]
    assert louder['readback']['status'] == 'verified' and conforms('write-receipt', louder)
    gain = channel.submit(
        store,
        intent(
            initial, 'set_clip', {'clip_id': 'c2', 'gain_db': -3}, frozen=['clips:c1..c5'], edit_id='edit-test-0002'
        ),
        lease,
        TOOLS,
    )
    assert gain['rejection']['conflicts'] == ['clips.c2.gain_db']
    swap = channel.submit(
        store,
        intent(initial, 'reorder', {'clip_ids': ['c4', 'c3']}, frozen=['clips:c3..c4'], edit_id='edit-test-0003'),
        lease,
        TOOLS,
    )
    assert swap['rejection']['conflicts'] == ['clips:order']
    unknown = channel.submit(
        store,
        intent(initial, 'set_clip', {'clip_id': 'c2', 'gain_db': -3}, frozen=['clips:c9'], edit_id='edit-test-0004'),
        lease,
        TOOLS,
    )
    assert unknown['rejection']['code'] == 'FROZEN_REF_UNKNOWN' and unknown['rejection']['conflicts'] == ['clips:c9']
    assert sequence(store) == initial['head_sequence']


def test_refusals_leave_the_work_alone(work):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    clip_09 = initial['clip_09']
    cases = [
        ('regrade_layer', {'layer_id': 'grade-1', 'params': {'exposure': 0.1}}, 'OP_NOT_YET_COMPILED'),
        ('set_component_props', {'instance_id': 'title-1', 'props': {'text': 'x'}}, 'COMPONENT_INSTANCE_UNKNOWN'),
        ('trim_words', {'word_ids': ['w1']}, 'INTENT_INVALID'),
        (
            'replace_same_length',
            {
                'target_clip_id': 'c2',
                'source': {'file': clip_09, 'start': 2, 'end': 4},
                'audio_policy': 'keep-original',
            },
            'OP_PARAM_UNSUPPORTED',
        ),
        (
            'replace_same_length',
            {'target_clip_id': 'c2', 'source': {'file': clip_09, 'start': 2, 'end': 5}, 'audio_policy': 'take-new'},
            'LENGTH_CHANGED',
        ),
        (
            'replace_same_length',
            {
                'target_clip_id': 'c2',
                'source': {'file': {**clip_09, 'sha256': '0' * 64}, 'start': 2, 'end': 4},
                'audio_policy': 'take-new',
            },
            'SOURCE_HASH_MISMATCH',
        ),
        ('remove', {'clip_ids': ['c2'], 'ripple': True}, 'ANCHORED_TO_REMOVED'),
        ('remove', {'clip_ids': ['c4'], 'ripple': False}, 'OP_PARAM_UNSUPPORTED'),
        ('set_clip', {'clip_id': 'c1', 'gain_db': 0}, 'NO_CHANGE'),
        ('set_clip', {'clip_id': 'c9', 'gain_db': -3}, 'CLIP_UNKNOWN'),
        ('trim_clip', {'clip_id': 'c1', 'end': 1.0}, 'TRIM_UNCOVERS_ANCHORED'),
        ('edit_caption', {'caption_id': 'cap2', 'end': 9}, 'CAPTION_RANGE_INVALID'),
        ('edit_caption', {'caption_id': 'cap2', 'start': 1.6}, 'CAPTION_RANGE_INVALID'),
        ('set_clip', {'clip_id': 'c1'}, 'INTENT_INVALID'),
    ]
    for n, (op, params, code) in enumerate(cases):
        receipt = channel.submit(store, intent(initial, op, params, edit_id=f'edit-refuse-{n:04d}'), lease, TOOLS)
        assert receipt['outcome'] == 'rejected', (op, receipt)
        assert receipt['rejection']['code'] == code, (code, receipt['rejection'])
        assert receipt['rejection']['relaxable'] and conforms('write-receipt', receipt)
        assert receipt['readback']['status'] == 'verified'
    foreign = channel.submit(
        store,
        {
            **intent(initial, 'set_clip', {'clip_id': 'c2', 'gain_db': -3}, edit_id='edit-foreign-01'),
            'work_id': 'another-work',
        },
        lease,
        TOOLS,
    )
    assert foreign['rejection']['code'] == 'WORK_ID_MISMATCH'
    with pytest.raises(channel.ChannelError, match='INTENT_INVALID: edit_id'):
        channel.submit(
            store, intent(initial, 'set_clip', {'clip_id': 'c2', 'gain_db': -3}, edit_id='short'), lease, TOOLS
        )
    assert sequence(store) == initial['head_sequence']


def test_three_level_readback(work):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']

    def tampered(store_path, seq):
        state = channel.read_revision(store_path, seq)
        state['document']['plan']['clips'][1]['gain_db'] = -12
        return state

    def unreadable(store_path, seq):
        raise sqlite3.OperationalError('database is locked')

    checks = {}
    for n, (task_id, reader, status) in enumerate(
        (('T01', None, 'verified'), ('T03', tampered, 'contradiction'), ('T06', unreadable, 'unverified'))
    ):
        head = judge.read_store(store)[1][-1]
        receipt = channel.submit(
            store,
            intent_for(task_id, initial, base_version=head, edit_id=f'readback-{n:04d}'),
            lease,
            TOOLS,
            reader=reader,
        )
        assert receipt['outcome'] == 'committed' and receipt['readback']['status'] == status, receipt['readback']
        assert conforms('write-receipt', receipt)
        checks[status] = receipt
    assert '文档与提交的候选不一致' in checks['contradiction']['readback']['detail']
    assert '后置条件不成立' not in checks['contradiction']['readback']['detail']  # c2 gain is not what T03 sets
    assert 'database is locked' in checks['unverified']['readback']['detail']
    assert [c for c in checks['unverified']['checks'] if c['name'] == 'readback'][0]['status'] == 'fail'


def test_correcting_a_caption_with_explicit_line_breaks_drops_the_stale_breaks(work, tmp_path):
    """Line breaks are offsets bound to the text's digest: new text cannot keep them, but the edit must still go
    through, with the cue back on automatic wrapping and its other per-cue style kept."""
    store, initial = work
    doc = copy.deepcopy(initial['head_document'])
    text = doc['captions']['cap2']['text']
    doc['captions']['cap2']['style_override'] = {
        'font_size': 30,
        'line_breaks': {'text_sha256': hashlib.sha256(text.encode('utf-8')).hexdigest(), 'offsets': [2]},
    }
    (tmp_path / 'broken').mkdir()
    setup_state.commit(store, TOOLS, tmp_path / 'broken', doc, 'human', 'break cap2 by hand')
    head = judge.read_store(store)
    lease = channel.open_lease(store, 'test-host')['lease_id']
    receipt = channel.submit(
        store,
        intent(
            initial,
            'edit_caption',
            {'caption_id': 'cap2', 'text': '三点之前提交'},
            ['captions.cap1', 'notes'],
            'edit-breaks-0001',
            head[1][-1],
        ),
        lease,
        TOOLS,
    )
    assert (receipt['outcome'], receipt['readback']['status']) == ('committed', 'verified'), receipt
    cue = judge.read_store(store)[0]['captions']['cap2']
    assert cue['text'] == '三点之前提交' and cue['style_override'] == {'font_size': 30}


def test_crash_between_store_commit_and_ledger_is_recovered(work, tmp_path):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    want = intent_for('T07', initial)
    proposal = channel.propose(store, want, lease, TOOLS)
    (tmp_path / 'crash').mkdir()
    work_ops.work_version(
        {
            'operation': 'work-version',
            'action': 'commit',
            'store': str(store),
            'expected_version': initial['head_version'],
            'candidate': proposal['candidate'],
            'author': 'agent',
            'message': 'landed before the ledger was updated',
            'write_lease': lease,
        },
        tmp_path / 'crash',
        TOOLS,
    )
    ledger = sqlite3.connect(str(channel.channel_dir(store) / 'ledger.sqlite3'))
    ledger.execute("UPDATE edits SET state='committing' WHERE edit_id=?", (want['edit_id'],))
    ledger.commit()
    ledger.close()
    receipt = channel.commit(store, want['edit_id'], lease, TOOLS)
    assert (receipt['outcome'], receipt['readback']['status']) == ('committed', 'verified')
    assert sequence(store) == initial['head_sequence'] + 1
    assert receipt['new_version'] == judge.read_store(store)[1][-1]


def test_another_edit_with_the_same_candidate_is_not_taken_for_this_one(work):
    """Two edit ids ask for the same change on the same base, so their candidates hash the same. The first lands and
    a later edit moves the gain on. Committing the second then fails its version check, and the revision the first
    one wrote is not this edit's: it is rejected, never reported as committed at the old revision."""
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    first, second, third, fourth = (
        intent(initial, 'set_clip', {'clip_id': 'c2', 'gain_db': -3}, edit_id=f'edit-twin-000{n}') for n in (1, 2, 4, 5)
    )
    proposals = [channel.propose(store, want, lease, TOOLS) for want in (first, second, third, fourth)]
    assert len({proposal['candidate']['sha256'] for proposal in proposals}) == 1
    assert channel.commit(store, first['edit_id'], lease, TOOLS)['outcome'] == 'committed'
    head = judge.read_store(store)[1][-1]
    later = channel.submit(
        store,
        intent(initial, 'set_clip', {'clip_id': 'c2', 'gain_db': -6}, base_version=head, edit_id='edit-twin-0003'),
        lease,
        TOOLS,
    )
    assert later['outcome'] == 'committed', later.get('rejection')
    receipt = channel.commit(store, second['edit_id'], lease, TOOLS)
    assert receipt['outcome'] == 'rejected', receipt
    assert receipt['rejection']['code'] in ('WORK_VERSION_CONFLICT', 'CANDIDATE_BASE_CONFLICT')
    assert receipt['readback']['status'] == 'verified' and conforms('write-receipt', receipt)
    assert sequence(store) == initial['head_sequence'] + 2
    # The same holds for a twin whose commit had crashed half way and is resumed, and for one that is discarded.
    ledger = sqlite3.connect(str(channel.channel_dir(store) / 'ledger.sqlite3'))
    ledger.execute("UPDATE edits SET state='committing' WHERE edit_id=?", (third['edit_id'],))
    ledger.commit()
    ledger.close()
    resumed = channel.commit(store, third['edit_id'], lease, TOOLS)
    assert resumed['outcome'] == 'rejected' and resumed['readback']['status'] == 'verified', resumed
    assert sequence(store) == initial['head_sequence'] + 2
    dropped = channel.discard(store, fourth['edit_id'], lease)
    assert dropped['readback']['status'] == 'verified', dropped['readback']


@pytest.mark.parametrize('order', ['retry-lands-first', 'retry-conflicts-after-landing'])
def test_overlapping_commits_of_one_edit_record_one_committed_edit(work, monkeypatch, order):
    """A client retries commit while the first call is still running. Whichever store write loses the race fails
    its version check because of the edit itself; that is not a rejection, and it never overwrites the record."""
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    want = intent_for('T01', initial)
    channel.propose(store, want, lease, TOOLS)
    real, calls, retried = channel.work_ops.work_version, [], {}

    def interleaved(request, folder, tools):
        calls.append(request['expected_version'])
        if len(calls) == 1 and order == 'retry-lands-first':  # the retry runs to the end before the first writes
            retried['receipt'] = channel.commit(store, want['edit_id'], lease, TOOLS)
        if len(calls) == 1 and order == 'retry-conflicts-after-landing':
            state = real(request, folder, tools)  # the first lands; the retry already looked and found nothing
            retried['receipt'] = channel.commit(store, want['edit_id'], lease, TOOLS)
            return state
        return real(request, folder, tools)

    monkeypatch.setattr(
        channel,
        '_landed',
        lambda store, sha, real_landed=channel._landed: (
            None if len(calls) == 1 and not retried else real_landed(store, sha)
        ),
    )
    monkeypatch.setattr(channel.work_ops, 'work_version', interleaved)
    first = channel.commit(store, want['edit_id'], lease, TOOLS)
    assert len(calls) == 2
    outcomes = {first['outcome'], retried['receipt']['outcome']}
    assert outcomes == {'committed', 'replayed'}, (first, retried['receipt'])
    assert first['new_version'] == retried['receipt']['new_version'] == judge.read_store(store)[1][-1]
    assert sequence(store) == initial['head_sequence'] + 1
    assert channel.commit(store, want['edit_id'], lease, TOOLS)['outcome'] == 'replayed'


def test_a_listed_frozen_clip_set_keeps_the_head_order_not_the_written_one(work):
    """clips:c4,c3 picks two clips; the frozen order is the head's (c3 then c4). Swapping them is refused, and an
    edit elsewhere passes even though the reference lists them the other way round."""
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    swap = channel.submit(
        store,
        intent(initial, 'reorder', {'clip_ids': ['c4', 'c3']}, frozen=['clips:c4,c3'], edit_id='edit-order-0001'),
        lease,
        TOOLS,
    )
    assert swap['outcome'] == 'rejected' and swap['rejection']['conflicts'] == ['clips:order'], swap.get('rejection')
    gain = channel.submit(
        store,
        intent(
            initial, 'set_clip', {'clip_id': 'c2', 'gain_db': -3}, frozen=['clips:c4,c3'], edit_id='edit-order-0002'
        ),
        lease,
        TOOLS,
    )
    assert gain['outcome'] == 'committed', gain.get('rejection')


def test_frozen_timing_is_checked_in_rendered_frames_too():
    """0.51 s + 0.49 s render as 13 + 12 frames at 25 fps; two 0.5 s clips as 12 + 12 (round half to even, as
    normalize_plan rounds). The summed seconds agree, the picture after them moves one frame: frozen duration and
    positions both catch it."""

    def doc(lengths):
        clips = [{'id': f'c{n}', 'source_id': 's', 'start': 0, 'end': length} for n, length in enumerate(lengths, 1)]
        return {'plan': {'fps': '25', 'clips': clips + [{'id': 'c3', 'source_id': 's', 'start': 0, 'end': 1}]}}

    head, candidate = doc([0.51, 0.49]), doc([0.5, 0.5])
    checks, conflicts, unknown = channel.frozen_conflicts(head, candidate, ['duration', 'positions:c3'])
    assert unknown == [] and conflicts == ['duration:2->1.96', 'positions.c3'], conflicts
    assert channel.frozen_conflicts(head, doc([0.51, 0.49]), ['duration', 'positions:c3'])[1] == []


def test_captions_across_kept_parts_end_on_the_same_picture():
    """Sixty kept 0.51 s parts at 25 fps render as 13 frames each. A caption over all of them ends 59 parts later,
    0.51 s into the last part: 59 x 0.52 + 0.51 = 31.19 s after its start, not the 30.6 s of summed seconds."""
    parts = [(Fraction(k), Fraction(k) + Fraction('0.51')) for k in range(60)]
    clip = {'id': 'c1', 'source_id': 's', 'start': 0, 'end': 60}
    doc = {
        'plan': {'fps': '25', 'clips': [clip]},
        'audio_tracks': {},
        'visual_layers': {},
        'captions': {'cap': {'clip_id': 'c1', 'start': 0, 'end': 59.51, 'text': '整段'}},
    }
    channel._cut_clips(doc, {0: (clip, parts)}, ['c1'], set(), [])
    cue = doc['captions']['cap']
    assert (cue['clip_id'], Fraction(str(cue['start'])), Fraction(str(cue['end']))) == ('c1', 0, Fraction('31.19'))
    assert channel._place(parts, Fraction(0), Fraction('59.51'))[2] == Fraction('30.6'), 'without fps: summed seconds'


def test_sound_that_starts_before_its_anchor_keeps_its_offset_when_the_anchor_is_cut():
    """Music anchored to c2 at offset -0.5 starts half a second before c2. Cutting the middle of c2 leaves its first
    part where c2 began, so the music keeps that offset rather than moving to the part's start (offset 0)."""
    c1 = {'id': 'c1', 'source_id': 's', 'start': 0, 'end': 2}
    c2 = {'id': 'c2', 'source_id': 's', 'start': 2, 'end': 6}
    for parts in ([(Fraction(2), Fraction(3)), (Fraction(4), Fraction(6))], [(Fraction('2.5'), Fraction(6))]):
        doc = {
            'plan': {'fps': '25', 'clips': [c1, c2]},
            'captions': {},
            'visual_layers': {},
            'audio_tracks': {'music': {'anchor_clip_id': 'c2', 'offset': -0.5}},
        }
        channel._cut_clips(doc, {1: (c2, parts)}, ['c1', 'c2'], set(), [])
        track = doc['audio_tracks']['music']
        assert (track['anchor_clip_id'], Fraction(str(track['offset']))) == ('c2', Fraction('-0.5')), (parts, track)


def test_trim_and_insert_keep_anchored_material_on_its_picture(work):
    store, initial = work
    lease = channel.open_lease(store, 'test-host')['lease_id']
    trimmed = channel.submit(store, intent(initial, 'trim_clip', {'clip_id': 'c2', 'start': 0.2}), lease, TOOLS)
    assert trimmed['outcome'] == 'committed' and trimmed['readback']['status'] == 'verified', trimmed
    document, history, _ = judge.read_store(store)
    assert {k: document['captions']['cap2'][k] for k in ('start', 'end')} == {'start': 0.1, 'end': 1.3}
    # "shifted" is any change of frame span, so the trimmed clip itself counts as well.
    assert trimmed['actual_diff']['captions'] == ['cap2']
    assert {k: trimmed['actual_diff']['clips'][k] for k in ('changed', 'shifted')} == {
        'changed': ['c2'],
        'shifted': ['c2', 'c3', 'c4', 'c5'],
    }
    inserted = channel.submit(
        store,
        intent(
            initial,
            'insert',
            {
                'source': {'file': initial['clip_09'], 'start': 0, 'end': 1},
                'after_clip_id': 'c2',
                'audio_policy': 'mute',
            },
            frozen=['clips:c1..c5', 'captions'],
            edit_id='edit-insert-01',
            base_version=history[-1],
        ),
        lease,
        TOOLS,
    )
    assert inserted['outcome'] == 'committed' and inserted['readback']['status'] == 'verified', inserted
    document = judge.read_store(store)[0]
    order = [c['id'] for c in document['plan']['clips']]
    new_id = inserted['actual_diff']['clips']['added'][0]
    assert order == ['c1', 'c2', new_id, 'c3', 'c4', 'c5'] and document['plan']['clips'][2]['mute'] is True
    assert inserted['actual_diff']['clips']['shifted'] == ['c3', 'c4', 'c5']


def test_undoing_a_notes_change_opens_exactly_those_notes(work, tmp_path):
    store, initial = work
    head = setup_state.read_head(store)
    document = copy.deepcopy(head['document'])
    document['notes']['memo'] = {'text': '先留着'}
    document['captions']['cap1']['text'] = '名额已满'
    setup_state.commit(store, TOOLS, tmp_path, document, 'human', 'a note and a caption')
    after = setup_state.read_head(store)
    lease = channel.open_lease(store, 'test-host')['lease_id']
    undone = channel.submit(
        store,
        intent(initial, 'undo_edit', {'sequence': after['sequence']}, base_version=after['version']),
        lease,
        TOOLS,
    )
    assert undone['outcome'] == 'committed' and undone['readback']['status'] == 'verified', undone.get('rejection')
    restored = judge.read_store(store)[0]
    assert 'memo' not in restored['notes'] and restored['captions']['cap1'] == head['document']['captions']['cap1']
    scope = json.loads(next(c['detail'] for c in undone['checks'] if c['name'] == 'scope'))
    assert scope['note_keys'] == ['memo']


def test_an_alias_of_the_store_shares_its_lease_ledger(work, tmp_path):
    store, _ = work
    alias = tmp_path / 'alias' / 'work.sqlite3'
    alias.parent.mkdir()
    alias.symlink_to(store)
    lease = channel.open_lease(store, 'test-host')['lease_id']
    assert channel.channel_dir(alias) == channel.channel_dir(store)
    with pytest.raises(runtime.ContractError, match='WORK_LEASE_HELD'):
        channel.lease_gate(alias, None)
    with pytest.raises(channel.ChannelError, match='LEASE_HELD'):
        channel.open_lease(alias, 'second-host')
    channel.lease_gate(alias, lease)


def test_restoring_other_bytes_under_the_same_source_id_breaks_a_frozen_clip(work, tmp_path):
    """restore_version can bring back a source entry with the same id but other media: a frozen clip whose record is
    unchanged must still count as changed, because its picture and sound are."""
    store, initial = work
    head = setup_state.read_head(store)
    sid = next(c['source_id'] for c in head['document']['plan']['clips'] if c['id'] == 'c1')
    original = head['document']['plan']['sources'][sid]
    other = tmp_path / 'c1-other.mp4'
    subprocess.run(
        [
            shutil.which('ffmpeg'),
            '-nostdin',
            '-v',
            'error',
            '-i',
            original['path'],
            '-c',
            'copy',
            '-metadata',
            'comment=other bytes',
            str(other),
        ],
        check=True,
    )
    document = copy.deepcopy(head['document'])
    document['plan']['sources'][sid] = {'path': str(other), 'sha256': hashlib.sha256(other.read_bytes()).hexdigest()}
    assert document['plan']['sources'][sid]['sha256'] != original['sha256']
    setup_state.commit(store, TOOLS, tmp_path, document, 'human', 'c1 from other bytes')
    after = setup_state.read_head(store)
    lease = channel.open_lease(store, 'test-host')['lease_id']
    frozen = channel.submit(
        store,
        intent(
            initial,
            'restore_version',
            {'sequence': head['sequence']},
            frozen=['clips:c1'],
            base_version=after['version'],
        ),
        lease,
        TOOLS,
    )
    assert frozen['outcome'] == 'rejected', 'the frozen clip would show the earlier bytes'
    assert 'clips.c1.source' in frozen['rejection']['conflicts']
    assert setup_state.read_head(store)['version'] == after['version']
    allowed = channel.submit(
        store,
        intent(
            initial,
            'restore_version',
            {'sequence': head['sequence']},
            frozen=['clips:c2'],
            base_version=after['version'],
            edit_id='edit-test-0002',
        ),
        lease,
        TOOLS,
    )
    assert allowed['outcome'] == 'committed', allowed.get('rejection')


def test_json_entry_point(work, tmp_path, capsys):
    store, initial = work
    lease = channel.handle({'operation': 'edit.lease', 'store': str(store), 'holder': 'cli'})
    request = tmp_path / 'submit.json'
    request.write_text(
        json.dumps(
            {
                'operation': 'edit.submit',
                'store': str(store),
                'lease_id': lease['lease_id'],
                'intent': intent_for('T03', initial),
            },
            ensure_ascii=False,
        ),
        encoding='utf-8',
    )
    assert channel.main([str(request)]) == 0
    assert json.loads(capsys.readouterr().out)['outcome'] == 'committed'
    bad = tmp_path / 'bad.json'
    bad.write_text(
        json.dumps(
            {
                'operation': 'edit.commit',
                'store': str(store),
                'edit_id': 'never-proposed',
                'lease_id': lease['lease_id'],
            }
        ),
        encoding='utf-8',
    )
    assert channel.main([str(bad)]) == 1
    assert 'EDIT_NOT_PROPOSED' in capsys.readouterr().out
