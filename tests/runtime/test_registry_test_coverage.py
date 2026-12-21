"""A registry status of local-synthetic-tested must be backed by a test that names each operation.

This is a floor, not a coverage measure: it only proves that some test sends
a request with that operation name. The status stays a claim about synthetic
local tests, never about real footage or creative quality.
"""

import json
from pathlib import Path
import re

ROOT = Path(__file__).resolve().parents[2]
# These files list every operation by construction, so they cannot count as tests of one.
INVENTORY_TESTS = {'test_operation_consistency.py', 'test_status_facts.py', Path(__file__).name}


def claimed_operations():
    claims = {}
    for entry in json.loads((ROOT / 'registry/skills.json').read_text(encoding='utf-8'))['entries']:
        if entry['status'] != 'local-synthetic-tested':
            continue
        for op in entry.get('runtime_operations') or [entry['id']]:
            claims[op] = entry['id']
    return claims


def test_every_synthetic_tested_operation_is_named_by_a_test():
    text = '\n'.join(
        path.read_text(encoding='utf-8')
        for path in sorted((ROOT / 'tests').rglob('*.py'))
        if path.name not in INVENTORY_TESTS
    )
    claims = claimed_operations()
    assert len(claims) >= 45
    missing = sorted(op for op in claims if not re.search(r"""['"]%s['"]""" % re.escape(op), text))
    assert missing == [], 'local-synthetic-tested without a test naming the operation: %s' % missing
