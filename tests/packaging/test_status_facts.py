"""The status page's engineering facts match the registry, directories, runtime and CI."""

import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
STATUS = ROOT / 'docs' / 'development-status.md'


def stated_facts():
    text = STATUS.read_text(encoding='utf-8')
    section = text.split('## 当前工程事实', 1)[1].split('\n## ', 1)[0]
    return {label.strip(): int(value) for label, value in re.findall(r'^\| ([^|]+?) \| (\d+) \|$', section, re.M)}


def actual_facts():
    entries = json.loads((ROOT / 'registry' / 'skills.json').read_text(encoding='utf-8'))['entries']
    layers = {}
    for entry in entries:
        layers[entry['layer']] = layers.get(entry['layer'], 0) + 1
    sys.path.insert(0, str(ROOT / 'runtime'))
    try:
        import dependency_discovery
    finally:
        sys.path.pop(0)
    workflow = (ROOT / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
    jobs = re.findall(r'^  ([a-z][a-z0-9-]*):\n', workflow.split('\njobs:\n', 1)[1], re.M)
    return {
        '注册条目': len(entries),
        '原子条目': layers.get('atomic', 0),
        '复杂场景条目': layers.get('complex', 0),
        'Agent 适配条目': layers.get('agent-adapter', 0),
        '`atomic/` 目录': sum(1 for p in (ROOT / 'atomic').iterdir() if p.is_dir()),
        '`workflows/` 场景目录': sum(1 for p in (ROOT / 'workflows').iterdir() if p.is_dir()),
        '运行时可派发操作': len(dependency_discovery.ATOMIC_REQUIREMENTS)
        + len(dependency_discovery.SUPPORTING_REQUIREMENTS),
        'CI 作业': len(jobs),
    }


def test_status_page_counts_match_the_repository():
    assert stated_facts() == actual_facts()


def test_project_extras_carry_the_ci_pins():
    """pip install -e ".[color,still,dev]" gives what the runtime-and-packages job tests with."""
    import tomllib

    project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
    groups = dict(project['optional-dependencies'])
    # The local embedding model pulls in PyTorch and is not installed in CI.
    assert [pin.split('==')[0] for pin in groups.pop('retrieval')] == ['sentence-transformers']
    extras = [pin for group in groups.values() for pin in group]
    required = (ROOT / '.github' / 'ci' / 'runtime-requirements.txt').read_text(encoding='utf-8').splitlines()
    assert sorted(extras) == sorted(line for line in required if line and not line.startswith('#'))
    assert project['dependencies'] == []
    workflow = (ROOT / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
    oldest = min(re.findall(r'"(3\.\d+)"', workflow), key=lambda text: int(text.split('.')[1]))
    assert project['requires-python'] == '>=' + oldest


def test_analysis_pin_matches_the_ci_pin():
    def pin(path):
        return re.search(r'^numpy==(\S+)$', path.read_text(encoding='utf-8'), re.M).group(1)

    assert pin(ROOT / 'runtime' / 'requirements-analysis.txt') == pin(
        ROOT / '.github' / 'ci' / 'runtime-requirements.txt'
    )
