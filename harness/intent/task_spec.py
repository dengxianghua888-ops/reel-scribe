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
from harness.intent import cards, in_full, retrieve, route, rules, same_again, split, step_values, taste
from harness.intent import normalize as nz

ROOT = Path(__file__).resolve().parents[2]
LEFT_OPEN = "left_open"  # the field of an assumption: something the words complain of and nothing was done about
NOT_TOLD_WHAT_TO_DO = "原话只说了现状，没有说怎么改，所以没有动"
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
ASK_PRIORITY = (
    "delivery-conflict",
    "materials",
    "target",
    "previous-version",
    "change",
    step_values.REASON,
    taste.REASON,
    "scenario",
)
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
    taste.REASON: (taste.QUESTION, []),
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


def _ask(missing, decision, mode, values=None):
    for reason in ASK_PRIORITY:
        if reason in missing:
            text, options = QUESTIONS.get(reason) or (values, [])
            if reason == "scenario" and decision.get("likely"):
                text, options = _question_for(decision["likely"])
            return {"reason": reason, "question": text, "options": options, "blocking": True}
    if decision["kind"] == "disambiguate" and mode not in READ_ONLY_MODES:
        text, options = _question_for(decision["between"])
        return {"reason": "disambiguation", "question": text, "options": options, "blocking": False}
    return None


_LENGTH_AFTER = re.compile(r"(?:(?:压缩|缩短|缩|压|剪|控制|改|变|做)(?:成|到|在)|不(?:要)?超过|限制在|保持在)\s*$")
_LENGTH_BEFORE = re.compile(r"\s*(?:以内|之内|内)")


def target_lengths(normalized):
    """``[(seconds, span)]`` of the lengths named for the whole piece (``压缩到1分30秒``, ``90秒以内``)."""
    rows = nz.parse_lengths(normalized)
    named = [row for row in rows if _LENGTH_AFTER.search(normalized[: row[1][0]])]
    return named + [row for row in rows if _LENGTH_BEFORE.match(normalized, row[1][1])]


def target_duration(normalized):
    """The first of ``target_lengths`` in seconds, or None."""
    named = target_lengths(normalized)
    return named[0][0] if named else None


def reshape(spec, *, intents, scenario, resolved_by, work_exists, materials=0, keep_ask=False):
    """Replace a compiled spec's intents and scenario and bring the derived fields back in line.

    Used by later layers (the session stack) that settle what the single-turn compiler could not.
    """
    intents = split.order(intents)
    spec = dict(spec, intents=intents, scenario=scenario)
    spec["routing"] = dict(spec["routing"], chosen=scenario, resolved_by=resolved_by, needs_model=False)
    done = {"scenario"} if any(not i["complete"] for i in intents) else {"scenario", "params"}
    spec["missing"] = [m for m in spec["missing"] if m not in done]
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


def restore_step(version, source):
    """Going back to a version: its number, ``rules.PREVIOUS`` (the one before the current), or ``None``."""
    return {
        "id": "",
        "kind": "atomic",
        "target": "work-version",
        "candidates": [],
        "params": {} if version is None else {"version": version},
        "stage": split.stage_of("work-version"),
        "depends_on": [],
        "anchor": "base_version",
        "complete": version is not None,
        "missing": [] if version is not None else ["version"],
        "source": source,
    }


# Chosen on dev (docs/architecture-v3/09 §十二): of 56 requests for one step 32 are found, none as the wrong
# step, and none of 272 other requests is taken for a step.
STEP_MIN_SCORE = 0.5
STEP_OVER_SCENARIO = 1.2  # how much better than the best scenario the words must fit the step
STEP_OVER_STEP = 1.15  # and than the next step


def _steps_allowed(mode, work_exists):
    """The operations a person asks for by themselves; the others are steps inside a workflow."""
    steps = rules.default_rules()["single_steps"]
    if mode in READ_ONLY_MODES:
        return set(steps["read_only"])
    # "音乐小声一点" on a Work is a revision of it, kept in its versions, not another file beside it
    either = steps["needs_a_work"] if work_exists else steps["changes_the_picture_or_sound"]
    return {*steps["read_only"], *steps["makes_a_file"], *either}


_A_SINGLE = re.compile(r"(?<![第\d.])1(?=\s*[句条个张段行])")  # the number in "加1句字幕" says nothing about the step


def _step_named(text, allowed, retriever):
    """``[step, runners-up]`` when the words fit one of the allowed operations clearly best, else ``[]``."""
    layer = {i: row["layer"] for i, row in _rows().items()}
    text = _A_SINGLE.sub(" ", text)
    ranked = retriever.search(text, k=len(layer), layers=("atomic", *SCENARIO_LAYERS))["candidates"]
    ranked = [c for c in ranked if c["source"] == "retrieval"]
    scenario = next((c["score"] for c in ranked if layer[c["id"]] != "atomic"), 0)
    found = [c for c in ranked if c["id"] in allowed][:3]
    if not found or found[0]["score"] < max(STEP_MIN_SCORE, STEP_OVER_SCENARIO * scenario):
        return []
    if len(found) > 1 and found[0]["score"] < STEP_OVER_STEP * found[1]["score"]:
        return []
    return [c["id"] for c in found]


def _plain_steps(r1, decision, retriever, work_exists):
    """The plain operations the words ask for ("给片子打上台标"), or ``[]`` when they may want a workflow.

    What the material looks like has no say: it makes a scenario likelier, never the words about one step.
    """
    asks = decision["kind"] == "ask" and set(decision.get("missing", ())) <= {"scenario", "materials"}
    if not (asks or decision["kind"] in ("route", "disambiguate")) or r1["explicit_ops"] or decision.get("rule"):
        return []
    if rules.CUTS.search(r1["normalized"]) or (work_exists and rules.PART_OF_WORK.search(r1["normalized"])):
        return []
    allowed = _steps_allowed(r1["delivery_mode"], work_exists)
    if rules.GOES_BACK.search(r1["normalized"]):
        allowed.discard("work-version")  # "第一段恢复到第2版的音量" is about one clip, not the whole Work
    whole, clauses = _step_named(r1["normalized"], allowed, retriever), r1["free_clauses"]
    parts = [_step_named(c, allowed, retriever) for c in clauses] if len(clauses) > 1 else []
    if not whole and not (parts and all(parts)):
        return []
    named = {}
    for ids in parts if parts and all(parts) else [whole, *parts]:  # "加个台标，再把字幕压进画面" is two
        if ids:
            named.setdefault(ids[0], ids[1:])
    for row in split.clause_scenarios(r1, retriever, SCENARIO_LAYERS) if parts else ():
        # "转成竖屏，再配上英文字幕": the clause beside the step is a job of its own and must not get lost
        here = retriever.search(row["clause"], k=len(_rows()), layers=("atomic", *SCENARIO_LAYERS))["candidates"]
        if next((c["id"] for c in here if c["id"] == row["target"] or c["id"] in named), None) == row["target"]:
            return []
    return [
        {
            "id": "",
            "kind": "atomic",
            "target": target,
            "candidates": others,
            "params": {},
            "stage": split.stage_of(target),
            "depends_on": [],
            "anchor": "materials",
            "complete": False,
            "missing": ["params"],
            "source": "retrieval:atomic",
        }
        for target, others in named.items()
    ]


def redeliver(spec, said, *, work_exists, materials=0):
    """``spec`` delivered as words said after it ask (``rules.delivery_said``); ``None`` changes nothing."""
    mode, writes = spec["delivery_mode"], ("PRODUCE", "REVISION")
    if said == "NO_RENDER":
        said = "PLAN" if mode in writes else None
    elif said == "PRODUCE":
        said = None if mode in writes else "REVISION" if work_exists else "PRODUCE"
    route = _production_route(said or mode, spec["scenario"], spec["requires_confirmation"], materials, work_exists)
    spec = dict(spec, production_route=route)
    if said in (None, mode):
        return spec
    return dict(
        spec,
        delivery_mode=said,
        degrade_policy=DEGRADE[said],
        assumptions=[a for a in spec["assumptions"] if a["field"] != "delivery_mode"],
        locked_fields=sorted({*spec["locked_fields"], "delivery_mode"}),
        provenance=dict(spec["provenance"], delivery_mode="session"),
    )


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
    words, changes = in_full.read(utterance) if work_exists else (utterance, [])
    res = route.route(
        words,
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
    if decision.get("rule"):
        resolved_by = provenance["scenario"] = "rules"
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
    if decision["kind"] == "route" and not (decision.get("was") or decision.get("rule")) and ranked:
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
    steps = [] if split_by or secondary else _plain_steps(r1, res["decision"], retriever, work_exists)
    if steps:
        # plain operations clearly named: plan those and leave their parameters to slot filling (R4)
        # instead of picking a workflow or asking what kind of video this is
        intents = split.order(steps)
        decision = {"kind": "atomic", "capability": steps[0]["target"], "was": decision["kind"]}
        assumptions = [a for a in assumptions if a["field"] != "scenario"]
        resolved_by, needs_model = "retrieval", True
        provenance["intents"] = "retrieval"
    unfinished = step_values.unfinished(r1, [f["name"] for f in [*brief["assets"], *brief.get("attachments", [])]])
    if unfinished:
        # frames or sound alone: what is not known are their times, not the kind of film
        intents = split.order([i for i in intents if i["kind"] == "atomic"])
        decision = {"kind": "atomic", "capability": intents[0]["target"], "was": decision["kind"]}
        assumptions = [a for a in assumptions if a["field"] != "scenario"]
        resolved_by, needs_model = "rules", True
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
    assumptions += [{"field": LEFT_OPEN, "value": c, "why": NOT_TOLD_WHAT_TO_DO} for c in r1["left_open"]]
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
    values = step_values.question(utterance, unfinished)
    if values:
        missing.append(step_values.REASON)
    elif unfinished and "materials" not in missing:
        missing.append("materials")  # a Work is no file to take a frame from
    ask = _ask(missing, decision, mode, values)
    if unfinished and ask and ask["reason"] == "materials":
        file = "请提供要处理的视频或音频文件，比如这个作品最近导出的成片。" if work_exists else ask["question"]
        ask["question"] = file + (values or "")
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
        **({"voices": r1["voices"]} if r1["voices"] else {}),
        **({"frozen_tracks": r1["frozen_tracks"]} if r1["frozen_tracks"] else {}),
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
            # a single step still has to be told its parameters
            "decision": "ask" if decision["kind"] == "atomic" else res["decision"]["kind"],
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
    back = rules.goes_back_to(r1["normalized"]) if work_exists else None
    if back is not None:
        row = restore_step(back, "rule:op.restore")
        return reshape(spec, intents=[row], scenario=None, resolved_by="rules", work_exists=True, materials=materials)
    return validate(same_again.spare(spec, changes))
