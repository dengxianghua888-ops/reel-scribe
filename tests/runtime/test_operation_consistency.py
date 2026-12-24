"""One operation set: manifest = dispatch = dependency profiles = registry declarations.

``runtime/operations.py`` is the only place an operation is listed. The
dispatcher looks rows up there, the dependency inventory derives its profiles
from it, and the registry must declare exactly the same names. A dispatcher
that grows its own branches again fails here.
"""

import ast
import importlib.util
import json
from pathlib import Path
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import dependency_discovery  # noqa: E402
import editing_runtime  # noqa: E402
import operations  # noqa: E402


def _execute_source():
    source = (ROOT / 'runtime' / 'editing_runtime.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    return next(node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'execute')


def _complexity(function):
    """McCabe complexity: one plus each decision point."""
    decisions = (
        ast.If,
        ast.For,
        ast.While,
        ast.IfExp,
        ast.ExceptHandler,
        ast.With,
        ast.Assert,
        ast.comprehension,
        ast.match_case,
    )
    score = 1
    for node in ast.walk(function):
        if isinstance(node, decisions):
            score += 1
        elif isinstance(node, ast.BoolOp):
            score += len(node.values) - 1
    return score


def _registry():
    return json.loads((ROOT / 'registry' / 'skills.json').read_text(encoding='utf-8'))['entries']


def _registry_operations():
    entries = _registry()
    atomics = {entry['id'] for entry in entries if entry.get('layer') == 'atomic'}
    declared = {operation for entry in entries for operation in entry.get('runtime_operations') or ()}
    return atomics, declared


DISPATCH = set(operations.BY_NAME)
ATOMICS, DECLARED = _registry_operations()
PROFILES = set(dependency_discovery.ATOMIC_REQUIREMENTS) | set(dependency_discovery.SUPPORTING_REQUIREMENTS)


def test_manifest_lists_every_operation_once():
    names = [row.name for row in operations.OPERATIONS]
    assert len(names) == len(set(names)) == 56
    assert {'media-inspect', 'work-variant-create', 'work-batch-render'} <= DISPATCH
    assert all(operations.find(name).name == name for name in names)
    assert operations.find(None) is None and operations.find(['media-inspect']) is None


def test_execute_is_a_table_lookup():
    execute = _execute_source()
    assert _complexity(execute) < 5
    constants = {node.value for node in ast.walk(execute) if isinstance(node, ast.Constant)}
    assert not constants & DISPATCH, 'execute names an operation instead of looking it up'


def test_every_row_points_at_a_defined_function():
    for row in operations.OPERATIONS:
        path = ROOT / 'runtime' / (row.module + '.py')
        tree = ast.parse(path.read_text(encoding='utf-8'))
        defined = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)}
        assert row.function in defined, (row.name, row.module, row.function)


def test_operation_modules_load_lazily():
    # The dispatcher imports an operation module on first use, not at start-up.
    import subprocess

    probe = (
        'import sys; sys.path.insert(0, sys.argv[1]); import editing_runtime, operations; '
        'kernel = set(sys.argv[2].split(",")); '
        'loaded = {row.module for row in operations.OPERATIONS if row.module in sys.modules}; '
        'print(sorted(loaded - kernel))'
    )
    kernel = 'media_ops,timeline_render,caption_core'
    result = subprocess.run(
        [sys.executable, '-c', probe, str(ROOT / 'runtime'), kernel], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == '[]'


def test_dependency_profiles_are_the_manifest():
    assert tuple(map(tuple, dependency_discovery.OPERATIONS)) == tuple(map(tuple, operations.OPERATIONS))
    for row in operations.OPERATIONS:
        profiles = (
            dependency_discovery.ATOMIC_REQUIREMENTS
            if row.layer == 'atomic'
            else dependency_discovery.SUPPORTING_REQUIREMENTS
        )
        assert profiles[row.name] == row.requirements
        assert dependency_discovery.BRANCH_KEYS.get(row.name) == row.branch_key


def test_dependency_inventory_reads_its_own_manifest():
    # A cached ``operations`` module from another root must not leak into the inventory.
    spec = importlib.util.spec_from_file_location(
        '_other_dependency_discovery', ROOT / 'runtime' / 'dependency_discovery.py'
    )
    module = importlib.util.module_from_spec(spec)
    sentinel = type(sys)('operations')
    sentinel.OPERATIONS = ()
    prior = sys.modules.get('operations')
    sys.modules['operations'] = sentinel
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules['operations'] = prior
    assert len(module.OPERATIONS) == 56


def test_dispatch_equals_dependency_profiles():
    assert DISPATCH - PROFILES == set(), 'dispatched without a dependency profile'
    assert PROFILES - DISPATCH == set(), 'dependency profile without a dispatch branch'


def test_dispatch_equals_registry_declarations():
    assert DISPATCH == ATOMICS | DECLARED
    for row in operations.OPERATIONS:
        assert row.layer == ('atomic' if row.name in ATOMICS else 'supporting'), row.name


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


def test_the_selected_operation_is_reported_with_its_owner(missing_tools):
    """`selected_operation` repeats the requested row, so a caller need not know which table holds it."""
    for operation, layer in (('media-inspect', 'atomic'), ('work-delivery', 'supporting_operations')):
        report = dependency_discovery.inspect(ROOT, request={'operation': operation}, **missing_tools)
        row = report[layer][operation]
        assert report['selected_operation'] == {
            'operation': operation,
            'owner': operation if layer == 'atomic' else 'work-version',
            **row,
        }
    assert dependency_discovery.inspect(ROOT, **missing_tools)['selected_operation'] is None


def test_supporting_operations_name_their_registry_entry(missing_tools):
    report = dependency_discovery.inspect(ROOT, **missing_tools)
    owners = {row['declared_by'] for row in report['supporting_operations'].values()}
    assert owners == {'work-version', 'generation-task'}
    assert report['supporting_operations']['host-bridge']['requirements'] == ['python']


@pytest.mark.parametrize(
    'request_body, expected_unknown',
    [
        ({'operation': 'model-text', 'action': 'send-once'}, 'provider profile, credential and network (not probed)'),
        (
            {'operation': 'model-text-deepseek', 'action': 'send-once'},
            'provider profile, credential and network (not probed)',
        ),
        (
            {'operation': 'generation-task', 'action': 'submit'},
            'host-injected provider adapter (none bundled; not probed)',
        ),
        (
            {'operation': 'work-delivery', 'action': 'select'},
            'FFmpeg/ffprobe identity recorded in the selected receipt binding',
        ),
    ],
)
def test_provider_and_recorded_tool_branches_stay_conditional(request_body, expected_unknown, missing_tools):
    report = dependency_discovery.inspect(ROOT, request=request_body, **missing_tools)
    row = report['supporting_operations'][request_body['operation']]
    assert row['status'] == 'CONDITIONAL_DEPENDENCIES_UNKNOWN'
    assert row['conditional_unknown'] == [expected_unknown]
    assert row['branch'] == request_body['action']


def test_profile_list_needs_no_ledger(missing_tools):
    report = dependency_discovery.inspect(
        ROOT, request={'operation': 'model-text', 'action': 'profile-list'}, **missing_tools
    )
    row = report['supporting_operations']['model-text']
    assert row['requirements'] == ['python']
    assert row['status'] == 'DECLARED_DEPENDENCIES_PRESENT_NOT_EXECUTED'
