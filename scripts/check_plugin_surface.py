#!/usr/bin/env python3
"""Check that the plugin description and READMEs match the registry and the default tool surface.

R1.6 completion standard: the plugin description agrees with the actual registration counts
and with the tools the MCP server lists by default (contracts/tool-surface.json).

  - "N 条场景工作流" / "N 个原子操作" (and the English README's "N operations") equal the
    registry's complex and atomic counts;
  - every MCP tool named in the long description is listed in the default tier, and in the
    atomic tier all three are named;
  - a stated "N 个工具" equals the number of tools the default tier lists;
  - in both READMEs, the stated maturity counts ("N 个在注册表中标为合成素材测过", "N 个仍是实验状态")
    equal the registry's atomic statuses, and the scenario table lists every workflow once, with
    the development status chapter 03 gives it (runtime/card_index.py SCENARIO_STATUS).

  python3 scripts/check_plugin_surface.py            # exit 1 and list problems on mismatch
"""

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


# the README scenario table's status column, per chapter 03 §三 status
STATUS_LABELS = {
    'README.md': {
        'active': '阶段 1 主线',
        'dormant (active from stage 2)': '下一阶段',
        'isolated': '独立维护',
        'dormant (merged)': '并入短剧技能',
        'dormant': '暂停投入',
    },
    'README.en.md': {
        'active': 'Stage 1 focus',
        'dormant (active from stage 2)': 'Next stage',
        'isolated': 'Maintained separately',
        'dormant (merged)': 'Merged into the drama skill',
        'dormant': 'Paused',
    },
}
WORKFLOW_LINK = re.compile(r'\]\(workflows/(raven-[a-z0-9-]+)/SKILL\.md\)')


def counts(root):
    registry = json.loads((root / 'registry' / 'skills.json').read_text(encoding='utf-8'))
    rows = registry['entries']
    atomic = [row['status'] for row in rows if row['layer'] == 'atomic']
    return {
        'complex': sum(row['layer'] == 'complex' for row in rows),
        'atomic': len(atomic),
        'synthetic-tested': atomic.count('local-synthetic-tested'),
        'experimental': sum(status.startswith('experimental') for status in atomic),
        'complex_ids': sorted(row['id'] for row in rows if row['layer'] == 'complex'),
    }


def untested_operations(root):
    """Atomic operations the registry marks local-synthetic-tested that no file under tests/ names (R0.21).
    Naming is a floor, not proof of a meaningful test; empty when the tree has no tests/ (packaged copies)."""
    tests = Path(root) / 'tests'
    if not tests.is_dir():
        return []
    rows = json.loads((Path(root) / 'registry' / 'skills.json').read_text(encoding='utf-8'))['entries']
    text = '\n'.join(path.read_text(encoding='utf-8', errors='replace') for path in sorted(tests.rglob('*.py')))
    return sorted(
        row['id']
        for row in rows
        if row['layer'] == 'atomic'
        and row['status'] == 'local-synthetic-tested'
        and not re.search(r"['\"]" + re.escape(row['id']) + r"['\"]", text)
    )


def scenario_status(root):
    sys.path.insert(0, str(root / 'runtime'))
    try:
        import card_index

        return dict(card_index.SCENARIO_STATUS)
    finally:
        sys.path.pop(0)


def scenario_problems(name, text, complex_ids, status):
    """The README's scenario table: every workflow once, in a row whose last cell is its status label."""
    labels, seen, problems = STATUS_LABELS[name], [], []
    for line in text.splitlines():
        ids = WORKFLOW_LINK.findall(line) if line.startswith('|') else []
        cell = line.strip().strip('|').split('|')[-1].strip() if ids else ''
        for wid in ids:
            seen.append(wid)
            want = labels[status.get(wid, 'dormant')]
            if cell != want:
                problems.append(f'{name}: {wid} is marked "{cell}", chapter 03 gives "{want}"')
    missing = sorted(set(complex_ids) - set(seen))
    if missing:
        problems.append(f'{name}: the scenario table leaves out ' + ', '.join(missing))
    twice = sorted({wid for wid in seen if seen.count(wid) > 1})
    if twice:
        problems.append(f'{name}: the scenario table lists more than once: ' + ', '.join(twice))
    return problems


def surface(root, tier):
    sys.path.insert(0, str(root / 'runtime'))
    try:
        import tool_groups

        listed = [s['name'] for s in tool_groups.listed_specs(tier)]
    finally:
        sys.path.pop(0)
    base = ['diagnose_installation', 'list_skills'] + (['run_operation'] if tier == 'atomic' else [])
    return base + listed


def check(root=ROOT, plugin=None, tier=None, readmes=True, readme_texts=None):
    """Problems as strings; empty when everything agrees. plugin, tier and readme_texts ({file name:
    text}) override the files on disk."""
    root = Path(root)
    plugin = plugin or json.loads((root / '.codex-plugin' / 'plugin.json').read_text(encoding='utf-8'))
    tier = (
        tier or json.loads((root / 'contracts' / 'tool-surface.json').read_text(encoding='utf-8'))['default_exposure']
    )
    want = counts(root)
    tools = surface(root, tier)
    problems = []
    texts = {
        'plugin.description': plugin.get('description', ''),
        'plugin.longDescription': plugin.get('interface', {}).get('longDescription', ''),
    }
    if readmes:
        for name in STATUS_LABELS:
            texts[name] = (readme_texts or {}).get(name) or (root / name).read_text(encoding='utf-8')
    patterns = {
        'complex': [r'(\d+) 条场景工作流', r'(\d+) scenario workflows'],
        'atomic': [r'(\d+) 个(?:可以单独调用的)?原子操作', r'sit (\d+) operations'],
        'synthetic-tested': [
            r'(\d+) 个在注册表中标为合成素材测过',
            r'(\d+) are marked in the registry as tested on synthetic media',
        ],
        'experimental': [r'(\d+) 个仍是实验状态', r'(\d+) are still experimental'],
    }
    for name, text in texts.items():
        for kind, regexes in patterns.items():
            for regex in regexes:
                for found in re.findall(regex, text):
                    if int(found) != want[kind]:
                        problems.append(f'{name}: says {found} {kind}, registry has {want[kind]}')
    if readmes:
        status = scenario_status(root)
        for name in STATUS_LABELS:
            problems += scenario_problems(name, texts[name], want['complex_ids'], status)
    untested = untested_operations(root)
    if untested:
        problems.append('registry marks these local-synthetic-tested but no test names them: ' + ', '.join(untested))
    long_text = texts['plugin.longDescription']
    named = set(re.findall(r'\b([a-z]+(?:_[a-z]+)+|describe|invoke)\b', long_text))
    unknown = sorted(named - set(tools))
    if unknown:
        problems.append(f'plugin.longDescription names tools not listed in the {tier} tier: ' + ', '.join(unknown))
    if tier == 'atomic' and not set(tools) <= named:
        problems.append('plugin.longDescription must name all three atomic-tier tools')
    for found in re.findall(r'(\d+) 个工具', long_text):
        if int(found) != len(tools):
            problems.append(f'plugin.longDescription says {found} tools, the {tier} tier lists {len(tools)}')
    return problems


def main():
    problems = check()
    print(
        json.dumps({'status': 'FAILED' if problems else 'PASSED', 'problems': problems}, ensure_ascii=False, indent=1)
    )
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
