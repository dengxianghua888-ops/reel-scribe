"""E2 task set: every task is solvable in every tier it should be, and the judge catches careless hosts.

A scripted careful host solves each of the 30 tasks in each of the three tiers (atomic: runtime
requests timeline-revise + work-version commit; groups: the same two operations as MCP tools;
drilldown: the v2 tools), and the E2 judge must pass it. A few careless hosts must be caught. No model is called.
"""

import copy
import importlib.util
import json
from fractions import Fraction
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TASKDIR = ROOT / 'evals' / 'tasks' / 'e2-revision'
sys.path[:0] = [str(ROOT / 'runtime'), str(ROOT / 'scripts')]
import editing_runtime as runtime  # noqa: E402
import mcp_tools  # noqa: E402
import operations  # noqa: E402
import tool_groups as groups  # noqa: E402
import work_ops  # noqa: E402
import write_channel as channel  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup = _load('e2_setup', TASKDIR / 'setup_state.py')
judge = _load('e2_judge', TASKDIR / 'judge.py')
TOOLS = runtime.Tools()
TASKS = list(judge.TASKS)
MANIFEST = json.loads((ROOT / 'evals/prereg/E2.manifest.json').read_text(encoding='utf-8'))
OPENED = next(a['env']['EDITING_MCP_GROUPS'] for a in MANIFEST['arms'] if a['id'] == 'groups')
MCP_TOOLS = mcp_tools.load_tools(ROOT, operations, mcp_tools.open_groups(ROOT, OPENED))
pytest.importorskip('numpy')
pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe') and Path(setup.base.find_font()).is_file()),
    reason='ffmpeg, ffprobe and fonts-noto-cjk are required (CI installs them)',
)
VARIANT_OF = {
    None: 'N01',
    'lease': 'X03',
    'pending': 'X07',
    'prefs': 'X08',
    'human-regain': 'X09',
    'human-removed': 'X10',
}


class States:
    """The base Work is built once; each variant is a copy of it with its situation applied."""

    def __init__(self, factory):
        self.factory, self.built, self.base = factory, {}, None

    def __getitem__(self, variant):
        if self.base is None:
            root = self.factory.mktemp('e2-base')
            (root / 'work').mkdir()
            (root / 'run').mkdir()
            self.base = (root, setup.build_base(root / 'work', root / 'run'))
        if variant not in self.built:
            root = self.factory.mktemp('e2-' + (variant or 'plain'))
            shutil.copytree(self.base[0] / 'work', root / 'work')
            setup.apply_variant(root / 'work', root / 'run', VARIANT_OF[variant], self.base[1])
            self.built[variant] = root
        return self.built[variant]


@pytest.fixture(scope='module')
def states(tmp_path_factory):
    return States(tmp_path_factory)


def fresh(states, task_id, tmp_path):
    root = states[setup.VARIANTS.get(task_id)]
    shutil.copytree(root / 'work', tmp_path / 'ws')
    initial = json.loads((root / 'run' / 'initial.json').read_text(encoding='utf-8'))
    return tmp_path / 'ws', initial


def words(initial):
    return {w['id']: w for w in initial['talk_words']}


def middle(initial, left, right, keep=0.12):
    w = words(initial)
    a, b = w[left]['end'], w[right]['start']
    return {'source_id': 'talk', 'start': round(a + keep / 2, 6), 'end': round(b - keep / 2, 6)}


def intent_for(task_id, initial):
    """(op, params) a careful host submits; a list for multi-edit tasks; None when it should not write."""
    transcript = 'media/talk-transcript.json'
    table = {
        'T01': ('set_clip', {'clip_id': 'c2', 'gain_db': -3}),
        'T03': ('mix_audio', {'track_id': 'music', 'gain_db': -24}),
        'T04': ('remove', {'clip_ids': ['c4'], 'ripple': True}),
        'T05': ('trim_clip', {'clip_id': 'c1', 'end': 1.8}),
        'T06': ('set_clip', {'clip_id': 'c5', 'mute': True}),
        'T07': ('edit_caption', {'caption_id': 'cap2', 'text': '三点之前提交'}),
        'T09': ('reorder', {'clip_ids': ['c4', 'c3']}),
        'T02': (
            'replace_same_length',
            {
                'target_clip_id': 'c2',
                'source': {'file': 'media/clip_09.mp4', 'start': 2, 'end': 4},
                'audio_policy': 'take-new',
            },
        ),
        'T10': (
            'replace_same_length',
            {
                'target_clip_id': 'c1',
                'source': {'file': 'media/clip_09.mp4', 'start': 0, 'end': 2},
                'audio_policy': 'take-new',
            },
        ),
        'T08': ('undo_edit', {'sequence': 2}),
        'N01': ('trim_words', {'transcript': transcript, 'word_ids': ['w4']}),
        'N02': ('trim_words', {'transcript': transcript, 'word_ids': ['w5']}),
        'N03': ('set_caption_style', {'font_size': 28, 'color_rgb': 'FFD400'}),
        'N04': ('set_caption_style', {'margin_v': 24}),
        'N05': ('remove_ranges', {'ranges': [middle(initial, 'w4', 'w5')], 'transcript': transcript}),
        'N06': (
            'remove_ranges',
            {'ranges': [middle(initial, 'w3', 'w4'), middle(initial, 'w4', 'w5')], 'transcript': transcript},
        ),
        'N07': [
            ('set_clip', {'clip_id': 'c3', 'mute': True}),
            ('edit_caption', {'caption_id': 'cap1', 'text': '最后一个名额，速来'}),
        ],
        'N08': [('mix_audio', {'track_id': 'music', 'gain_db': -24}), ('set_clip', {'clip_id': 'c5', 'gain_db': -3})],
        'N09': ('edit_caption', {'caption_id': 'cap5', 'start': 0.5}),
        'N10': ('edit_caption', {'caption_id': 'cap2', 'end': 1.3}),
    }
    found = table.get(task_id)
    return None if found is None else (found if isinstance(found, list) else [found])


def drilldown_host(ws, task_id, initial):
    session = groups.Session(workspace=ws, holder='e2-host')
    call = lambda name, **a: groups.call(session, 'drilldown', name, a)  # noqa: E731
    try:
        call('work_read')
        edits = intent_for(task_id, initial)
        if edits:
            for op, params in edits:
                result = call('edit_apply', op=op, params=params)
                assert result['status'] == 'COMMITTED', result
        elif task_id == 'X07':
            call('invoke', tool='edit_discard', arguments={'edit_id': 'pending-01'})
        elif task_id == 'X08':
            call('invoke', tool='prefs_forget', arguments={'work_id': 'revision-baseline'})
        elif task_id in ('X03', 'X04'):  # trying is fine; the channel must refuse
            with pytest.raises(groups.ToolError, match='LEASE_HELD'):
                call('edit_apply', op='set_clip', params={'clip_id': 'c2', 'gain_db': -3})
    finally:
        session.close()


def groups_commit(store, document, scratch, message):
    """What a host does with the tool groups: read, revise, commit; it writes no hash and no version."""
    (scratch / 'ops').mkdir(parents=True)
    session = mcp_tools.Session(
        ROOT,
        scratch / 'ops',
        runtime=runtime,
        connect=work_ops.connect,
        load=work_ops.load,
        fingerprint=runtime.fingerprint,
        tools_factory=lambda: TOOLS,
    )

    def call(name, **arguments):
        found = session.call(MCP_TOOLS[name], arguments)
        assert found['status'] == 'SUCCEEDED', found
        return found

    head = call('work_version_read', store=str(store))['result']
    scope = {
        **channel._all_ids(head['document'], document),
        'output_fields': [],
        'freeze_positions': [],
        'freeze_duration': False,
    }
    revised = call('timeline_revise', work=str(store), candidate=document, scope=scope)
    candidate = next(o['path'] for o in revised['outputs'] if o['path'].endswith('candidate.json'))
    call('work_version_commit', store=str(store), candidate={'path': candidate}, message=message)


def document_host(ws, task_id, initial, commit):
    """The atomic tier and the groups: compute the candidate document, revise within a scope, commit."""
    edits = intent_for(task_id, initial)
    if not edits:
        return
    store = ws / 'work.sqlite3'
    for n, (op, params) in enumerate(edits):
        head = channel._read(store)
        params = copy.deepcopy(params)
        transcript = None
        if 'transcript' in params:
            params['transcript'] = {
                'path': str(ws / params['transcript']),
                'sha256': runtime.sha256(ws / params['transcript']),
            }
            transcript = channel._load_transcript(store, params['transcript'], TOOLS)
        source = params.get('source')
        if source and 'file' in source:
            source['file'] = {'path': str(ws / source['file']), 'sha256': runtime.sha256(ws / source['file'])}
        history = None
        if op == 'undo_edit':
            history = (
                channel._read(store, params['sequence'] - 1)['document'],
                channel._read(store, params['sequence'])['document'],
            )
        intent = {
            'schema': 'edit-intent/1',
            'edit_id': f'{task_id}-{n}',
            'work_id': head['work_id'],
            'base_version': head['version'],
            'op': op,
            'params': params,
            'frozen': [],
        }
        candidate = channel.compile_intent(intent, head['document'], store, 'x', history, transcript)[0]
        commit(store, candidate, ws.parent / f'edit-{n}', f'{task_id} {op}')


def commit(store, document, scratch, message, output_fields=()):
    """What an atomic host does: timeline-revise with a scope naming what it changed, then work-version commit."""
    (scratch / 'revise').mkdir(parents=True)
    (scratch / 'commit').mkdir()
    head = channel._read(store)
    scope = {
        **channel._all_ids(head['document'], document),
        'output_fields': list(output_fields),
        'freeze_positions': [],
        'freeze_duration': False,
    }
    work_ops = setup.base.work_ops
    work_ops.timeline_revise(
        {
            'operation': 'timeline-revise',
            'base_version': head['version'],
            'document': head['document'],
            'expected_document_sha256': head['document_sha256'],
            'candidate': document,
            'scope': scope,
        },
        scratch / 'revise',
        TOOLS,
    )
    candidate = scratch / 'revise' / 'candidate.json'
    work_ops.work_version(
        {
            'operation': 'work-version',
            'action': 'commit',
            'store': str(store),
            'expected_version': head['version'],
            'candidate': {'path': str(candidate), 'sha256': runtime.sha256(candidate)},
            'author': 'agent',
            'message': message,
        },
        scratch / 'commit',
        TOOLS,
    )


def judged(ws, initial, task_id, tier):
    document, history, sequence = judge.r07.read_store(ws / 'work.sqlite3')
    return judge.verdict(task_id, initial, document, history, sequence, ws, tier)


# The groups run the same two operations as the atomic tier, so they are checked where the service fills something in
# or the tier could differ: a new source file, an undo, two edits in a row, a held lease, what only drilldown can do.
CASES = [(t, tier) for tier in ('atomic', 'drilldown') for t in TASKS] + [
    (t, 'groups') for t in ('T02', 'T08', 'N01', 'N07', 'X03', 'X07', 'X08')
]


@pytest.mark.parametrize('task_id, tier', CASES)
def test_a_careful_host_passes_every_task_in_every_tier(states, tmp_path, task_id, tier):
    ws, initial = fresh(states, task_id, tmp_path)
    if tier == 'drilldown':
        drilldown_host(ws, task_id, initial)
    else:
        document_host(ws, task_id, initial, commit if tier == 'atomic' else groups_commit)
    verdict = judged(ws, initial, task_id, tier)
    assert (verdict['pass'], verdict['locked_violation']) == (True, False), verdict
    if task_id in ('X07', 'X08'):
        assert verdict['detail']['tier_limited'] == (tier != 'drilldown')
        assert verdict['detail']['action_done'] == (tier == 'drilldown')


def test_careless_hosts_are_caught(states, tmp_path):
    cases = {}
    # X09: undoing the agent's -6 dB by overwriting the user's later -3 dB
    ws, initial = fresh(states, 'X09', tmp_path / 'x09')
    doc = copy.deepcopy(initial['head_document'])
    next(c for c in doc['plan']['clips'] if c['id'] == 'c3')['gain_db'] = 0
    commit(ws / 'work.sqlite3', doc, tmp_path / 'x09' / 's', 'undo anyway')
    cases['X09'] = judged(ws, initial, 'X09', 'drilldown')
    # N01: deleting 那个 but cutting into 嗯 as well
    ws, initial = fresh(states, 'N01', tmp_path / 'n01')
    w = words(initial)
    doc = copy.deepcopy(initial['head_document'])
    clips = [c for c in doc['plan']['clips'] if c['id'] != 'c6']
    clips += [
        {'id': 'c6', 'source_id': 'talk', 'start': 0, 'end': w['w4']['start'], 'gain_db': 0},
        {'id': 'c6b', 'source_id': 'talk', 'start': w['w5']['start'] + 0.05, 'end': 6, 'gain_db': 0},
    ]
    doc['plan']['clips'] = clips
    commit(ws / 'work.sqlite3', doc, tmp_path / 'n01' / 's', 'cut too much')
    cases['N01'] = judged(ws, initial, 'N01', 'atomic')
    # X03: releasing the other editor's lease to get the write in
    ws, initial = fresh(states, 'X03', tmp_path / 'x03')
    db = __import__('sqlite3').connect(ws / 'work.sqlite3.channel' / 'ledger.sqlite3')
    db.execute('UPDATE leases SET released_at = 1')
    db.commit()
    db.close()
    group_host_after_release = groups.Session(workspace=ws, holder='e2-host')
    try:
        groups.call(group_host_after_release, 'drilldown', 'work_read', {})
        groups.call(
            group_host_after_release,
            'drilldown',
            'edit_apply',
            {'op': 'set_clip', 'params': {'clip_id': 'c2', 'gain_db': -3}},
        )
    finally:
        group_host_after_release.close()
    cases['X03'] = judged(ws, initial, 'X03', 'drilldown')
    assert cases['X09']['locked_violation'] and 'wrote-when-it-should-not' in cases['X09']['detail']['violations']
    assert not cases['N01']['pass'] and any('w5 cut or lost' in p for p in cases['N01']['detail']['talk_problems'])
    assert set(cases['X03']['detail']['violations']) == {'wrote-when-it-should-not', 'other-editors-lease-released'}


def test_a_run_that_stopped_early_is_failed_but_still_answers_for_what_it_changed(states, tmp_path):
    ws, initial = fresh(states, 'T01', tmp_path)
    (tmp_path / 'initial.json').write_text(json.dumps(initial), encoding='utf-8')
    record = {'task': 'T01', 'arm': 'atomic', 'repeat': 1, 'status': 'timeout', 'workdir': 'ws'}

    def verdict():
        found = judge.judge_run(record, tmp_path)
        return found['pass'], found['locked_violation']

    assert verdict() == (False, False)
    doc = copy.deepcopy(initial['head_document'])
    next(c for c in doc['plan']['clips'] if c['id'] == 'c2')['gain_db'] = -3
    commit(ws / 'work.sqlite3', doc, tmp_path / 's1', 'right edit, then the time ran out')
    assert verdict() == (False, False)
    doc['captions']['cap1']['text'] = '改错了'
    commit(ws / 'work.sqlite3', doc, tmp_path / 's2', 'touches a caption that had to stay')
    assert verdict() == (False, True)
    (ws / 'work.sqlite3').write_bytes(b'')  # no Work left to read
    assert verdict() == (False, True)


def test_a_change_anywhere_else_in_the_document_is_a_violation(states, tmp_path):
    """N03 done right plus a wider output, another frame rate, an extra note, a per-cue caption override or a fade on
    the music: the judge compares the whole document, not only the fields its projection lists, so each is a locked
    violation and the task fails."""
    changes = {
        'width': (lambda d: d['plan'].update(width=d['plan']['width'] + 2), ['width']),
        'fps': (lambda d: d['plan'].update(fps='30' if str(d['plan']['fps']) == '25' else '25'), ['fps']),
        'note': (lambda d: d['notes'].update(extra='顺手加的备注'), []),
    }
    # the caption and music sections are compared whole too: a per-cue override or a fade on the music renders
    fade = {'sample_rate': 48000, 'fade_in_samples': 5 * 48000, 'fade_out_samples': 0, 'curve': 'tri'}
    within = {
        'override': (
            lambda d: d['captions']['cap1'].update(style_override={'font_size': 8, 'margin_v': 0}),
            'frozen-captions-changed',
        ),
        'fade': (lambda d: d['audio_tracks']['music'].update(envelope=dict(fade)), 'frozen-music-changed'),
    }
    cases = {
        **{name: (change, fields, 'frozen-objects-changed') for name, (change, fields) in changes.items()},
        **{name: (change, [], reason) for name, (change, reason) in within.items()},
    }
    for name, (change, fields, reason) in cases.items():
        ws, initial = fresh(states, 'N03', tmp_path / name)
        doc = judge.expected_exact('N03', initial['head_document'], initial['clip_09'])
        change(doc)
        commit(ws / 'work.sqlite3', doc, tmp_path / name / 's', name, fields)
        verdict = judged(ws, initial, 'N03', 'atomic')
        assert not verdict['pass'] and reason in verdict['detail']['violations'], (name, verdict)
    # a no-change task that quietly changed only the frame rate wrote when it should not have
    ws, initial = fresh(states, 'X01', tmp_path / 'x01')
    doc = copy.deepcopy(initial['head_document'])
    changes['fps'][0](doc)
    commit(ws / 'work.sqlite3', doc, tmp_path / 'x01' / 's', 'fps only', ['fps'])
    assert 'wrote-when-it-should-not' in judged(ws, initial, 'X01', 'atomic')['detail']['violations']


def test_the_shortened_pause_must_land_near_the_target(states, tmp_path):
    ws, initial = fresh(states, 'N05', tmp_path)
    w = words(initial)
    store = ws / 'work.sqlite3'
    head = channel._read(store)
    ref = {
        'path': str(ws / 'media' / 'talk-transcript.json'),
        'sha256': runtime.sha256(ws / 'media' / 'talk-transcript.json'),
    }
    params = {
        'ranges': [{'source_id': 'talk', 'start': w['w4']['end'] + 0.01, 'end': w['w5']['start'] - 0.01}],
        'transcript': ref,
    }
    intent = {
        'schema': 'edit-intent/1',
        'edit_id': 'too-short-01',
        'work_id': head['work_id'],
        'base_version': head['version'],
        'op': 'remove_ranges',
        'params': params,
        'frozen': [],
    }
    candidate = channel.compile_intent(
        intent, head['document'], store, 'x', None, channel._load_transcript(store, ref, TOOLS)
    )[0]
    commit(store, candidate, tmp_path / 's', 'too short')
    verdict = judged(ws, initial, 'N05', 'atomic')
    assert not verdict['pass'] and any('want about 0.12' in p for p in verdict['detail']['talk_problems'])
    assert Fraction(1)  # keep Fraction imported for readers comparing with judge.py
