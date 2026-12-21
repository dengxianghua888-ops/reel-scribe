"""Request schemas agree with the runtime's own first field check.

``contracts/schemas/requests/<operation>.schema.json`` describes each request
(JSON Schema 2020-12). The runtime never reads these files. Held to it here:

* one schema per manifest row, naming its operation and its contract;
* every valid example passes and every invalid example fails;
* key-set variants of each valid example (an unknown field added, each
  required field removed, each optional field removed) get the same verdict
  from the schema as from ``request_probe.first_check``, which runs the real
  operation up to its first field check;
* a typed field turned into another JSON type is rejected by the schema. The
  runtime checks types after it has opened files, so that direction is shown
  on the schema alone;
* each action or method branch has a valid example.
"""

import ast
import importlib.util
import json
import os
from pathlib import Path
import sys

import pytest

# CI installs jsonschema for these tests, so there a missing package fails instead of skipping.
jsonschema = __import__('jsonschema') if os.environ.get('CI') else pytest.importorskip('jsonschema')

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import operations  # noqa: E402
from request_probe import first_check  # noqa: E402

_SPEC = importlib.util.spec_from_file_location('check_request_schemas', ROOT / 'scripts' / 'check_request_schemas.py')
schema_check = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(schema_check)

NAMES = [row.name for row in operations.OPERATIONS]
DISCRIMINATORS = ('action', 'method')


def _schema(name):
    return json.loads(schema_check.schema_path(ROOT, name).read_text(encoding='utf-8'))


def _examples(name):
    return json.loads(schema_check.examples_path(ROOT, name).read_text(encoding='utf-8'))


def _validator(name):
    return jsonschema.Draft202012Validator(_schema(name))


def _branch(schema, request):
    """The branch schema that governs this request's fields (the whole schema when it has no branches)."""
    for alternative in schema.get('oneOf', ()):
        properties = alternative.get('properties')
        if properties is None:
            continue
        if any(key in properties and properties[key].get('const') != request.get(key) for key in DISCRIMINATORS):
            continue
        if set(alternative.get('required', ())) <= set(request):
            return alternative
    return schema


def _accepts(schema, part, request):
    return jsonschema.Draft202012Validator({**part, '$defs': schema.get('$defs', {})}).is_valid(request)


def test_one_schema_and_example_file_per_operation():
    schemas = {
        path.name[: -len('.schema.json')] for path in (ROOT / schema_check.SCHEMA_DIRECTORY).glob('*.schema.json')
    }
    examples = {
        path.name[: -len('.examples.json')] for path in (ROOT / schema_check.EXAMPLE_DIRECTORY).glob('*.examples.json')
    }
    assert schemas == examples == set(NAMES)


def test_script_passes():
    report = schema_check.check(ROOT)
    assert report['status'] == 'PASSED', report['errors']
    assert report['schemas'] == len(NAMES) == 56


@pytest.mark.parametrize('row', operations.OPERATIONS, ids=NAMES)
def test_schema_names_operation_and_contract(row):
    schema = _schema(row.name)
    jsonschema.Draft202012Validator.check_schema(schema)
    assert schema['$schema'] == 'https://json-schema.org/draft/2020-12/schema'
    assert schema['$id'] == 'urn:editing-skill-library:request:' + row.name
    assert schema['title'] == row.name + ' request'
    assert row.contract in schema['description']
    assert schema['properties']['operation'] == {'const': row.name}


@pytest.mark.parametrize('name', NAMES)
def test_every_branch_has_a_valid_example(name):
    schema = _schema(name)
    valid = [example['request'] for example in _examples(name)['valid']]
    for key in DISCRIMINATORS:
        if key in schema['properties'] and 'enum' in schema['properties'][key]:
            assert {request[key] for request in valid} == set(schema['properties'][key]['enum'])
    for alternative in schema.get('oneOf', ()):
        assert any(_accepts(schema, alternative, request) for request in valid), (name, alternative.get('required'))


def _variants(name):
    for index, example in enumerate(_examples(name)['valid']):
        request = example['request']
        branch = _branch(_schema(name), request)
        required = set(branch.get('required', ())) - {'operation'}
        yield f'{index}:base', request
        yield f'{index}:+unexpected', {**request, 'unexpected_field': True}
        for key in sorted(request):
            if key == 'operation':
                continue
            yield (
                f'{index}:-{key}' + ('(required)' if key in required else '(optional)'),
                {k: v for k, v in request.items() if k != key},
            )


# Cross-field rules a schema states although the runtime checks them after its first field
# check (after opening a file). A variant may differ from the first check only by such a rule,
# and the operation's module must raise the named code.
CROSS_FIELD_RULES = {'color-lut-apply': 'COLOR_LUT_OR_LAYERS_REQUIRED'}


@pytest.mark.parametrize('name', NAMES)
def test_key_set_variants_match_the_runtime(name):
    schema = _schema(name)
    checker = jsonschema.Draft202012Validator(schema)
    without_rule = jsonschema.Draft202012Validator({k: v for k, v in schema.items() if k != 'oneOf'})
    disagreements, by_rule = [], 0
    for label, request in _variants(name):
        runtime, message = first_check(request)
        verdict = 'pass' if checker.is_valid(request) else 'reject'
        if runtime == verdict:
            continue
        if name in CROSS_FIELD_RULES and runtime == 'pass' and without_rule.is_valid(request):
            by_rule += 1
            continue
        disagreements.append((label, 'runtime', runtime, message, 'schema', verdict))
    assert disagreements == []
    if by_rule:
        module = ROOT / 'runtime' / (operations.find(name).module + '.py')
        assert CROSS_FIELD_RULES[name] in module.read_text(encoding='utf-8')


def _other_type(value):
    if isinstance(value, bool):
        return 'yes'
    if isinstance(value, (int, float)):
        return 'not-a-number'
    if isinstance(value, str):
        return 12345
    if isinstance(value, list):
        return {'not': 'a list'}
    if isinstance(value, dict):
        return ['not', 'an', 'object']
    return 0


def _typed(rule, defs):
    while isinstance(rule, dict) and '$ref' in rule and set(rule) <= {'$ref', 'description'}:
        rule = defs[rule['$ref'].split('/')[-1]]
    if not isinstance(rule, dict):
        return False
    return (
        'type' in rule or 'const' in rule or 'enum' in rule or any(_typed(part, defs) for part in rule.get('allOf', ()))
    )


@pytest.mark.parametrize('name', NAMES)
def test_wrong_json_type_is_rejected(name):
    schema = _schema(name)
    checker = jsonschema.Draft202012Validator(schema)
    checked = 0
    for example in _examples(name)['valid']:
        request = example['request']
        properties = _branch(schema, request).get('properties', {})
        for key, value in request.items():
            if key in ('operation',) + DISCRIMINATORS or not _typed(properties.get(key), schema.get('$defs', {})):
                continue
            assert not checker.is_valid({**request, key: _other_type(value)}), (name, key)
            checked += 1
    assert checked, name


def test_runtime_does_not_import_jsonschema():
    for path in sorted((ROOT / 'runtime').glob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            names = (
                [alias.name for alias in node.names]
                if isinstance(node, ast.Import)
                else [node.module or '']
                if isinstance(node, ast.ImportFrom)
                else []
            )
            assert not any(name.split('.')[0] == 'jsonschema' for name in names), path.name
