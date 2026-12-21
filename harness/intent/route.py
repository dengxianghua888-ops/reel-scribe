"""Keyless routing pipeline R0-R3 + R5: rules, material priors, retrieval, decision.

R4 (model disambiguation) is left to the caller: when the decision is ``disambiguate`` the
candidates and the card questions are what a model, or the user, chooses from.
"""

from harness.intent import cards, guard, material_brief, retrieve, rules

MARGIN = 1.3  # top-1 must beat top-2 by this ratio; chosen on dev split (see docs/architecture-v3/09)
SCENARIO_LAYERS = ("complex",)

_RETRIEVER = None


def default_retriever():
    global _RETRIEVER
    if _RETRIEVER is None:
        _RETRIEVER = retrieve.Retriever(cards.load_index())
    return _RETRIEVER


def route(
    utterance, *, work_exists=False, brief=None, attachments=(), material_text="", unavailable=(), retriever=None, k=5
):
    retriever = retriever or default_retriever()
    brief = brief or material_brief.build([])
    materials = len(brief["assets"]) + len(brief.get("attachments", []))
    r1 = rules.apply(utterance, work_exists=work_exists, materials=materials, attachments=attachments)
    if work_exists and not materials:
        prior = {"scores": {}, "fired": [], "version": None}  # the work itself is the material
    else:
        prior = material_brief.priors(brief)
    found = retriever.search(
        r1["normalized"], k=k, priors=prior["scores"], unavailable=set(unavailable), layers=SCENARIO_LAYERS
    )
    ranked = [c for c in found["candidates"] if c["source"] == "retrieval"]
    if r1["ask"]:
        decision = {"kind": "ask", "missing": r1["missing"]}
    elif r1["fast_path"]:
        decision = {"kind": "fast_path", "ops": r1["fast_path"]}
    elif not ranked:
        decision = {"kind": "ask", "missing": ["scenario"]}
    elif len(ranked) == 1 or ranked[0]["score"] >= MARGIN * ranked[1]["score"]:
        decision = {"kind": "route", "capability": ranked[0]["id"]}
    else:
        decision = {"kind": "disambiguate", "between": [c["id"] for c in found["candidates"][:4]]}
    if decision["kind"] == "ask" and ranked:
        decision["likely"] = [c["id"] for c in ranked[:3]]
    if decision["kind"] in ("route", "fast_path") and r1["requires_confirmation"]:
        decision["confirm"] = r1["requires_confirmation"]
    return {
        "schema": "route-result/0",
        "rules": r1,
        "priors": prior,
        "retrieval": found,
        "injection_flags": guard.scan(material_text),
        "decision": decision,
    }
