#!/usr/bin/env python3
"""Check the request schemas against their examples (needs the jsonschema package).

For every operation in runtime/operations.py:
  contracts/schemas/requests/<operation>.schema.json   JSON Schema 2020-12 for the request
  contracts/schemas/examples/<operation>.examples.json valid and invalid example requests

Each schema must be a valid 2020-12 schema; every valid example must pass and every
invalid example must fail. The runtime never reads these files and does not need
jsonschema; this check and the tests do.

Each schema must also turn into the subset strict function calling accepts
(harness/models/strict.py), and every valid example must survive the way there and back.
"""

import argparse
import importlib.util
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from harness.models import strict  # noqa: E402

SCHEMA_DIRECTORY = 'contracts/schemas/requests'
EXAMPLE_DIRECTORY = 'contracts/schemas/examples'
EXAMPLES_SCHEMA = 'request-examples/1'


def load_operations(root):
    path = Path(root) / 'runtime' / 'operations.py'
    spec = importlib.util.spec_from_file_location('_schema_check_operations', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.OPERATIONS


def schema_path(root, name):
    return Path(root) / SCHEMA_DIRECTORY / (name + '.schema.json')


def examples_path(root, name):
    return Path(root) / EXAMPLE_DIRECTORY / (name + '.examples.json')


def validator(root, name):
    from jsonschema import Draft202012Validator

    schema = json.loads(schema_path(root, name).read_text(encoding='utf-8'))
    Draft202012Validator.check_schema(schema)
    return Draft202012Validator(schema)


def check_strict(name, schema, examples):
    """Problems of the strict form of one request schema: keywords outside the subset, or a lossy example."""
    from jsonschema import Draft202012Validator

    form = strict.StrictForm(schema)
    errors = [f'{name}: strict form: {p}' for p in strict.problems(form.schema)[:3]]
    accepts = Draft202012Validator(form.schema)
    for index, example in enumerate(examples):
        try:
            encoded = json.loads(json.dumps(form.encode(example['request']), ensure_ascii=False))
            if not accepts.is_valid(encoded):
                errors.append(f'{name}: strict form of valid example {index} is refused by its own schema')
            elif form.restore(encoded) != example['request']:
                errors.append(f'{name}: valid example {index} changed on the way through the strict form')
        except strict.StrictError as exc:
            errors.append(f'{name}: valid example {index} has no strict form: {exc}')
    return errors


def check(root=ROOT):
    root = Path(root)
    errors, counts = [], {'schemas': 0, 'valid_examples': 0, 'invalid_examples': 0, 'strict_forms': 0}
    for row in load_operations(root):
        name = row.name
        try:
            checker = validator(root, name)
        except Exception as exc:  # noqa: BLE001 - every failure is reported, not raised
            errors.append(name + ': schema unusable: ' + str(exc).splitlines()[0])
            continue
        counts['schemas'] += 1
        try:
            examples = json.loads(examples_path(root, name).read_text(encoding='utf-8'))
        except (OSError, ValueError) as exc:
            errors.append(name + ': examples unreadable: ' + str(exc))
            continue
        if examples.get('schema') != EXAMPLES_SCHEMA or examples.get('operation') != name:
            errors.append(name + ': examples header wrong')
            continue
        if not examples.get('valid'):
            errors.append(name + ': no valid example')
        for index, example in enumerate(examples.get('valid', [])):
            problems = sorted(checker.iter_errors(example['request']), key=str)
            if problems:
                errors.append(f'{name}: valid example {index} rejected: {problems[0].message[:160]}')
            counts['valid_examples'] += 1
        for index, example in enumerate(examples.get('invalid', [])):
            if checker.is_valid(example['request']):
                errors.append(f'{name}: invalid example {index} accepted')
            counts['invalid_examples'] += 1
        lossy = check_strict(name, checker.schema, examples.get('valid', []))
        errors += lossy
        counts['strict_forms'] += not lossy
    return {
        'status': 'FAILED' if errors else 'PASSED',
        **counts,
        'errors': errors,
        'scope': 'request shape only; files, hashes, stores and cross-field rules stay with the runtime',
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--root', type=Path, default=ROOT)
    args = parser.parse_args(argv)
    report = check(args.root)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0 if report['status'] == 'PASSED' else 1


if __name__ == '__main__':
    sys.exit(main())
