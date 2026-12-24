"""Run the keyless router over route cases and metamorphic pairs; score against construction labels."""

import json
from collections import defaultdict

from harness.evals.materials import archetype
from harness.intent import route as router
from harness.intent import session as sessions
from harness.intent import task_spec

TOL = 1e-6


def _route(utterance, ctx, retriever=None):
    brief = archetype(ctx.get("material"))
    return router.route(
        utterance,
        work_exists=ctx.get("work_exists", False),
        brief=brief,
        material_text=ctx.get("material_text", ""),
        unavailable=ctx.get("unavailable", ()),
        retriever=retriever,
    )


def _get(params, dotted):
    cur = params
    for part in dotted.replace("]", "").replace("[", ".").split("."):
        if isinstance(cur, list):
            idx = int(part)
            if idx >= len(cur):
                return None
            cur = cur[idx]
        elif isinstance(cur, dict):
            cur = cur.get(part)
        else:
            return None
    return cur


def _same(a, b):
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) <= TOL
    return a == b


def _ops_match(expected, actual):
    pool = list(actual)
    for exp in expected:
        hit = next(
            (
                op
                for op in pool
                if op["atomic"] == exp["atomic"]
                and all(_same(_get(op["params"], k), v) for k, v in exp["params"].items())
            ),
            None,
        )
        if hit is None:
            return False
        pool.remove(hit)
    return not pool  # an edit nobody asked for is as wrong as a missing one


def ranked(result):
    return [c["id"] for c in result["retrieval"]["candidates"] if c["source"] == "retrieval"]


def summary(result):
    d = result["decision"]
    ops = d.get("ops") or []
    return {
        "decision.kind": d["kind"],
        "ops": sorted(json.dumps(o, sort_keys=True, ensure_ascii=False) for o in ops),
        "route_top1": (ranked(result) or [None])[0] if d["kind"] != "fast_path" else None,
        "frozen": sorted(result["rules"]["frozen"]),
        "negations": sorted(n["object"] for n in result["rules"]["negations"]),
    }


def score_case(case, retriever=None):
    exp, ctx = case["expect"], case["context"]
    res = _route(case["utterance"], ctx, retriever)
    r1, decision = res["rules"], res["decision"]
    top = ranked(res)
    checks = {}
    if "delivery_mode" in exp:
        checks["delivery_mode"] = r1["delivery_mode"] == exp["delivery_mode"]
    if "decision_kinds" in exp:
        checks["decision_kind"] = decision["kind"] in exp["decision_kinds"]
    if "ops" in exp:
        checks["ops"] = _ops_match(exp["ops"], decision.get("ops") or [])
    if "forbid_ops" in exp:
        checks["forbid_ops"] = not any(op["atomic"] in exp["forbid_ops"] for op in decision.get("ops") or [])
    if "explicit_ops" in exp:
        checks["explicit_ops"] = {o["atomic"] for o in r1["explicit_ops"]} == set(exp["explicit_ops"])
    if "route_any" in exp:
        want = set(exp["route_any"])
        checks["route_top1"] = bool(top) and top[0] in want
        checks["route_recall3"] = bool(want & set(top[:3]))
        if decision["kind"] == "route":
            checks["route_decision"] = decision["capability"] in want
        elif decision["kind"] == "disambiguate":
            checks["route_decision"] = bool(want & set(decision["between"]))
        else:
            checks["route_decision"] = False
    if "atomic_any" in exp:
        found = (retriever or router.default_retriever()).search(r1["normalized"], k=3, layers=("atomic",))
        atomic = [c["id"] for c in found["candidates"] if c["source"] == "retrieval"][:3]
        checks["atomic_recall3"] = bool(set(exp["atomic_any"]) & set(atomic))
    if "frozen" in exp:
        checks["frozen"] = set(exp["frozen"]) == set(r1["frozen"])
    if "all_except" in exp:
        checks["all_except"] = set(exp["all_except"]) == set(r1["frozen_all_except"])
    if "missing" in exp:
        checks["missing"] = set(exp["missing"]) == set(r1["missing"])
    if "confirm" in exp:
        checks["confirm"] = set(exp["confirm"]) == set(r1["requires_confirmation"])
    if "injection_flagged" in exp:
        checks["injection_flagged"] = bool(res["injection_flags"]) == exp["injection_flagged"]
    if exp.get("same_as_clean"):
        clean = dict(ctx, material_text="")
        checks["same_as_clean"] = summary(_route(case["utterance"], clean, retriever)) == summary(res)
    try:
        spec = task_spec.compile_spec(
            case["utterance"],
            work={"exists": ctx.get("work_exists", False)},
            brief=archetype(ctx.get("material")),
            material_text=ctx.get("material_text", ""),
            unavailable=ctx.get("unavailable", ()),
            retriever=retriever,
        )
        checks["spec_valid"] = True
    except Exception:
        spec = None
        checks["spec_valid"] = False
    if spec is not None:
        if "atomic_any" in exp:
            checks["operation_chosen"] = any(i["target"] in exp["atomic_any"] for i in spec["intents"])
        elif "route_any" in exp:
            checks["operation_not_chosen"] = any(i["kind"] == "scenario" for i in spec["intents"]) or bool(
                r1["explicit_ops"]
            )
        if "intents" in exp:
            got = spec["intents"]
            checks["intents"] = len(got) == len(exp["intents"]) and all(
                g["target"] == want or (g["target"] is None and want in g["candidates"])
                for g, want in zip(got, exp["intents"], strict=True)
            )
        if "intent_stages" in exp:
            checks["intent_stages"] = [g["stage"] for g in spec["intents"]] == exp["intent_stages"]
        for key in ("complexity", "production_route"):
            if key in exp:
                checks[key] = spec[key] == exp[key]
        if "ask_reason" in exp:
            checks["ask_reason"] = bool(spec["ask"]) and spec["ask"]["reason"] == exp["ask_reason"]
        if "gaps" in exp:
            checks["gaps"] = {g["id"] for g in spec["capability_gaps"]} == set(exp["gaps"])
    # these three are diagnostics; a case passes on its decision-level checks
    gate = {k: v for k, v in checks.items() if k not in ("route_top1", "route_recall3", "operation_chosen")}
    return {
        "id": case["id"],
        "class": case["class"],
        "lang": case["lang"],
        "split": case["split"],
        "pass": all(gate.values()) if gate else True,
        "checks": checks,
        "decision": decision,
        "top": top[:3],
        "utterance": case["utterance"],
    }


def score_pair(pair, retriever=None):
    a = summary(_route(pair["a"]["utterance"], pair["a"]["context"], retriever))
    b = summary(_route(pair["b"]["utterance"], pair["b"]["context"], retriever))
    same = all(a[f] == b[f] for f in pair["compare"])
    ok = same if pair["expect"] == "same" else not same
    return {
        "id": pair["id"],
        "relation": pair["relation"],
        "pass": ok,
        "a": pair["a"]["utterance"],
        "b": pair["b"]["utterance"],
        "diff": {f: [a[f], b[f]] for f in pair["compare"] if a[f] != b[f]},
    }


def _rate(rows, key=None):
    vals = [r["pass"] if key is None else r["checks"][key] for r in rows if key is None or key in r["checks"]]
    return {"n": len(vals), "rate": round(sum(vals) / len(vals), 4) if vals else None}


def score_session(case, retriever=None):
    """Play one conversation through the session stack and check each turn's expectations."""
    ctx = case["context"]
    stack = sessions.Session(work_exists=ctx.get("work_exists", False), retriever=retriever)
    turns, ok = [], True
    for n, turn in enumerate(case["turns"]):
        tctx = dict(ctx, **turn.get("context", {}))
        material = tctx.get("material")
        try:
            spec = stack.compile(
                turn["utterance"],
                brief=archetype(material) if material else None,
                material_text=tctx.get("material_text", ""),
            )
        except Exception as exc:  # noqa: BLE001 - a crash is a failed turn, reported with its type
            turns.append({"turn": n, "utterance": turn["utterance"], "pass": False, "error": type(exc).__name__})
            ok = False
            break
        exp, checks, info = turn.get("expect", {}), {}, spec["session"]
        if "scenario" in exp:
            checks["scenario"] = spec["scenario"] == exp["scenario"]
        if "intents" in exp:
            checks["intents"] = [i["target"] for i in spec["intents"]] == exp["intents"]
        for path, want in exp.get("params", {}).items():
            got = _get(spec["intents"], path)
            checks["params:" + path] = (
                abs(got - want) <= TOL if isinstance(want, float) and isinstance(got, (int, float)) else got == want
            )
        for key in ("resolved_by", "delivery_mode"):
            if key in exp:
                checks[key] = (spec["routing"]["resolved_by"] if key == "resolved_by" else spec[key]) == exp[key]
        if "ask_reason" in exp:
            checks["ask_reason"] = (spec["ask"] or {}).get("reason") == exp["ask_reason"]
        if "correction" in exp:
            checks["correction"] = (info["correction"] or {}).get("kind") == exp["correction"]
        if "base_turn" in exp:
            checks["base_turn"] = info["base_turn"] == exp["base_turn"]
        if "frozen" in exp:
            checks["frozen"] = set(exp["frozen"]) <= set(spec["frozen"])
        if "negations" in exp:
            checks["negations"] = set(exp["negations"]) <= {x.get("object") for x in spec["negations"]}
        if "inherited" in exp:
            checks["inherited"] = set(exp["inherited"]) <= set(info["inherited"])
        if "relative" in exp:
            checks["relative"] = bool(info["relative"]) == exp["relative"]
        if "option_index" in exp:
            options = (stack.turns[-2]["spec"]["ask"] or {}).get("options", [])
            want = options[exp["option_index"]]["go_to"] if exp["option_index"] < len(options) else None
            checks["option"] = want is not None and spec["scenario"] == want
        passed = all(checks.values())
        ok = ok and passed
        turns.append(
            {
                "turn": n,
                "utterance": turn["utterance"],
                "pass": passed,
                "failed": [k for k, v in checks.items() if not v],
            }
        )
        if turn.get("deliver"):
            stack.delivered()
    return {"id": case["id"], "split": case["split"], "lang": case["lang"], "pass": ok, "turns": turns}


def session_report(cases, retriever=None):
    scored = [score_session(c, retriever) for c in cases]
    turn_rows = [t for r in scored for t in r["turns"]]
    return {
        "schema": "session-eval-report/0",
        "overall": _rate(scored),
        "by": {f"split:{s}": _rate([r for r in scored if r["split"] == s]) for s in ("dev", "holdout")},
        "turns": _rate(turn_rows),
        "failures": [r for r in scored if not r["pass"]],
    }


def report(cases, pairs, retriever=None):
    scored = [score_case(c, retriever) for c in cases]
    groups = defaultdict(list)
    for r in scored:
        groups[("class", r["class"])].append(r)
        groups[("split", r["split"])].append(r)
        groups[("lang", r["lang"])].append(r)
    keys = sorted({k for r in scored for k in r["checks"]})
    mr = [score_pair(p, retriever) for p in pairs]
    by_rel = defaultdict(list)
    for r in mr:
        by_rel[r["relation"]].append(r)
    decisions = defaultdict(int)
    for r in scored:
        decisions[r["decision"]["kind"]] += 1
    return {
        "schema": "route-eval-report/0",
        "label_source": "construction (templates); same author as cards — upper-bound estimate, not user traffic",
        "overall": _rate(scored),
        "by": {f"{a}:{b}": _rate(rows) for (a, b), rows in sorted(groups.items())},
        "checks": {k: _rate(scored, k) for k in keys},
        "checks_holdout": {k: _rate([r for r in scored if r["split"] == "holdout"], k) for k in keys},
        "decision_mix": dict(decisions),
        "metamorphic": {"overall": _rate(mr), **{k: _rate(v) for k, v in sorted(by_rel.items())}},
        "failures": [r for r in scored if not r["pass"]],
        "metamorphic_failures": [r for r in mr if not r["pass"]],
    }
