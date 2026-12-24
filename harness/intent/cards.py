"""Capability cards (``capability-card/1``) and the generated capability index.

Cards are another representation of the existing registry entries; they never add entries.
The semantic part is authored under ``registry/cards/``; the mechanical part comes from
``registry/skills.json``, the operation manifest ``runtime/operations.py`` (effects,
requirements, contract) and the request schemas ``contracts/schemas/requests/`` (required and
optional fields per branch). ``registry/capability-index.json`` is generated and checked in CI.
"""

import hashlib
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
REGISTRY = ROOT / "registry" / "skills.json"
CARDS_DIR = ROOT / "registry" / "cards"
INDEX_PATH = ROOT / "registry" / "capability-index.json"
MODES = ("ANALYZE", "PLAN", "EDITABLE", "PRODUCE", "REVISION")
CARD_FIELDS = {
    "schema",
    "id",
    "card_version",
    "summary",
    "use_when",
    "not_when",
    "disambiguation_question",
    "material_predicates",
    "delivery_modes",
}
SUMMARY_MAX = 60


class CardError(ValueError):
    pass


def _sha(data):
    return hashlib.sha256(data).hexdigest()


def registry_entries(path=None):
    doc = json.loads(Path(path or REGISTRY).read_text(encoding="utf-8"))
    return {e["id"]: e for e in doc["entries"]}


def validate_card(card, known_ids):
    if not isinstance(card, dict) or set(card) != CARD_FIELDS or card["schema"] != "capability-card/1":
        raise CardError("CARD_FIELDS_INVALID:" + str(card.get("id") if isinstance(card, dict) else card))
    cid = card["id"]
    if cid not in known_ids:
        raise CardError("CARD_ID_NOT_REGISTERED:" + cid)
    if not isinstance(card["summary"], str) or not card["summary"] or len(card["summary"]) > SUMMARY_MAX:
        raise CardError("CARD_SUMMARY_LENGTH:" + cid)
    if not (3 <= len(card["use_when"]) <= 8) or not all(isinstance(x, str) and x for x in card["use_when"]):
        raise CardError("CARD_USE_WHEN_COUNT:" + cid)
    for row in card["not_when"]:
        if set(row) != {"pattern", "go_to", "why"} or row["go_to"] not in known_ids or row["go_to"] == cid:
            raise CardError("CARD_NOT_WHEN_INVALID:" + cid)
    question = card["disambiguation_question"]
    if question is not None:
        options = question.get("options", [])
        if (
            not question.get("text")
            or not (2 <= len(options) <= 4)
            or any(o.get("go_to") not in known_ids for o in options)
        ):
            raise CardError("CARD_QUESTION_INVALID:" + cid)
    if not card["delivery_modes"] or set(card["delivery_modes"]) - set(MODES):
        raise CardError("CARD_DELIVERY_MODES_INVALID:" + cid)
    return card


def load_cards(cards_dir=None, known_ids=None):
    known_ids = known_ids if known_ids is not None else set(registry_entries())
    cards = {}
    for path in sorted(Path(cards_dir or CARDS_DIR).glob("*.json")):
        card = json.loads(path.read_text(encoding="utf-8"))
        validate_card(card, known_ids)
        if path.stem != card["id"] or card["id"] in cards:
            raise CardError("CARD_FILE_NAME_MISMATCH:" + path.name)
        cards[card["id"]] = card
    return cards


def default_summary(description):
    first = description.split("；")[0].split("。")[0]
    return first if len(first) <= SUMMARY_MAX else first[: SUMMARY_MAX - 1] + "…"


def entry_title(entry_path):
    """First Markdown H1 of the entry SKILL.md, used as a short human label (generated)."""
    path = ROOT / entry_path
    if not path.is_file():
        return None
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return None


def _manifest(root):
    """The operation manifest, loaded by path: pure data, no runtime import."""
    spec = importlib.util.spec_from_file_location("_cards_operations", Path(root) / "runtime" / "operations.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def request_branches(schema):
    """Each request branch: the action/method value that selects it, then required and optional fields."""
    parts = [part for part in schema.get("oneOf", ()) if "properties" in part] or [schema]
    rows = []
    for part in parts:
        properties = part.get("properties", {})
        when = {key: properties[key]["const"] for key in ("action", "method") if "const" in properties.get(key, {})}
        required = [name for name in part.get("required", ()) if name != "operation" and name not in when]
        optional = sorted(set(properties) - set(part.get("required", ())) - {"operation"})
        rows.append({"when": when, "required": required, "optional": optional})
    return rows


def mechanical_operations(root=None):
    """Runtime operations per registry entry, from the manifest and the request schemas."""
    root = Path(root or ROOT)
    manifest = _manifest(root)
    by_entry, sources = {}, {"runtime/operations.py": _sha((root / "runtime" / "operations.py").read_bytes())}
    for op in manifest.OPERATIONS:
        raw = (root / op.request_schema).read_bytes()
        sources[op.request_schema] = _sha(raw)
        by_entry.setdefault(op.registry_entry, []).append(
            {
                "name": op.name,
                "effects": list(op.effects),
                "requirements": list(op.requirements),
                "branch_key": op.branch_key,
                "contract": op.contract,
                "request_schema": op.request_schema,
                "branches": request_branches(json.loads(raw)),
            }
        )
    return by_entry, sources


def build_index(registry_path=None, cards_dir=None, root=None):
    entries = registry_entries(registry_path)
    cards = load_cards(cards_dir, set(entries))
    operations, operation_sources = mechanical_operations(root)
    rows = []
    for cid, entry in entries.items():
        card = cards.get(cid)
        rows.append(
            {
                "id": cid,
                "layer": entry["layer"],
                "status": entry["status"],
                "entry": entry["entry"],
                "title": entry_title(entry["entry"]) or cid,
                "description": entry["description"],
                "summary": card["summary"] if card else default_summary(entry["description"]),
                "use_when": card["use_when"] if card else [],
                "not_when": card["not_when"] if card else [],
                "disambiguation_question": card["disambiguation_question"] if card else None,
                "material_predicates": card["material_predicates"] if card else [],
                "delivery_modes": card["delivery_modes"] if card else None,
                "card_version": card["card_version"] if card else None,
                "operations": operations.get(cid, []),
            }
        )
    body = json.dumps(rows, ensure_ascii=False, sort_keys=True).encode("utf-8")
    sources = {"registry/skills.json": _sha(Path(registry_path or REGISTRY).read_bytes())}
    for path in sorted(Path(cards_dir or CARDS_DIR).glob("*.json")):
        sources["registry/cards/" + path.name] = _sha(path.read_bytes())
    sources.update(operation_sources)
    return {
        "schema": "capability-index/1",
        "generated": True,
        "notes": (
            "生成文件，勿手改：由 scripts/build_capability_index.py 从 registry/skills.json、registry/cards/、"
            "runtime/operations.py 与 contracts/schemas/requests/ 生成。"
        ),
        "index_digest": _sha(body),
        "sources": sources,
        "card_count": len(cards),
        "entries": rows,
    }


def render(index):
    return json.dumps(index, ensure_ascii=False, indent=1) + "\n"


def load_index(path=None):
    doc = json.loads(Path(path or INDEX_PATH).read_text(encoding="utf-8"))
    if doc.get("schema") != "capability-index/1":
        raise CardError("CAPABILITY_INDEX_SCHEMA_INVALID")
    return doc
