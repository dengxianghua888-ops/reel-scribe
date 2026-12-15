"""Engineering review 2026-12-14, item 1.1: the dispatcher, the dependency table and the registry agree.

`execute()` dispatches every runtime operation, `dependency_discovery` declares a local dependency profile for each,
and the registry lists each under an atomic or adapter entry (`runtime_operations`, or the entry id itself). Before
this test, five operations the dispatcher ran (`host-bridge`, `work-delivery`, `generation-task`, `model-text`,
`model-text-deepseek`) had no profile, and `diagnose_installation` raised REQUEST_LOCAL_ATOMIC_OPERATION_UNKNOWN for
them.
"""
import ast
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import dependency_discovery  # noqa: E402


def _dispatched():
    """Operation names compared against `op` in editing_runtime.execute (== 'x' or in [...])."""
    tree = ast.parse((ROOT / 'runtime' / 'editing_runtime.py').read_text(encoding='utf-8'))
    execute = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == 'execute')
    names = set()
    for node in ast.walk(execute):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == 'op':
            for operator, value in zip(node.ops, node.comparators, strict=True):
                if isinstance(operator, ast.Eq) and isinstance(value, ast.Constant):
                    names.add(value.value)
                elif isinstance(operator, ast.In) and isinstance(value, (ast.List, ast.Tuple, ast.Set)):
                    names |= {element.value for element in value.elts}
    return names


def _registry_operations():
    entries = json.loads((ROOT / 'registry' / 'skills.json').read_text(encoding='utf-8'))['entries']
    return {name: entry['id'] for entry in entries if entry.get('layer') in ('atomic', 'agent-adapter')
            for name in (entry.get('runtime_operations') or [entry['id']])}


def test_dispatcher_dependency_table_and_registry_name_the_same_operations():
    dispatched, registry = _dispatched(), set(_registry_operations())
    profiles = set(dependency_discovery.ATOMIC_REQUIREMENTS)
    sub_profiles = set(dependency_discovery.SUBOPERATION_REQUIREMENTS)
    assert len(dispatched) >= 56, 'the AST reading lost dispatch branches'
    assert dispatched == registry, {'dispatched only': dispatched - registry, 'registry only': registry - dispatched}
    assert profiles.isdisjoint(sub_profiles)
    assert profiles | sub_profiles == registry, {'no profile': registry - profiles - sub_profiles}


def test_the_doctor_accepts_every_runtime_operation():
    owners = _registry_operations()
    for operation, owner in sorted(owners.items()):
        report = dependency_discovery.inspect(ROOT, request={'operation': operation})
        selected = report['selected_operation']
        assert selected['operation'] == operation and selected['owner'] == owner, operation
        assert selected['status'] in ('DECLARED_DEPENDENCIES_PRESENT_NOT_EXECUTED', 'CONDITIONAL_DEPENDENCIES_UNKNOWN',
                                      'DEPENDENCY_BLOCKED'), (operation, selected['status'])
        assert selected['requirements'][0] == 'python'


def test_sub_operations_report_their_own_profile_and_unprobed_providers():
    delivery = dependency_discovery.inspect(ROOT, request={'operation': 'work-delivery', 'action': 'read'})
    assert delivery['selected_operation']['requirements'] == ['python', 'sqlite']
    assert delivery['selected_operation']['status'] == 'DECLARED_DEPENDENCIES_PRESENT_NOT_EXECUTED'
    bridge = dependency_discovery.inspect(ROOT, request={'operation': 'host-bridge', 'action': 'export'})
    assert bridge['selected_operation']['requirements'] == ['python']
    text = dependency_discovery.inspect(ROOT, request={'operation': 'model-text'})['selected_operation']
    assert text['owner'] == 'generation-task' and text['status'] == 'CONDITIONAL_DEPENDENCIES_UNKNOWN'
    assert any('provider' in note for note in text['conditional_unknown'])
    # the inventory of atomic rows is unchanged: sub-operations do not become atomic capabilities
    assert 'work-delivery' not in delivery['atomic'] and 'work-version' in delivery['atomic']
    try:
        dependency_discovery.inspect(ROOT, request={'operation': 'not-an-operation'})
    except ValueError as exc:
        assert str(exc) == 'REQUEST_LOCAL_ATOMIC_OPERATION_UNKNOWN'
    else:
        raise AssertionError('an unknown operation must still be refused')
