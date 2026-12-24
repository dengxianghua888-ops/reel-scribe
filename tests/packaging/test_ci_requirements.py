"""A dependency update pull request must be tested with the versions it proposes.

Dependabot edits the files under .github/ci (and the requirement files they include), never the commands in the
workflow. A pin written into ci.yml would keep CI on the old version while the pull request shows green.
"""

from pathlib import Path
import re

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = (ROOT / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
PIN = re.compile(r'^([A-Za-z0-9._-]+)==(\S+)$')
# torch needs its own index; it is one tested set with the local-alignment pins and is updated by hand.
BY_HAND = {'torch'}


def pins(path):
    """name -> version, following `-r` includes."""
    found = {}
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.startswith('-r '):
            found.update(pins((path.parent / line[3:].strip()).resolve()))
        elif line.strip() and not line.startswith('#'):
            match = PIN.match(line.strip())
            assert match, f'{path.relative_to(ROOT)}: not an exact pin: {line}'
            found[match[1].lower()] = match[2]
    return found


def installed_files():
    return {ROOT / name for name in re.findall(r'pip install -r (\S+)', WORKFLOW)}


def test_the_workflow_installs_from_files_and_pins_nothing_itself():
    inline = {
        name.lower()
        for line in WORKFLOW.splitlines()
        if 'pip install' in line
        for name in re.findall(r'([A-Za-z0-9._-]+)==', line)
    }
    assert inline == BY_HAND
    assert installed_files() and all(path.is_file() for path in installed_files())


def test_dependabot_covers_every_file_the_workflow_installs():
    config = yaml.safe_load((ROOT / '.github' / 'dependabot.yml').read_text(encoding='utf-8'))
    pip = {ROOT / entry['directory'].strip('/') for entry in config['updates'] if entry['package-ecosystem'] == 'pip'}
    assert {path.parent for path in installed_files()} == pip


def test_dependabot_does_not_propose_versions_the_library_cannot_use():
    """The first update pull request took numpy 2.5 (no Python 3.11) and OpenCV 5 (no face detector)."""
    config = yaml.safe_load((ROOT / '.github' / 'dependabot.yml').read_text(encoding='utf-8'))
    ignored = {
        rule['dependency-name']: rule.get('versions') for entry in config['updates'] for rule in entry.get('ignore', [])
    }
    assert ignored['opencv-python-headless'] == ['>=5']
    if "'3.11'" in WORKFLOW or '"3.11"' in WORKFLOW:
        assert ignored['numpy'] == ['>=2.5']


def test_the_jobs_and_the_user_list_agree_on_versions():
    users = pins(ROOT / 'runtime' / 'requirements-analysis.txt')
    runtime, macos = (pins(ROOT / '.github' / 'ci' / f'{name}-requirements.txt') for name in ('runtime', 'macos'))
    assert users.items() <= runtime.items()
    assert {
        name: (macos[name], runtime[name]) for name in macos.keys() & runtime.keys() if macos[name] != runtime[name]
    } == {}
