"""Task-spec compiler (M1.4): one checkable ``task-spec/1`` from the keyless routing layers.

Every field carries a source in ``provenance``; fields decided by rules are listed in
``locked_fields`` and later layers (a model included) may not rewrite them. Defaults that were
taken without asking are listed in ``assumptions`` so the user can overturn them in one sentence.
At most one question is asked, and never about what the materials or the work already show.
"""

import re
from pathlib import Path

from harness import schema_lite
from harness.intent import availability as avail
from harness.intent import cards, retrieve, route, split

ROOT = Path(__file__).resolve().parents[2]
SCHEMA_PATH = ROOT / "contracts" / "task-spec.schema.json"
SCENARIO_LAYERS = ("complex",)
READ_ONLY_MODES = ("ANALYZE", "PLAN")
DEGRADE = {
    "PRODUCE": ["PRODUCE", "EDITABLE", "PLAN"],
    "REVISION": ["REVISION", "PLAN"],
    "EDITABLE": ["EDITABLE", "PLAN"],
    "ANALYZE": ["ANALYZE"],
    "PLAN": ["PLAN"],
}
GENERATIVE = ("raven-script-generation", "raven-drama-production")
STYLE_WORDS = re.compile(
    r"电影感|高级感?|氛围感?|治愈|燃|酷|温馨|搞笑|悬疑|复古|胶片|赛博|极简|清新|"
    r"紧凑|舒展|节奏感|卡点|风格|调性|色调|质感|(?:[^\s,]{1,6})(?:风)(?![格险])"
)
ASK_PRIORITY = ("delivery-conflict", "materials", "target", "previous-version", "change", "scenario")
QUESTIONS = {
    "delivery-conflict": (
        "这次是只要分析，还是要直接出成片？",
        [{"label": "只要分析", "mode": "ANALYZE"}, {"label": "直接出成片", "mode": "PRODUCE"}],
    ),
    "materials": ("请提供要处理的素材（视频、音频、图片或文稿）。", []),
    "target": ("你说的是哪一段？可以说“第几段”，或者给出时间点。", []),
    # there is no Work to look a version up in yet, so either answer leads to asking for it ("then")
    "previous-version": (
        "要在哪一版的基础上改？",
        [
            {"label": "最新一版", "then": "请打开或提供那一版作品，我在它上面接着改。"},
            {"label": "指定版本", "then": "是第几版？请打开或提供那一版作品。"},
        ],
    ),
    "change": ("原话只说了现状或不要做的事，要做什么改动？", []),
    "scenario": ("想做成哪一类视频？", []),
}
_SCHEMA = None
_INDEX = None


def _index():
    global _INDEX
    if _INDEX is None:
        _INDEX = cards.load_index()
    return _INDEX


def _rows():
    return {r["id"]: r for r in _index()["entries"]}


def schema():
    global _SCHEMA
    if _SCHEMA is None:
        _SCHEMA = schema_lite.load(SCHEMA_PATH)
    return _SCHEMA


def validate(spec):
    return schema_lite.validate(spec, schema())


def _question_for(candidates):
    """One question that separates the top candidates, from a card when one covers them."""
    rows = _rows()
    pool = [c for c in candidates if c in rows][:4]
    for cid in pool:
        q = rows[cid]["disambiguation_question"]
        if q and len({o["go_to"] for o in q["options"]} & set(pool)) >= 2:
            return q["text"], [{"label": o["label"], "go_to": o["go_to"]} for o in q["options"]]
    options = [{"label": rows[c]["title"], "go_to": c} for c in pool[:3]]
    return "你想要的是下面哪一种？", options


def _ask(missing, decision, mode):
    for reason in ASK_PRIORITY:
        if reason in missing:
            text, options = QUESTIONS[reason]
            if reason == "scenario" and decision.get("likely"):
                text, options = _question_for(decision["likely"])
            return {"reason": reason, "question": text, "options": options, "blocking": True}
    if decision["kind"] == "disambiguate" and mode not in READ_ONLY_MODES:
        text, options = _question_for(decision["between"])
        return {"reason": "disambiguation", "question": text, "options": options, "blocking": False}
    return None


_DURATION = re.compile(
    r"(?:(?:压缩|缩短|缩|压|剪|控制|改|变|做)(?:成|到|在)|不(?:要)?超过|限制在|保持在)\s*"
    r"(\d+(?:\.\d+)?)\s*(秒|s|分钟|分|min)(?![\d:])"
)
_DURATION_WITHIN = re.compile(r"(\d+(?:\.\d+)?)\s*(秒|s|分钟|分|min)\s*(?:以内|之内|内)")


def target_duration(normalized):
    """Target length in seconds named for the whole piece (``压缩到1分钟``, ``90秒以内``), else None."""
    m = _DURATION.search(normalized) or _DURATION_WITHIN.search(normalized)
    if not m:
        return None
    value = float(m.group(1))
    return value * 60 if m.group(2) in ("分钟", "分", "min") else value


def reshape(spec, *, intents, scenario, resolved_by, work_exists, materials=0, keep_ask=False):
    """Replace a compiled spec's intents and scenario and bring the derived fields back in line.

    Used by later layers (the session stack) that settle what the single-turn compiler could not.
    """
    intents = split.order(intents)
    spec = dict(spec, intents=intents, scenario=scenario)
    spec["routing"] = dict(spec["routing"], chosen=scenario, resolved_by=resolved_by, needs_model=False)
    spec["missing"] = [m for m in spec["missing"] if m != "scenario"]
    if not keep_ask and spec["ask"] and spec["ask"]["reason"] in ("scenario", "disambiguation"):
        spec["ask"] = None
    if intents and all(i["kind"] == "atomic" and i["complete"] for i in intents):
        spec["complexity"] = "fast"
    elif len([i for i in intents if i["kind"] == "scenario"]) >= 2:
        spec["complexity"] = "deep"
    elif spec["complexity"] == "fast":
        spec["complexity"] = "standard"
    if spec["ask"] is None and (scenario or spec["complexity"] == "fast"):
        spec["routing"]["decision"] = "fast_path" if spec["complexity"] == "fast" else "route"
    spec["production_route"] = _production_route(
        spec["delivery_mode"], scenario, spec["requires_confirmation"], materials, work_exists
    )
    return validate(spec)


ATOMIC_MIN_SCORE = 0.65  # chosen on dev (docs/architecture-v3/09 §十一): 9 right, 0 wrong
ATOMIC_MARGIN = 1.2


def _atomic_fallback(r1, decision, retriever):
    if decision["kind"] != "ask" or decision.get("missing") != ["scenario"] or r1["explicit_ops"]:
        return None
    found = [
        c
        for c in retriever.search(r1["normalized"], k=3, layers=("atomic",))["candidates"]
        if c["source"] == "retrieval"
    ]
    if not found or found[0]["score"] < ATOMIC_MIN_SCORE:
        return None
    if len(found) > 1 and found[0]["score"] < ATOMIC_MARGIN * found[1]["score"]:
        return None
    target = found[0]["id"]
    return {
        "id": "",
        "kind": "atomic",
        "target": target,
        "candidates": [c["id"] for c in found[1:]],
        "params": {},
        "stage": split.stage_of(target),
        "depends_on": [],
        "anchor": "materials",
        "complete": False,
        "missing": ["params"],
        "source": "retrieval:atomic",
    }


def _complexity(decision, intents, brief):
    if decision["kind"] == "fast_path":
        return "fast"
    durations = [a.get("duration_s") or 0 for a in brief["assets"]]
    scenarios = [i for i in intents if i["kind"] == "scenario"]
    if len(scenarios) >= 2 or sum(durations) >= 1200 or brief["relations"]["multicam_groups"]:
        return "deep"
    return "standard"


def _production_route(mode, scenario, confirmations, materials, work_exists):
    if mode in READ_ONLY_MODES:
        return "PLAN"
    if "cf.paid-generation" in confirmations:
        return "HYBRID" if (materials or work_exists) else "GENERATE"
    if scenario in GENERATIVE and not materials and not work_exists:
        return "GENERATE"
    return "EDIT"


def compile_spec(
    utterance,
    *,
    work=None,
    brief=None,
    material_text="",
    unavailable=(),
    availability=None,
    retriever=None,
    settled_mode=None,
):
    """``work`` is ``None`` or ``{"exists": True, "host": optional, "scenario": optional}``.

    ``availability`` comes from ``harness.intent.availability`` (the runtime's dependency inventory);
    ``unavailable`` is a plain list of ids for callers without one. ``settled_mode`` is the delivery mode
    the user chose after being asked which of two they meant.
    """
    work = work or {}
    if unavailable:
        extra = sorted(set(unavailable) - set((availability or {}).get("unavailable", [])))
        base = availability or avail.empty()
        availability = dict(base, unavailable=sorted(set(base["unavailable"]) | set(extra)))
    unavailable = tuple((availability or {}).get("unavailable", ()))
    work_exists = bool(work.get("exists"))
    retriever = retriever or route.default_retriever()
    res = route.route(
        utterance,
        work_exists=work_exists,
        brief=brief,
        material_text=material_text,
        unavailable=unavailable,
        retriever=retriever,
        settled_mode=settled_mode,
    )
    r1, decision = res["rules"], dict(res["decision"])
    brief = brief or {"assets": [], "relations": {"multicam_groups": []}, "attachments": []}
    materials = len(brief["assets"]) + len(brief.get("attachments", []))
    mode = r1["delivery_mode"]
    ranked = [c for c in res["retrieval"]["candidates"] if c["source"] == "retrieval"]
    margin = round(ranked[0]["score"] / ranked[1]["score"], 3) if len(ranked) > 1 and ranked[1]["score"] > 0 else None
    assumptions, provenance = [], {}
    resolved_by = {"fast_path": "rules", "route": "retrieval", "disambiguate": "none", "ask": "none"}[decision["kind"]]
    needs_model = decision["kind"] == "disambiguate"

    decision, secondary, split_by = split.plan_scenarios(r1, decision, retriever, SCENARIO_LAYERS)
    if split_by:
        resolved_by, needs_model = "split", False
    # safer side: a read-only deliverable may proceed on the leading candidate; writes may not
    if decision["kind"] == "disambiguate" and mode in READ_ONLY_MODES:
        decision = {"kind": "route", "capability": decision["between"][0], "was": "disambiguate"}
        resolved_by, needs_model = "safe-side", False
        assumptions.append(
            {
                "field": "scenario",
                "value": decision["capability"],
                "alternatives": res["decision"]["between"][1:3],
                "why": "只读交付，先按最可能的场景给出分析或方案，说错了可以一句话改",
            }
        )
    if decision["kind"] == "route" and decision.get("was") is None and ranked:
        top = ranked[0]
        if top["bm25"] == 0:
            assumptions.append(
                {
                    "field": "scenario",
                    "value": top["id"],
                    "alternatives": [c["id"] for c in ranked[1:3]],
                    "why": "原话没有点明场景，按素材特征判断",
                }
            )
            provenance["scenario"] = "material"
    intents = split.build_intents(r1, decision, secondary)
    atomic = _atomic_fallback(r1, decision, retriever)
    if atomic:
        # no scenario named, one atomic operation clearly named: plan that operation and leave its
        # parameters to slot filling (R4) instead of asking what kind of video this is
        intents = split.order([atomic])
        decision = {"kind": "atomic", "capability": atomic["target"], "was": "ask"}
        resolved_by, needs_model = "retrieval", True
        provenance["intents"] = "retrieval"
    target_s = target_duration(r1["normalized"])
    if target_s is not None:
        for row in intents:
            if row["kind"] == "scenario" and row["stage"] == "structure":
                row["params"] = dict(row["params"], target_duration_s=target_s)
                provenance["target_duration_s"] = "utterance"
                break
    scenario = decision.get("capability") if decision["kind"] == "route" else None
    if scenario is None and work.get("scenario") and decision["kind"] == "fast_path":
        scenario = work["scenario"]
        provenance["scenario"] = "work"

    fired = r1["fired_rules"]
    if any(f in ("dm.default", "dm.default-with-work") for f in fired):
        why = "原话没有说明交付形式；已有作品时按修订处理" if work_exists else "原话没有说明交付形式，按出成片处理"
        assumptions.append({"field": "delivery_mode", "value": mode, "why": why})
        provenance["delivery_mode"] = "work" if work_exists else "default"
    else:
        provenance["delivery_mode"] = "utterance"
    provenance.setdefault("scenario", {"route": "retrieval", "fast_path": "rules"}.get(decision["kind"], "retrieval"))
    provenance.update(
        {
            "intents": "utterance",
            "frozen": "utterance",
            "negations": "utterance",
            "missing": "rules",
            "production_route": "inference",
            "complexity": "inference",
            "state_authority": "work" if work.get("host") else "default",
        }
    )

    gaps = avail.gaps(intents, availability, alternatives=[c["id"] for c in ranked])
    locked = list(r1["locked_fields"])
    if decision["kind"] == "fast_path":
        locked.append("intents")
    if r1["requires_confirmation"]:
        locked.append("requires_confirmation")
    missing = r1["missing"] + [m for m in res["decision"].get("missing", []) if m not in r1["missing"]]
    if decision["kind"] == "atomic":
        missing = [m for m in missing if m != "scenario"] + ["params"]
    ask = _ask(missing, decision, mode)
    spec = {
        "schema": "task-spec/1",
        "query": utterance,
        "normalized": r1["normalized"],
        "delivery_mode": mode,
        "scenario": scenario,
        "production_route": _production_route(mode, scenario, r1["requires_confirmation"], materials, work_exists),
        "intents": intents,
        "frozen": r1["frozen"],
        "protected": r1["protected"],
        "frozen_all_except": r1["frozen_all_except"],
        "negations": r1["negations"],
        "style_intent": sorted(set(STYLE_WORDS.findall(r1["normalized"]))),
        "budget": None,
        "state_authority": "host:" + work["host"] if work.get("host") else "local-work",
        "missing": missing,
        "ask": ask,
        "assumptions": assumptions,
        "complexity": _complexity(decision, intents, brief),
        "acceptance_profile": None,
        "degrade_policy": DEGRADE[mode],
        "locked_fields": sorted(set(locked)),
        "requires_confirmation": r1["requires_confirmation"],
        "routing": {
            "decision": res["decision"]["kind"],
            "chosen": scenario if decision["kind"] == "route" else None,
            "candidates": [
                {"id": c["id"], "score": c["score"], "source": c["source"]} for c in res["retrieval"]["candidates"]
            ],
            "margin": margin,
            "needs_model": needs_model,
            "resolved_by": resolved_by,
            "backend": res["retrieval"]["backend"],
            "fired_rules": fired,
            "priors_fired": res["priors"]["fired"],
            "rules_version": r1["rules_version"],
            "index_digest": _index()["index_digest"],
            "retriever_version": retrieve.VERSION,
        },
        "capability_gaps": gaps,
        "injection_flags": res["injection_flags"],
        "provenance": provenance,
    }
    return validate(spec)
