"""A slow mirror must cost one download attempt, not the whole CI job."""

import os
from pathlib import Path
import shutil
import subprocess

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / '.github' / 'ci' / 'install-packages.sh'
# Records each call. The first SLOW downloads outlast the attempt limit.
APT = '''#!/bin/sh
echo "$*" >> "$APT_LOG"
case "$*" in *--download-only*)
  [ "$(grep -c -- --download-only "$APT_LOG")" -gt "$SLOW" ] || exec sleep 5;;
esac
'''


@pytest.mark.parametrize('slow,code,downloads,installs', [(0, 0, 1, 1), (2, 0, 3, 1), (9, 1, 4, 0)])
def test_a_slow_download_is_tried_again_and_only_a_complete_one_is_installed(tmp_path, slow, code, downloads, installs):
    for name, text in (('apt-get', APT), ('sudo', '#!/bin/sh\nexec "$@"\n')):
        (tmp_path / name).write_text(text, encoding='utf-8')
        (tmp_path / name).chmod(0o755)
    log = tmp_path / 'log'
    env = {
        'PATH': f'{tmp_path}:{os.environ["PATH"]}',
        'APT_LOG': str(log),
        'SLOW': str(slow),
        'APT_ATTEMPT_SECONDS': '1',
    }
    if shutil.which('timeout') is None:
        pytest.skip('coreutils timeout is required')
    done = subprocess.run([str(SCRIPT), 'ffmpeg', 'fonts'], env=env, capture_output=True, text=True, timeout=60)
    calls = log.read_text(encoding='utf-8').splitlines()
    assert done.returncode == code, done.stdout + done.stderr
    assert calls.count('install -y --download-only ffmpeg fonts') == downloads
    assert calls.count('install -y ffmpeg fonts') == installs


def test_the_workflow_installs_packages_only_through_the_script():
    workflow = (ROOT / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
    commands = [
        step['run']
        for job in yaml.safe_load(workflow)['jobs'].values()
        for step in job['steps']
        if 'install-packages.sh' in step.get('run', '')
    ]
    assert commands and 'apt-get' not in workflow
    # Two jobs run in a subfolder, where a relative path would not resolve.
    assert all(command.startswith('bash "$GITHUB_WORKSPACE/.github/ci/install-packages.sh" ') for command in commands)


def test_downloads_are_kept_in_the_cached_folder(tmp_path):
    for name, text in (('apt-get', APT), ('sudo', '#!/bin/sh\nexec "$@"\n')):
        (tmp_path / name).write_text(text, encoding='utf-8')
        (tmp_path / name).chmod(0o755)
    if shutil.which('timeout') is None:
        pytest.skip('coreutils timeout is required')
    log, kept = tmp_path / 'log', tmp_path / 'archives'
    env = {'PATH': f'{tmp_path}:{os.environ["PATH"]}', 'APT_LOG': str(log), 'SLOW': '0', 'APT_ARCHIVES': str(kept)}
    subprocess.run([str(SCRIPT), 'ffmpeg'], env=env, check=True, capture_output=True, timeout=60)
    installs = [line for line in log.read_text(encoding='utf-8').splitlines() if line.startswith('install')]
    assert len(installs) == 2 and all(f'-o Dir::Cache::Archives={kept} ffmpeg' in line for line in installs)
    assert (kept / 'partial').is_dir()
