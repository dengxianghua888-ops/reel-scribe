#!/usr/bin/env python3
"""Check that the plugin description and READMEs match the registry and the default tool surface.

R1.6 completion standard: the plugin description agrees with the actual registration counts
and with the tools the MCP server lists by default (contracts/tool-surface.json).

  - "N 条场景工作流" / "N 个原子操作" (and the English README's "N operations") equal the
    registry's complex and atomic counts;
  - every MCP tool named in the long description is listed in the default tier, and in the
    atomic tier all three are named;
  - a stated "N 个工具" equals the number of tools the default tier lists.

  python3 scripts/check_plugin_surface.py            # exit 1 and list problems on mismatch
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def counts(root):
    registry = json.loads((root / 'registry' / 'skills.json').read_text(encoding='utf-8'))
    layers = [row['layer'] for row in registry['entries']]
    return {'complex': layers.count('complex'), 'atomic': layers.count('atomic')}


def surface(root, tier):
    sys.path.insert(0, str(root / 'runtime'))
    try:
        import tool_groups
        listed = [s['name'] for s in tool_groups.listed_specs(tier)]
    finally:
        sys.path.pop(0)
    base = ['diagnose_installation', 'list_skills'] + (['run_operation'] if tier == 'atomic' else [])
    return base + listed


def check(root=ROOT, plugin=None, tier=None, readmes=True):
    """Problems as strings; empty when everything agrees. plugin and tier override the files on disk."""
    root = Path(root)
    plugin = plugin or json.loads((root / '.codex-plugin' / 'plugin.json').read_text(encoding='utf-8'))
    tier = tier or json.loads((root / 'contracts' / 'tool-surface.json').read_text(encoding='utf-8'))['default_exposure']
    want = counts(root)
    tools = surface(root, tier)
    problems = []
    texts = {'plugin.description': plugin.get('description', ''),
             'plugin.longDescription': plugin.get('interface', {}).get('longDescription', '')}
    if readmes:
        texts['README.md'] = (root / 'README.md').read_text(encoding='utf-8')
        texts['README.en.md'] = (root / 'README.en.md').read_text(encoding='utf-8')
    patterns = {'complex': [r'(\d+) 条场景工作流', r'(\d+) scenario workflows'],
                'atomic': [r'(\d+) 个(?:可以单独调用的)?原子操作', r'sit (\d+) operations']}
    for name, text in texts.items():
        for kind, regexes in patterns.items():
            for regex in regexes:
                for found in re.findall(regex, text):
                    if int(found) != want[kind]:
                        problems.append(f'{name}: says {found} {kind}, registry has {want[kind]}')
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
    print(json.dumps({'status': 'FAILED' if problems else 'PASSED', 'problems': problems}, ensure_ascii=False, indent=1))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
