"""The downgrade ladder: what is delivered when a finished result cannot be (roadmap batch 7, M6.5).

The model is simulated and told how to fail. Media cases run whole attempts on the synthetic fixture.
"""

import copy
import importlib.util
import json
import os
import shutil

import pytest

from harness import runtime_bridge
from harness.evals import tier_batch, vertical, vertical_fixtures
from harness.intent import task_spec
from harness.models import judge
from harness.plan import compile as plan_compile
from harness.plan import deliver

bridge = runtime_bridge.load()
acceptance = bridge.acceptance
FFMPEG = os.environ.get("EDITING_FFMPEG") or shutil.which("ffmpeg")
needs_media = pytest.mark.skipif(
    not FFMPEG or any(importlib.util.find_spec(m) is None for m in ("numpy", "PIL")),
    reason="needs FFmpeg, numpy and Pillow",
)
TASKS = {t["id"]: t for t in tier_batch.load_tasks()}


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    return vertical_fixtures.build(tmp_path_factory.mktemp("fixture") / "f")


def attempt(fixture, folder, task, script=(), **options):
    made = []

    def judge_for(row):
        made.append(tier_batch.make_judge(row, "perfect", "t", script=script, **options))
        return made[0]

    row = vertical.run_attempt(task, fixture, folder, runtime_bridge.tools(), trace_id="t-deliver", judge=judge_for)
    return row, json.loads((folder / "acceptance-report.json").read_text(encoding="utf-8")), made[0]


def head_version(store, folder):
    request = {"operation": "work-version", "action": "read", "store": str(store)}
    return bridge.rt.run(request, folder, runtime_bridge.tools())["result"]


# ---------------------------------------------------------------- whole attempts


@needs_media
def test_with_the_model_down_a_readable_request_still_ends_in_a_candidate_that_can_be_adopted(fixture, tmp_path):
    row, report, _ = attempt(fixture, tmp_path / "a", TASKS["L09"], script=["outage"] * 40)
    assert (row["status"], row["rung"]) == ("DOWNGRADED", "candidate"), row
    assert row["downgrade_reason"]["code"] == "MODEL_UNAVAILABLE" and row["report_problems"] == []
    assert row["a6"] == "passed" and row["linkage"]["status"] == "passed"
    assert all(e["status"] == "passed" for e in row["expectations"]) and row["expectations"]
    assert {c["by"] for c in report["delivery"]["choices"]} == {"program"}
    assert [g["status"] for g in (report["gates"][n] for n in ("A0", "A1", "A2", "A3", "A4", "A5"))] == ["passed"] * 6
    assert report["delivery"]["work"]["unchanged"] and not any(i["completed"] for i in report["intents"])
    reply = (tmp_path / "a" / "reply.txt").read_text(encoding="utf-8")
    assert "配置的模型都联系不上" in reply and "原作品读回一致，没有改动" in reply and "已完成" not in reply
    # the user says yes: exactly this candidate becomes the next version
    store = tmp_path / "a" / "work" / "work.sqlite"
    done = deliver.adopt(report["delivery"], store, tmp_path / "adopt", runtime_bridge.tools(), message="ok")
    assert done["status"] == "SUCCEEDED", done.get("error")
    after = head_version(store, tmp_path / "after")
    assert after["version"] != report["delivery"]["work"]["base_version"]
    assert after["document"]["captions"]["cap-b"]["text"] == "欢迎回来"


@needs_media
def test_a_target_the_words_do_not_name_ends_in_an_editable_plan_that_can_be_finished(fixture, tmp_path):
    row, report, _ = attempt(fixture, tmp_path / "a", TASKS["U03"])
    assert (row["status"], row["rung"]) == ("DOWNGRADED", "editable-plan"), row
    assert row["downgrade_reason"]["code"] == "ANSWER_NOT_CONFIRMED_BY_REQUEST"
    assert row["report_problems"] == [] and row["a6"] == "passed" and row["linkage"]["status"] == "passed"
    path = tmp_path / "a" / "editable-plan.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    rows = {j["node"]: j for j in data["judgments"]}
    assert rows["locate"]["status"] == "open" and rows["locate"]["proposal"] == {"caption_ids": ["cap-b"]}
    assert any("第二句" in c["label"] for c in rows["locate"]["choices"])
    tools = runtime_bridge.tools()
    with pytest.raises(deliver.EditablePlanError, match="STILL_OPEN: choose"):
        deliver.resume(path, {"locate": {"caption_ids": ["cap-b"]}}, tmp_path / "x", tools)
    with pytest.raises(deliver.EditablePlanError, match="NODE_UNKNOWN"):
        deliver.resume(path, {"other": 1}, tmp_path / "y", tools)
    answers = {
        "locate": {"caption_ids": ["cap-b"]},
        "choose": {"edits": [{"caption_id": "cap-b", "set": {"text": "欢迎回来"}}]},
    }
    plan, run = deliver.resume(path, answers, tmp_path / "resumed", tools)
    assert run["status"] == "SUCCEEDED", run["failed_node"]
    assert run["outputs"]["readback"]["document"]["captions"]["cap-b"]["text"] == "欢迎回来"
    with pytest.raises(deliver.EditablePlanError, match="STALE"):
        deliver.resume(path, answers, tmp_path / "again", tools)


@needs_media
@pytest.mark.parametrize("task_id", ["U03", "U04"])
def test_a_middle_model_asks_where_and_finishes_after_one_confirmation(fixture, tmp_path, task_id):
    task = TASKS[task_id]
    row, report, model = attempt(fixture, tmp_path / "a", task, model=tier_batch.MIDDLE)
    assert (row["status"], row["rung"]) == ("DOWNGRADED", "editable-plan"), row
    assert row["report_problems"] == [] and row["a6"] == "passed" and report["delivery"]["work"]["unchanged"]
    reply = (tmp_path / "a" / "reply.txt").read_text(encoding="utf-8")
    place = {"U03": "第 2 段的字幕“第二句”", "U04": "第 2 段视频（b）"}[task_id]
    assert f"待你确认：要改的是{place}，对吗？" in reply and "确认后继续执行" in reply
    path, tools = tmp_path / "a" / "editable-plan.json", runtime_bridge.tools()
    with pytest.raises(deliver.EditablePlanError, match="STILL_OPEN"):  # the model may not settle it alone
        deliver.resume(path, {}, tmp_path / "x", tools, judge=model)
    where = report["delivery"]["choices"][0]
    again = tier_batch.make_judge(task, "perfect", "t", model=tier_batch.MIDDLE)
    _, run = deliver.resume(path, {where["node"]: where["answer"]}, tmp_path / "resumed", tools, judge=again)
    assert run["status"] == "SUCCEEDED", run["failed_node"]
    by = {j["node"]: j["by"] for j in run["judgments"]}
    assert by == {"locate": "user:editable-plan", "choose": "model:" + tier_batch.MIDDLE}
    assert not any(s["op"] == "locate" for s in again.steps)


def test_an_answer_that_rests_on_a_replaced_one_is_asked_again(tmp_path):
    def node(name, kind="mechanical", *refs):
        return {"id": name, "kind": kind, "op": name, "params": {}, "inputs": {r: {"ref": r + ".result"} for r in refs}}

    names = {"locate": "b", "choose": "edit b", "apart": "x"}
    plan = {
        "base": None,
        "nodes": [
            node("locate", "judgment"),
            node("targets", "mechanical", "locate"),
            node("choose", "judgment", "targets"),
            node("apart", "judgment"),
        ],
    }
    rows = [{"node": n, "status": "answered", "answer": a} for n, a in names.items()]
    path = tmp_path / "editable-plan.json"
    data = {"schema": deliver.EDITABLE_SCHEMA, "plan": plan, "template": "t", "judgments": rows}

    class Model:
        name = "model:m"

        def __call__(self, request):
            return "new " + request["node_id"]

    def run(plan, directory, tools, judge):
        return {n: (judge({"node_id": n}), judge.by(n)) for n in names}

    def resumed(answers, why=None, **options):
        path.write_text(json.dumps({**data, "why": {"node": why}}), encoding="utf-8")
        return deliver.resume(path, answers, tmp_path, None, execute=run, **options)[1]

    user = "user:editable-plan"
    settled = {n: (a, user) for n, a in names.items()}
    assert resumed({}) == settled and resumed({"locate": "b"}) == settled  # the same answer again changes nothing
    with pytest.raises(deliver.EditablePlanError, match="STILL_OPEN: choose .*asked again.*choose"):
        resumed({"locate": "c"})
    both = resumed({"locate": "c", "choose": "edit c"})
    assert both == settled | {"locate": ("c", user), "choose": ("edit c", user)}
    for why in (None, "choose"):  # the plan stopped at the question it had then, which is another one now
        found = resumed({"locate": "c"}, why, judge=Model())
        assert found == settled | {"locate": ("c", user), "choose": ("new choose", "model:m")}


def test_only_an_open_place_that_does_not_contradict_the_words_becomes_a_question():
    asked = question("把那个绿色的镜头换掉")
    assert deliver._to_confirm(asked, {"clip_ids": ["b"]}) == "要改的是第 2 段视频（b），对吗？"
    both = {"clip_ids": ["a", "c"]}
    assert deliver._to_confirm(asked, both) == "要改的是第 1 段视频（a）、第 3 段视频（c），对吗？"
    assert deliver._to_confirm(asked, {"clip_ids": ["gone"]}) is None
    assert deliver._to_confirm(question("第三段换掉"), {"clip_ids": ["b"]}) is None
    assert deliver._to_confirm({**asked, "op": "choose", "options": {}}, {"edits": []}) is None


@needs_media
def test_without_a_scenario_the_material_is_analysed_and_the_question_is_asked(fixture, tmp_path):
    task = {**TASKS["F01"], "utterance": "给这个视频按逐字稿加字幕，不要挡住顶部标题。"}
    row, report, _ = attempt(fixture, tmp_path / "a", task, script=["outage"] * 40)
    assert (row["status"], row["rung"]) == ("DOWNGRADED", "analysis"), row
    text = (tmp_path / "a" / "analysis.md").read_text(encoding="utf-8")
    assert "clip.mkv" in text and "需要你回答" in text and report["plan_digest"] is None
    assert row["report_problems"] == [] and row["a6"] == "passed"


@needs_media
def test_a_change_that_must_not_be_rendered_is_told_and_leaves_the_work_as_it_was(fixture, tmp_path):
    task = {"id": "P1", "suite": "fast-path", "utterance": "第二段降3dB，先不要渲染", "work": True, "expect": {}}
    row, report, _ = attempt(fixture, tmp_path / "a", task)
    assert (row["status"], row["rung"]) == ("DOWNGRADED", "text-plan"), row
    assert report["delivery"]["reason"]["code"] == "PLAN_NOTHING_TO_RENDER"
    assert report["delivery"]["work"]["unchanged"] and not (tmp_path / "a" / "run").exists()
    text = (tmp_path / "a" / "text-plan.md").read_text(encoding="utf-8")
    assert "先不要渲染" in text and "没有改动作品，也没有渲染" in text
    assert "出片" in (tmp_path / "a" / "reply.txt").read_text(encoding="utf-8")


@needs_media
def test_a_scenario_no_template_covers_ends_in_a_text_plan(fixture, tmp_path):
    task = copy.deepcopy(TASKS["F01"])
    task.update(
        utterance="给这个视频按逐字稿加字幕，不要挡住顶部标题。", answers={"resolve-scenario": "raven-localization"}
    )
    row, report, _ = attempt(fixture, tmp_path / "a", task)
    assert (row["status"], row["rung"]) == ("DOWNGRADED", "text-plan"), row
    text = (tmp_path / "a" / "text-plan.md").read_text(encoding="utf-8")
    assert "raven-localization" in text and "还缺什么" in text
    assert report["delivery"]["reason"]["code"] == "PLAN_TEMPLATE_UNAVAILABLE" and row["report_problems"] == []


# ---------------------------------------------------------------- the candidate plan


def work():
    sources = {n: {"path": f"/fixture/{n}.mkv", "sha256": "0" * 64} for n in "abc"}
    clips = [{"id": n, "source_id": n, "start": 0, "end": 2} for n in "abc"]
    document = {
        "schema": "work-document/1",
        "plan": {"fps": "25", "sources": sources, "clips": clips},
        "captions": {},
        "audio_tracks": {},
    }
    return {
        "store": "/w/work.sqlite",
        "state": {"version": "1" * 64, "document_sha256": "2" * 64, "document": document},
    }


def candidate_plan():
    spec = task_spec.compile_spec("第二段声音太小了，其他不动", work={"exists": True})
    profile = acceptance.load_profile("local-revision")
    return plan_compile.compile_plan(spec, trace_id="t", work=work(), profile=profile, delivery="candidate")


def test_a_candidate_plan_has_no_commit_and_ends_by_reading_the_work_again():
    plan = candidate_plan()
    assert bridge.plan_check.check(plan) == [] and plan["delivery"] == "candidate"
    ops = [(n["op"], n["params"].get("action")) for n in plan["nodes"]]
    assert ("work-version", "commit") not in ops and not any(n["effects"] == "work" for n in plan["nodes"])
    reread = next(n for n in plan["nodes"] if n["id"] == "reread")
    assert set(reread["after"]) == {"gate_constraints", "gate_content", "gate_tech"}
    gate = next(n for n in plan["nodes"] if n.get("gate") == "A4")
    assert gate["params"]["checks"] == [{"kind": "work-unchanged"}]


def test_the_readback_of_a_candidate_fails_when_the_work_moved():
    base = work()["state"]
    node = {"gate": "A4", "params": {"checks": [{"kind": "work-unchanged"}]}}
    same = acceptance.evaluate_gate(node, {"state": copy.deepcopy(base), "base_state": base}, ".", None)
    moved = acceptance.evaluate_gate(node, {"state": {**base, "version": "3" * 64}, "base_state": base}, ".", None)
    lost = acceptance.evaluate_gate(node, {"state": None, "base_state": base}, ".", None)
    assert [same["status"], moved["status"], lost["status"]] == ["passed", "failed", "failed"]
    assert lost["checks"][0]["status"] == "unverified"


def test_a_fast_path_has_no_candidate_and_an_unknown_delivery_is_refused():
    spec = task_spec.compile_spec("第二段降3dB", work={"exists": True})
    with pytest.raises(plan_compile.CompileError, match="PLAN_CANDIDATE_UNAVAILABLE"):
        plan_compile.compile_plan(spec, trace_id="t", work=work(), delivery="candidate")
    with pytest.raises(ValueError, match="PLAN_DELIVERY_UNKNOWN"):
        plan_compile.compile_plan(spec, trace_id="t", work=work(), delivery="maybe")


# ---------------------------------------------------------------- which failures go down the ladder


def run_of(plan, failed, error="x", committed=False):
    rows = []
    for n in plan["nodes"]:
        status = "FAILED" if n["id"] == failed else "SUCCEEDED" if committed or n["kind"] != "commit" else "NOT_RUN"
        rows.append({"id": n["id"], "status": status, "error": error if n["id"] == failed else None})
    return {"status": "FAILED", "failed_node": failed, "nodes": rows}


def final_plan():
    spec = task_spec.compile_spec("第二段声音太小了，其他不动", work={"exists": True})
    return plan_compile.compile_plan(spec, trace_id="t", work=work(), profile=acceptance.load_profile("local-revision"))


def test_only_failures_of_the_answer_are_downgraded_never_faults_or_changed_works():
    plan, made = final_plan(), tier_batch.make_judge(TASKS["L02"], "perfect", "x")
    made.steps = [{"node": "locate", "reason": "ANSWER_NO_JSON"}]
    assert deliver.cause(plan, {"status": "SUCCEEDED"}, made) is None
    assert deliver.cause(plan, run_of(plan, "locate"), made)["code"] == "ANSWER_NO_JSON"
    assert (
        deliver.cause(plan, run_of(plan, "gate_constraints", "GATE_FAILED: A3: a3.x"), made)["code"] == "GATE_FAILED:A3"
    )
    assert deliver.cause(plan, run_of(plan, "revise", "EDIT: no"), made)["code"] == "PICK_REFUSED"
    assert deliver.cause(plan, run_of(plan, "render_base", "ffmpeg died"), made) is None
    assert deliver.cause(plan, run_of(plan, "commit", "conflict"), made) is None
    assert deliver.cause(plan, run_of(plan, "gate_tech", "GATE_FAILED: A2: x", committed=True), made) is None


def question(words, op="locate"):
    params = {"request": words, "materials": {}, "policy": "same-length"}
    document = work()["state"]["document"]
    if op == "locate":
        return bridge.judgments.request({"id": "locate", "op": op, "params": params}, {"document": document})
    targets = {"clip_ids": ["b"], "caption_ids": [], "audio_ids": []}
    return bridge.judgments.request({"id": op, "op": op, "params": params}, {"document": document, "targets": targets})


def test_candidate_answers_prefer_what_is_settled_then_the_words_and_never_a_guessed_target():
    made = tier_batch.make_judge(TASKS["L02"], "perfect", "x")
    asked = question("第二段声音太小了")
    made(asked)
    calls = made.calls
    answers = deliver.CandidateAnswers(made)
    assert answers(asked) == {"clip_ids": ["b"]} and made.calls == calls
    assert deliver.CandidateAnswers(made, distrust={"locate"})(asked)["clip_ids"] == ["b"]
    assert answers.choices[0]["by"] == "model" and answers.choices[0]["confirmed"]
    vague = question("笑的那段声音太小了")
    with pytest.raises(judge.NoAnswer):
        made(vague)
    assert made.proposals["locate"] == {"clip_ids": ["b"]}
    with pytest.raises(judge.NoAnswer, match="NOTHING_TO_SHOW"):
        deliver.CandidateAnswers(made)(vague)


def test_a_change_to_an_existing_work_always_shows_the_local_revision():
    words = "把打招呼那句字幕改成欢迎回来"
    spec = task_spec.compile_spec(words, work={"exists": True})
    found = [c["id"] for c in spec["routing"]["candidates"]]
    assert "raven-local-revision" not in found[:3], "the case this rule is for"
    options = vertical.scenario_request(spec, work_exists=True, offer=3)["options"]
    assert options == found[:2] + ["raven-local-revision"]
    without = vertical.scenario_request(task_spec.compile_spec(words), work_exists=False, offer=3)
    assert "raven-local-revision" not in without["options"]


# ---------------------------------------------------------------- what a report may say


def delivered(tmp_path, **changes):
    path = tmp_path / "x.json"
    path.write_text("{}", encoding="utf-8")
    base = {
        "rung": "text-plan",
        "reason": {"code": "C", "message": "原因在这里"},
        "recover": "这样恢复",
        "artifacts": [{"kind": "text-plan", **bridge.executor.file_ref(path)}],
        "work": {"base_version": "1", "found_version": "1", "unchanged": True},
    }
    return {**base, **changes}


GATES = {"A0": {"status": "passed"}, "A5": {"status": "not_run"}}


def test_a_downgrade_is_only_correct_with_reason_recovery_files_and_an_untouched_work(tmp_path):
    good = delivered(tmp_path)
    assert acceptance.delivery_problems(good, GATES) == []
    for change, code in (
        ({"rung": "final"}, "RUNG_UNKNOWN"),
        ({"reason": {"code": "C", "message": ""}}, "REASON_MISSING"),
        ({"recover": ""}, "RECOVERY_MISSING"),
        ({"artifacts": []}, "NOTHING_DELIVERED"),
        ({"work": {"unchanged": False}}, "WORK_CHANGED"),
        ({"rung": "candidate"}, "GATE_NOT_PASSED: A4"),
    ):
        assert code in acceptance.delivery_problems({**good, **change}, GATES), code
    (tmp_path / "x.json").write_text("changed", encoding="utf-8")
    assert acceptance.delivery_problems(good, GATES) == ["ARTIFACT_CHANGED: text-plan"]


def report_for(tmp_path, delivery, model=None):
    spec = task_spec.compile_spec("第二段声音太小了，其他不动", work={"exists": True})
    return acceptance.build_report(
        task_id="t",
        spec=spec,
        plan=None,
        plan_errors=[],
        run=None,
        profile=acceptance.load_profile("local-revision"),
        delivery=delivery,
        model=model,
    )


def test_the_reply_has_to_disclose_the_downgrade_and_what_left_the_machine(tmp_path):
    model = {
        "model": "m",
        "tier": "T2",
        "tier_source": "catalog-prior",
        "tier_measured": False,
        "requests": 3,
        "tokens": 30,
        "egress": [{"provider": "deepseek", "local": False, "calls": 3, "classes": {"utterance": 3, "transcript": 1}}],
    }
    report = report_for(tmp_path, delivered(tmp_path), model)
    assert report["status"] == "DOWNGRADED" and acceptance.check_report(report) == []
    assert report["cost"]["model_calls"] == 3 and report["cost"]["tokens"] == 30
    reply = acceptance.reply_from_report(report)
    assert acceptance.gate_a6(reply, report)["status"] == "passed"
    for part in ("原因在这里", "这样恢复", "档位未测", "逐字稿或字幕文字"):
        assert part in reply
        assert acceptance.gate_a6(reply.replace(part, ""), report)["status"] == "failed", part
    assert acceptance.gate_a6(reply + "\n字幕已修改。", report)["status"] == "failed"


def test_a_report_cannot_call_a_broken_downgrade_correct(tmp_path):
    broken = report_for(tmp_path, delivered(tmp_path, work={"unchanged": False}))
    assert broken["status"] == "FAILED"
    forged = {**broken, "status": "DOWNGRADED"}
    forged["statement"] = acceptance.statement_for(forged)
    assert "DOWNGRADE_WORK_CHANGED" in acceptance.check_report(forged)
