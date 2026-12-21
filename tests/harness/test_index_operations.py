"""The capability index's mechanical operation fields equal the manifest and the request schemas.

Cards stay semantic (summary, use_when, not_when ...). Which runtime operations an
entry exposes, their effects, local requirements, contract and request fields are
generated, so a card can never drift from the runtime.
"""

import importlib.util
import json
from pathlib import Path

from harness.intent import cards

ROOT = Path(__file__).resolve().parents[2]
_SPEC = importlib.util.spec_from_file_location("_index_test_operations", ROOT / "runtime" / "operations.py")
operations = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(operations)


def _index_operations():
    index = cards.load_index()
    return {op["name"]: (row["id"], op) for row in index["entries"] for op in row["operations"]}


def test_checked_in_index_is_fresh():
    assert cards.render(cards.build_index()) == (ROOT / "registry" / "capability-index.json").read_text(
        encoding="utf-8"
    )


def test_every_operation_appears_once_under_its_registry_entry():
    index = cards.load_index()
    names = [op["name"] for row in index["entries"] for op in row["operations"]]
    assert sorted(names) == sorted(row.name for row in operations.OPERATIONS)
    found = _index_operations()
    for row in operations.OPERATIONS:
        entry, op = found[row.name]
        assert entry == row.registry_entry
        assert op["effects"] == list(row.effects) and op["requirements"] == list(row.requirements)
        assert op["branch_key"] == row.branch_key and op["contract"] == row.contract
        assert op["request_schema"] == row.request_schema


def test_branch_fields_equal_the_request_schema():
    found = _index_operations()
    for row in operations.OPERATIONS:
        schema = json.loads((ROOT / row.request_schema).read_text(encoding="utf-8"))
        parts = [part for part in schema.get("oneOf", ()) if "properties" in part] or [schema]
        branches = found[row.name][1]["branches"]
        assert len(branches) == len(parts), row.name
        for branch, part in zip(branches, parts, strict=True):
            assert set(branch["required"]) | set(branch["when"]) | {"operation"} == set(part["required"])
            assert set(branch["optional"]) == set(part["properties"]) - set(part["required"])


def test_entries_without_runtime_operations_say_so():
    index = cards.load_index()
    owners = {row.registry_entry for row in operations.OPERATIONS}
    for row in index["entries"]:
        assert bool(row["operations"]) == (row["id"] in owners), row["id"]


def test_index_sources_cover_the_manifest_and_every_schema():
    sources = cards.load_index()["sources"]
    assert "runtime/operations.py" in sources
    assert {row.request_schema for row in operations.OPERATIONS} <= set(sources)
