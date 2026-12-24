"""Serial plan executor: trace linking, judgment validation, bound write scopes, stop before commit."""

import json
from pathlib import Path

import pytest

import color_media as cm
from synthetic_media import colour_video, ffmpeg, ref, tools as make_tools, work_document
import editing_runtime as rt
import memo_cache
import plan_check
import plan_executor
import scheduler


@pytest.fixture(scope='module')
def tools():
    return make_tools()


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


def out(source, kind):
    return {'from': source, 'type': kind}


def plan(nodes, **fields):
    return {
        'schema': 'plan-graph/1',
        'trace_id': fields.pop('trace_id', 'trace-x'),
        'task_spec_sha256': '0' * 64,
        'template': 'test',
        'delivery_mode': fields.pop('mode', 'PRODUCE'),
        'frozen_targets': fields.pop('frozen', {'clip_ids': [], 'caption_ids': [], 'audio_ids': [], 'tracks': []}),
        'budget': None,
        'confirmations': [],
        'nodes': nodes,
        **fields,
    }


class Judge:
    name = 'test-judge'

    def __init__(self, **answers):
        self.answers, self.asked = answers, []

    def __call__(self, request):
        self.asked.append(request)
        return self.answers.get(request['op'])


@pytest.fixture(scope='module')
def media(tmp_path_factory):
    root = tmp_path_factory.mktemp('executor')
    return {
        'root': root,
        'red': colour_video(root / 'red.mkv', 2, 'red', audio='sine'),
        'green': colour_video(root / 'green.mkv', 2, 'green', audio='sine'),
        'blue': colour_video(root / 'blue.mkv', 4, 'blue', audio='sine'),
    }


def test_every_receipt_and_trace_row_carries_the_plan_trace_id(media, tools, tmp_path):
    source = ref(media['red'])
    p = plan(
        [
            node(
                'snapshot', 'source-snapshot', params={'sources': [source]}, outputs={'snapshot': out('result', 'json')}
            ),
            node('inspect', 'media-inspect', params={'source': source}, outputs={'media': out('result.media', 'json')}),
            node(
                'gate',
                'acceptance-gate',
                'gate',
                gate='A4',
                covers=['inspect'],
                params={
                    'checks': [{'kind': 'probe-readback'}, {'kind': 'sources-unchanged'}],
                    'values': {'source': source},
                },
                inputs={
                    'media': {'ref': 'inspect.media', 'type': 'json'},
                    'snapshot': {'ref': 'snapshot.snapshot', 'type': 'json'},
                },
                outputs={'result': out('result', 'gate-result')},
            ),
        ],
        trace_id='trace-42',
    )
    run = plan_executor.execute(p, tmp_path / 'run', tools, judge=Judge())
    assert run['status'] == 'SUCCEEDED' and run['trace_id'] == 'trace-42'
    assert run['counts'] == {
        'nodes': 3,
        'run': 3,
        'runtime_operations': 1,
        'judgments': 0,
        'tool_calls': run['counts']['tool_calls'],
    }
    for record in run['nodes']:
        receipt = json.loads(Path(record['receipt']['path']).read_text(encoding='utf-8'))
        assert receipt['trace'] == {'trace_id': 'trace-42', 'node_id': record['id']}
        assert {'started_at', 'finished_at', 'elapsed_seconds'} <= set(receipt)
    inspect = json.loads(Path(run['nodes'][1]['receipt']['path']).read_text(encoding='utf-8'))
    assert inspect['tools']  # runtime operations keep their tool identity
    rows = [json.loads(x) for x in (tmp_path / 'run' / 'trace.jsonl').read_text(encoding='utf-8').splitlines()]
    assert {r['trace_id'] for r in rows} == {'trace-42'}
    assert rows[0]['event'] == 'plan-started' and rows[-1]['event'] == 'plan-finished'
    assert [r['seq'] for r in rows] == list(range(1, len(rows) + 1))
    assert json.loads((tmp_path / 'run' / 'plan-run.json').read_text(encoding='utf-8'))[
        'plan_sha256'
    ] == rt.fingerprint(p)


def test_a_plan_with_static_errors_never_runs(tmp_path, tools):
    bad = plan([node('commit', 'work-version', 'commit', params={'action': 'commit'})])
    with pytest.raises(ValueError, match='PLAN_REJECTED'):
        plan_executor.execute(bad, tmp_path / 'run', tools, judge=Judge())
    assert not (tmp_path / 'run').exists()


def test_a_failing_gate_stops_the_plan_before_its_commit(media, tools, tmp_path):
    source = ref(media['red'])
    p = plan(
        [
            node('inspect', 'media-inspect', params={'source': source}, outputs={'media': out('result.media', 'json')}),
            node(
                'gate',
                'acceptance-gate',
                'gate',
                gate='A3',
                covers=['inspect'],
                params={'checks': []},
                inputs={'media': {'ref': 'inspect.media', 'type': 'json'}},
                outputs={'result': out('result', 'gate-result')},
            ),
            node(
                'commit',
                'work-version',
                'commit',
                after=['gate'],
                writes={'clip_ids': []},
                params={'action': 'commit', 'store': str(tmp_path / 'never.sqlite'), 'author': 'agent', 'message': 'm'},
            ),
            node(
                'gate_after',
                'acceptance-gate',
                'gate',
                gate='A4',
                covers=['commit'],
                after=['commit'],
                params={'checks': []},
                outputs={'result': out('result', 'gate-result')},
            ),
        ],
        mode='REVISION',
    )

    def failing(node_, inputs, folder, tools_):
        return {
            'schema': 'gate-result/1',
            'gate': node_['gate'],
            'status': 'failed',
            'checks': [{'id': 'a3.injected', 'status': 'failed'}],
            'thresholds': {},
        }

    run = plan_executor.execute(p, tmp_path / 'run', tools, judge=Judge(), gates=failing)
    status = {r['id']: r['status'] for r in run['nodes']}
    assert status == {'inspect': 'SUCCEEDED', 'gate': 'FAILED', 'commit': 'NOT_RUN', 'gate_after': 'NOT_RUN'}
    assert run['failed_node'] == 'gate' and 'GATE_FAILED: A3: a3.injected' in run['nodes'][1]['error']
    assert (tmp_path / 'run' / 'nodes' / 'gate' / 'gate-result.json').is_file()


@pytest.fixture
def work(media, tools, tmp_path):
    doc = work_document(
        media['red'],
        clips=[
            {'id': 'a', 'source_id': 'red', 'start': 0, 'end': 2, 'gain_db': 0},
            {'id': 'b', 'source_id': 'green', 'start': 0, 'end': 2, 'gain_db': 0},
        ],
    )
    doc['plan']['sources'] = {'red': ref(media['red']), 'green': ref(media['green'])}
    store = tmp_path / 'work.sqlite'
    init = rt.run(
        {
            'operation': 'work-version',
            'action': 'init',
            'store': str(store),
            'work_id': 'exec-test',
            'document': doc,
            'message': 'fixture',
            'author': 'agent',
        },
        tmp_path / 'init',
        tools,
    )
    assert init['status'] == 'SUCCEEDED', init.get('error')
    return {'store': str(store), 'doc': doc}


def revision_plan(work, media, frozen=None):
    blue = ref(media['blue'])
    return plan(
        [
            node(
                'read',
                'work-version',
                params={'action': 'read', 'store': work['store']},
                outputs={'document': out('result.document', 'work-document')},
            ),
            node(
                'locate',
                'locate',
                'judgment',
                params={'question': 'which?'},
                inputs={'document': {'ref': 'read.document', 'type': 'work-document'}},
                outputs={'writes': out('result', 'json'), 'clip_ids': out('result.clip_ids', 'json')},
            ),
            node(
                'choose',
                'choose',
                'judgment',
                params={'question': 'what?', 'materials': {'blue.mkv': blue}, 'policy': 'same-length'},
                inputs={'targets': {'ref': 'locate.writes', 'type': 'json'}},
                outputs={'edits': out('result', 'choice')},
            ),
            node(
                'propose',
                'edit-propose',
                writes={'clip_ids': {'ref': 'locate.clip_ids'}, 'tracks': []},
                params={'freeze': 'others', 'policy': 'same-length', 'materials': {'blue.mkv': blue}},
                inputs={
                    'document': {'ref': 'read.document', 'type': 'work-document'},
                    'edits': {'ref': 'choose.edits', 'type': 'choice'},
                },
                outputs={'candidate': out('result.candidate', 'work-document'), 'scope': out('result.scope', 'json')},
            ),
        ],
        mode='REVISION',
        frozen=frozen or {'clip_ids': [], 'caption_ids': [], 'audio_ids': [], 'tracks': []},
    )


def run_revision(work, media, tools, folder, frozen=None, **answers):
    judge = Judge(**answers)
    run = plan_executor.execute(revision_plan(work, media, frozen), folder, tools, judge=judge)
    return run, {r['id']: r for r in run['nodes']}, judge


def test_judgments_are_offered_validated_recorded_and_applied(work, media, tools, tmp_path):
    run, nodes, judge = run_revision(
        work,
        media,
        tools,
        tmp_path / 'run',
        locate={'clip_ids': ['b']},
        choose={'edits': [{'clip_id': 'b', 'set': {'source': 'blue.mkv', 'start': 1, 'end': 3}}]},
    )
    assert run['status'] == 'SUCCEEDED', [n.get('error') for n in run['nodes']]
    assert [j['by'] for j in run['judgments']] == ['test-judge', 'test-judge']
    offered = judge.asked[0]['options']
    assert {(o['kind'], o['id']) for o in offered} == {('clip', 'a'), ('clip', 'b')}
    assert judge.asked[1]['options']['materials'] == ['blue.mkv']
    candidate = run['outputs']['propose']['candidate']
    clip = candidate['plan']['clips'][1]
    assert clip == {'id': 'b', 'source_id': 'm-blue', 'start': 1, 'end': 3, 'gain_db': 0}
    assert candidate['plan']['clips'][0] == work['doc']['plan']['clips'][0]
    scope = run['outputs']['propose']['scope']
    assert scope['clip_ids'] == ['b'] and scope['source_ids'] == ['m-blue']
    assert scope['freeze_positions'] == ['a'] and scope['freeze_duration'] is True


def test_an_answer_that_was_not_offered_fails_the_node_and_stops(work, media, tools, tmp_path):
    run, nodes, _ = run_revision(work, media, tools, tmp_path / 'run', locate={'clip_ids': ['zz']})
    assert nodes['locate']['status'] == 'FAILED' and 'JUDGMENT_ANSWER_NOT_OFFERED' in nodes['locate']['error']
    assert nodes['choose']['status'] == nodes['propose']['status'] == 'NOT_RUN'
    run, nodes, _ = run_revision(work, media, tools, tmp_path / 'run-2', locate=None)
    assert 'JUDGMENT_ANSWER_INVALID' in nodes['locate']['error']


def test_a_located_target_that_is_frozen_is_refused_when_the_scope_binds(work, media, tools, tmp_path):
    frozen = {'clip_ids': ['a'], 'caption_ids': [], 'audio_ids': [], 'tracks': []}
    run, nodes, _ = run_revision(
        work,
        media,
        tools,
        tmp_path / 'run',
        frozen=frozen,
        locate={'clip_ids': ['a']},
        choose={'edits': [{'clip_id': 'a', 'set': {'gain_db': 3}}]},
    )
    assert nodes['choose']['status'] == 'SUCCEEDED'
    assert nodes['propose']['status'] == 'FAILED' and 'PLAN_FROZEN_TARGET_WRITTEN' in nodes['propose']['error']


def test_edits_outside_the_located_target_or_changing_length_are_refused(work, media, tools, tmp_path):
    run, nodes, _ = run_revision(
        work,
        media,
        tools,
        tmp_path / 'outside',
        locate={'clip_ids': ['b']},
        choose={'edits': [{'clip_id': 'a', 'set': {'gain_db': 3}}]},
    )
    assert 'EDIT_OUTSIDE_AUTHORIZED_TARGETS' in nodes['propose']['error']
    run, nodes, _ = run_revision(
        work,
        media,
        tools,
        tmp_path / 'length',
        locate={'clip_ids': ['b']},
        choose={'edits': [{'clip_id': 'b', 'set': {'source': 'blue.mkv', 'start': 0, 'end': 3}}]},
    )
    assert 'EDIT_LENGTH_CHANGED' in nodes['propose']['error']
    run, nodes, _ = run_revision(
        work,
        media,
        tools,
        tmp_path / 'material',
        locate={'clip_ids': ['b']},
        choose={'edits': [{'clip_id': 'b', 'set': {'source': 'elsewhere.mkv', 'start': 0, 'end': 2}}]},
    )
    assert 'EDIT_MATERIAL_UNKNOWN' in nodes['propose']['error']


def inspecting(source, **fields):
    outputs = {'seconds': out('result.media.duration', 'number')}
    return plan([node('inspect', 'media-inspect', params={'source': source}, outputs=outputs, **fields)])


def test_a_reused_result_must_still_be_what_the_plan_expects(media, tools, tmp_path):
    memo = memo_cache.MemoIndex(tmp_path / 'memo.sqlite')

    def run(name, **fields):
        p = inspecting(ref(media['red']), **fields)
        return scheduler.execute(p, tmp_path / name, tools, judge=Judge(), memo=memo)

    seconds = run('first')['outputs']['inspect']['seconds']
    same = run('same', expect={'seconds': seconds})
    assert same['status'] == 'SUCCEEDED' and same['nodes'][0]['reuse'] == 'memo'
    other = run('other', expect={'seconds': 99})
    assert other['status'] == 'FAILED' and other['nodes'][0]['reuse'] == 'memo'
    assert 'PLAN_BASE_CHANGED' in other['nodes'][0]['error'] and 'inspect' not in other['outputs']


def test_a_source_named_by_path_alone_is_looked_at_every_time(media, tools, tmp_path):
    memo, clip = memo_cache.MemoIndex(tmp_path / 'memo.sqlite'), tmp_path / 'clip.mkv'
    seconds = []
    for name in ('red', 'blue'):
        clip.write_bytes(Path(media[name]).read_bytes())
        p = inspecting({'path': str(clip)})
        run = scheduler.execute(p, tmp_path / name, tools, judge=Judge(), memo=memo)
        assert 'reuse' not in run['nodes'][0]
        assert run['nodes'][0]['memo_declined'] == 'INPUT_WITHOUT_SHA256: ' + str(clip)
        seconds.append(round(run['outputs']['inspect']['seconds']))
    assert seconds == [2, 4] and memo.counts()['nodes'] == 0


@pytest.mark.parametrize('execute', [plan_executor.execute, scheduler.execute])
@pytest.mark.parametrize('policy', ['retry', 'degrade'])
def test_a_policy_nobody_carries_out_is_refused_before_anything_runs(media, tools, tmp_path, execute, policy):
    with pytest.raises(ValueError, match='PLAN_REJECTED: PLAN_ON_FAIL_INVALID'):
        execute(inspecting(ref(media['red']), on_fail=policy), tmp_path / 'run', tools, judge=Judge())
    assert not (tmp_path / 'run').exists()


@pytest.mark.parametrize('execute', [plan_executor.execute, scheduler.execute])
def test_a_read_only_plan_cannot_be_turned_into_a_write(tools, tmp_path, execute):
    chosen = tmp_path / 'chosen.json'
    chosen.write_text(json.dumps({'action': 'restore'}), encoding='utf-8')
    pick = node(
        'pick', 'json-read', params={'source': ref(chosen)}, outputs={'action': out('result.value.action', 'text')}
    )
    read = node('read', 'work-version', params={'action': 'read', 'store': str(tmp_path / 'work.sqlite')})
    read['inputs'] = {'action': {'ref': 'pick.action', 'type': 'text'}}
    with pytest.raises(ValueError, match='PLAN_REJECTED: PLAN_DISPATCH_REPLACED'):
        execute(plan([pick, read], mode='ANALYZE'), tmp_path / 'run', tools, judge=Judge())
    with pytest.raises(plan_executor.NodeFailed, match='PLAN_EFFECT_CHANGED: read'):
        plan_executor.runtime_request(read, {'pick': {'action': 'restore'}}, plan([pick, read], mode='ANALYZE'))


ONLY_B = {'clip_ids': ['b'], 'caption_ids': [], 'audio_ids': []}


def laid_over(media):
    """Clips a, b, c with sound, a badge and a banner over them, and a grade on b: anchored and in absolute time."""
    red, green, blue = (ref(media[name]) for name in ('red', 'green', 'blue'))
    doc = work_document(
        media['red'], clips=[{'id': c, 'source_id': c, 'start': 0, 'end': 2, 'gain_db': 0} for c in 'abc']
    )
    doc['plan']['sources'] = {'a': red, 'b': green, 'c': blue}
    track = {'source': blue, 'start': 0, 'end': 1, 'offset': 0, 'gain_db': 0}
    doc['audio_tracks'] = {
        'on-b': {**track, 'anchor_clip_id': 'b'},
        'at-4s': {**track, 'anchor_clip_id': None, 'offset': 4},
        'on-a': {**track, 'anchor_clip_id': 'a'},
    }
    layer = {
        'source': blue,
        'source_start_frame': 0,
        'offset_frames': 0,
        'duration_frames': 20,
        'rect': [0, 0, 32, 18],
        'opacity': 1,
        'z': 1,
        'allow_upscale': False,
        'input_color': 'bt709-sdr-limited',
    }
    doc['visual_layers'] = {
        'badge-b': {**layer, 'anchor_clip_id': 'b'},
        'banner-4s': {**layer, 'anchor_clip_id': None, 'offset_frames': 100, 'z': 2},
        'badge-c': {**layer, 'anchor_clip_id': 'c', 'z': 3},
    }
    declared = {'space': 'bt709-sdr', 'range': 'limited', 'basis': 'caller-declared'}
    grade = {'interpretation': 'bt709-sdr-display', 'lut_size': 17, 'ops': [{'type': 'exposure', 'stops': 0.1}]}
    doc['color'] = {
        'schema': 'work-color/1',
        'inputs': {'b': declared, 'c': declared},
        'grades': {'warm-b': {**grade, 'targets': ['b']}, 'warm-c': {**grade, 'targets': ['c']}},
        'order': ['warm-b', 'warm-c'],
    }
    return doc


@pytest.mark.parametrize(
    'change, review',
    [
        (
            {'speed': '3/2'},  # everything after b moves: what is fixed in the time of the piece meets other footage
            {
                'audio_ids': ['at-4s', 'on-b'],
                'visual_ids': ['badge-b', 'banner-4s'],
                'grade_ids': ['warm-b'],
            },
        ),
        (
            {'source': 'tagged.mkv', 'start': 0, 'end': 2},
            {'audio_ids': ['on-b'], 'visual_ids': ['badge-b'], 'grade_ids': ['warm-b']},
        ),
        ({'gain_db': -3}, {'audio_ids': [], 'visual_ids': [], 'grade_ids': []}),
    ],
)
def test_the_proposal_lists_all_that_the_revision_wants_reviewed(media, tools, change, review):
    """Captions, tracks, layers and grades over what changed are in the scope, and stay as they are."""
    import work_ops

    doc = laid_over(media)
    step = {'params': {'freeze': None, 'materials': {'tagged.mkv': ref(tagged(media))}}}
    edits = {'document': doc, 'edits': {'edits': [{'clip_id': 'b', 'set': change}]}}
    got = plan_executor._edit_propose(step, edits, ONLY_B, tools)
    scope, candidate = got['scope'], got['candidate']
    assert {key: scope[key] for key in review} == review
    diff = work_ops.revision_diff(doc, candidate, scope, tools)
    assert diff['changed_clip_ids'] == ['b']
    assert not (diff['audio_tracks'] or diff['visual_layers'] or diff['color_grades'])
    for key, code in (('visual_ids', 'VISUAL'), ('audio_ids', 'AUDIO'), ('grade_ids', 'COLOR')):
        if review[key]:  # the gate itself is as strict as before
            with pytest.raises(rt.ContractError, match=code + '_REVIEW_SCOPE_REQUIRED'):
                work_ops.revision_diff(doc, candidate, {**scope, key: review[key][1:]}, tools)


def tagged(media):
    """Footage whose file says which colours it holds."""
    path = media['root'] / 'tagged.mkv'
    if not path.exists():
        tags = cm.frame_tags(colorspace='bt709', color_primaries='bt709', color_trc='bt709', color_range='tv')
        source = ['-f', 'lavfi', '-i', 'color=c=yellow:s=64x36:r=25:d=2', '-vf', 'format=yuv420p,' + tags]
        ffmpeg(*source, '-c:v', 'libx264', path)
    return path


def test_new_footage_under_a_grade_is_declared_only_when_its_own_tags_prove_it(media, tools):
    doc = laid_over(media)
    blank = colour_video(media['root'] / 'blank.mkv', 2, 'purple')
    offered = {'tagged.mkv': ref(tagged(media)), 'blank.mkv': ref(blank)}

    def propose(name):
        edit = {'clip_id': 'b', 'set': {'source': name, 'start': 0, 'end': 2}}
        step = {'params': {'freeze': None, 'materials': offered}}
        return plan_executor._edit_propose(step, {'document': doc, 'edits': {'edits': [edit]}}, ONLY_B, tools)

    got = propose('tagged.mkv')
    (sid,) = set(got['candidate']['color']['inputs']) - {'b', 'c'}
    assert got['candidate']['color']['inputs'][sid]['basis'] == 'verified-metadata'
    assert got['scope']['color_inputs'] is True
    with pytest.raises(rt.ContractError, match='WORK_COLOR_INPUT_DECLARATION_REQUIRED'):
        propose('blank.mkv')


def test_a_candidate_that_names_a_file_of_its_run_is_not_reused_in_another(tmp_path, tools, media):
    """The key of the second run matches, but the candidate would still read the file made in the first."""
    made, keys = {}, []
    for name in ('一', '二'):
        run = tmp_path / name
        graded = run / 'nodes' / 'grade' / 'graded.mp4'
        graded.parent.mkdir(parents=True)
        graded.write_bytes(media['green'].read_bytes())
        base = work_document(media['red'])
        candidate = json.loads(json.dumps(base))
        source_id = next(iter(base['plan']['sources']))
        candidate['plan']['sources'][source_id] = ref(graded)
        scope = dict.fromkeys(('clip_ids', 'caption_ids', 'audio_ids', 'style_keys', 'note_keys', 'output_fields'), [])
        request = {
            'operation': 'timeline-revise',
            'base_version': 'a' * 64,
            'document': base,
            'expected_document_sha256': rt.fingerprint(base),
            'candidate': candidate,
            'scope': {
                **scope,
                'source_ids': [source_id],
                'clip_ids': [c['id'] for c in base['plan']['clips']],
                'caption_style': False,
                'freeze_positions': [],
                'freeze_duration': True,
            },
        }
        folder = run / 'nodes' / 'revise'
        receipt = rt.run(request, folder, tools)
        assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
        made[name] = (run, folder, receipt['result'])
        env = {'runtime_files': {}, 'tools': {}}
        keys.append(memo_cache.node_key({'op': 'timeline-revise'}, request, run, env))
    assert keys[0] == keys[1]
    run, folder, result = made['一']
    assert memo_cache.unsuitable(folder, result, run) == 'ARTIFACT_NAMES_ITS_RUN: candidate.json'
    assert memo_cache.unsuitable(folder, result, tmp_path / 'elsewhere') is None
    escaped = tmp_path / '三' / 'nodes' / 'n'
    escaped.mkdir(parents=True)
    (escaped / 'plan.json').write_text(json.dumps({'path': str(tmp_path / '三' / 'nodes' / 'x.mp4')}))
    assert memo_cache.unsuitable(escaped, {}, tmp_path / '三') == 'ARTIFACT_NAMES_ITS_RUN: plan.json'
    (escaped / 'plan.json').unlink()
    moved = {'path': str(tmp_path / '三' / 'nodes' / 'x.mp4')}  # a path of the result is moved along
    assert memo_cache.unsuitable(escaped, moved, tmp_path / '三') is None
    assert memo_cache.unsuitable(escaped, {'log': 'read ' + moved['path']}, tmp_path / '三') == 'RESULT_NAMES_ITS_RUN'


def test_a_large_artifact_is_searched_for_its_folder_name_a_piece_at_a_time(tmp_path):
    import tracemalloc

    folder = tmp_path / 'node'
    folder.mkdir()
    marker, piece = str(folder).encode(), 1 << 20
    media = folder / 'output.wav'
    with open(media, 'wb') as f:
        for _ in range(24):
            f.write(bytes(piece))
    tracemalloc.start()
    try:
        assert memo_cache.unsuitable(folder, {}, folder) is None
        assert tracemalloc.get_traced_memory()[1] < 6 * piece
    finally:
        tracemalloc.stop()
    for at in (0, piece - 5, 2 * piece - len(marker), 24 * piece - len(marker)):  # across two reads, and at both ends
        media.write_bytes(bytes(at) + marker + bytes(24 * piece - len(marker) - at))
        assert memo_cache.unsuitable(folder, {}, folder) == 'ARTIFACT_NAMES_ITS_RUN: output.wav'
