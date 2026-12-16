"""One operation set: dispatch table = dependency profiles = registry declarations.

The dispatch set is read from ``editing_runtime.execute`` itself, so a new
branch without a dependency profile or registry declaration fails here, and a
profile or declaration without a branch fails as well.
"""
import ast
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import dependency_discovery  # noqa: E402
import editing_runtime  # noqa: E402


def _dispatch_operations():
    tree = ast.parse((ROOT / 'runtime' / 'editing_runtime.py').read_text(encoding='utf-8'))
    execute = next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'execute')
    operations = set()
    for node in ast.walk(execute):
        if not (isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == 'op'):
            continue
        for operator, comparator in zip(node.ops, node.comparators, strict=True):
            if isinstance(operator, ast.Eq) and isinstance(comparator, ast.Constant):
                operations.add(comparator.value)
            elif isinstance(operator, ast.In) and isinstance(comparator, (ast.List, ast.Tuple, ast.Set)):
                operations.update(element.value for element in comparator.elts)
    return operations


def _registry():
    return json.loads((ROOT / 'registry' / 'skills.json').read_text(encoding='utf-8'))['entries']


def _registry_operations():
    entries = _registry()
    atomics = {entry['id'] for entry in entries if entry.get('layer') == 'atomic'}
    declared = {operation for entry in entries for operation in entry.get('runtime_operations') or ()}
    return atomics, declared


DISPATCH = _dispatch_operations()
ATOMICS, DECLARED = _registry_operations()
PROFILES = set(dependency_discovery.ATOMIC_REQUIREMENTS) | set(dependency_discovery.SUPPORTING_REQUIREMENTS)


def test_dispatch_table_is_read_from_source():
    # Guard the AST reader itself: it must see a known single and a known list branch.
    assert {'media-inspect', 'work-variant-create', 'work-batch-render'} <= DISPATCH
    assert len(DISPATCH) >= 56


def test_dispatch_equals_dependency_profiles():
    assert DISPATCH - PROFILES == set(), 'dispatched without a dependency profile'
    assert PROFILES - DISPATCH == set(), 'dependency profile without a dispatch branch'


def test_dispatch_equals_registry_declarations():
    assert DISPATCH == ATOMICS | DECLARED


def test_atomic_and_supporting_profiles_do_not_overlap():
    assert set(dependency_discovery.ATOMIC_REQUIREMENTS) == ATOMICS
    assert set(dependency_discovery.SUPPORTING_REQUIREMENTS) == DECLARED - ATOMICS
    assert not set(dependency_discovery.ATOMIC_REQUIREMENTS) & set(dependency_discovery.SUPPORTING_REQUIREMENTS)


def test_unknown_operation_is_rejected_by_dispatch(tmp_path):
    with pytest.raises(editing_runtime.ContractError, match='UNSUPPORTED_OPERATION'):
        editing_runtime.execute({'operation': 'not-an-operation'}, tmp_path, None)


@pytest.fixture(scope='module')
def missing_tools(tmp_path_factory):
    # Absent executables keep the inventory fast and independent of the machine.
    missing = tmp_path_factory.mktemp('tools') / 'absent'
    return {'ffmpeg': str(missing / 'ffmpeg'), 'ffprobe': str(missing / 'ffprobe')}


@pytest.mark.parametrize('operation', sorted(DISPATCH))
def test_diagnostics_accept_every_dispatched_operation(operation, missing_tools):
    report = dependency_discovery.inspect(ROOT, request={'operation': operation}, **missing_tools)
    rows = {**report['atomic'], **report['supporting_operations']}
    assert operation in rows
    assert rows[operation]['status'] != 'UNDECLARED_DEPENDENCIES'
    assert report['missing_atomic_declarations'] == []
    assert report['missing_operation_declarations'] == []


def test_diagnostics_reject_an_undeclared_operation(missing_tools):
    with pytest.raises(ValueError, match='REQUEST_LOCAL_ATOMIC_OPERATION_UNKNOWN'):
        dependency_discovery.inspect(ROOT, request={'operation': 'not-an-operation'}, **missing_tools)


def test_supporting_operations_name_their_registry_entry(missing_tools):
    report = dependency_discovery.inspect(ROOT, **missing_tools)
    owners = {row['declared_by'] for row in report['supporting_operations'].values()}
    assert owners == {'work-version', 'generation-task'}
    assert report['supporting_operations']['host-bridge']['requirements'] == ['python']


@pytest.mark.parametrize('request_body, expected_unknown', [
    ({'operation': 'model-text', 'action': 'send-once'}, 'provider profile, credential and network (not probed)'),
    ({'operation': 'model-text-deepseek', 'action': 'send-once'}, 'provider profile, credential and network (not probed)'),
    ({'operation': 'generation-task', 'action': 'submit'}, 'host-injected provider adapter (none bundled; not probed)'),
    ({'operation': 'work-delivery', 'action': 'select'}, 'FFmpeg/ffprobe identity recorded in the selected receipt binding'),
])
def test_provider_and_recorded_tool_branches_stay_conditional(request_body, expected_unknown, missing_tools):
    report = dependency_discovery.inspect(ROOT, request=request_body, **missing_tools)
    row = report['supporting_operations'][request_body['operation']]
    assert row['status'] == 'CONDITIONAL_DEPENDENCIES_UNKNOWN'
    assert row['conditional_unknown'] == [expected_unknown]
    assert row['branch'] == request_body['action']


def test_profile_list_needs_no_ledger(missing_tools):
    report = dependency_discovery.inspect(ROOT, request={'operation': 'model-text', 'action': 'profile-list'},
                                          **missing_tools)
    row = report['supporting_operations']['model-text']
    assert row['requirements'] == ['python']
    assert row['status'] == 'DECLARED_DEPENDENCIES_PRESENT_NOT_EXECUTED'
