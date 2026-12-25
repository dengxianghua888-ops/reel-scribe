"""E2 and E5 started with Claude Code instead of Codex, with a stand-in for the program."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
BASE = ROOT / 'evals' / 'prereg'
FAKE = '''#!{python}
import json, os, sys
print(json.dumps({{"argv": sys.argv[1:], "cwd": os.getcwd(), "env": dict(os.environ)}}))
'''


@pytest.fixture
def start(tmp_path):
    fake, library = tmp_path / 'claude', tmp_path / 'editing-skill-library'
    fake.write_text(FAKE.format(python=sys.executable), encoding='utf-8')
    fake.chmod(0o755)
    library.mkdir()

    def run(experiment, task_id, arm_id, **changes):
        manifest = json.loads((BASE / f'{experiment}.manifest.json').read_text(encoding='utf-8'))
        task = next(t for t in manifest['tasks'] if t['id'] == task_id)
        arm = next(a for a in manifest['arms'] if a['id'] == arm_id)
        work = tmp_path / experiment / arm_id
        work.mkdir(parents=True)
        prompt = work.parent / f'{arm_id}.txt'
        prompt.write_text(task['prompt'], encoding='utf-8')
        # The one change that turns the registered command into the Claude one.
        command = [
            part.replace('codex_host.py', 'claude_host.py').format(
                workdir=work, prompt_file=prompt, arm=arm_id, card=task.get('card', ''), manifest_dir=BASE
            )
            for part in manifest['host']['command']
        ]
        env = {
            'PATH': os.environ['PATH'],
            'TMPDIR': '/tmp',
            'EVAL_CLAUDE_BIN': str(fake),
            'EVAL_CLAUDE_MODEL': 'm',
            'EVAL_CLAUDE_EFFORT': 'high',
            'CLAUDE_CONFIG_DIR': str(tmp_path),
            'EVAL_LIBRARY': str(library),
            **arm['env'],
            **changes,
        }
        done = subprocess.run(command, cwd=work, env=env, capture_output=True, text=True, timeout=60)
        return work, task, done, json.loads(done.stdout) if done.returncode == 0 else None

    run.library = library
    return run


def option(seen, name):
    return seen['argv'][seen['argv'].index(name) + 1]


@pytest.mark.parametrize('arm', ['atomic', 'groups', 'drilldown'])
def test_e2_gives_every_tier_the_same_card_its_own_tool_map_and_its_folder(start, arm):
    work, task, done, seen = start('E2', 'T01', arm)
    assert done.returncode == 0, done.stderr
    card = (ROOT / 'evals/tasks/e2-revision/card.md').read_text(encoding='utf-8').strip()
    tool_map = (ROOT / 'evals/tasks/e2-revision/tool-maps' / f'{arm}.md').read_text(encoding='utf-8').strip()
    dashes, prompt = seen['argv'][-2:]
    assert dashes == '--' and card in prompt and tool_map in prompt and prompt.endswith(task['prompt'])
    assert seen['cwd'] == str(work)
    server = json.loads(option(seen, '--mcp-config'))['mcpServers']['editing-skill-library']
    assert server['args'] == [str(start.library / 'scripts' / 'mcp_server.py')]
    settings = str(work.parent / 'library-settings.json')
    given = {
        'atomic': {'EDITING_SKILL_WORK_ROOT': str(work / 'ops')},
        'groups': {'EDITING_SKILL_WORK_ROOT': str(work / 'ops'), 'EDITING_MCP_GROUPS': 'work,render'},
        'drilldown': {'EDITING_SKILL_WORKSPACE': str(work)},
    }[arm]
    tier = 'drilldown' if arm == 'drilldown' else 'atomic'
    assert server['env'] == {'EDITING_SKILL_TOOL_EXPOSURE': tier, 'EDITING_HARNESS_CONFIG': settings, **given}
    assert (work / 'ops').is_dir() == (arm != 'drilldown')


def test_a_run_is_fenced_in_and_learns_nothing_from_other_runs(start):
    work, _, _, seen = start('E2', 'T01', 'groups')
    settings = json.loads(option(seen, '--settings'))
    assert f'Edit(/{work}/**)' in settings['permissions']['allow'] and 'Bash' not in settings['permissions']['allow']
    assert settings['sandbox']['failIfUnavailable'] and not settings['sandbox']['allowUnsandboxedCommands']
    assert option(seen, '--permission-mode') == 'dontAsk' and '--no-session-persistence' in seen['argv']
    assert (option(seen, '--model'), option(seen, '--effort')) == ('m', 'high')
    assert seen['env']['CLAUDE_CODE_DISABLE_AUTO_MEMORY'] == '1' and seen['env']['ENABLE_TOOL_SEARCH'] == 'false'


def test_e5_no_card_arm_adds_nothing_and_needs_a_library_without_the_cards(start):
    _, task, _, seen = start('E5', 'S18', 'no-card')
    assert seen['argv'][-1] == task['prompt']
    server = json.loads(option(seen, '--mcp-config'))['mcpServers']['editing-skill-library']
    assert server['env']['EDITING_SKILL_HIDE_TOOLS'] == 'guide_search'
    card = start.library / 'workflows/raven-speech-edit/SKILL.md'
    card.parent.mkdir(parents=True)
    card.write_text('card', encoding='utf-8')
    _, _, done, _ = start('E5', 'S18', 'with-card')
    assert done.returncode == 0
    (start.library.parent / 'E5/no-card').rmdir()
    _, _, done, _ = start('E5', 'S18', 'no-card')
    assert done.returncode != 0 and 'CARD_STILL_INSTALLED' in done.stderr


@pytest.mark.parametrize(
    'changes,message',
    [
        ({'TMPDIR': '/tmp/' + 'x' * 66}, 'TMPDIR_TOO_LONG'),  # 71 bytes: no sandbox, so no shell command would work
        ({'EVAL_LIBRARY': str(ROOT)}, 'LIBRARY_HOLDS_ANSWERS'),
        ({'EVAL_CLAUDE_MODEL': ''}, 'HOST_ENV_MISSING: EVAL_CLAUDE_MODEL'),
    ],
)
def test_a_run_that_could_not_count_does_not_start(start, changes, message):
    _, _, done, _ = start('E2', 'T01', 'groups', **changes)
    assert done.returncode != 0 and message in done.stderr
