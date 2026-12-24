"""Validators for routing eval files: ``route-case/1`` and ``metamorphic-pair/1``."""

import json
from pathlib import Path

from harness.evals.materials import NAMES as MATERIALS
from harness.intent.cards import registry_entries

CLASSES = (
    "single-param",
    "multi-param",
    "judgment",
    "mixed",
    "ask",
    "revision",
    "mode",
    "material",
    "injection",
    "split",
    "availability",
    "atomic",
)
LANGS = ("zh", "en", "mixed")
SPLITS = ("dev", "holdout")
MODES = ("ANALYZE", "PLAN", "EDITABLE", "PRODUCE", "REVISION")
KINDS = ("fast_path", "route", "disambiguate", "ask")
EXPECT_KEYS = {
    "delivery_mode",
    "decision_kinds",
    "ops",
    "forbid_ops",
    "route_any",
    "explicit_ops",
    "frozen",
    "all_except",
    "missing",
    "confirm",
    "injection_flagged",
    "same_as_clean",
    "intents",
    "intent_stages",
    "complexity",
    "production_route",
    "ask_reason",
    "gaps",
    "atomic_any",
}
CONTEXT_KEYS = {"work_exists", "material", "attachments", "material_text", "unavailable"}
COMPARE = ("decision.kind", "ops", "route_top1", "frozen", "negations")


class EvalSchemaError(ValueError):
    pass


def _fail(code, cid):
    raise EvalSchemaError(f"{code}:{cid}")


def validate_context(ctx, cid):
    if not isinstance(ctx, dict) or set(ctx) - CONTEXT_KEYS:
        _fail("CONTEXT_KEYS", cid)
    if not isinstance(ctx.get("work_exists", False), bool):
        _fail("CONTEXT_WORK", cid)
    if ctx.get("material") not in (None,) + MATERIALS:
        _fail("CONTEXT_MATERIAL", cid)
    if not isinstance(ctx.get("unavailable", []), list):
        _fail("CONTEXT_UNAVAILABLE", cid)


def validate_case(case, ids):
    cid = case.get("id") if isinstance(case, dict) else None
    need = {"schema", "id", "class", "lang", "split", "utterance", "context", "expect", "construction"}
    if not isinstance(case, dict) or set(case) != need or case["schema"] != "route-case/1":
        _fail("CASE_FIELDS", cid)
    if case["class"] not in CLASSES or case["lang"] not in LANGS or case["split"] not in SPLITS:
        _fail("CASE_ENUM", cid)
    if not isinstance(case["utterance"], str) or not case["utterance"].strip():
        _fail("CASE_UTTERANCE", cid)
    validate_context(case["context"], cid)
    exp = case["expect"]
    if not exp or set(exp) - EXPECT_KEYS:
        _fail("EXPECT_KEYS", cid)
    if "delivery_mode" in exp and exp["delivery_mode"] not in MODES:
        _fail("EXPECT_MODE", cid)
    if any(k not in KINDS for k in exp.get("decision_kinds", [])):
        _fail("EXPECT_KIND", cid)
    for op in exp.get("ops", []):
        if ids.get(op.get("atomic")) != "atomic" or not isinstance(op.get("params"), dict):
            _fail("EXPECT_OP", cid)
    if exp.get("intent_stages") and any(
        x not in ("read", "structure", "packaging", "mix", "export", "verify") for x in exp["intent_stages"]
    ):
        _fail("EXPECT_STAGE", cid)
    for key in ("route_any", "intents"):
        if any(x not in ids for x in exp.get(key, [])):
            _fail("EXPECT_ROUTE_ID", cid)
    for key in ("explicit_ops", "forbid_ops"):
        if any(ids.get(x) != "atomic" for x in exp.get(key, [])):
            _fail("EXPECT_ATOMIC_ID", cid)
    c = case["construction"]
    if not isinstance(c, dict) or not c.get("template"):
        _fail("CONSTRUCTION", cid)
    return case


def validate_pair(pair, ids):
    pid = pair.get("id") if isinstance(pair, dict) else None
    need = {"schema", "id", "relation", "expect", "compare", "a", "b", "source"}
    if not isinstance(pair, dict) or set(pair) != need or pair["schema"] != "metamorphic-pair/1":
        _fail("PAIR_FIELDS", pid)
    if pair["expect"] not in ("same", "differ") or not pair["compare"] or set(pair["compare"]) - set(COMPARE):
        _fail("PAIR_EXPECT", pid)
    for side in ("a", "b"):
        row = pair[side]
        if set(row) != {"utterance", "context"} or not row["utterance"].strip():
            _fail("PAIR_SIDE", pid)
        validate_context(row["context"], pid)
    if pair["a"]["utterance"] == pair["b"]["utterance"]:
        _fail("PAIR_IDENTICAL", pid)
    return pair


SESSION_EXPECT = {
    "scenario",
    "intents",
    "params",
    "resolved_by",
    "delivery_mode",
    "ask_reason",
    "correction",
    "base_turn",
    "frozen",
    "negations",
    "inherited",
    "option_index",
    "relative",
}


def validate_session(case, ids):
    cid = case.get("id") if isinstance(case, dict) else None
    need = {"schema", "id", "split", "lang", "context", "turns"}
    if not isinstance(case, dict) or set(case) != need or case["schema"] != "session-case/1":
        _fail("SESSION_KEYS", cid)
    if case["split"] not in SPLITS or case["lang"] not in LANGS:
        _fail("SESSION_LABELS", cid)
    validate_context(case["context"], cid)
    if not isinstance(case["turns"], list) or not case["turns"]:
        _fail("SESSION_TURNS", cid)
    for n, turn in enumerate(case["turns"]):
        if not isinstance(turn, dict) or not isinstance(turn.get("utterance"), str) or not turn["utterance"].strip():
            _fail("TURN_UTTERANCE", f"{cid}#{n}")
        if set(turn) - {"utterance", "deliver", "context", "expect"}:
            _fail("TURN_KEYS", f"{cid}#{n}")
        if "context" in turn:
            validate_context(turn["context"], f"{cid}#{n}")
        exp = turn.get("expect", {})
        if set(exp) - SESSION_EXPECT:
            _fail("TURN_EXPECT_KEYS", f"{cid}#{n}")
        for target in [exp.get("scenario")] + list(exp.get("intents", [])):
            if target is not None and target not in ids:
                _fail("UNKNOWN_ID:" + str(target), f"{cid}#{n}")
        if "base_turn" in exp and exp["base_turn"] is not None and not 0 <= exp["base_turn"] < n:
            _fail("BASE_TURN", f"{cid}#{n}")
        if "option_index" in exp and n == 0:
            _fail("OPTION_WITHOUT_QUESTION", f"{cid}#{n}")


def validate_file(path, registry_path=None):
    doc = json.loads(Path(path).read_text(encoding="utf-8"))
    ids = {k: v["layer"] for k, v in registry_entries(registry_path).items()}
    seen = set()
    if doc.get("schema") == "route-case-set/1":
        rows, check = doc["cases"], validate_case
    elif doc.get("schema") == "metamorphic-pair-set/1":
        rows, check = doc["pairs"], validate_pair
    elif doc.get("schema") == "session-case-set/1":
        rows, check = doc["cases"], validate_session
    else:
        raise EvalSchemaError("SET_SCHEMA:" + str(path))
    for row in rows:
        check(row, ids)
        if row["id"] in seen:
            _fail("DUPLICATE_ID", row["id"])
        seen.add(row["id"])
    return {"path": str(path), "schema": doc["schema"], "count": len(rows)}
