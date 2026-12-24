"""Batch-6 scheduler: parallel execution, reuse, checkpoint and resume on the synthetic vertical slice.

Whole attempts go through the same gates, report, A6, expectations and trace-linkage checks as the
serial executor. They prove program behaviour (ordering, reuse, recovery, no duplicate writes), not how
an edit looks or sounds.
"""

from contextlib import closing
import copy
import functools
import importlib.util
import json
import os
import shutil
import sqlite3
import threading
import time
from pathlib import Path

import pytest

from harness import runtime_bridge
from harness.evals import acceptance_tasks, vertical, vertical_fixtures
from harness.plan import deliver

bridge = runtime_bridge.load()
scheduler, memo_cache = bridge.scheduler, bridge.memo_cache

FFMPEG = os.environ.get("EDITING_FFMPEG") or shutil.which("ffmpeg")
needs_media = pytest.mark.skipif(not FFMPEG, reason="FFmpeg not installed")
needs_analysis = pytest.mark.skipif(
    any(importlib.util.find_spec(m) is None for m in ("numpy", "PIL")),
    reason="local revision runs A5 content checks: needs numpy and Pillow",
)


def task(task_id):
    tasks = vertical.load_tasks(Path(__file__).resolve().parents[2] / "evals" / "tasks" / "vertical-slice.json")
    return json.loads(json.dumps(next(t for t in tasks["tasks"] if t["id"] == task_id)))


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    if not FFMPEG:
        pytest.skip("FFmpeg not installed")
    try:
        vertical_fixtures.find_font()
    except RuntimeError:
        pytest.skip("Noto Sans CJK not installed")
    return vertical_fixtures.build(tmp_path_factory.mktemp("scheduled") / "fixture")


def history(folder):
    """Revision sequences of the attempt's Work: 1 is the fixture's init, each commit adds one."""
    with closing(sqlite3.connect(folder / "work" / "work.sqlite")) as db:
        return [row[0] for row in db.execute("SELECT sequence FROM revisions ORDER BY sequence")]


def plan_run(folder):
    return json.loads((folder / "run" / "plan-run.json").read_text(encoding="utf-8"))


def spans(folder):
    events = [json.loads(line) for line in (folder / "run" / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
    start = {e["node"]: e["offset_seconds"] for e in events if e["event"] == "node-started"}
    end = {e["node"]: e["offset_seconds"] for e in events if e["event"] == "node-finished"}
    return {n: (start[n], end[n]) for n in start if n in end}


@needs_media
@needs_analysis
def test_a_scheduled_local_revision_matches_the_serial_run_and_overlaps_independent_nodes(fixture, tmp_path):
    tools = runtime_bridge.tools()
    serial = vertical.run_attempt(
        task("L01"), fixture, tmp_path / "serial", tools, trace_id="t-serial", executor=bridge.executor.execute
    )
    # the default executor is the scheduler
    parallel = vertical.run_attempt(task("L01"), fixture, tmp_path / "parallel", tools, trace_id="t-parallel")
    assert serial["passed"] and parallel["passed"], (serial, parallel)
    # Same plan, answers, verdicts, committed document and decoded outputs.
    assert parallel["replay_digest"] == serial["replay_digest"]
    assert parallel["linkage"]["status"] == "passed"
    run = plan_run(tmp_path / "parallel")
    assert run["scheduler"]["kind"] == "parallel" and run["counts"]["reused"]["render"] == 1
    reuse = {n["id"]: n.get("reuse") for n in run["nodes"]}
    assert reuse["render_head"] == "render" and reuse["preview"] is None  # the deliverable is the previewed render
    s = spans(tmp_path / "parallel")
    overlap = lambda a, b: s[a][0] < s[b][1] and s[b][0] < s[a][1]  # noqa: E731
    assert overlap("render_base", "propose") and overlap("gate_constraints", "gate_content")
    assert history(tmp_path / "parallel") == [1, 2]


@needs_media
@needs_analysis
def test_rerunning_a_revision_reuses_its_read_only_producers_and_runs_every_gate(fixture, tmp_path):
    tools = runtime_bridge.tools()
    memo = memo_cache.MemoIndex(tmp_path / "memo.sqlite")
    run = functools.partial(scheduler.execute, memo=memo)
    first = vertical.run_attempt(task("L01"), fixture, tmp_path / "1", tools, trace_id="t-r1", executor=run)
    again = vertical.run_attempt(task("L01"), fixture, tmp_path / "2", tools, trace_id="t-r2", executor=run)
    assert first["passed"] and again["passed"], (first, again)
    assert first["replay_digest"] == again["replay_digest"] and again["linkage"]["status"] == "passed"
    for folder in ("1", "2"):  # the report counts what the run took over
        report = json.loads((tmp_path / folder / "acceptance-report.json").read_text(encoding="utf-8"))
        reused = plan_run(tmp_path / folder)["counts"]["reused"]
        assert report["cost"]["cache_hits"] == reused["memo"] + reused["render"] > 0
    nodes = {n["id"]: n for n in plan_run(tmp_path / "2")["nodes"]}
    producers = ("render_base", "propose", "revise", "preview", "render_head")
    assert {k: nodes[k].get("reuse") for k in producers} == {
        "render_base": "render",
        "propose": "memo",
        "revise": "memo",
        "preview": "render",
        "render_head": "render",
    }
    # Verification, observation, decisions and the write always run.
    for k in ("snapshot", "read_work", "locate", "choose", "gate_constraints", "gate_content", "commit"):
        assert nodes[k].get("reuse") is None and nodes[k]["status"] == "SUCCEEDED", k
    hit = json.loads(Path(nodes["revise"]["receipt"]["path"]).read_text(encoding="utf-8"))
    assert hit["schema"] == "cached-node-receipt/1" and hit["trace"]["trace_id"] == "t-r2"
    assert hit["cache"]["source_trace"]["trace_id"] == "t-r1" and hit["tools"]


def interrupting(node_id, phase):
    def hook(current, when):
        if current == node_id and when == phase:
            raise scheduler.Interrupted(f"{node_id} {phase}")

    return hook


def crash_then_resume(node_id, phase, judged):
    def execute(plan, directory, tools, *, judge):
        def counted(request):
            judged.append(request["node_id"])
            return judge(request)

        counted.name = getattr(judge, "name", "judge")
        with pytest.raises(scheduler.Interrupted):
            scheduler.execute(plan, directory, tools, judge=counted, interrupt=interrupting(node_id, phase))
        return scheduler.execute(plan, directory, tools, judge=counted, resume=True)

    return execute


@needs_media
@needs_analysis
@pytest.mark.parametrize(
    "node_id, phase",
    [
        ("propose", "before"),
        ("choose", "after"),
        ("preview", "after"),
        ("commit", "before"),
        ("commit", "after"),
        ("render_head", "before"),
    ],
)
def test_an_interrupted_run_resumes_to_a_pass_with_exactly_one_commit(fixture, tmp_path, node_id, phase):
    judged = []
    attempt = vertical.run_attempt(
        task("L01"),
        fixture,
        tmp_path / "a",
        runtime_bridge.tools(),
        trace_id="t-resume",
        executor=crash_then_resume(node_id, phase, judged),
    )
    assert attempt["passed"], attempt
    assert attempt["linkage"]["status"] == "passed"
    assert history(tmp_path / "a") == [1, 2]  # duplicate writes: 0
    # A judgment checkpointed before the crash is restored; one lost with the crash is asked again.
    assert sorted(judged) == (["choose", "choose", "locate"] if node_id == "choose" else ["choose", "locate"])
    run = plan_run(tmp_path / "a")
    assert run["scheduler"]["session"] == 2 and run["counts"]["restored"] >= 3
    record = next(n for n in run["nodes"] if n["id"] == node_id)
    assert record["attempt"] == 2  # the interrupted node ran again in nodes/<id>~2
    assert record["receipt"]["path"].endswith(f"/nodes/{node_id}~2/receipt.json")
    if (node_id, phase) == ("commit", "after"):
        assert record["reuse"] == "recovered"
        receipt = json.loads(Path(record["receipt"]["path"]).read_text(encoding="utf-8"))
        assert receipt["execution"] == "RECOVERED_FROM_READBACK"
    else:
        assert record.get("reuse") != "recovered"


@needs_media
@needs_analysis
def test_a_commit_overtaken_while_interrupted_is_a_conflict_not_a_second_write(fixture, tmp_path):
    folder = tmp_path / "a"

    def execute(plan, directory, tools, *, judge):
        with pytest.raises(scheduler.Interrupted):
            scheduler.execute(plan, directory, tools, judge=judge, interrupt=interrupting("commit", "after"))
        # Someone else commits on top before the run resumes.
        store = folder / "work" / "work.sqlite"
        head = bridge.rt.run(
            {"operation": "work-version", "action": "read", "store": str(store)}, folder / "other-read", tools
        )["result"]
        candidate = folder / "other-candidate.json"
        document = json.loads(json.dumps(head["document"]))
        document["notes"] = {"other": "a later edit"}
        bundle = {
            "schema": "work-candidate/1",
            "base_version": head["version"],
            "base_document_sha256": head["document_sha256"],
            "document": document,
            "scope": {
                "clip_ids": [],
                "source_ids": [],
                "caption_ids": [],
                "audio_ids": [],
                "style_keys": [],
                "note_keys": ["other"],
                "output_fields": [],
                "caption_style": False,
                "freeze_positions": [],
                "freeze_duration": False,
            },
        }
        bridge.rt.write_json(candidate, bundle)
        other = bridge.rt.run(
            {
                "operation": "work-version",
                "action": "commit",
                "store": str(store),
                "expected_version": head["version"],
                "candidate": {"path": str(candidate), "sha256": bridge.rt.sha256(candidate)},
                "message": "a later edit",
                "author": "human",
            },
            folder / "other-commit",
            tools,
        )
        assert other["status"] == "SUCCEEDED", other.get("error")
        return scheduler.execute(plan, directory, tools, judge=judge, resume=True)

    attempt = vertical.run_attempt(
        task("L01") | {"expect": {"status": "FAILED"}},
        fixture,
        folder,
        runtime_bridge.tools(),
        trace_id="t-conflict",
        executor=execute,
    )
    run = plan_run(folder)
    commit = next(n for n in run["nodes"] if n["id"] == "commit")
    assert commit["status"] == "FAILED" and commit["error"].startswith("COMMIT_OUTCOME_CONFLICT")
    assert history(folder) == [1, 2, 3]  # ours (before the interruption) and theirs; nothing written twice
    assert attempt["status"] == "FAILED"


@pytest.fixture(scope="module")
def talk(tmp_path_factory):
    if not FFMPEG:
        pytest.skip("FFmpeg not installed")
    return acceptance_tasks.build(tmp_path_factory.mktemp("new-work") / "fixture")


def new_work(talk, folder, executor):
    tasks = vertical.load_tasks(acceptance_tasks.TASKS)["tasks"]
    return vertical.run_attempt(
        next(t for t in tasks if t["id"] == "C01"),
        talk,
        folder,
        runtime_bridge.tools(),
        trace_id="t-init",
        answers=acceptance_tasks.answers,
        executor=executor,
    )


@needs_media
@needs_analysis
@pytest.mark.parametrize("phase", ["before", "after"])
def test_an_interrupted_init_creates_the_new_work_exactly_once(talk, tmp_path, phase):
    attempt = new_work(talk, tmp_path / "a", crash_then_resume("init", phase, []))
    assert attempt["passed"] and attempt["linkage"]["status"] == "passed", attempt
    assert history(tmp_path / "a") == [1]
    record = next(n for n in plan_run(tmp_path / "a")["nodes"] if n["id"] == "init")
    assert record["attempt"] == 2 and record.get("reuse") == ("recovered" if phase == "after" else None)


@needs_media
@needs_analysis
@pytest.mark.parametrize("found", ["unfinished", "someone-elses"])
def test_an_interrupted_init_never_overwrites_a_store_it_cannot_account_for(talk, tmp_path, found):
    folder = tmp_path / "a"
    left = []

    def execute(plan, directory, tools, *, judge):
        with pytest.raises(scheduler.Interrupted):
            scheduler.execute(plan, directory, tools, judge=judge, interrupt=interrupting("init", "before"))
        store = folder / "work" / "work.sqlite"
        assert not store.exists()
        store.parent.mkdir(exist_ok=True)
        if found == "unfinished":
            store.touch()  # creation cut short: the file exists, the tables do not
        else:
            shutil.copyfile(talk["work"]["template"], store)
        left.append(store.read_bytes())
        return scheduler.execute(plan, directory, tools, judge=judge, resume=True)

    attempt = new_work(talk, folder, execute)
    record = next(n for n in plan_run(folder)["nodes"] if n["id"] == "init")
    code = "INIT_READBACK_FAILED" if found == "unfinished" else "INIT_OUTCOME_CONFLICT"
    assert record["status"] == "FAILED" and record["error"].startswith(code)
    assert (folder / "work" / "work.sqlite").read_bytes() == left[0]
    assert not attempt["passed"] and attempt["status"] == "FAILED"


def test_the_broker_grants_fast_before_interactive_before_batch_and_holds_one_writer():
    broker = scheduler.ResourceBroker({"media": 1})
    broker.acquire("media", "batch", task="holder")
    order, threads = [], []
    for priority, name in (("batch", "b"), ("interactive", "i"), ("fast", "f")):

        def take(priority=priority, name=name):
            broker.acquire("media", priority, task=name)
            order.append(name)
            broker.release("media")

        t = threading.Thread(target=take)
        t.start()
        threads.append(t)
        time.sleep(0.05)  # arrival order: batch, interactive, fast
    broker.release("media")
    for t in threads:
        t.join(5)
    assert order == ["f", "i", "b"]
    assert broker.capacity("write:/x/work.sqlite") == 1 and broker.capacity("light") >= 2


def test_resource_classes_follow_the_node():
    assert (
        scheduler.resource_of(
            {"id": "c", "op": "work-version", "kind": "commit", "effects": "work", "params": {"store": "/s.sqlite"}}
        )
        == "write:/s.sqlite"
    )
    assert scheduler.resource_of({"id": "j", "op": "locate", "kind": "judgment", "effects": "read"}) == "model"
    assert (
        scheduler.resource_of({"id": "r", "op": "work-render", "kind": "mechanical", "effects": "run-dir"}) == "media"
    )
    assert scheduler.resource_of({"id": "g", "op": "acceptance-gate", "kind": "gate", "effects": "read"}) == "media"
    assert (
        scheduler.resource_of({"id": "p", "op": "edit-propose", "kind": "mechanical", "effects": "run-dir"}) == "light"
    )


def test_reuse_policy_never_reuses_gates_observations_decisions_or_writes():
    cases = {
        ("acceptance-gate", "gate", "read"): "verify",
        ("source-snapshot", "mechanical", "read"): "observe",
        ("work-version", "mechanical", "read"): "observe",
        ("locate", "judgment", "read"): "decide",
        ("work-version", "commit", "work"): "write",
        ("work-render", "mechanical", "run-dir"): "render",
        ("timeline-revise", "mechanical", "run-dir"): "produce",
        ("media-inspect", "mechanical", "read"): "produce",
        ("timeline-render", "mechanical", "run-dir"): "uncached",
    }
    for (op, kind, effects), expected in cases.items():
        assert memo_cache.policy({"op": op, "kind": kind, "effects": effects}) == expected, op


@needs_media
@needs_analysis
def test_an_editable_plan_for_a_new_work_resumes_beside_the_work_its_first_run_left(talk, tmp_path):
    plans = []

    def keep_plan(plan, directory, tools, judge):
        plans.append(copy.deepcopy(plan))
        return scheduler.execute(plan, directory, tools, judge=judge)

    assert new_work(talk, tmp_path / "a", keep_plan)["passed"]
    plan, first = plans[0], tmp_path / "a" / "work" / "work.sqlite"
    judged = [n["id"] for n in plan["nodes"] if n["kind"] == "judgment"]
    data = {"schema": deliver.EDITABLE_SCHEMA, "plan": plan}
    data["judgments"] = [{"node": n, "status": "open", "answer": None} for n in judged]
    path, before = tmp_path / "editable-plan.json", first.read_bytes()
    path.write_text(json.dumps(data), encoding="utf-8")
    answers = {n: {"ids": ["bottom"]} for n in judged}
    again, run = deliver.resume(path, answers, tmp_path / "resumed", runtime_bridge.tools())
    assert run["status"] == "SUCCEEDED", run["failed_node"]
    stores = {n["params"]["store"] for n in again["nodes"] if "store" in (n.get("params") or {})}
    assert stores == {str(first.with_name("work-2.sqlite"))} and first.read_bytes() == before
