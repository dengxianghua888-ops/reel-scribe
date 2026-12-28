#!/usr/bin/env python3
"""Switch the plugin to the architecture v2 entry, cards and tool surface (R1.6).

Not to be applied: the v2 entry lost the comparison of the three entries on 2026-12-25
(evals/reports/2026-12-25-entry-choice/README.md). Kept until the cards and the tool tier are decided.

Driven by skills-v2/activation.json:
  1. archive the current entry and the two active cards under evals/variants/ (E3's long-router
     arm and the rollback copy), with relative links rewritten for their new place;
  2. install the v2 entry and cards over them, links rewritten likewise;
  3. set contracts/tool-surface.json default_exposure to drilldown and mark it activated;
  4. replace the plugin's long description with the v2 one;
  5. rebuild registry/capability-index.json, which holds the titles of the entry files just replaced.

--check (the default) builds every file in memory and validates it: links resolve from the new
location, the entry stays within its resident budget, the plugin description agrees with the
registry and the new default tool surface, and the files to be replaced are still the ones the v2
texts were written from. Nothing is written. --apply writes only when the
check passes, and refuses a second activation.

  python3 scripts/activate_v2.py            # check
  python3 scripts/activate_v2.py --apply    # not since the comparison; see above
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'scripts'))
sys.path.insert(0, str(ROOT / 'runtime'))
import check_plugin_surface  # noqa: E402

LINK = re.compile(r'\[([^\]]*)\]\(([^)\s]+)\)')
BUDGET = 3000
INDEX = 'registry/capability-index.json'  # generated; carries each entry file's title


class ActivationError(Exception):
    pass


def rewrite_links(text, source, target):
    """Relative Markdown links written for `source` re-pointed from `target` (both repo-relative)."""
    source_dir, target_dir = Path(source).parent, Path(target).parent

    def fix(match):
        label, link = match.groups()
        if re.match(r'^[a-z][a-z0-9+.-]*:', link) or link.startswith('#'):
            return match.group(0)
        path, sep, anchor = link.partition('#')
        moved = os.path.relpath(os.path.normpath(source_dir / path), target_dir)
        return f'[{label}]({moved}{sep}{anchor})'

    return LINK.sub(fix, text)


def plan(root=ROOT):
    """{repo-relative path: new text} for every file activation writes."""
    root = Path(root)
    manifest = json.loads((root / 'skills-v2' / 'activation.json').read_text(encoding='utf-8'))
    surface = json.loads((root / 'contracts' / 'tool-surface.json').read_text(encoding='utf-8'))
    if surface.get('v2_activated'):
        raise ActivationError('ALREADY_ACTIVATED: contracts/tool-surface.json says v2 is active')
    writes = {}
    for step in manifest['archive'] + manifest['install']:
        source = root / step['from']
        if not source.is_file():
            raise ActivationError('SOURCE_MISSING: ' + step['from'])
        writes[step['to']] = rewrite_links(source.read_text(encoding='utf-8'), step['from'], step['to'])
    for step in manifest['archive']:  # archive first: install overwrites these sources
        if step['to'] in [s['to'] for s in manifest['install']]:
            raise ActivationError('ARCHIVE_TARGET_IS_INSTALLED: ' + step['to'])
    surface = {**surface, 'default_exposure': manifest['default_exposure'], 'v2_activated': True}
    writes['contracts/tool-surface.json'] = json.dumps(surface, ensure_ascii=False, indent=1) + '\n'
    plugin = json.loads((root / '.codex-plugin' / 'plugin.json').read_text(encoding='utf-8'))
    plugin['interface']['longDescription'] = manifest['plugin']['longDescription']
    writes['.codex-plugin/plugin.json'] = json.dumps(plugin, ensure_ascii=False, indent=2) + '\n'
    return writes


def validate(writes, root=ROOT):
    """Problems with a plan, checked against the repository as it would be after writing."""
    import card_index

    root = Path(root)
    problems = []
    exists = lambda rel: rel in writes or (root / rel).exists()  # noqa: E731
    for rel, text in writes.items():
        if not rel.endswith('.md'):
            continue
        for _, link in LINK.findall(text):
            if re.match(r'^[a-z][a-z0-9+.-]*:', link) or link.startswith('#'):
                continue
            target = os.path.normpath(Path(rel).parent / link.partition('#')[0])
            if not exists(target):
                problems.append(f'{rel}: link does not resolve: {link}')
    entry = writes.get('skills/editing-skill-library/SKILL.md', '')
    if card_index.estimate_tokens(entry) > BUDGET:
        problems.append(f'entry exceeds the resident budget of {BUDGET} estimated tokens')
    plugin = json.loads(writes['.codex-plugin/plugin.json'])
    tier = json.loads(writes['contracts/tool-surface.json'])['default_exposure']
    problems += ['plugin: ' + p for p in check_plugin_surface.check(root, plugin=plugin, tier=tier)]
    problems += [
        f'{rel}: changed since its v2 text was written; carry the change over, then update written_against'
        for rel in changed_since_v2(root)
    ]
    return problems


def changed_since_v2(root=ROOT):
    """Files activation replaces whose text is no longer the one the v2 version was written from."""
    root = Path(root)
    manifest = json.loads((root / 'skills-v2' / 'activation.json').read_text(encoding='utf-8'))
    return [
        rel
        for rel, digest in manifest['written_against'].items()
        if hashlib.sha256((root / rel).read_bytes()).hexdigest() != digest
    ]


def apply(writes, root=ROOT):
    root = Path(root)
    for rel, text in writes.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    rebuilt = [INDEX] if (root / INDEX).is_file() else []
    if rebuilt:
        command = [sys.executable, str(root / 'scripts' / 'build_capability_index.py')]
        subprocess.run(command, check=True, cwd=root, stdout=subprocess.DEVNULL)
    return sorted([*writes, *rebuilt])


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--root', default=str(ROOT))
    args = parser.parse_args(argv)
    root = Path(args.root)
    try:
        writes = plan(root)
    except ActivationError as exc:
        print(json.dumps({'status': 'FAILED', 'error': str(exc)}, ensure_ascii=False))
        return 1
    problems = validate(writes, root)
    report = {
        'status': 'FAILED' if problems else 'READY' if not args.apply else 'APPLIED',
        'files': sorted([*writes, INDEX]),
        'problems': problems,
    }
    if args.apply and not problems:
        apply(writes, root)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
