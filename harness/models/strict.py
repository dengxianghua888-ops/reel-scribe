"""Turn any request schema into the subset strict function calling accepts, and values back (M6.8).

Strict modes want every property required, closed objects, no ``oneOf`` and no maps. A ``StrictForm``
rewrites a JSON Schema into that subset and keeps what is needed to undo it:

==============================  ==============================================
in the request schema           in the strict form
==============================  ==============================================
optional property               required and nullable; ``null`` means absent
``$ref``                        written out in place
``const``                       a one-value ``enum``
``oneOf`` / ``anyOf``           ``anyOf`` of closed objects, base fields merged in
``allOf``                       merged into one schema
``not: {required: [...]}``      the property is left out of that branch
map (values share a schema)     list of ``{key, value}``
free object, list or any value  JSON written as text
a union at the top              one property ``request`` around it
==============================  ==============================================

``encode`` puts a plain value into the strict form and ``restore`` takes a model's value out of it;
``restore(encode(v)) == v`` for every valid value. Limits the subset has no word for (lengths, counts,
uniqueness) are dropped from the schema and listed in ``dropped``: the runtime still checks them.
"""

import copy
import json

KEPT = (
    "type",
    "enum",
    "description",
    "pattern",
    "minimum",
    "maximum",
    "exclusiveMinimum",
    "exclusiveMaximum",
    "multipleOf",
)
STRUCTURE = ("properties", "required", "additionalProperties", "items", "anyOf")
IGNORED = ("$schema", "$id", "title", "$defs", "default", "examples", "$ref", "const", "oneOf", "allOf", "not")
AS_TEXT = "写成 JSON 文本。"
ROOT = "request"


class StrictError(ValueError):
    pass


def _type_of(value):
    return {bool: "boolean", int: "integer", float: "number", str: "string", type(None): "null"}.get(type(value))


def _banned(rule):
    """Properties a ``not`` forbids; any other ``not`` stays with the runtime."""
    if set(rule) == {"required"} and len(rule["required"]) == 1:
        return list(rule["required"])
    if set(rule) == {"anyOf"} and all(set(r) == {"required"} and len(r["required"]) == 1 for r in rule["anyOf"]):
        return [r["required"][0] for r in rule["anyOf"]]
    return None


class StrictForm:
    def __init__(self, schema):
        self.source, self.dropped = schema, []
        self._plan = self._read(schema, "$")
        self.wrapped = self._plan["kind"] != "object"
        inner = self._write(self._plan)
        self.schema = (
            {"type": "object", "properties": {ROOT: inner}, "required": [ROOT], "additionalProperties": False}
            if self.wrapped
            else inner
        )

    # ------------------------------------------------------------ schema -> plan

    def _merge(self, base, extra):
        out = {**base, **{k: v for k, v in extra.items() if k not in ("properties", "required")}}
        if "properties" in base or "properties" in extra:
            fields = dict(base.get("properties", {}))
            for name, sub in extra.get("properties", {}).items():
                fields[name] = self._merge(self._inline(fields[name]), self._inline(sub)) if name in fields else sub
            out["properties"] = fields
        need = list(base.get("required", [])) + [
            r for r in extra.get("required", []) if r not in base.get("required", [])
        ]
        if need:
            out["required"] = need
        return out

    def _inline(self, node):
        """``$ref`` and ``allOf`` written out; siblings of a ``$ref`` apply on top of it."""
        if "$ref" in node:
            target = self.source["$defs"][node["$ref"].rsplit("/", 1)[-1]]
            node = self._merge(self._inline(target), {k: v for k, v in node.items() if k != "$ref"})
        if "allOf" in node:
            merged = {k: v for k, v in node.items() if k != "allOf"}
            for part in node["allOf"]:
                merged = self._merge(merged, self._inline(part))
            node = merged
        return node

    def _note(self, node, path):
        for key in node:
            if key not in KEPT + STRUCTURE + IGNORED:
                self.dropped.append(f"{path}: {key}={json.dumps(node[key], ensure_ascii=False)}")

    def _read(self, node, path):
        node = self._inline(node)
        self._note(node, path)
        keep = {k: copy.deepcopy(node[k]) for k in KEPT if k in node}
        branches = node.get("oneOf") or node.get("anyOf")
        if branches:
            base = {k: v for k, v in node.items() if k not in ("oneOf", "anyOf")}
            rows = []
            for n, branch in enumerate(branches):
                merged = self._merge(base, self._inline(branch))
                banned = _banned(merged.pop("not")) if "not" in merged else []
                if banned is None:
                    self.dropped.append(f"{path}/{n}: not")
                merged["properties"] = {
                    k: v for k, v in merged.get("properties", {}).items() if k not in (banned or [])
                }
                if not merged["properties"]:
                    del merged["properties"]
                rows.append(self._read(merged, f"{path}/{n}"))
            return {"kind": "union", "branches": rows, "keep": {k: v for k, v in keep.items() if k == "description"}}
        if "not" in node:
            self.dropped.append(f"{path}: not")
        if "const" in node:
            kind = _type_of(node["const"])
            if kind is None:
                return self._text(keep, path)
            return {"kind": "leaf", "keep": {**keep, "type": kind, "enum": [node["const"]]}}
        kinds = node.get("type")
        if isinstance(kinds, list):
            rows = [
                self._read({**{k: v for k, v in node.items() if k != "description"}, "type": k}, path) for k in kinds
            ]
            return {"kind": "union", "branches": rows, "keep": {k: v for k, v in keep.items() if k == "description"}}
        if kinds is None and "enum" in node:
            found = {_type_of(v) for v in node["enum"]}
            if len(found) == 1 and None not in found:
                return {"kind": "leaf", "keep": {**keep, "type": found.pop()}}
            return self._text(keep, path)
        if "properties" in node:
            required = set(node.get("required", []))
            fields = {
                name: {"optional": name not in required, "plan": self._read(sub, f"{path}.{name}")}
                for name, sub in node["properties"].items()
            }
            return {"kind": "object", "fields": fields, "keep": {**keep, "type": "object"}}
        if kinds == "object" and isinstance(node.get("additionalProperties"), dict):
            return {"kind": "map", "value": self._read(node["additionalProperties"], path + ".*"), "keep": keep}
        if kinds == "array" and "items" in node:
            return {"kind": "list", "item": self._read(node["items"], path + "[]"), "keep": keep}
        if kinds in ("object", "array") or kinds is None:
            return self._text(keep, path)
        return {"kind": "leaf", "keep": keep}

    @staticmethod
    def _text(keep, path):
        return {"kind": "text", "keep": {"type": "string", "description": keep.get("description", "") + AS_TEXT}}

    # ------------------------------------------------------------ plan -> strict schema

    def _write(self, plan):
        kind, keep = plan["kind"], plan["keep"]
        if kind in ("leaf", "text"):
            return copy.deepcopy(keep)
        if kind == "union":
            return {**keep, "anyOf": [self._write(b) for b in plan["branches"]]}
        if kind == "list":
            return {**keep, "items": self._write(plan["item"])}
        if kind == "map":
            row = {
                "type": "object",
                "properties": {"key": {"type": "string"}, "value": self._write(plan["value"])},
                "required": ["key", "value"],
                "additionalProperties": False,
            }
            return {**keep, "type": "array", "items": row}
        fields = {}
        for name, field in plan["fields"].items():
            sub = self._write(field["plan"])
            if field["optional"]:
                sub = _nullable(sub)
            fields[name] = sub
        return {**keep, "properties": fields, "required": list(fields), "additionalProperties": False}

    # ------------------------------------------------------------ values

    def encode(self, value):
        out = self._encode(value, self._plan, "$")
        return {ROOT: out} if self.wrapped else out

    def restore(self, value):
        if self.wrapped:
            if not isinstance(value, dict) or set(value) != {ROOT}:
                raise StrictError(f"STRICT_VALUE_INVALID: $ needs exactly one field {ROOT}")
            value = value[ROOT]
        return self._restore(value, self._plan, "$")

    def _either(self, walk, value, plan, path):
        errors = []
        for branch in plan["branches"]:
            try:
                return walk(value, branch, path)
            except StrictError as exc:
                errors.append(str(exc))
        raise StrictError(
            errors[0] if len(errors) == 1 else f"STRICT_VALUE_INVALID: {path} fits no branch ({errors[0]})"
        )

    @staticmethod
    def _leaf(value, plan, path):
        keep = plan["keep"]
        kind, found = keep["type"], _type_of(value)
        good = found == kind or (kind == "number" and found == "integer")
        if not good or ("enum" in keep and value not in keep["enum"]):
            raise StrictError(f"STRICT_VALUE_INVALID: {path}")
        return value

    def _encode(self, value, plan, path):
        kind = plan["kind"]
        if kind == "leaf":
            return self._leaf(value, plan, path)
        if kind == "text":
            return json.dumps(value, ensure_ascii=False)
        if kind == "union":
            return self._either(self._encode, value, plan, path)
        if kind == "list":
            if not isinstance(value, list):
                raise StrictError(f"STRICT_VALUE_INVALID: {path}")
            return [self._encode(v, plan["item"], f"{path}[{i}]") for i, v in enumerate(value)]
        if not isinstance(value, dict):
            raise StrictError(f"STRICT_VALUE_INVALID: {path}")
        if kind == "map":
            return [{"key": k, "value": self._encode(v, plan["value"], f"{path}.{k}")} for k, v in value.items()]
        self._fields(value, plan, path)
        out = {}
        for name, field in plan["fields"].items():
            out[name] = self._encode(value[name], field["plan"], f"{path}.{name}") if name in value else None
        return out

    def _restore(self, value, plan, path):
        kind = plan["kind"]
        if kind == "leaf":
            return self._leaf(value, plan, path)
        if kind == "text":
            try:
                return json.loads(value)
            except (ValueError, TypeError):
                raise StrictError(f"STRICT_VALUE_INVALID: {path} is not JSON text") from None
        if kind == "union":
            return self._either(self._restore, value, plan, path)
        if kind == "list":
            if not isinstance(value, list):
                raise StrictError(f"STRICT_VALUE_INVALID: {path}")
            return [self._restore(v, plan["item"], f"{path}[{i}]") for i, v in enumerate(value)]
        if kind == "map":
            if not isinstance(value, list) or not all(
                isinstance(r, dict) and set(r) == {"key", "value"} for r in value
            ):
                raise StrictError(f"STRICT_VALUE_INVALID: {path}")
            if len({r["key"] for r in value}) != len(value):
                raise StrictError(f"STRICT_VALUE_INVALID: {path} repeats a key")
            return {r["key"]: self._restore(r["value"], plan["value"], f"{path}.{r['key']}") for r in value}
        if not isinstance(value, dict):
            raise StrictError(f"STRICT_VALUE_INVALID: {path}")
        present = {k: v for k, v in value.items() if not (v is None and plan["fields"].get(k, {}).get("optional"))}
        self._fields(present, plan, path)
        return {k: self._restore(v, plan["fields"][k]["plan"], f"{path}.{k}") for k, v in present.items()}

    @staticmethod
    def _fields(value, plan, path):
        extra = sorted(set(value) - set(plan["fields"]))
        missing = sorted(k for k, f in plan["fields"].items() if not f["optional"] and k not in value)
        if extra or missing:
            raise StrictError(
                f"STRICT_VALUE_INVALID: {path} "
                + ", ".join([f"unexpected {k}" for k in extra] + [f"missing {k}" for k in missing])
            )


def _nullable(node):
    if "anyOf" in node:
        return {**node, "anyOf": node["anyOf"] + [{"type": "null"}]}
    if node["type"] == "object":
        return {"anyOf": [node, {"type": "null"}]}
    out = {**node, "type": [node["type"], "null"]}
    if "enum" in out:
        out["enum"] = out["enum"] + [None]
    return out


def problems(schema, path="$"):
    """What in a schema is outside the strict subset (empty for every ``StrictForm.schema``)."""
    found = [f"{path}: {k}" for k in schema if k not in KEPT + STRUCTURE]
    if "anyOf" in schema:
        if path == "$":
            found.append("$: anyOf at the top")
        for n, sub in enumerate(schema["anyOf"]):
            found += problems(sub, f"{path}/{n}")
        return found
    kinds = schema.get("type")
    if kinds is None:
        found.append(f"{path}: no type")
    if "object" in (kinds if isinstance(kinds, list) else [kinds]):
        fields = schema.get("properties", {})
        if schema.get("additionalProperties") is not False or schema.get("required") != list(fields) or not fields:
            found.append(f"{path}: object not closed")
        for name, sub in fields.items():
            found += problems(sub, f"{path}.{name}")
    if "array" in (kinds if isinstance(kinds, list) else [kinds]):
        found += problems(schema["items"], path + "[]") if "items" in schema else [f"{path}: array without items"]
    return found
