"""The runtime kernel: modules that hold shared code and import no operation module.

Checks the import graph from source (AST), that ``editing_runtime`` still
re-exports every moved name, that receipts cover the kernel files, that the
installation diagnosis binds exactly the modules the target runtime loads, and
that the command-line entry point keeps one error class across modules.
"""

import ast
import importlib
import json
from pathlib import Path
import subprocess
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
RUNTIME = ROOT / 'runtime'
sys.path.insert(0, str(RUNTIME))
import dependency_discovery  # noqa: E402
import editing_runtime  # noqa: E402

KERNEL = ('contract_core', 'process_core', 'media_tools', 'timeline_render', 'caption_core')
# Helpers a kernel function may reach inside its body. None of them is an operation module.
KERNEL_HELPERS = {'source_binding', 'caption_style', 'caption_font_binding', 'vorbis_group_clock', 'tool_identity'}
RUNTIME_MODULES = {path.stem for path in RUNTIME.glob('*.py')}


def _tree(name):
    return ast.parse((RUNTIME / (name + '.py')).read_text(encoding='utf-8'))


def _imports(name):
    """(module, imported names, at_top_level) for every runtime-module import in ``name``."""
    tree = _tree(name)
    top = {id(node) for node in tree.body}
    rows = []
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module in RUNTIME_MODULES:
            rows.append((node.module, [a.name for a in node.names], id(node) in top))
        elif isinstance(node, ast.Import):
            rows.extend((a.name, [], id(node) in top) for a in node.names if a.name in RUNTIME_MODULES)
    return rows


def _operation_modules():
    """Modules the dispatcher reaches, read from the operation manifest if present, else from execute()."""
    try:
        import operations

        return {row.module for row in operations.OPERATIONS}
    except ImportError:
        execute = next(
            node
            for node in _tree('editing_runtime').body
            if isinstance(node, ast.FunctionDef) and node.name == 'execute'
        )
        return {node.module for node in ast.walk(execute) if isinstance(node, ast.ImportFrom)}


def _kernel_names():
    names = {}
    for module in KERNEL:
        for node in _tree(module).body:
            if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                names[node.name] = module
            elif isinstance(node, ast.Assign):
                names.update({t.id: module for t in node.targets if isinstance(t, ast.Name)})
    return {name: module for name, module in names.items() if not name.startswith('_')}


def test_contract_and_process_cores_import_only_the_standard_library_and_each_other():
    assert _imports('contract_core') == []
    assert {module for module, _, _ in _imports('process_core')} == {'contract_core'}
    assert {module for module, _, _ in _imports('media_tools')} == {
        'contract_core',
        'process_core',
        'tool_identity',
        'vorbis_group_clock',
    }


@pytest.mark.parametrize('kernel', KERNEL)
def test_kernel_imports_no_operation_module_and_never_editing_runtime(kernel):
    operations = _operation_modules() - set(KERNEL)
    assert 'audio_ops' in operations and 'work_ops' in operations
    for module, _, at_top in _imports(kernel):
        assert module != 'editing_runtime'
        assert module not in operations, f'{kernel} imports operation module {module}'
        assert module in KERNEL or module in KERNEL_HELPERS, module
        if module not in KERNEL:
            assert not at_top, f'{kernel} imports helper {module} at module level'


def test_helpers_reached_by_the_kernel_are_not_operation_modules():
    assert not KERNEL_HELPERS & _operation_modules()


@pytest.mark.parametrize('name', sorted(RUNTIME_MODULES - {'editing_runtime'}))
def test_no_function_local_import_of_kernel_names(name):
    kernel_names = _kernel_names()
    for module, names, at_top in _imports(name):
        if at_top:
            continue
        if module == 'editing_runtime' or module in KERNEL:
            assert not set(names) & set(kernel_names), (
                f'{name}: function-local import of {sorted(set(names) & set(kernel_names))}'
            )


def test_editing_runtime_reexports_every_public_kernel_name():
    for name, module in _kernel_names().items():
        assert getattr(editing_runtime, name) is getattr(importlib.import_module(module), name), name


def test_one_binding_context_variable():
    import process_core
    import source_binding

    assert source_binding.ACTIVE_BINDING is process_core.ACTIVE_BINDING is editing_runtime.ACTIVE_BINDING


def _top_level_closure(name, seen=None):
    seen = set() if seen is None else seen
    for module, _, at_top in _imports(name):
        if at_top and module not in seen:
            seen.add(module)
            _top_level_closure(module, seen)
    return seen


def test_diagnosis_binds_exactly_what_the_target_runtime_loads():
    order = dependency_discovery.TARGET_RUNTIME_MODULES
    needed = _top_level_closure('editing_runtime') | {'editing_runtime'}
    # Clock observations import these inside Tools; the diagnosis binds them up front.
    needed |= {module for module, _, at_top in _imports('media_tools') if not at_top}
    assert set(order) == needed and len(order) == len(needed)
    for index, name in enumerate(order):
        earlier = set(order[:index])
        assert {m for m, _, at_top in _imports(name) if at_top} <= earlier, name


def test_diagnosis_loads_the_target_runtime_from_its_own_root(tmp_path):
    target = tmp_path / 'target'
    (target / 'runtime').mkdir(parents=True)
    for name in dependency_discovery.TARGET_RUNTIME_MODULES:
        (target / 'runtime' / (name + '.py')).write_bytes((RUNTIME / (name + '.py')).read_bytes())
    before = {name: sys.modules.get(name) for name in dependency_discovery.TARGET_RUNTIME_MODULES}
    with dependency_discovery._target_clock_runtime(target) as (runtime, identities):
        assert Path(runtime.__file__).parent == target / 'runtime'
        assert Path(sys.modules['media_tools'].__file__).parent == target / 'runtime'
        assert runtime.Tools is sys.modules['media_tools'].Tools
        assert [Path(row['path']).stem for row in identities] == list(dependency_discovery.TARGET_RUNTIME_MODULES)
    assert {name: sys.modules.get(name) for name in before} == before


def test_receipt_covers_kernel_files(tmp_path):
    original = editing_runtime.execute
    editing_runtime.execute = lambda request, directory, tools: {'ok': True}
    try:
        absent = tmp_path / 'absent'
        receipt = editing_runtime.run(
            {'operation': 'media-inspect'},
            tmp_path / 'run',
            editing_runtime.Tools(str(absent / 'ffmpeg'), str(absent / 'ffprobe')),
        )
    finally:
        editing_runtime.execute = original
    assert receipt['status'] == 'SUCCEEDED'
    for name in KERNEL + ('media_ops',):
        path = str((RUNTIME / (name + '.py')).resolve())
        assert name + '.py' in receipt['runtime_files']
        assert path in receipt['runtime_source_snapshot']
        assert receipt['loaded_runtime_modules'][name]['path'] == path


def _cli(tmp_path, request):
    request_path = tmp_path / 'request.json'
    request_path.write_text(json.dumps(request), encoding='utf-8')
    absent = tmp_path / 'absent'
    completed = subprocess.run(
        [
            sys.executable,
            str(RUNTIME / 'editing_runtime.py'),
            'run',
            '--ffmpeg',
            str(absent / 'ffmpeg'),
            '--ffprobe',
            str(absent / 'ffprobe'),
            '--request',
            str(request_path),
            '--work-dir',
            str(tmp_path / 'work'),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    return completed.returncode, json.loads(completed.stdout)


def test_command_line_contract_errors_from_operation_modules_stay_contract_errors(tmp_path):
    # Raised in contract_core while editing_runtime runs as __main__: still a contract failure, not internal.
    code, receipt = _cli(tmp_path, {'operation': 'media-inspect', 'source': {'path': 'relative.mp4'}})
    assert code == 1 and receipt['status'] == 'FAILED'
    assert receipt['error'] == 'ABSOLUTE_SOURCE_PATH_REQUIRED'
    assert 'internal_error' not in receipt


def test_command_line_unknown_operation(tmp_path):
    code, receipt = _cli(tmp_path, {'operation': 'not-an-operation'})
    assert code == 1 and receipt['error'].startswith('UNSUPPORTED_OPERATION')
