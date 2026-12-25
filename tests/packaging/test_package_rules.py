"""The checked-in member list is what the rules give, and the rules behave as documented."""

import importlib.util
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))
try:
    import build_package_members as members
finally:
    sys.path.pop(0)
SPEC = importlib.util.spec_from_file_location('large_files_under_test', ROOT / 'scripts/check_large_files.py')
large = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(large)


def compiled(*rows):
    return [(verb == 'include', text, members.pattern(text)) for verb, text in rows]


def test_the_checked_in_list_matches_the_rules():
    current = json.loads((ROOT / members.common.MEMBERS_FILE).read_text(encoding='utf-8'))
    assert members.build(ROOT) == current


# Left out of the package on purpose, and only imported behind a check that refuses when it is not there.
GUARDED = {'style_apply': 'style_ops_available'}


def test_every_runtime_import_of_a_packaged_module_is_packaged():
    """A new runtime module that a packaged one needs may not be excluded by a rule."""
    import ast

    files = {Path(name) for name in members.build(ROOT)['files']}
    for folder, names in (('runtime', {p.stem for p in ROOT.glob('runtime/*.py')}), ('scripts', {'mcp_tools'})):
        for path in sorted(p for p in files if p.parent == Path(folder) and p.suffix == '.py'):
            source = (ROOT / path).read_text(encoding='utf-8')
            tree = ast.parse(source)
            for node in ast.walk(tree):
                used = [node.module] if isinstance(node, ast.ImportFrom) else []
                used += [alias.name for alias in node.names] if isinstance(node, ast.Import) else []
                for name in set(used) & names:
                    if name in GUARDED:
                        assert node not in tree.body and GUARDED[name] in source, (str(path), name)
                        continue
                    assert Path(folder, name + '.py') in files, (str(path), name)


def test_every_harness_import_of_a_packaged_module_is_packaged():
    """The slim entry runs from the package: an import that only the checkout can serve breaks it there."""
    import ast

    files = set(members.build(ROOT)['files'])
    lacking = set()
    for name in sorted(f for f in files if f.startswith('harness/') and f.endswith('.py')):
        for node in ast.walk(ast.parse((ROOT / name).read_text(encoding='utf-8'))):
            if isinstance(node, ast.Import):
                used = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                parts = Path(name).parent.parts
                base = '.'.join(parts[: len(parts) - node.level + 1]) if node.level else ''
                module = '.'.join(x for x in (base, node.module) if x)
                used = [module, *(f'{module}.{alias.name}' for alias in node.names)]
            else:
                continue
            paths = [module.replace('.', '/') + '.py' for module in used if module.startswith('harness.')]
            lacking |= {(name, path) for path in paths if (ROOT / path).is_file() and path not in files}
    assert not lacking


def test_the_last_matching_rule_decides_and_stars_respect_folders():
    rules = compiled(('include', 'a/**'), ('exclude', 'a/b/*'), ('include', 'a/b/keep.py'))
    names = ['a/x.py', 'a/b/drop.py', 'a/b/keep.py', 'a/b/c/deep.py', 'other.py', 'a/.env', 'a/__pycache__/x.pyc']
    assert members.select(names, rules) == (['a/x.py', 'a/b/keep.py', 'a/b/c/deep.py'], [])
    assert members.select(['a1.py'], compiled(('include', 'a?.py')))[0] == []


def test_a_rule_without_effect_is_reported(tmp_path):
    subprocess.run(['git', 'init', '-q', str(tmp_path)], check=True)
    (tmp_path / 'contracts').mkdir()
    (tmp_path / 'a.md').write_text('a')
    rules = [{'include': ['*.md'], 'reason': 'r'}, {'exclude': ['gone/**'], 'reason': 'r'}]
    path = tmp_path / members.RULES_FILE
    path.write_text(json.dumps({'schema': members.SCHEMA, 'scope': 's', 'rules': rules}))
    with pytest.raises(ValueError, match='PACKAGE_RULE_WITHOUT_EFFECT: gone'):
        members.build(tmp_path)
    path.write_text(json.dumps({'schema': members.SCHEMA, 'scope': 's', 'rules': rules[:1]}))
    assert members.build(tmp_path)['files'] == ['a.md']


@pytest.mark.parametrize(
    'row', ({'include': ['a']}, {'include': ['a'], 'exclude': ['b'], 'reason': 'r'}, {'reason': 'r'})
)
def test_a_rule_needs_one_verb_and_a_reason(tmp_path, row):
    (tmp_path / 'contracts').mkdir()
    (tmp_path / members.RULES_FILE).write_text(json.dumps({'schema': members.SCHEMA, 'scope': 's', 'rules': [row]}))
    with pytest.raises(ValueError, match='PACKAGE_RULE_INVALID'):
        members.load_rules(tmp_path)


def test_no_new_large_file_and_a_shrunk_exception_is_reported(tmp_path):
    assert large.problems(ROOT, large.tracked(ROOT)) == []
    (tmp_path / 'big.bin').write_bytes(b'0' * (large.LIMIT + 1))
    (tmp_path / 'edge.bin').write_bytes(b'0' * large.LIMIT)
    assert large.problems(tmp_path, ['big.bin', 'edge.bin'], allowed={}) == [
        {'path': 'big.bin', 'bytes': large.LIMIT + 1, 'problem': 'LARGER_THAN_LIMIT'}
    ]
    changed = large.problems(tmp_path, ['big.bin'], allowed={'big.bin': 5, 'gone.bin': 7})
    assert [row['problem'] for row in changed] == ['EXCEPTION_SIZE_CHANGED', 'EXCEPTION_NOT_NEEDED']
