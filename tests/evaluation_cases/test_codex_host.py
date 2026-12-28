"""The E2 and E5 host command, run as the batch runner runs it, with a stand-in for the Codex binary."""

import json
import os
from pathlib import Path
import re
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
CARDS = ROOT / 'evals' / 'tasks' / 'e5' / 'cards'
FAKE = '''#!{python}
import json, os, sys
print(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ)}}))
'''


@pytest.fixture
def start(tmp_path):
    fake = tmp_path / 'codex'
    fake.write_text(FAKE.format(python=sys.executable), encoding='utf-8')
    fake.chmod(0o755)
    home = tmp_path / 'home'
    home.mkdir()

    def run(experiment, task_id, arm_id):
        base = ROOT / 'evals' / 'prereg'
        manifest = json.loads((base / f'{experiment}.manifest.json').read_text(encoding='utf-8'))
        task = next(t for t in manifest['tasks'] if t['id'] == task_id)
        arm = next(a for a in manifest['arms'] if a['id'] == arm_id)
        work = tmp_path / experiment / task_id / arm_id
        work.mkdir(parents=True)
        prompt = work.parent / f'{arm_id}.txt'
        prompt.write_text(task['prompt'], encoding='utf-8')
        command = [
            part.format(workdir=work, prompt_file=prompt, arm=arm_id, card=task.get('card', ''), manifest_dir=base)
            for part in manifest['host']['command']
        ]
        env = {'PATH': os.environ['PATH'], 'EVAL_CODEX_BIN': str(fake), 'CODEX_HOME': str(home), **arm['env']}
        done = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True, timeout=60)
        return work, task, done, json.loads(done.stdout) if done.returncode == 0 else None

    run.home = home
    return run


def card(name):
    return (CARDS / f'{name}.md').read_text(encoding='utf-8').strip()


@pytest.mark.parametrize('arm', ['atomic', 'groups', 'drilldown'])
def test_e2_gives_every_tier_the_same_card_its_own_tool_map_and_its_folder(start, arm):
    work, task, done, seen = start('E2', 'T01', arm)
    assert done.returncode == 0, done.stderr
    prompt = seen['argv'][-1]
    tool_map = (ROOT / 'evals/tasks/e2-revision/tool-maps' / f'{arm}.md').read_text(encoding='utf-8').strip()
    shared = (ROOT / 'evals/tasks/e2-revision/card.md').read_text(encoding='utf-8').strip()
    assert shared in prompt and tool_map in prompt
    assert prompt.endswith(task['prompt'])
    assert seen['argv'][:-1] == [
        'exec',
        '--json',
        '--ephemeral',
        '--skip-git-repo-check',
        '--sandbox',
        'workspace-write',
    ]
    assert seen['cwd'] == str(work)
    folder = {k: seen['env'].get(k) for k in ('EDITING_SKILL_WORK_ROOT', 'EDITING_SKILL_WORKSPACE')}
    assert folder == (
        {'EDITING_SKILL_WORK_ROOT': str(work / 'ops'), 'EDITING_SKILL_WORKSPACE': None}
        if arm != 'drilldown'
        else {'EDITING_SKILL_WORK_ROOT': None, 'EDITING_SKILL_WORKSPACE': str(work)}
    )
    assert (work / 'ops').is_dir() == (arm != 'drilldown')
    # every tier starts from the slim entry; its switch lies outside the folder the agent works in
    settings = Path(seen['env']['EDITING_HARNESS_CONFIG'])
    assert json.loads(settings.read_text(encoding='utf-8'))['slim_entry'] is True and work not in settings.parents
    assert seen['env'].get('EDITING_MCP_GROUPS') == ('work,render' if arm == 'groups' else None)


def test_the_card_all_tiers_share_names_no_tool_and_every_map_answers_the_same_steps():
    folder = ROOT / 'evals/tasks/e2-revision'
    named = re.findall('[a-z]+(?:[_-][a-z]+)+', (folder / 'card.md').read_text(encoding='utf-8'))
    assert named == ['raven-local-revision']  # the library's own card, which this one replaces
    maps = {path.stem: path.read_text(encoding='utf-8') for path in (folder / 'tool-maps').glob('*.md')}
    assert sorted(maps) == ['atomic', 'drilldown', 'groups']
    for step in ('读作品与历史', '按词删改', '缩短停顿', '撤销某一次修改', '预览', '检查', '丢弃', '删除偏好记录'):
        assert all(step in text for text in maps.values()), step


def test_a_permission_profile_in_the_configuration_is_not_overridden(start):
    (start.home / 'config.toml').write_text('model = "m"\ndefault_permissions = "r07"\n', encoding='utf-8')
    argv = start('E2', 'T01', 'atomic')[3]['argv']
    assert '--sandbox' not in argv and argv[:4] == ['exec', '--json', '--ephemeral', '--skip-git-repo-check']


E5 = [('E5-local', 'LR-T01', 'raven-local-revision'), ('E5-speech', 'S18', 'raven-speech-edit')]


@pytest.mark.parametrize('batch,task_id,name', E5)
def test_e5_arms_differ_only_in_the_attached_page(start, batch, task_id, name):
    note = (ROOT / 'evals/tasks/e5/no-card.md').read_text(encoding='utf-8').strip()
    seen = {}
    for arm, page in (('with-card', card(name)), ('no-card', note)):
        work, task, done, run = start(batch, task_id, arm)
        assert done.returncode == 0, done.stderr
        prompt = run['argv'][-1]
        assert page in prompt and prompt.endswith(task['prompt'])
        assert run['env']['EDITING_SKILL_TOOL_EXPOSURE'] == 'atomic' and 'EDITING_SKILL_HIDE_TOOLS' not in run['env']
        settings = Path(run['env']['EDITING_HARNESS_CONFIG'])
        assert json.loads(settings.read_text(encoding='utf-8'))['slim_entry'] is True and work not in settings.parents
        seen[arm] = prompt.replace(page, '')
    assert seen['with-card'] == seen['no-card'] and card(name)[:80] not in seen['no-card']


@pytest.mark.parametrize('arm', ['with-card', 'no-card'])
@pytest.mark.parametrize('name', ['raven-local-revision', 'raven-speech-edit'])
def test_neither_e5_arm_starts_while_a_current_card_is_installed(start, name, arm):
    installed = start.home / 'plugins/cache/personal/editing-skill-library/0.1.0/workflows' / name / 'SKILL.md'
    installed.parent.mkdir(parents=True)
    installed.write_text('card', encoding='utf-8')
    _, _, done, _ = start('E5-speech', 'S18', arm)
    assert done.returncode != 0 and 'CARD_STILL_INSTALLED' in done.stderr
