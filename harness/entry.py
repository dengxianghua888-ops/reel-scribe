"""Which entry an agent starts from: the long router, or the slim entry with programmatic routing.

The switch is ``slim_entry`` in the project settings (``harness/config.py``) and is off. The slim entry
won the comparison of three entries (``evals/reports/2026-12-25-entry-choice``); whether it becomes the
default is decided at the stage 1 release. ``route_request`` is the slim entry's first step: the request
goes through the same compiler as ``scripts/route.py --spec`` and comes back as one next action.
"""

import json
import tempfile
from functools import lru_cache
from pathlib import Path

from harness.intent import cards, material_brief, material_files, normalize, route, task_spec

ROOT = Path(__file__).resolve().parents[1]
LONG = ("skills/editing-skill-library/SKILL.md", "registry/router.md", "registry/skills.json")
SLIM = ("registry/entry-slim.md",)
V2_TOOLS = "registry/entry-slim-v2-tools.md"  # the section on tools for the composite and drilldown tiers
TOOLS_HEADING = "## 工具组\n"


def files(settings):
    """What the agent reads before the first action."""
    return SLIM if settings["slim_entry"] else LONG


def instructions(tier, root):
    """The slim entry as the MCP server sends it: its text, with the section on tools that fits the tier.

    An installed plugin runs in the user's project with the long entry still listed as a Skill, so the last
    line says where the relative paths start and that the long entry need not be read as well.
    """
    text = (Path(root) / SLIM[0]).read_text(encoding="utf-8")
    if tier != "atomic":
        text = text.partition(TOOLS_HEADING)[0] + (Path(root) / V2_TOOLS).read_text(encoding="utf-8")
    where = f"本库目录：`{root}`，上面的相对路径都从这里算。"
    return f"{text}\n{where}这份说明已经代替 `editing-skill-library` 这个 Skill，不用再读它和路由表。\n"


def estimate_tokens(text):
    """Rough count without a tokenizer: one per CJK character, one per four of the rest."""
    wide = sum(1 for ch in text if ord(ch) > 0x2E7F)
    return wide + (len(text) - wide) // 4


def standing_tokens(settings):
    return sum(estimate_tokens((ROOT / name).read_text(encoding="utf-8")) for name in files(settings))


@lru_cache(maxsize=1)
def _entries():
    rows = json.loads((ROOT / "registry" / "skills.json").read_text(encoding="utf-8"))["entries"]
    return {row["id"]: row["entry"] for row in rows}


@lru_cache(maxsize=1)
def _summaries():
    return {row["id"]: row["summary"] for row in cards.load_index()["entries"]}


def next_step(spec):
    """One of ``ask``, ``choose``, ``operations``, ``read``; a question the compiler raised wins."""
    if spec["ask"]:
        return "ask"
    kinds = {intent["kind"] for intent in spec["intents"]}
    if not kinds:
        return "ask"
    if spec["routing"]["needs_model"]:
        return "choose"
    return "operations" if "scenario" not in kinds else "read"


def route_request(utterance, *, work_exists=False, materials=(), material_text="", folder=None):
    """The compiled request, cut to what the agent needs for its next step."""
    if not isinstance(utterance, str) or not utterance.strip():
        raise ValueError("UTTERANCE_REQUIRED")
    if materials:
        with tempfile.TemporaryDirectory(dir=folder, prefix="route-") as scratch:
            brief, _ = material_files.from_files(list(materials), Path(scratch) / "brief")
    else:
        brief = material_brief.build([])
    spec = task_spec.compile_spec(utterance, work={"exists": work_exists}, brief=brief, material_text=material_text)
    return cut(spec, utterance)


def _single_operations(utterance, retriever=None):
    """The closest atomic operations by wording: a request may want one plain step and no workflow."""
    text = normalize.spoken(utterance)
    found = (retriever or route.default_retriever()).search(text, k=3, layers=("atomic",))
    return [c["id"] for c in found["candidates"] if c["source"] == "retrieval"][:3]


def cut(spec, utterance):
    """What the agent needs of a compiled request to take its next step."""
    step = next_step(spec)
    targets = [i["target"] for i in spec["intents"] if i["target"]]
    offered = [c["id"] for c in spec["routing"]["candidates"]][:5] if step in ("choose", "ask") else []
    operations = [i for i in spec["intents"] if i["kind"] != "scenario" and i["target"]]
    row = lambda c: {"id": c, "summary": _summaries()[c], "entry": _entries()[c]}  # noqa: E731
    return {
        "next": step,
        "delivery_mode": spec["delivery_mode"],
        "read": [{"id": t, "entry": _entries()[t]} for t in dict.fromkeys(targets)] if step == "read" else [],
        "candidates": [row(c) for c in offered],
        "single_operations": [] if operations else [row(c) for c in _single_operations(utterance)],
        "operations": [
            {"id": i["target"], "params": i["params"], "entry": _entries()[i["target"]]} for i in operations
        ],
        "question": spec["ask"],
        "frozen": [*spec["frozen"], *(f"音轨 {t}" for t in spec.get("frozen_tracks", []))],
        "frozen_all_except": spec["frozen_all_except"],
        "negations": spec["negations"],
        "requires_confirmation": spec["requires_confirmation"],
        "missing": spec["missing"],
        "assumptions": spec["assumptions"],
        "capability_gaps": spec["capability_gaps"],
        "injection_flags": spec["injection_flags"],
        "limit": "程序按规则与检索给出，没有调用模型；不是对内容的判断。",
    }
