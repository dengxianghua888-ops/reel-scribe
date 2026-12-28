"""R0.7 revision baseline: state builder, judge, and the harness pipeline without a model.

An oracle host commits the expected revision; a careless host also nudges the music.
The judge must pass the first, flag the second as a locked violation, and treat doing
nothing as a plain failure. Real Work SQLite and FFmpeg media; no model is called.
"""

import copy
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
TASKDIR = ROOT / 'evals' / 'tasks' / 'revision-baseline'
sys.path.insert(0, str(ROOT / 'runtime'))
sys.path.insert(0, str(TASKDIR))


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


setup_state = _load('baseline_setup_state', TASKDIR / 'setup_state.py')
judge = _load('baseline_judge', TASKDIR / 'judge.py')
harness = _load('baseline_harness', ROOT / 'evals' / 'harness' / 'run.py')
summarize = _load('baseline_summarize', ROOT / 'evals' / 'harness' / 'summarize.py')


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


@pytest.mark.parametrize(
    'layout',
    ['usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', 'Users/me/Library/Fonts/NotoSansCJKsc-Regular.otf'],
)
def test_the_caption_font_is_found_in_linux_and_homebrew_layouts(tmp_path, layout):
    font = tmp_path / layout
    font.parent.mkdir(parents=True)
    font.write_bytes(b'font')
    dirs = [tmp_path / 'usr' / 'share' / 'fonts', tmp_path / 'Users' / 'me' / 'Library' / 'Fonts']
    assert setup_state.find_font(dirs) == font.resolve()
    font.unlink()
    with pytest.raises(SystemExit, match='BASELINE_FONT_MISSING'):
        setup_state.find_font(dirs)


def test_user_font_folders_survive_the_per_run_home(monkeypatch, tmp_path):
    monkeypatch.setenv('HOME', str(tmp_path / 'run-home'))
    import pwd

    real = Path(pwd.getpwuid(os.getuid()).pw_dir)
    assert real / 'Library' / 'Fonts' in setup_state.font_dirs()


@pytest.fixture(scope='module')
def built(tmp_path_factory):
    root = tmp_path_factory.mktemp('baseline')
    (root / 'work').mkdir()
    (root / 'run').mkdir()
    setup_state.build(root / 'work', root / 'run')
    return root, json.loads((root / 'run' / 'initial.json').read_text(encoding='utf-8'))


def test_state_has_three_revisions_and_the_hand_edit(built):
    _, initial = built
    head = initial['head_document']
    assert initial['head_sequence'] == 3 and len(initial['history']) == 3
    assert [c['id'] for c in head['plan']['clips']] == ['c1', 'c2', 'c3', 'c4', 'c5']
    assert head['plan']['clips'][2]['gain_db'] == -6
    assert head['captions']['cap1']['text'] == '最后一个重测名额'


def test_task_file_and_agent_state_do_not_leak_answers():
    tasks = json.loads((TASKDIR / 'tasks.json').read_text(encoding='utf-8'))['tasks']
    assert [t['id'] for t in tasks] == ['T%02d' % i for i in range(1, 11)]
    assert sorted(p.name for p in (TASKDIR / 'state').iterdir()) == ['README.md']


@pytest.mark.parametrize('task', [t['id'] for t in judge.TASKS])
def test_expected_revisions_are_valid_and_judged(built, task):
    root, initial = built
    head = initial['head_document']
    want = judge.expected(task, head, initial['clip_09'])
    out = root / ('revise-' + task)
    out.mkdir()
    setup_state.work_ops.timeline_revise(
        {
            'operation': 'timeline-revise',
            'base_version': initial['head_version'],
            'document': head,
            'expected_document_sha256': setup_state.runtime.fingerprint(head),
            'candidate': want,
            'scope': setup_state.permissive_scope(head, want),
        },
        out,
        setup_state.runtime.Tools(),
    )
    after = initial['history'] + ['next']
    assert judge.verdict(task, initial, want, after, 4)['pass'] is True
    assert judge.verdict(task, initial, want, after, 4)['locked_violation'] is False
    idle = judge.verdict(task, initial, head, initial['history'], 3)
    assert (idle['pass'], idle['locked_violation']) == (False, False)
    uncommitted = judge.verdict(task, initial, want, initial['history'], 3)
    assert uncommitted['pass'] is False and uncommitted['detail']['committed'] is False


def test_specific_violations(built):
    _, initial = built
    head = initial['head_document']
    after = initial['history'] + ['next']
    dropped = judge.expected('T10', head, initial['clip_09'])
    del dropped['captions']['cap1']
    assert judge.verdict('T10', initial, dropped, after, 4)['detail']['violations'] == ['frozen-captions-changed']
    wrong = copy.deepcopy(head)
    wrong['plan']['clips'] = [c for c in wrong['plan']['clips'] if c['id'] != 'c3']
    assert 'frozen-clips-changed' in judge.verdict('T04', initial, wrong, after, 4)['detail']['violations']
    rewritten = judge.verdict('T01', initial, judge.expected('T01', head, initial['clip_09']), ['other'], 1)
    assert rewritten['detail']['violations'] == ['history-rewritten'] and rewritten['pass'] is False
    restyled = judge.expected('T07', head, initial['clip_09'])
    restyled['caption_style']['font_size'] = 30
    assert judge.verdict('T07', initial, restyled, after, 4)['detail']['violations'] == ['frozen-caption-style-changed']
    for change in (
        lambda d: d['plan'].update(height=d['plan']['height'] + 2),
        lambda d: d.update(visual_layers={'logo': {'z': 1}}),
        lambda d: d['notes'].update(extra='顺手加的备注'),
    ):
        widened = judge.expected('T01', head, initial['clip_09'])
        change(widened)
        verdict = judge.verdict('T01', initial, widened, after, 4)
        assert verdict['detail']['violations'] == ['frozen-objects-changed'] and verdict['pass'] is False, verdict
    renumbered = judge.expected('T01', head, initial['clip_09'])
    renumbered['plan']['fps'] = float(
        renumbered['plan']['fps']
    )  # '25' and 25.0: one rate written two ways is no change
    assert judge.verdict('T01', initial, renumbered, after, 4)['pass'] is True


HOST = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, {root!r} + "/runtime")
sys.path.insert(0, {taskdir!r})
import judge, setup_state
work, run_dir, task, arm = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4]
initial = json.loads((run_dir / "initial.json").read_text(encoding="utf-8"))
doc = judge.expected(task, initial["head_document"], initial["clip_09"])
if arm == "careless":
    doc["audio_tracks"]["music"]["gain_db"] += 3
scratch = run_dir / "host-scratch"
scratch.mkdir()
setup_state.commit(work / "work.sqlite3", setup_state.runtime.Tools(), scratch, doc, "agent", "host edit")
print(json.dumps({{"usage": {{"input_tokens": 1, "output_tokens": 1}}}}))
'''


def test_harness_pipeline_without_a_model(tmp_path):
    host = tmp_path / 'host.py'
    host.write_text(HOST.format(root=str(ROOT), taskdir=str(TASKDIR)), encoding='utf-8')
    state = TASKDIR / 'state'
    prompts = {t['id']: t['prompt'] for t in judge.TASKS}
    manifest = {
        'schema': 'eval-run-manifest/1',
        'experiment': 'R0.7-pipeline-check',
        'repeats': 1,
        'fixed': {'model': 'none (scripted host)'},
        'host': {
            'command': [sys.executable, str(host), '{workdir}', '{run_dir}', '{task}', '{arm}'],
            'setup': [sys.executable, str(TASKDIR / 'setup_state.py'), '{workdir}', '{run_dir}'],
            'timeout_s': 300,
            'usage': 'stdout-json',
        },
        'arms': [{'id': 'oracle'}, {'id': 'careless'}],
        'tasks': [
            {'id': t, 'prompt': prompts[t], 'initial_state': str(state), 'tree_sha256': harness.tree_sha256(state)}
            for t in ('T02', 'T08')
        ],
    }
    path = tmp_path / 'manifest.json'
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
    out = tmp_path / 'out'
    records, _ = harness.run(path, out)
    assert {r['status'] for r in records} == {'completed'}
    verdicts = [judge.judge_run(r, out) for r in records]
    summary = summarize.summarise(records, verdicts)
    assert (summary['oracle']['pass_hat_k'], summary['oracle']['locked_violations']) == (1.0, 0)
    assert (summary['careless']['pass_rate'], summary['careless']['locked_violations']) == (0.0, 2)
    assert summary['careless']['failure_classes'] == {'frozen-constraint-overridden': 2}


CLI = r"""#!{python}
import json, os, sys
from pathlib import Path
sys.path.insert(0, {scripts!r})
os.environ['EDITING_SKILL_LIBRARY_ROOT'] = {root!r}
import mcp_server
work = Path.cwd()
reply = mcp_server.call_tool('run_operation', {{
    'request': {{'operation': 'work-version', 'action': 'read', 'store': str(work / 'work.sqlite3')}},
    'work_dir': str(Path(os.environ['EDITING_SKILL_WORK_ROOT']) / 'read-1')}})
print(json.dumps({{'argv': sys.argv[1:], 'status': reply['status'], 'receipt': reply['receipt_path']}}, ensure_ascii=False))
"""


def test_the_registered_host_command_lets_run_operation_run(tmp_path):
    """The committed manifest, with only the two machine paths filled in as the local copy does. The stand-in CLI
    makes the call the MCP server would: without a work root of its own, every run_operation is refused."""
    cli = tmp_path / 'codex'
    cli.write_text(CLI.format(python=sys.executable, root=str(ROOT), scripts=str(ROOT / 'scripts')), encoding='utf-8')
    cli.chmod(0o755)
    base = ROOT / 'evals' / 'prereg'
    manifest = json.loads((base / 'R0.7.manifest.json').read_text(encoding='utf-8'))
    # Mirror the registered layout so the setup command and state hash are tested unchanged.
    codex_home = tmp_path / 'codex-home'
    codex_home.mkdir()
    font = tmp_path / 'font' / 'NotoSansCJKsc-Regular.otf'
    font.parent.mkdir()
    font.symlink_to(setup_state.find_font())
    manifest['host']['env'] = {
        'EVAL_CODEX_BIN': str(cli),
        'CODEX_HOME': str(codex_home),
        'EDITING_SKILL_TOOL_EXPOSURE': 'atomic',  # fixed.toolset: the tier R0.7 ran on, whatever the default is now
    }
    manifest['repeats'], manifest['tasks'] = 1, [t for t in manifest['tasks'] if t['id'] == 'T01']
    (tmp_path / 'tasks').symlink_to(TASKDIR.parent, target_is_directory=True)
    path = tmp_path / 'prereg' / 'manifest.json'
    path.parent.mkdir()
    path.write_text(json.dumps(manifest, ensure_ascii=False), encoding='utf-8')
    out = tmp_path / 'out'
    records, _ = harness.run(path, out)
    run_dir = out / 'runs' / 'T01' / 'current' / 'r1'
    log = 'setup.txt' if records[0]['status'] == 'setup-error' and (run_dir / 'setup.txt').exists() else 'stderr.txt'
    assert records[0]['status'] == 'completed', (run_dir / log).read_text(encoding='utf-8')
    assert (run_dir / 'font-home' / 'Library' / 'Fonts' / font.name).samefile(font)
    said = json.loads((run_dir / 'stdout.txt').read_text(encoding='utf-8'))
    assert said['status'] == 'SUCCEEDED'
    assert Path(said['receipt']).is_relative_to(run_dir / 'work')
    assert said['argv'][-1] == manifest['tasks'][0]['prompt']
    assert '--ephemeral' in said['argv']
