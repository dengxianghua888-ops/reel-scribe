"""Drill for the operation manifest check in ``verify_library.py structure``.

A fake operation is wired into all five places (manifest row, registry
declaration, entry SKILL.md, contract link, package members). Taking away any
one of them must fail the check with an error that names the operation.
"""

import importlib.util
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import operations  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('verify_library_under_test', ROOT / 'scripts' / 'verify_library.py')
verify_library = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(verify_library)

FAKE = operations.Operation(
    'fake-op',
    'atomic',
    'fake_ops',
    'run_fake',
    ('ffprobe',),
    None,
    ('writes-run-dir',),
    'contracts/fake-contract.md',
    'fake-op',
)
SUPPORTING = operations.Operation(
    'fake-helper',
    'supporting',
    'fake_ops',
    'run_fake',
    (),
    'action',
    ('read-only',),
    'contracts/fake-contract.md',
    'fake-op',
)


def _build(root):
    files = {
        'runtime/fake_ops.py': 'def run_fake(request, directory, tools):\n    return {}\n',
        'contracts/fake-contract.md': '# Fake contract\n',
        'atomic/fake-op/SKILL.md': '---\nname: fake-op\n---\nSee [the contract](../../contracts/fake-contract.md#request).\n',
        'contracts/schemas/requests/fake-op.schema.json': '{}\n',
        'contracts/schemas/requests/fake-helper.schema.json': '{}\n',
    }
    for relative, text in files.items():
        path = root / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')
    entries = [
        {
            'id': 'fake-op',
            'layer': 'atomic',
            'entry': 'atomic/fake-op/SKILL.md',
            'runtime_operations': ['fake-op', 'fake-helper'],
        }
    ]
    members = {(root / relative).resolve() for relative in files}
    return entries, members


def _check(root, rows, entries, members):
    return verify_library.operation_manifest(root, rows, entries, members, operations.EFFECTS)


@pytest.fixture
def wired(tmp_path):
    entries, members = _build(tmp_path)
    return tmp_path, [FAKE, SUPPORTING], entries, members


def test_fully_wired_fake_operation_passes(wired):
    assert _check(*wired) == []


def test_real_repository_manifest_passes():
    manifest = verify_library.load_operations(ROOT)
    entries = json.loads((ROOT / 'registry' / 'skills.json').read_text(encoding='utf-8'))['entries']
    members = set(verify_library._common.package_files(ROOT))
    assert verify_library.operation_manifest(ROOT, manifest.OPERATIONS, entries, members, manifest.EFFECTS) == []


def _errors_for(errors, name):
    return [error for error in errors if name in error]


def test_missing_manifest_row_fails(wired):
    root, rows, entries, members = wired
    errors = _check(root, [SUPPORTING], entries, members)
    assert _errors_for(errors, 'fake-op without a manifest row')


def test_missing_registry_declaration_fails(wired):
    root, rows, entries, members = wired
    entries[0]['runtime_operations'] = ['fake-op']
    errors = _check(root, rows, entries, members)
    assert _errors_for(errors, 'fake-helper: not declared in the registry')


def test_missing_entry_file_fails(wired):
    root, rows, entries, members = wired
    (root / 'atomic/fake-op/SKILL.md').unlink()
    errors = _check(root, rows, entries, members)
    assert _errors_for(errors, 'fake-op: entry missing atomic/fake-op/SKILL.md')


def test_missing_contract_link_fails(wired):
    root, rows, entries, members = wired
    (root / 'atomic/fake-op/SKILL.md').write_text('---\nname: fake-op\n---\nNo link.\n', encoding='utf-8')
    errors = _check(root, rows, entries, members)
    assert _errors_for(errors, 'fake-op: contract contracts/fake-contract.md is not linked')


@pytest.mark.parametrize(
    'relative',
    [
        'runtime/fake_ops.py',
        'contracts/fake-contract.md',
        'atomic/fake-op/SKILL.md',
        'contracts/schemas/requests/fake-op.schema.json',
    ],
)
def test_missing_package_member_fails(wired, relative):
    root, rows, entries, members = wired
    members.discard((root / relative).resolve())
    errors = _check(root, rows, entries, members)
    assert _errors_for(errors, 'is not a package member ' + relative)


def test_missing_function_fails(wired):
    root, rows, entries, members = wired
    (root / 'runtime/fake_ops.py').write_text(
        'def other(request, directory, tools):\n    return {}\n', encoding='utf-8'
    )
    assert _errors_for(_check(root, rows, entries, members), 'fake_ops does not define run_fake')


def test_missing_request_schema_fails(wired):
    root, rows, entries, members = wired
    (root / 'contracts/schemas/requests/fake-op.schema.json').unlink()
    assert _errors_for(_check(root, rows, entries, members), 'request schema missing')


@pytest.mark.parametrize(
    'effects',
    [(), ('read-only', 'writes-run-dir'), ('writes-run-dir', 'writes-run-dir'), ('spends-money',), ['writes-run-dir']],
)
def test_invalid_effects_fail(wired, effects):
    root, rows, entries, members = wired
    errors = _check(root, [FAKE._replace(effects=effects), SUPPORTING], entries, members)
    assert _errors_for(errors, 'fake-op: invalid effects')


def test_wrong_layer_and_owner_fail(wired):
    root, rows, entries, members = wired
    errors = _check(
        root, [FAKE._replace(layer='supporting'), SUPPORTING._replace(registry_entry='other')], entries, members
    )
    assert _errors_for(errors, 'fake-op: layer supporting but registry says atomic')
    assert _errors_for(errors, 'fake-helper: registry_entry other but declared by fake-op')


def test_duplicate_rows_fail(wired):
    root, rows, entries, members = wired
    assert _errors_for(_check(root, [FAKE, FAKE, SUPPORTING], entries, members), 'duplicate operation names')
