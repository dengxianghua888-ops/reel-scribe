"""The strict function-calling form of a schema and the way back (roadmap batch 7, M6.8)."""

import pytest

from harness.models import client, strict

REF = {
    "type": "object",
    "properties": {"path": {"type": "string", "minLength": 1}},
    "required": ["path"],
    "additionalProperties": False,
}


def form(schema):
    out = strict.StrictForm(schema)
    assert strict.problems(out.schema) == []
    return out


def closed(properties, required=(), **extra):
    return {
        "type": "object",
        "properties": properties,
        "required": list(required),
        "additionalProperties": False,
        **extra,
    }


def test_optional_fields_become_nullable_and_an_enum_accepts_null():
    f = form(
        closed({"id": {"type": "string", "enum": ["a", "b"]}, "gain": {"type": "number"}, "k": {"const": "x"}}, ["k"])
    )
    fields = f.schema["properties"]
    assert fields["id"] == {"type": ["string", "null"], "enum": ["a", "b", None]}
    assert fields["gain"]["type"] == ["number", "null"] and fields["k"] == {"type": "string", "enum": ["x"]}
    assert f.encode({"k": "x", "gain": 1}) == {"id": None, "gain": 1, "k": "x"}
    assert f.restore({"id": None, "gain": None, "k": "x"}) == {"k": "x"}


def test_references_unions_maps_and_free_objects_survive_both_ways():
    schema = {
        "$defs": {"file": REF},
        **closed({"action": {"enum": ["read", "write"]}}, ["action"]),
        "oneOf": [
            closed({"action": {"const": "read"}, "file": {"$ref": "#/$defs/file"}}, ["action", "file"]),
            closed(
                {
                    "action": {"const": "write"},
                    "sources": {"type": "object", "additionalProperties": {"$ref": "#/$defs/file"}},
                    "fps": {"type": ["string", "number"]},
                    "extra": {"type": "object"},
                    "any": {},
                },
                ["action", "sources"],
            ),
        ],
    }
    f = form(schema)
    assert f.wrapped and f.schema["required"] == ["request"]
    for value in (
        {"action": "read", "file": {"path": "/a"}},
        {"action": "write", "sources": {}},
        {"action": "write", "sources": {"x": {"path": "/a"}}, "fps": "30000/1001", "extra": {"deep": [1, {"b": None}]}},
        {"action": "write", "sources": {}, "fps": 25, "any": None},
    ):
        assert f.restore(f.encode(value)) == value
    assert any("minLength" in d for d in f.dropped), "what the subset cannot say must be listed"


def test_a_field_one_branch_forbids_is_left_out_of_it():
    base = closed({"lut": {"type": "string"}, "layers": {"type": "array", "items": {"type": "string"}}})
    f = form(
        {
            **base,
            "oneOf": [
                {"required": ["lut"], "not": {"required": ["layers"]}},
                {"required": ["layers"], "not": {"required": ["lut"]}},
            ],
        }
    )
    first, second = f.schema["properties"]["request"]["anyOf"]
    assert set(first["properties"]) == {"lut"} and set(second["properties"]) == {"layers"}
    with pytest.raises(strict.StrictError):
        f.encode({"lut": "a", "layers": ["b"]})


@pytest.mark.parametrize(
    "value",
    [
        {"n": "1", "m": []},
        {"m": []},
        {"n": 1, "m": [], "more": 2},
        {"n": 1, "m": [{"key": "a", "value": "1"}, {"key": "a", "value": "2"}]},
        {"n": 1, "m": [{"key": "a", "value": "{broken"}]},
        [],
    ],
)
def test_a_value_that_does_not_fit_is_refused(value):
    f = form(
        closed(
            {"n": {"type": "integer"}, "m": {"type": "object", "additionalProperties": {"type": "object"}}}, ["n", "m"]
        )
    )
    with pytest.raises(strict.StrictError):
        f.restore(value)


def test_the_check_notices_what_strict_modes_refuse():
    assert strict.problems(closed({"a": {"type": "string"}}))  # optional field
    assert strict.problems({"type": "object"})
    assert strict.problems({"anyOf": [closed({"a": {"type": "string"}}, ["a"])]})
    assert strict.problems(closed({"a": {"type": "string", "minLength": 1}}, ["a"]))
    assert client.to_strict_schema(closed({"a": {"type": "string"}}))["required"] == ["a"]
