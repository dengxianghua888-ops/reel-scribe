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


def ci_pins(path=ROOT / '.github' / 'ci' / 'runtime-requirements.txt'):
    """The pins CI installs, following -r lines the way pip does."""
    pins = []
    for line in path.read_text(encoding='utf-8').splitlines():
        if line.startswith('-r '):
            pins += ci_pins((path.parent / line[3:].strip()).resolve())
        elif line and not line.startswith('#'):
            pins.append(line)
    return pins


def test_project_extras_carry_the_ci_pins():
    """pip install -e ".[color,still,dev]" gives what the runtime-and-packages job tests with."""
    import tomllib

    project = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['project']
    groups = dict(project['optional-dependencies'])
    # The local embedding model pulls in PyTorch and is not installed in CI.
    assert [pin.split('==')[0] for pin in groups.pop('retrieval')] == ['sentence-transformers']
    extras = [pin for group in groups.values() for pin in group]
    assert sorted(extras) == sorted(ci_pins())
    assert project['dependencies'] == []
    workflow = (ROOT / '.github' / 'workflows' / 'ci.yml').read_text(encoding='utf-8')
    oldest = min(re.findall(r'"(3\.\d+)"', workflow), key=lambda text: int(text.split('.')[1]))
    assert project['requires-python'] == '>=' + oldest


def test_analysis_pins_are_the_ones_ci_installs():
    analysis = ci_pins(ROOT / 'runtime' / 'requirements-analysis.txt')
    assert {pin.split('==')[0] for pin in analysis} == {'numpy', 'Pillow', 'opencolorio'}
    assert set(analysis) <= set(ci_pins())


def readme_numbers(name):
    """(workflows, style cards, style categories, operations, operation counts by group) as the page states them."""
    text = (ROOT / name).read_text(encoding='utf-8')
    if name == 'README.md':
        patterns = (r'(\d+) 条[^\n]{0,8}工作流', r'(\d+) 张', r'(\d+) 类', r'(\d+) 个(?:剪辑操作|素材、字幕)')
        section = '## 🧰 能力一览'
    else:
        patterns = (
            r'(\d+) (?:scenario |editing )?workflows',
            r'(\d+) (?:storytelling |style |narrative, |cards like)',
            r'(\d+) (?:kinds of content|categories)',
            r'(\d+) editing operations',
        )
        section = '## 🧰 Capabilities'
    stated = [sorted({int(value) for value in re.findall(pattern, text)}) for pattern in patterns]
    table = text.split(section, 1)[1].split('\n## ', 1)[0]
    return stated, [int(value) for value in re.findall(r'^\| [^|]+ \| (\d+) \|', table, re.M)]


def test_readme_numbers_match_the_repository():
    catalogs = sorted((ROOT / 'styles').glob('*/catalog.json'))
    cards = sum(len(json.loads(path.read_text(encoding='utf-8'))['styles']) for path in catalogs)
    facts = actual_facts()
    expected = [[facts['`workflows/` 场景目录']], [cards], [len(catalogs)], [facts['`atomic/` 目录']]]
    for name in ('README.md', 'README.en.md'):
        stated, groups = readme_numbers(name)
        assert stated == expected, name
        assert len(groups) == 10 and sum(groups) == facts['`atomic/` 目录'], name


def test_readme_links_every_workflow():
    workflows = {path.name for path in (ROOT / 'workflows').iterdir() if path.is_dir()}
    for name, start in (('README.md', '## 🧭 能剪什么片子'), ('README.en.md', '## 🧭 What it can edit')):
        section = (ROOT / name).read_text(encoding='utf-8').split(start, 1)[1].split('\n## ', 1)[0]
        assert set(re.findall(r'\]\(workflows/([^/)]+)/SKILL\.md\)', section)) == workflows, name
