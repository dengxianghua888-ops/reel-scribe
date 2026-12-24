#!/usr/bin/env python3
"""Structure and immutable package manifests. Does not score creative quality."""

import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
PACKAGED = (
    'atomic',
    'workflows',
    'styles',
    'contracts',
    'runtime',
    'registry',
    'scripts',
    'provenance',
    'skills',
    'docs',
    '.codex-plugin',
    'README.md',
    'AGENTS.md',
    'LICENSES.md',
    '.mcp.json',
)
_SPEC = importlib.util.spec_from_file_location('packaging_common', Path(__file__).with_name('packaging_common.py'))
_common = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_common)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def files():
    return sorted(_common.package_files(ROOT))


_LINK = re.compile(r'\]\(([^)\s]+)\)')


def load_operations(root):
    """The target root's operation manifest, bound by path rather than through sys.modules."""
    path = _common.checked_path(root, 'runtime/operations.py')
    spec = importlib.util.spec_from_file_location('_verify_operations', path)
    module = importlib.util.module_from_spec(spec)
    exec(compile(path.read_bytes(), str(path), 'exec'), module.__dict__)
    return module


def _defines(path, name):
    """True when a module binds ``name`` at top level (def, class, assignment or import)."""
    import ast

    for node in ast.parse(path.read_text(encoding='utf-8')).body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return True
        if isinstance(node, (ast.Import, ast.ImportFrom)) and any((a.asname or a.name) == name for a in node.names):
            return True
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return True
    return False


def operation_manifest(root, rows, entries, members, effects):
    """Manifest = registry declarations = entry files = contract links = package members.

    ``rows`` are the manifest rows, ``entries`` the registry entries, ``members`` the
    resolved package member paths and ``effects`` the manifest's effect vocabulary.
    Returns error strings; an empty list means all five places agree.
    """
    errors = []
    root = Path(root).resolve()
    by_id = {entry['id']: entry for entry in entries}
    atomics = {entry['id'] for entry in entries if entry.get('layer') == 'atomic'}
    declared = {}
    for entry in entries:
        for name in entry.get('runtime_operations') or ():
            declared.setdefault(name, entry['id'])
    names = [row.name for row in rows]
    if len(set(names)) != len(names):
        errors.append('operation manifest: duplicate operation names')
    for name in sorted((atomics | set(declared)) - set(names)):
        errors.append('operation manifest: registry declares ' + name + ' without a manifest row')

    def member(relative, what, name):
        path = root / relative
        if not path.is_file():
            errors.append('operation ' + name + ': ' + what + ' missing ' + relative)
            return None
        if path not in members:
            errors.append('operation ' + name + ': ' + what + ' is not a package member ' + relative)
        return path

    for row in rows:
        name = row.name
        if name not in atomics and name not in declared:
            errors.append('operation ' + name + ': not declared in the registry')
        expected_layer = 'atomic' if name in atomics else 'supporting'
        if row.layer != expected_layer:
            errors.append('operation ' + name + ': layer ' + str(row.layer) + ' but registry says ' + expected_layer)
        owner = name if name in atomics else declared.get(name)
        if row.registry_entry != owner:
            errors.append(
                'operation ' + name + ': registry_entry ' + str(row.registry_entry) + ' but declared by ' + str(owner)
            )
        if (
            not isinstance(row.effects, tuple)
            or not row.effects
            or len(set(row.effects)) != len(row.effects)
            or not set(row.effects) <= set(effects)
            or ('read-only' in row.effects and len(row.effects) > 1)
        ):
            errors.append('operation ' + name + ': invalid effects ' + repr(row.effects))
        if not isinstance(row.requirements, tuple) or not all(isinstance(x, str) for x in row.requirements):
            errors.append('operation ' + name + ': requirements must be a tuple of names')
        if row.branch_key is not None and not isinstance(row.branch_key, str):
            errors.append('operation ' + name + ': branch_key must be a string or None')
        module = member('runtime/' + str(row.module) + '.py', 'module', name)
        if module is not None and not _defines(module, row.function):
            errors.append('operation ' + name + ': ' + str(row.module) + ' does not define ' + str(row.function))
        contract = member(str(row.contract), 'contract', name)
        member(row.request_schema, 'request schema', name)
        registry_row = by_id.get(row.registry_entry)
        entry = member(registry_row['entry'], 'entry', name) if registry_row else None
        if entry is not None and contract is not None and contract != entry:
            text = entry.read_text(encoding='utf-8')
            links = {
                (entry.parent / target.split('#')[0]).resolve()
                for target in _LINK.findall(text)
                if not re.match(r'[a-z][a-z0-9+.-]*:', target)
            }
            if contract.resolve() not in links:
                errors.append(
                    'operation '
                    + name
                    + ': contract '
                    + str(row.contract)
                    + ' is not linked from '
                    + registry_row['entry']
                )
    return errors


def structure(inventory=None):
    errors = []
    skills = []
    for kind in ['atomic', 'workflows']:
        for entry in sorted((ROOT / kind).glob('*/SKILL.md')):
            text = entry.read_text(encoding='utf-8')
            parts = text.split('---', 2)
            if len(parts) != 3:
                errors.append(str(entry) + ' frontmatter')
                continue
            name = re.search(r'^name:\s*(\S+)\s*$', parts[1], re.M)
            description = re.search(r'^description:\s*(.+)$', parts[1], re.M)
            if not name or name.group(1) != entry.parent.name:
                errors.append(str(entry) + ' name')
            if not description:
                errors.append(str(entry) + ' description')
            skills.append({'id': entry.parent.name, 'kind': kind, 'entry': str(entry.relative_to(ROOT))})
    if len({s['id'] for s in skills}) != len(skills):
        errors.append('duplicate skill ID')
    external_pairs = set()
    members = None
    if inventory is not None:
        if inventory.get('schema') != 'editing-package-check/1':
            raise ValueError('INVALID_PACKAGE_CHECK_INVENTORY')
        rows = inventory['files']
        _common.verify_rows(ROOT, rows)
        members = {_common.checked_path(ROOT, row['path']) for row in rows}
        if len(members) != len(rows):
            raise ValueError('DUPLICATE_PACKAGE_CHECK_MEMBER')
        external_pairs = {tuple(pair) for pair in inventory['external_links']}
    package_manifest = ROOT / 'bundle-manifest.json'
    if inventory is None and package_manifest.is_file():
        policy = json.loads(package_manifest.read_text(encoding='utf-8')).get('distribution_policy') or {}
        external_pairs = {(row['from']['path'], row['target']['path']) for row in policy.get('external_links', [])}
    try:
        references = _common.validate_package(ROOT, members if members is not None else set(files()), external_pairs)
        links = len(references)
    except (ValueError, OSError, KeyError) as exc:
        errors.append(str(exc))
        links = 0
    required = [
        'id',
        'name',
        'family',
        'fit',
        'question',
        'selection',
        'sequence',
        'audio',
        'rhythm',
        'visual',
        'anti',
        'example',
        'nearest',
        'effect_check',
        'status',
        'source_ids',
    ]
    style_counts = {}
    for catalog_path in sorted((ROOT / 'styles').glob('*/catalog.json')):
        catalog = json.loads(catalog_path.read_text(encoding='utf-8'))
        styles = catalog['styles']
        ids = set()
        style_counts[catalog_path.parent.name] = len(styles)
        for style in styles:
            for key in required:
                if not style.get(key):
                    errors.append(style.get('id', '?') + ' missing ' + key)
            if style['id'] in ids:
                errors.append('duplicate style ' + style['id'])
            ids.add(style['id'])
            if not (catalog_path.parent / f'{style["id"]}.md').is_file():
                errors.append('missing style card ' + style['id'])
    registry = json.loads((ROOT / 'registry/skills.json').read_text(encoding='utf-8'))
    entries = registry['entries']
    known = {s['id'] for s in skills}
    if {e['id'] for e in entries} != known:
        errors.append('registry does not match actual skill entries')
    for entry in entries:
        if not (ROOT / entry['entry']).is_file():
            errors.append('registry missing entry ' + entry['id'])
        for dep in entry.get('atomic_dependencies', []):
            if dep not in known:
                errors.append('unknown dependency ' + dep)
    try:
        manifest = load_operations(ROOT)
        manifest_members = members if members is not None else set(_common.package_files(ROOT))
        operation_errors = operation_manifest(ROOT, manifest.OPERATIONS, entries, manifest_members, manifest.EFFECTS)
        operation_count = len(manifest.OPERATIONS)
    except (ValueError, OSError, KeyError, SyntaxError, AttributeError) as exc:
        operation_errors = ['operation manifest: ' + str(exc)]
        operation_count = 0
    errors += operation_errors
    return {
        'status': 'FAILED' if errors else 'PASSED',
        'skills': len(skills),
        'atomic_skills': sum(s['kind'] == 'atomic' for s in skills),
        'workflow_skills': sum(s['kind'] == 'workflows' for s in skills),
        'style_cards': sum(style_counts.values()),
        'style_families': style_counts,
        'local_links_checked': links,
        'runtime_operations': operation_count,
        'errors': errors,
        'scope': 'structure only; no routing or creative quality inference',
    }


def snapshot(path):
    if path.exists():
        raise ValueError('Snapshot exists; verify it, or use a distinct release filename')
    result = structure()
    if result['errors']:
        return result
    manifest = {
        'schema': 'library-manifest/1',
        'scope': list(PACKAGED),
        'self_excluded': True,
        'files': [{'path': str(p.relative_to(ROOT)), 'bytes': p.stat().st_size, 'sha256': sha(p)} for p in files()],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('x') as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=2)
    with path.with_suffix(path.suffix + '.sha256').open('x') as stream:
        stream.write(sha(path) + '\n')
    return {
        'status': 'BASELINE_CREATED',
        'files': len(manifest['files']),
        'manifest_sha256': sha(path),
        'scope': 'local baseline creation, not proof of upstream authenticity or functional quality',
    }


def verify(path):
    failures = []
    if sha(path) != path.with_suffix(path.suffix + '.sha256').read_text(encoding='utf-8').strip():
        failures.append('manifest hash mismatch')
    manifest = json.loads(path.read_text(encoding='utf-8'))
    expected = {}
    for item in manifest['files']:
        rel = Path(item['path'])
        if rel.is_absolute() or '..' in rel.parts:
            failures.append('invalid path ' + str(rel))
            continue
        p = ROOT / rel
        expected[str(rel)] = item
        if not p.is_file() or p.stat().st_size != item['bytes'] or sha(p) != item['sha256']:
            failures.append('missing or changed ' + str(rel))
    for p in files():
        if str(p.relative_to(ROOT)) not in expected:
            failures.append('unexpected added file ' + str(p.relative_to(ROOT)))
    return {
        'status': 'FAILED' if failures else 'VERIFIED',
        'files': len(expected),
        'errors': failures,
        'scope': 'byte integrity against local baseline; no creative quality inference',
    }


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('command', choices=['structure', 'snapshot', 'verify'])
    parser.add_argument('--manifest', type=Path)
    parser.add_argument('--inventory', type=Path, help='Builder candidate rows and external edges; structure only')
    args = parser.parse_args()
    try:
        if args.command == 'structure':
            result = structure(json.loads(args.inventory.read_text(encoding='utf-8')) if args.inventory else None)
        else:
            if not args.manifest:
                raise ValueError('--manifest required')
            result = snapshot(args.manifest) if args.command == 'snapshot' else verify(args.manifest)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        sys.exit(1 if result.get('errors') else 0)
    except (ValueError, OSError, KeyError) as exc:
        print(json.dumps({'status': 'FAILED', 'error': str(exc)}, ensure_ascii=False))
        sys.exit(1)
