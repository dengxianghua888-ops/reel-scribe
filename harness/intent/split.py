"""Mixed-request split: sub-intents with stages and single-writer dependencies.

Freeze and negation clauses become global constraints, not intents. Explicit operations become
atomic intents; the routed scenario becomes the main scenario intent; a free clause that points
strongly at a different scenario (``旅行素材剪个 vlog，再加英文字幕``) becomes a second one.
Write intents run in stage order structure → packaging → mix → export, one writer at a time;
read intents have no dependencies; verify intents come last.
"""

STAGES = ("read", "structure", "packaging", "mix", "export", "verify")
WRITE_STAGES = ("structure", "packaging", "mix", "export")
STAGE_OF = {
    "read": {
        "media-inspect",
        "frame-extract",
        "audio-extract",
        "media-signal-scan",
        "color-profile-scan",
        "sync-offset-measure",
        "transcript-import",
        "speech-transcribe-local",
        "transcript-reference-compare",
        "revision-impact-inspect",
    },
    "packaging": {
        "caption-burn",
        "caption-map",
        "color-lut-apply",
        "color-grade-compile",
        "color-grade-adjust",
        "color-input-transform",
        "color-log-transform",
        "color-reference-fit",
        "film-texture-apply",
        "video-reframe",
        "visual-layer-render",
        "style-recipe-compile",
        "screen-focus",
        "raven-localization",
    },
    "mix": {"audio-mix", "audio-envelope"},
    "export": {"work-render", "work-batch-render", "work-variant-create", "raven-multiplatform-batch"},
    "verify": {
        "media-qc",
        "caption-coverage-check",
        "color-consistency-check",
        "cue-alignment-check",
        "tutorial-artifact-check",
    },
}
import re

SECONDARY_MIN_LEX = 0.6  # lexical evidence a free clause needs to open a second scenario
SECONDARY_MARGIN = 1.2
# "A，然后 B" announces a second job, so each clause needs less evidence to name its own scenario
SEQUENCED_MIN_LEX = 0.5
SEQUENCED_MARGIN = 1.15
SEQUENCED_UNIQUE_MIN_LEX = 0.4  # a sequenced clause whose words point at one scenario only
SEQUENCE_JOIN = re.compile(r"[好完](?:以后|之后)|然后")
SEQUENCE_CUE = re.compile(
    r"^(?:然后|再|另外|顺便|同时|并且|接着|之后|最后|还要|也要|then\b|also\b|and then\b|and also\b|plus\b)", re.I
)


def stage_of(target, rule=None):
    if rule in ("op.gain", "op.level"):
        return "mix"
    for stage, ids in STAGE_OF.items():
        if target in ids:
            return stage
    return "structure"


def _lex(candidate):
    return candidate["bm25"] / (candidate["bm25"] + 4.0) if candidate["bm25"] > 0 else 0.0


def clause_scenarios(r1, retriever, layers):
    """Scenarios that single free clauses name with strong, unambiguous lexical evidence."""
    out = []
    clauses = r1["free_clauses"]
    sequenced = len(clauses) >= 2 and (
        any(SEQUENCE_CUE.match(c.strip()) for c in clauses[1:]) or bool(SEQUENCE_JOIN.search(r1["normalized"]))
    )
    min_lex, margin = (SEQUENCED_MIN_LEX, SEQUENCED_MARGIN) if sequenced else (SECONDARY_MIN_LEX, SECONDARY_MARGIN)
    for clause in clauses:
        found = [c for c in retriever.search(clause, k=3, layers=layers)["candidates"] if c["source"] == "retrieval"]
        if not found:
            continue
        top, second = found[0], (found[1] if len(found) > 1 else None)
        floor = SEQUENCED_UNIQUE_MIN_LEX if sequenced and second is None else min_lex
        if _lex(top) >= floor and (second is None or top["score"] >= margin * second["score"]):
            out.append({"target": top["id"], "clause": clause})
    return out


def plan_scenarios(r1, decision, retriever, layers):
    """Primary scenario and secondary ones for a request that may name several jobs.

    When two or more clauses each name a different scenario, the request asks for several jobs,
    not for a choice between them: the structure-stage job leads, the others follow by stage.
    """
    if decision.get("rule"):
        return decision, [], None  # the words said it; a clause of theirs is no second job
    hits = clause_scenarios(r1, retriever, layers)
    distinct = []
    for row in hits:
        if row["target"] not in [d["target"] for d in distinct]:
            distinct.append(row)
    if decision["kind"] in ("route", "disambiguate") and len(distinct) >= 2:
        ordered = sorted(distinct, key=lambda r: STAGES.index(stage_of(r["target"])))
        return {"kind": "route", "capability": ordered[0]["target"], "was": decision["kind"]}, ordered[1:], "split"
    if decision["kind"] == "route":
        return decision, [d for d in distinct if d["target"] != decision["capability"]], None
    return decision, [], None


def build_intents(r1, decision, secondary=()):
    intents = []
    if decision["kind"] == "route":
        intents.append({"kind": "scenario", "target": decision["capability"], "candidates": [], "source": "retrieval"})
    elif decision["kind"] == "disambiguate":
        intents.append({"kind": "scenario", "target": None, "candidates": decision["between"], "source": "retrieval"})
    elif decision["kind"] == "ask" and decision.get("likely"):
        intents.append({"kind": "scenario", "target": None, "candidates": decision["likely"], "source": "retrieval"})
    for row in secondary:
        intents.append(
            {"kind": "scenario", "target": row["target"], "candidates": [], "source": "clause:" + row["clause"]}
        )
    for op in r1["explicit_ops"]:
        intents.append(
            {
                "kind": "atomic",
                "target": op["atomic"],
                "candidates": [],
                "params": op["params"],
                "rule": op["rule"],
                "complete": op["complete"],
                "missing": op["missing"],
                "source": "rule:" + op["rule"],
            }
        )
    rows = []
    for item in intents:
        target = item["target"] or (item["candidates"][0] if item["candidates"] else None)
        params = item.get("params", {})
        rows.append(
            {
                "id": "",
                "kind": item["kind"],
                "target": item["target"],
                "candidates": item["candidates"],
                "params": params,
                "stage": stage_of(target, item.get("rule")),
                "depends_on": [],
                "anchor": "base_version"
                if "segment" in params
                else ("materials" if item["kind"] == "atomic" else "none"),
                "complete": item.get("complete", item["target"] is not None),
                "missing": item.get("missing", []),
                "source": item["source"],
            }
        )
    return order(rows)


def order(rows):
    """Sort intent rows by stage, renumber them and chain write stages through a single writer."""
    rows = sorted(rows, key=lambda r: STAGES.index(r["stage"]))
    for n, row in enumerate(rows):
        row["id"] = f"i{n + 1}"
        row["depends_on"] = []
    previous_writers = []
    for row in rows:
        if row["stage"] in WRITE_STAGES:
            row["depends_on"] = [w["id"] for w in previous_writers[-1:]]
            previous_writers.append(row)
        elif row["stage"] == "verify":
            row["depends_on"] = [w["id"] for w in previous_writers[-1:]]
    return rows
