"""The downgrade ladder: what is delivered when a finished result cannot be (roadmap batch 7, M6.5).

    finished result -> unadopted candidate -> editable plan -> text plan -> analysis

The caller runs the plan for a finished result first when the model's tier allows that template (K10).
When a judgment had no usable answer, or a pick failed a gate, ``step_down`` delivers the best lower
rung it can really stand behind:

- **candidate**: rendered and checked by the same gates, but not adopted. A revision stops before the
  commit, a new Work goes into a folder of its own. A target nobody could confirm from the request is
  never rendered: a preview of a change in the wrong place helps no one;
- **editable plan**: the checked plan with its open judgments, their options and any proposal, which the
  reply puts to the user as a question; ``resume`` runs it once the open answers are filled in, or lets
  the model go on from the ones the user gave;
- **text plan** and **analysis**: what was understood, what is missing and the question to answer.

A broken tool or a failed commit is a fault, not a downgrade: it stays FAILED. Nothing here relaxes a
check, and every rung states its reason and how to get the finished result.
"""

import copy
import itertools
import json
import os
from pathlib import Path

from harness import runtime_bridge
from harness.intent import task_spec
from harness.models import tiers
from harness.models.judge import NoAnswer
from harness.plan import candidates
from harness.plan import compile as plan_compile

EDITABLE_SCHEMA = "editable-plan/1"
# Nodes that only turn a pick into a document; a refusal here is about the pick, not about the machine.
PICK_OPS = frozenset(
    {"edit-propose", "timeline-revise", "speech-cut", "speech-plan-compile", "highlight-cut", "document-assemble"}
)
OP_NAMES = {
    "locate": "确定要改哪里",
    "choose": "确定怎么改",
    "select": "挑选内容",
    "resolve-scenario": "判断要做哪一类",
}
TEMPLATE_NAMES = {
    "local-revision": "局部修改",
    "speech-cleanup": "口播精剪",
    "highlights": "高光集锦",
    "captions": "加字幕",
}
WHY = {
    "ANSWER_NOT_CONFIRMED_BY_REQUEST": "模型给了答案，但从原话核对不出来",
    "ANSWER_CONTRADICTS_REQUEST": "模型的答案与原话对不上，重试后仍然如此",
    "NO_OFFERED_CHOICE_FITS": "模型认为列出的选项都不合适",
    "JUDGMENT_NO_MAJORITY": "几次作答互不一致",
    "MODEL_UNAVAILABLE": "配置的模型都联系不上",
    "EGRESS_DENIED": "数据外发规则不允许把这一步需要的内容发给配置的模型",
    "CALL_BUDGET_SPENT": "这个任务的模型调用次数用完了",
    "PLAN_NOTHING_TO_RENDER": "原话没有要成片，所以没有改动作品，也没有渲染",
    "TEMPLATE_NOT_SAFE_FOR_TIER": "首选模型联系不上，作答的备用模型档位较低，不能直接交付这类成片",
}
RECOVER = {
    "MODEL_UNAVAILABLE": "模型恢复后重试，或在配置里加一个备用模型",
    "EGRESS_DENIED": "换一个允许接收这类内容的模型，或改用本地模型",
    "CALL_BUDGET_SPENT": "重新执行一次，或改用更强的模型",
    "PLAN_NOTHING_TO_RENDER": "要成片的话，说一声“出片”",
}


def reason(code, message, node=None):
    return {"code": code, "message": message, "node": node}


def no_answer(exc, request):
    why = WHY.get(exc.code) or (
        "模型重试后仍没有给出可用的答案" if exc.code.startswith("ANSWER_") else "模型给的答案没有通过检查"
    )
    return reason(exc.code, f"“{OP_NAMES[request['op']]}”这一步：{why}", request["node_id"])


def permitted(template, judge):
    """K10: whether every model behind the result so far may deliver a finished one for the template."""
    return _too_weak(template, judge) is None


def _too_weak(template, judge):
    seats = [judge.seat, *judge.answered_by]
    return next((s for s in seats if not tiers.allows_final(template, s.knobs, judge.config)), None)


def not_permitted(template, judge):
    name = TEMPLATE_NAMES.get(template, template)
    return reason(
        "TEMPLATE_NOT_SAFE_FOR_TIER",
        f"{_too_weak(template, judge).tier} 档模型不直接交付“{name}”的成片，要先由你或更强的模型确认",
    )


def cause(plan, run, judge):
    """Why a run did not finish, when that is something the ladder covers; ``None`` for a fault."""
    if run["status"] == "SUCCEEDED":
        return None
    nodes = {n["id"]: n for n in plan["nodes"]}
    node = nodes[run["failed_node"]]
    committed = any(nodes[r["id"]]["kind"] == "commit" and r["status"] == "SUCCEEDED" for r in run["nodes"])
    if committed and plan["base"] is not None:
        return None
    record = next(r for r in run["nodes"] if r["id"] == node["id"])
    error = str(record.get("error"))
    if node["kind"] == "judgment":
        step = next((s for s in reversed(judge.steps) if s["node"] == node["id"]), None)
        if step is None or step["reason"] is None:
            return reason("JUDGMENT_REFUSED", f"“{OP_NAMES[node['op']]}”这一步的答案没有通过检查", node["id"])
        return no_answer(NoAnswer(step["reason"]), {"op": node["op"], "node_id": node["id"]})
    if node["kind"] == "gate" and node["gate"] in ("A2", "A3", "A5"):
        return reason(
            "GATE_FAILED:" + node["gate"], "成片没有通过程序检查（" + error.split(": ", 1)[-1] + "）", node["id"]
        )
    if node["op"] in PICK_OPS:
        return reason("PICK_REFUSED", "选出来的改动无法编成成片（" + error.split(":")[0] + "）", node["id"])
    return None


# ---------------------------------------------------------------- the candidate


class CandidateAnswers:
    """Answers for a candidate: what the model already settled, else what the words or the stated rules
    give, else what the model proposes. Every answer keeps its origin so the user sees what is open."""

    def __init__(self, judge, distrust=()):
        self.judge, self.distrust = judge, set(distrust)
        self.name, self.choices = judge.name, []

    def _note(self, request, answer, by):
        verdict = candidates.assess(request, answer)[0]
        label = candidates.describe(request, answer)
        self.choices.append(
            {
                "node": request["node_id"],
                "op": request["op"],
                "by": by,
                "answer": answer,
                "confirmed": verdict == candidates.AGREES,
                "what": f"{OP_NAMES[request['op']]}：{label or json.dumps(answer, ensure_ascii=False)}",
            }
        )
        return answer

    def __call__(self, request):
        judge, node, op = self.judge, request["node_id"], request["op"]
        settled = judge.asked.get(node) == request
        if settled and node in judge.accepted and node not in self.distrust:
            return self._note(request, copy.deepcopy(judge.accepted[node]), "model")
        if not settled and op != "locate":
            try:
                return self._note(request, judge.ask(request, for_candidate=True), "model")
            except NoAnswer:
                pass
        answer = candidates.program_answer(request)
        if answer is not None:
            return self._note(request, answer, "program")
        proposal = judge.proposals.get(node)
        if op != "locate" and settled and proposal is not None and node not in self.distrust:
            if candidates.assess(request, proposal)[0] != candidates.CONTRADICTS:
                return self._note(request, copy.deepcopy(proposal), "model")
        raise NoAnswer("NOTHING_TO_SHOW", "没有可以做成候选的答案")


def _candidate(context, distrust):
    """``(plan, run, run_dir, answers)`` of a candidate that passed its gates, or the failed run."""
    folder = context["folder"] / "candidate"
    folder.mkdir()
    try:
        plan = plan_compile.compile_plan(
            context["spec"],
            trace_id=context["trace_id"],
            work=context["work"],
            materials=context["materials"],
            profile=context["profile"],
            store=None if context["work"] else folder / "work.sqlite",
            delivery="candidate",
        )
    except plan_compile.CompileError:
        return None, None, None, None
    if runtime_bridge.load().plan_check.check(plan):
        return None, None, None, None
    answers = CandidateAnswers(context["judge"], distrust)
    run = context["execute"](plan, folder / "run", context["tools"], judge=answers)
    return plan, run, folder / "run", answers


def _file(kind, path):
    return {"kind": kind, **runtime_bridge.load().executor.file_ref(path)}


def _candidate_files(run, folder):
    outputs = run["outputs"]
    if "preview" in outputs:
        return [
            {"kind": "preview-video", **outputs["preview"]["video"]},
            {"kind": "work-candidate", **outputs["revise"]["candidate_file"]},
        ]
    path = folder / "candidate" / "document.json"
    runtime_bridge.load().rt.write_json(path, outputs["readback"]["document"])
    return [{"kind": "candidate-video", **outputs["render_head"]["video"]}, _file("work-document", path)]


def as_finished(outputs):
    """A candidate run's outputs under the names a finished run uses, to measure both the same way."""
    if "preview" not in outputs or "readback" in outputs:
        return outputs
    shown = {"document": outputs.get("propose", {}).get("candidate")}
    return {**outputs, "readback": shown, "render_head": outputs["preview"]}


def adopt(delivery, store, directory, tools, *, message):
    """Commit a delivered candidate to the Work it was made for, once the user says so."""
    rt = runtime_bridge.load().rt
    candidate = next(a for a in delivery["artifacts"] if a["kind"] == "work-candidate")
    request = {
        "operation": "work-version",
        "action": "commit",
        "store": str(store),
        "author": "human",
        "message": message,
        "expected_version": delivery["work"]["base_version"],
        "candidate": {k: candidate[k] for k in ("path", "sha256")},
    }
    return rt.run(request, directory, tools)


# ---------------------------------------------------------------- the editable plan


def _to_confirm(asked, proposal):
    """The question that settles a place the model proposed and the words cannot confirm, or ``None``."""
    if asked["op"] != "locate" or candidates.assess(asked, proposal)[0] == candidates.CONTRADICTS:
        return None
    label = candidates.describe(asked, proposal)
    return label and f"要改的是{label}，对吗？"


def _editable(context):
    """``(files, choices)``: the plan for a finished result, with what is settled and what is still open."""
    judge, plan = context["judge"], context["plan"]
    rows, choices = [], []
    for node in plan["nodes"]:
        if node["kind"] != "judgment":
            continue
        asked = judge.asked.get(node["id"])
        row = {
            "node": node["id"],
            "op": node["op"],
            "question": node["params"].get("question"),
            "status": "open",
            "answer": None,
            "options": None if asked is None else asked["options"],
            "choices": [] if asked is None else candidates.offer(asked),
            "proposal": None,
        }
        if node["id"] in judge.accepted and node["id"] != (context["reason"]["node"] or ""):
            row.update(status="answered", answer=judge.accepted[node["id"]])
            row["confirmed"] = candidates.assess(asked, row["answer"])[0] == candidates.AGREES
        elif node["id"] in judge.proposals or node["id"] in judge.accepted:
            row["proposal"] = judge.proposals.get(node["id"]) or judge.accepted[node["id"]]
            what = _to_confirm(asked, row["proposal"])
            if what:
                about = {"node": node["id"], "op": node["op"], "by": "model", "answer": row["proposal"]}
                choices.append({**about, "confirmed": False, "what": what})
        rows.append(row)
    path = context["folder"] / "editable-plan.json"
    runtime_bridge.load().rt.write_json(
        path,
        {
            "schema": EDITABLE_SCHEMA,
            "trace_id": context["trace_id"],
            "request": context["spec"]["query"],
            "why": context["reason"],
            "template": context["template"],
            "plan": plan,
            "judgments": rows,
        },
    )
    return [_file("editable-plan", path)], choices


class EditablePlanError(ValueError):
    pass


def _fresh_store(plan):
    """Point a plan that makes a new Work at a file that does not exist yet: ``work.sqlite``, ``work-2.sqlite``, …"""
    nodes = [n for n in plan["nodes"] if (n.get("params") or {}).get("store")]
    made = next((n["params"]["store"] for n in nodes if n["params"].get("action") == "init"), None)
    if made is None:
        return
    old = Path(made)
    names = (old.with_name(f"{old.stem}-{n}{old.suffix}") for n in itertools.count(2))
    store = str(next(p for p in itertools.chain([old], names) if not os.path.lexists(p)))
    for node in nodes:
        if node["params"]["store"] == made:
            node["params"]["store"] = store


class _Answers:
    """What the user confirmed; a model, when there is one, answers what is still open after that."""

    name = "user:editable-plan"

    def __init__(self, known, model):
        self.known, self.model = known, model

    def __call__(self, request):
        if request["node_id"] in self.known:
            return copy.deepcopy(self.known[request["node_id"]])
        return self.model(request)

    def by(self, node):
        return self.name if node in self.known else self.model.name


def _asked_after(plan, replaced):
    """The judgments whose question is made from the answers of ``replaced``, directly or through other nodes."""
    reads = {n["id"]: {i["ref"].partition(".")[0] for i in n["inputs"].values()} for n in plan["nodes"]}
    reached, more = set(), set(replaced)
    while more - reached:
        reached |= more
        more = {n for n, sources in reads.items() if sources & reached}
    return {n["id"] for n in plan["nodes"] if n["kind"] == "judgment" and n["id"] in reached} - set(replaced)


def resume(path, answers, directory, tools, *, judge=None, execute=None):
    """Run an editable plan: ``answers`` fills open judgments (``{node: answer}``) and may replace settled
    ones. A settled answer that rests on a replaced one is open again, because its question is another one
    now, unless ``answers`` holds it too. With ``judge`` (a ``ModelJudge``) the user only has to settle what
    the plan stopped at: the model answers the rest under its own tier's rules, K10 included. The Work must
    still be the version the plan was made for. A plan that makes a new Work puts it beside the one its first
    run left behind, which stays as it is; the returned plan names the file."""
    bridge = runtime_bridge.load()
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != EDITABLE_SCHEMA:
        raise EditablePlanError("EDITABLE_PLAN_SCHEMA_UNSUPPORTED")
    plan = data["plan"]
    rows = {j["node"]: j for j in data["judgments"]}
    known = {n: j["answer"] for n, j in rows.items() if j["status"] == "answered"}
    unknown = sorted(set(answers) - set(rows))
    if unknown:
        raise EditablePlanError("EDITABLE_PLAN_NODE_UNKNOWN: " + ", ".join(unknown))
    asked_anew = _asked_after(plan, [n for n, answer in answers.items() if n in known and answer != known[n]])
    known = {n: answer for n, answer in known.items() if n not in asked_anew} | answers
    still_open = sorted(set(rows) - set(known))
    stopped_at = (data.get("why") or {}).get("node")
    if still_open and (judge is None or stopped_at in set(still_open) - asked_anew):
        again = sorted(asked_anew & set(still_open))
        why = f" (asked again, because an answer before it was replaced: {', '.join(again)})" if again else ""
        raise EditablePlanError("EDITABLE_PLAN_STILL_OPEN: " + ", ".join(still_open) + why)
    if still_open:
        if not data.get("template"):
            raise EditablePlanError("EDITABLE_PLAN_TEMPLATE_UNKNOWN: answer every open judgment yourself")
        judge.template = data["template"]
    if plan["base"] is not None:
        store = next(n["params"]["store"] for n in plan["nodes"] if n["op"] == "work-version")
        read = {"operation": "work-version", "action": "read", "store": store}
        head = bridge.rt.run(read, Path(directory) / "head", tools)
        if head["status"] != "SUCCEEDED" or head["result"]["version"] != plan["base"]["version"]:
            raise EditablePlanError("EDITABLE_PLAN_STALE: the Work has changed since this plan was made")

    else:
        _fresh_store(plan)

    answered = _Answers(known, judge)
    return plan, (execute or bridge.scheduler.execute)(plan, Path(directory) / "run", tools, judge=answered)


# ---------------------------------------------------------------- text plan and analysis


def _title(target):
    from harness.intent import cards

    entry = next((e for e in cards.load_index()["entries"] if e["id"] == target), None)
    return f"{entry['title']}（{target}）" if entry else str(target)


def _understood(spec):
    lines = ["# 理解", "", f"- 原话：{spec['query']}", f"- 交付形式：{spec['delivery_mode']}"]
    kept = [*spec["frozen"], *(f"音轨 {t}" for t in spec.get("frozen_tracks", []))]
    lines += [f"- 不动的部分：{'、'.join(kept)}"] if kept else []
    for a in spec["assumptions"]:
        settled = (
            f"没有处理：{a['value']}"
            if a["field"] == task_spec.LEFT_OPEN
            else f"按默认处理：{a['field']} = {a['value']}"
        )
        lines.append(f"- {settled}（{a['why']}）")
    return lines


def _text_plan(context):
    spec = context["spec"]
    lines = _understood(spec) + ["", "# 要做的事", ""]
    lines += [f"{n}. {_title(i['target'])}" for n, i in enumerate(spec["intents"], start=1) if i["target"]]
    lines += ["", "# 还缺什么", "", f"- {context['reason']['message']}"]
    lines += [f"- 素材或信息：{m}" for m in spec["missing"]]
    lines += [f"- 能力：{g.get('id', g)}" for g in spec["capability_gaps"]]
    path = context["folder"] / "text-plan.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return [_file("text-plan", path)]


def _analysis(context):
    spec, brief = context["spec"], context.get("brief")
    lines = _understood(spec) + ["", "# 可能是哪一类", ""]
    found = [c["id"] for c in spec["routing"]["candidates"] if c["source"] == "retrieval"][:4]
    lines += [f"- {_title(c)}" for c in found]
    if (spec.get("ask") or {}).get("question"):
        lines += ["", "# 需要你回答", "", spec["ask"]["question"]]
    lines += ["", "# 素材", ""]
    for m in context["materials"]:
        streams = (m.get("probe") or {}).get("streams", [])
        kinds = "、".join(sorted({s.get("codec_type", "?") for s in streams}))
        seconds = (m.get("probe") or {}).get("duration")
        lines.append(f"- {m['name']}" + (f"：{float(seconds):.2f} 秒，{kinds}" if seconds else ""))
    if not context["materials"]:
        lines.append("- 没有收到素材")
    if brief is not None:
        path = context["folder"] / "material-brief.json"
        runtime_bridge.load().rt.write_json(path, brief)
    path = context["folder"] / "analysis.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return [_file("analysis", path)]


# ---------------------------------------------------------------- the ladder


def _work_check(context):
    """Read the user's Work again: whatever was delivered instead, it must be as it was."""
    work = context["work"]
    if work is None:
        return None
    rt = runtime_bridge.load().rt
    read = {"operation": "work-version", "action": "read", "store": work["store"]}
    token = rt.RUN_TRACE.set({"trace_id": context["trace_id"], "node_id": "deliver"})
    try:
        receipt = rt.run(read, context["folder"] / "work-after", context["tools"])
    finally:
        rt.RUN_TRACE.reset(token)
    found = receipt["result"] if receipt["status"] == "SUCCEEDED" else {}
    base = work["state"]
    return {
        "base_version": base["version"],
        "found_version": found.get("version"),
        "unchanged": all(found.get(k) == base[k] for k in ("version", "document_sha256")),
    }


def _recover(why, rung, plan=None, choices=()):
    if why["code"] in RECOVER:
        return RECOVER[why["code"]]
    if rung == "editable-plan" and any(n["id"] == why["node"] and n["op"] == "locate" for n in plan["nodes"]):
        where = "说出是第几段、哪句字幕或哪条音轨"
        return f"确认后继续执行；不对就{where}" if choices else f"{where}，再继续执行"
    if rung == "candidate":
        return "确认采用这个候选，或换用更强的模型重做"
    if rung == "editable-plan":
        return "回答计划里空着的问题后继续执行，或换用更强的模型"
    return "补充说明要做什么，或换用更强的模型"


def step_down(context):
    """Deliver the best lower rung.

    ``context``: ``spec``, ``judge``, ``reason``, ``folder``, ``trace_id``, ``tools``, ``work``,
    ``materials``, ``brief``, ``profile``, ``execute`` and, when a plan for a finished result exists,
    ``plan`` (already checked) and ``template``; ``distrust`` names judgments whose accepted answer led to
    a failed gate. Returns ``{delivery, plan, run, run_dir, others}``; ``plan`` and ``run`` belong to the
    delivered rung, ``others`` are ``(plan, run, run_dir)`` rows of candidates that did not pass.
    """
    why, plan = context["reason"], context.get("plan")
    rung, files, run, run_dir, choices, others = None, None, None, None, [], []
    if plan is not None:
        shown, tried, tried_dir, answers = _candidate(context, context.get("distrust", ()))
        if tried is not None and tried["status"] == "SUCCEEDED":
            rung, plan, run, run_dir = "candidate", shown, tried, tried_dir
            files, choices = _candidate_files(tried, context["folder"]), answers.choices
        else:
            if tried is not None:
                others.append((shown, tried, tried_dir))
            rung, (files, choices) = "editable-plan", _editable(context)
    elif context["spec"].get("scenario") or any(i["target"] for i in context["spec"]["intents"]):
        rung, files = "text-plan", _text_plan(context)
    else:
        rung, files = "analysis", _analysis(context)
    delivery = {
        "requested": "final",
        "rung": rung,
        "reason": why,
        "recover": _recover(why, rung, plan, choices),
        "artifacts": files,
        "choices": choices,
        "work": _work_check(context),
    }
    return {"delivery": delivery, "plan": plan, "run": run, "run_dir": run_dir, "others": others}
