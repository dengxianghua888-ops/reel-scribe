#!/usr/bin/env python3
"""Generate contracts/package-members.json from contracts/package-rules.json.

The packagers read only the generated list, so what goes into a package stays reviewable file by file.
The rules say why: each one names include or exclude patterns with a reason, and the last rule that
matches a file decides. A file that no rule matches stays out. ``--check`` fails when the checked-in
list differs from what the rules give for the tracked files (used in CI).

    python3 scripts/build_package_members.py            # rewrite the list
    python3 scripts/build_package_members.py --check
"""

import argparse
import json
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys

import packaging_common as common

ROOT = Path(__file__).resolve().parents[1]
RULES_FILE = 'contracts/package-rules.json'
SCHEMA = 'editing-package-rules/1'


def tracked(root):
    """Tracked and newly added files; ignored files and work leftovers never become members."""
    done = subprocess.run(
        ['git', '-C', str(root), 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
        capture_output=True,
        check=True,
    )
    names = {name for name in done.stdout.decode('utf-8').split('\0') if name}
    return sorted(name for name in names if (root / name).is_file())


def pattern(text):
    """``*`` stays within one folder level, ``**`` crosses levels; everything else is literal."""
    parts = re.split(r'(\*\*|\*)', text)
    return re.compile(''.join({'**': '.*', '*': '[^/]*'}.get(part, re.escape(part)) for part in parts))


def load_rules(root):
    value = json.loads((root / RULES_FILE).read_text(encoding='utf-8'))
    if value.get('schema') != SCHEMA or not isinstance(value.get('rules'), list):
        raise ValueError('PACKAGE_RULES_INVALID')
    rules = []
    for row in value['rules']:
        verbs = [verb for verb in ('include', 'exclude') if verb in row]
        if len(verbs) != 1 or not row.get('reason') or set(row) != {verbs[0], 'reason'}:
            raise ValueError('PACKAGE_RULE_INVALID: ' + json.dumps(row, ensure_ascii=False)[:120])
        rules += [(verbs[0] == 'include', text, pattern(text)) for text in row[verbs[0]]]
    return value, rules


def select(names, rules):
    """(members, patterns that decided nothing). A pattern without effect is a typo or a leftover."""
    members, used = [], set()
    for name in names:
        if common.excluded(PurePosixPath(name)):
            continue
        deciding = next((rule for rule in reversed(rules) if rule[2].fullmatch(name)), None)
        if deciding is None:
            continue
        used.add(deciding[1])
        if deciding[0]:
            members.append(name)
    return members, [text for _, text, _ in rules if text not in used]


def build(root):
    value, rules = load_rules(root)
    members, idle = select(tracked(root), rules)
    if idle:
        raise ValueError('PACKAGE_RULE_WITHOUT_EFFECT: ' + ', '.join(idle))
    return {'schema': 'editing-package-members/1', 'scope': value['scope'], 'files': members}


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    target = ROOT / common.MEMBERS_FILE
    value = build(ROOT)
    if args.check:
        current = json.loads(target.read_text(encoding='utf-8'))
        added = sorted(set(value['files']) - set(current['files']))
        gone = sorted(set(current['files']) - set(value['files']))
        same = current == value
        print(
            json.dumps({'members': len(value['files']), 'missing': added, 'unexpected': gone, 'same': same}, indent=2)
        )
        return 0 if same else 1
    target.write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print('wrote', common.MEMBERS_FILE, len(value['files']), 'files')
    return 0


if __name__ == '__main__':
    sys.exit(main())
