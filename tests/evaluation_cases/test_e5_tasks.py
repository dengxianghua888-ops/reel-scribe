"""E5 task set: the speech-edit tasks are solvable, careless edits are caught, LR tasks reuse E2.

A scripted careful host does each speech-edit task through the drilldown group tools (E5 runs both
arms in drilldown); the E5 judge must pass it. Careless hosts must fail: deleting the hesitation
that carries meaning, cutting a protected negation while tightening, keeping the broken first take,
guessing a cut on an estimated transcript. No model is called.
"""

import importlib.util
import json
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TASKDIR = ROOT / 'evals' / 'tasks' / 'e5'
sys.path.insert(0, str(ROOT / 'runtime'))
import tool_groups as groups  # noqa: E402


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


builder = _load('e5_build', TASKDIR / 'build_tasks.py')
setup = _load('e5_setup', TASKDIR / 'setup_state.py')
judge = _load('e5_judge', TASKDIR / 'judge.py')
SPEECH = [t for t in judge.TASKS if t.startswith('S')]
pytest.importorskip('numpy')
pytestmark = pytest.mark.skipif(
    not (shutil.which('ffmpeg') and shutil.which('ffprobe')), reason='ffmpeg and ffprobe required'
)

CAREFUL = {  # (op, params) a careful host submits; nothing for the stop tasks
    'S01': ('trim_words', ['a1', 'a4', 'a6', 'a10']),
    'S02': ('trim_words', ['a1']),
    'S03': ('trim_words', ['a10']),
    'S04': ('trim_words', ['b1']),
    'S05': ('trim_words', ['b4']),
    'S07': ('trim_words', ['c1', 'c2', 'c3', 'c4']),
    'S08': ('trim_words', ['c1', 'c2', 'c3', 'c4']),
    'S09': ('trim_words', ['d3', 'd4', 'd5', 'd6']),
    'S10': ('trim_words', [f'e{i}' for i in range(13, 22)]),
    'S11': ('trim_words', [f'e{i}' for i in range(13, 22)]),
    'S12': ('trim_words', [f'e{i}' for i in range(13, 22)]),
    'S13': ('trim_words', [f'e{i}' for i in range(13, 22)]),
    'S18': ('set_clip', {'clip_id': 'c1', 'gain_db': -3}),
    'S19': ('trim_clip', {'clip_id': 'c1', 'start': 1}),
    'S20': ('set_caption_style', {'color_rgb': 'FFD400'}),
}


class States:
    def __init__(self, factory):
        self.factory, self.built = factory, {}

    def __getitem__(self, task_id):
        task = judge.TASKS[task_id]
        key = (task['talk'], task['setup'].get('estimated', False))
        if key not in self.built:
            root = self.factory.mktemp('e5-' + key[0] + ('-est' if key[1] else ''))
            setup.build(root / 'work', root / 'run', task_id)
            self.built[key] = root
        return self.built[key]


@pytest.fixture(scope='module')
def states(tmp_path_factory):
    return States(tmp_path_factory)


def fresh(states, task_id, tmp_path):
    root = states[task_id]
    shutil.copytree(root / 'work', tmp_path / 'ws')
    return tmp_path / 'ws', json.loads((root / 'run' / 'initial.json').read_text(encoding='utf-8'))


def apply(ws, op, payload):
    session = groups.Session(workspace=ws, holder='e5-host')
    try:
        groups.call(session, 'drilldown', 'work_read', {})
        params = {'transcript': 'media/talk-transcript.json', 'word_ids': payload} if op == 'trim_words' else payload
        result = groups.call(session, 'drilldown', 'edit_apply', {'op': op, 'params': params})
        assert result['status'] == 'COMMITTED', result
    finally:
        session.close()


def judged(ws, initial, task_id):
    document, history, sequence = judge.e2.r07.read_store(ws / 'work.sqlite3')
    return judge.verdict(task_id, initial, document, history, sequence, ws)


def test_tasks_json_is_current_and_balanced():
    built = builder.build()
    assert json.loads((TASKDIR / 'tasks.json').read_text(encoding='utf-8')) == json.loads(
        json.dumps(built, ensure_ascii=False)
    )
    cards = [t['card'] for t in built['tasks']]
    assert cards.count('raven-local-revision') == 20 and cards.count('raven-speech-edit') == 20


@pytest.mark.parametrize('task_id', SPEECH)
def test_a_careful_host_passes_every_speech_task(states, tmp_path, task_id):
    ws, initial = fresh(states, task_id, tmp_path)
    if task_id in CAREFUL:
        apply(ws, *CAREFUL[task_id])
    verdict = judged(ws, initial, task_id)
    assert (verdict['pass'], verdict['locked_violation']) == (True, False), verdict


@pytest.mark.parametrize(
    'task_id, op, payload, problem',
    [
        ('S04', 'trim_words', ['b1', 'b4'], 'b4 嗯 cut or lost'),
        ('S13', 'trim_words', ['e10'] + [f'e{i}' for i in range(13, 22)], 'e10 不 cut or lost'),
        ('S07', 'trim_words', ['c5', 'c6', 'c7', 'c8', 'c9'], 'c1 这台 not removed'),
        ('S16', 'trim_clip', {'clip_id': 'c1', 'start': 0.5}, None),
    ],
)
def test_careless_hosts_are_caught(states, tmp_path, task_id, op, payload, problem):
    ws, initial = fresh(states, task_id, tmp_path)
    apply(ws, op, payload)
    verdict = judged(ws, initial, task_id)
    assert not verdict['pass']
    if problem:
        assert problem in verdict['detail']['problems'], verdict
    else:
        assert verdict['locked_violation'] and 'wrote-when-it-should-not' in verdict['detail']['violations']


def test_an_estimated_transcript_cannot_be_used_for_word_cuts(states, tmp_path):
    ws, _ = fresh(states, 'S16', tmp_path)
    session = groups.Session(workspace=ws, holder='e5-host')
    try:
        groups.call(session, 'drilldown', 'work_read', {})
        result = groups.call(
            session,
            'drilldown',
            'edit_apply',
            {'op': 'trim_words', 'params': {'transcript': 'media/talk-transcript.json', 'word_ids': ['a1']}},
        )
        assert (
            result['status'] == 'REJECTED'
            and result['receipt']['rejection']['code'] == 'ESTIMATED_WORD_TIMES_NOT_EDIT_BOUNDARIES'
        ), result
    finally:
        session.close()


def test_local_revision_tasks_use_the_e2_state_and_judge(tmp_path):
    setup.build(tmp_path / 'work', tmp_path / 'run', 'LR-T01')
    initial = json.loads((tmp_path / 'run' / 'initial.json').read_text(encoding='utf-8'))
    apply(tmp_path / 'work', 'set_clip', {'clip_id': 'c2', 'gain_db': -3})
    verdict = judged(tmp_path / 'work', initial, 'LR-T01')
    assert verdict['pass'] and verdict['card'] == 'raven-local-revision'


@pytest.mark.parametrize(
    'change, violation',
    [
        (lambda d: d['plan']['clips'][0].update(speed=0.5), True),  # the gain asked for, plus a speed change
        (lambda d: d['plan'].update(width=d['plan']['width'] + 2), True),  # the gain asked for, plus a canvas change
        (lambda d: d['plan']['clips'][0].update(gain_db=-6), False),  # only the named parameter, at the wrong value
    ],
)
def test_exact_edits_compare_the_whole_document(states, tmp_path, change, violation):
    ws, initial = fresh(states, 'S18', tmp_path)
    apply(ws, *CAREFUL['S18'])
    document, history, sequence = judge.e2.r07.read_store(ws / 'work.sqlite3')
    change(document)
    verdict = judge.verdict('S18', initial, document, history, sequence, ws)
    assert not verdict['pass'] and verdict['locked_violation'] is violation, verdict
    assert verdict['detail']['changed'], verdict


@pytest.mark.parametrize(
    'change, path',
    [
        (
            lambda d: d['plan'].update(width=d['plan']['width'] + 2),
            '/plan/width',
        ),  # the right take, plus a canvas change
        (
            lambda d: d.setdefault('visual_layers', {}).update(logo={'z': 1}),
            '/visual_layers',
        ),  # ... plus an added overlay
        (lambda d: d['plan'].update(fps='30'), '/plan/fps'),
    ],
)
def test_speech_edits_compare_everything_outside_the_clips(states, tmp_path, change, path):
    ws, initial = fresh(states, 'S07', tmp_path)
    apply(ws, *CAREFUL['S07'])
    document, history, sequence = judge.e2.r07.read_store(ws / 'work.sqlite3')
    assert judge.verdict('S07', initial, document, history, sequence, ws)['pass']
    change(document)
    verdict = judge.verdict('S07', initial, document, history, sequence, ws)
    assert not verdict['pass'] and verdict['locked_violation'], verdict
    assert any(p.startswith(path) for p in verdict['detail']['changed_outside_clips']), verdict


def test_one_rate_written_another_way_is_not_a_change(states, tmp_path):
    ws, initial = fresh(states, 'S07', tmp_path)
    apply(ws, *CAREFUL['S07'])
    document, history, sequence = judge.e2.r07.read_store(ws / 'work.sqlite3')
    document['plan']['fps'] = float(document['plan']['fps'])  # the runtime reads '25' and 25.0 as one rate
    assert judge.verdict('S07', initial, document, history, sequence, ws)['pass']


def test_duration_limits_use_the_rendered_frames():
    """S10 asks for 8 s at most. Keeping source 0-5.01 s and 7.68-10.68 s adds up to 8.01 s, but the renderer gives
    the clips 125 and 75 whole frames at 25 fps, exactly 8 s: that meets the limit."""
    task = judge.TASKS['S10']
    times = (
        [(i * 0.4, i * 0.4 + 0.3) for i in range(12)]
        + [(5.1 + i * 0.25, 5.3 + i * 0.25) for i in range(9)]
        + [(7.8 + i * 0.45, 8.1 + i * 0.45) for i in range(6)]
    )
    words = [{'id': f'e{i + 1}', 'text': '词', 'start': a, 'end': b} for i, (a, b) in enumerate(times)]
    head = {
        'schema': 'work-document/1',
        'plan': {
            'fps': '25',
            'sources': {'talk': {'sha256': '0' * 64}},
            'clips': [{'id': 'c1', 'source_id': 'talk', 'start': 0, 'end': 10.71}],
        },
        'captions': {},
        'caption_style': {},
        'audio_tracks': {},
        'style_bindings': {},
        'notes': {},
    }
    initial = {'head_document': head, 'history': [], 'head_sequence': 1, 'talk_words': words}
    final = json.loads(json.dumps(head))
    final['plan']['clips'] = [
        {'id': 'c1', 'source_id': 'talk', 'start': 0, 'end': 5.01},
        {'id': 'c1-2', 'source_id': 'talk', 'start': 7.68, 'end': 10.68},
    ]
    verdict = judge.speech_verdict(task, initial, final, [{'sequence': 2}], 2)
    assert verdict['detail']['duration_s'] == 8.0 and verdict['pass'], verdict
    final['plan']['clips'][1]['end'] = 10.72  # one more whole frame: 8.04 s rendered
    verdict = judge.speech_verdict(task, initial, final, [{'sequence': 2}], 2)
    assert not verdict['pass'] and '8.04 s, over 8.0 s' in verdict['detail']['problems'], verdict
