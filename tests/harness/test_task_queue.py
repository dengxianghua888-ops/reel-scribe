"""Batch-6 global task queue: several plans share one broker; fast tasks overtake batch tasks between nodes."""

from contextlib import closing
import copy
import importlib.util
import json
import os
import shutil
import sqlite3
from pathlib import Path

import pytest

from harness import runtime_bridge
from harness.evals import vertical, vertical_fixtures
from harness.intent import material_files, task_spec
from harness.plan import compile as plan_compile

bridge = runtime_bridge.load()
rt, scheduler = bridge.rt, bridge.scheduler
import task_queue  # noqa: E402 - runtime/ is on sys.path once the bridge has loaded

FFMPEG = os.environ.get("EDITING_FFMPEG") or shutil.which("ffmpeg")
pytestmark = [
    pytest.mark.skipif(not FFMPEG, reason="FFmpeg not installed"),
    pytest.mark.skipif(
        any(importlib.util.find_spec(m) is None for m in ("numpy", "PIL")),
        reason="local revision runs A5 content checks: needs numpy and Pillow",
    ),
]


def task(task_id):
    tasks = vertical.load_tasks(Path(__file__).resolve().parents[2] / "evals" / "tasks" / "vertical-slice.json")
    return copy.deepcopy(next(t for t in tasks["tasks"] if t["id"] == task_id))


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    try:
        vertical_fixtures.find_font()
    except RuntimeError:
        pytest.skip("Noto Sans CJK not installed")
    return vertical_fixtures.build(tmp_path_factory.mktemp("queued") / "fixture")


def compiled(t, fixture, folder, tools):
    """The plan run_attempt would write for this task, against a fresh copy of the Work."""
    work = None
    if t.get("work"):
        store = vertical_fixtures.fresh_work(fixture, folder / "work")
        read = rt.run({"operation": "work-version", "action": "read", "store": str(store)}, folder / "read", tools)
        work = {"store": str(store), "state": read["result"]}
    paths = [fixture["media"][n]["path"] for n in t.get("materials", [])]
    brief, materials = material_files.from_files(paths, folder / "materials", tools) if paths else (None, [])
    spec = task_spec.compile_spec(t["utterance"], work={"exists": True} if work else None, brief=brief)
    assert spec["routing"]["decision"] != "disambiguate"
    template = plan_compile.template_for(spec, work)
    profile = bridge.acceptance.load_profile("local-revision" if template == "local-revision" else "fast-path")
    return plan_compile.compile_plan(spec, trace_id="q-" + t["id"], work=work, materials=materials, profile=profile)


def test_fast_tasks_overtake_batch_tasks_between_nodes_and_all_pass(fixture, tmp_path):
    tools = runtime_bridge.tools()
    queue = task_queue.TaskQueue(tmp_path / "queue")
    tasks = {}
    for tid, priority in (("L01", "batch"), ("L02", "batch"), ("F01", "fast"), ("F06", "fast")):
        tasks[tid] = task(tid)
        plan = compiled(tasks[tid], fixture, tmp_path / tid, tools)
        queue.submit(tid, plan, tmp_path / tid / "run", priority=priority)
    broker = scheduler.ResourceBroker({"media": 1})
    rows = {
        r["id"]: r for r in queue.run(tools, lambda tid: vertical.ScriptedAgent(tasks[tid]["answers"]), broker=broker)
    }
    assert {r["state"] for r in rows.values()} == {"SUCCEEDED"}, rows
    # Both fast tasks finish while the batch tasks are still running.
    assert max(rows[f]["finished_at"] for f in ("F01", "F06")) < min(rows[b]["finished_at"] for b in ("L01", "L02"))
    fast_waits = [w for (resource, priority, _, w) in broker.grants if priority == "fast" and resource == "media"]
    batch_nodes = [w for (resource, priority, _, w) in broker.grants if priority == "batch" and resource == "media"]
    assert fast_waits and batch_nodes
    elapsed = {}
    for tid in tasks:
        run = json.loads((tmp_path / tid / "run" / "plan-run.json").read_text(encoding="utf-8"))
        assert run["scheduler"]["priority"] == rows[tid]["priority"]
        elapsed[tid] = [n["elapsed_seconds"] for n in run["nodes"]]
    # A fast node waits for the one node holding the slot and for other fast nodes, never for a whole batch task.
    # The bound comes from this run's own node times, so it holds on a slow machine too.
    bound = max(elapsed["L01"] + elapsed["L02"]) + sum(elapsed["F01"]) + sum(elapsed["F06"]) + 1.0
    assert max(fast_waits) <= bound, (max(fast_waits), bound)
    # One runner at a time.
    with queue._exclusive(), pytest.raises(rt.ContractError, match="QUEUE_BUSY"):
        queue.run(tools, lambda tid: None)


def test_a_task_left_running_by_a_dead_runner_is_resumed(fixture, tmp_path):
    tools = runtime_bridge.tools()
    queue = task_queue.TaskQueue(tmp_path / "queue")
    t = task("L01")
    plan = compiled(t, fixture, tmp_path / "L01", tools)
    queue.submit("L01", plan, tmp_path / "L01" / "run", priority="interactive")

    def crash(node_id, phase):
        if node_id == "commit" and phase == "after":
            raise scheduler.Interrupted("runner died")

    with pytest.raises(scheduler.Interrupted):
        scheduler.execute(
            plan, tmp_path / "L01" / "run", tools, judge=vertical.ScriptedAgent(t["answers"]), interrupt=crash
        )
    queue._set("L01", state="RUNNING", sessions=1)
    rows = queue.run(tools, lambda tid: vertical.ScriptedAgent(t["answers"]))
    assert rows[0]["state"] == "SUCCEEDED" and rows[0]["sessions"] == 2
    run = json.loads((tmp_path / "L01" / "run" / "plan-run.json").read_text(encoding="utf-8"))
    assert {n["id"]: n.get("reuse") for n in run["nodes"]}["commit"] == "recovered"
    with closing(sqlite3.connect(tmp_path / "L01" / "work" / "work.sqlite")) as db:
        assert [r[0] for r in db.execute("SELECT sequence FROM revisions")] == [1, 2]


@pytest.mark.parametrize("left", [[], ["plan.json.tmp"], ["plan.json"]])
def test_a_task_whose_runner_died_before_the_first_checkpoint_is_run(fixture, tmp_path, left):
    tools, t, folder = runtime_bridge.tools(), task("L01"), tmp_path / "L01" / "run"
    plan = compiled(t, fixture, tmp_path / "L01", tools)
    queue = task_queue.TaskQueue(tmp_path / "queue")
    queue.submit("L01", plan, folder)
    queue._set("L01", state="RUNNING", sessions=1)
    folder.mkdir()
    for name in left:
        whole = json.dumps(plan, ensure_ascii=False)
        (folder / name).write_text(whole if name == "plan.json" else whole[:40], encoding="utf-8")
    rows = queue.run(tools, lambda tid: vertical.ScriptedAgent(t["answers"]))
    assert rows[0]["state"] == "SUCCEEDED", rows[0]["error"]
    assert json.loads((folder / "plan.json").read_text(encoding="utf-8")) == plan


@pytest.mark.parametrize("name, text", [("plan.json", '{"schema": "plan-graph/1"}'), ("cut.mp4", "someone's file")])
def test_a_folder_that_holds_something_else_is_never_taken_over(fixture, tmp_path, name, text):
    tools, t, folder = runtime_bridge.tools(), task("L01"), tmp_path / "L01" / "run"
    queue = task_queue.TaskQueue(tmp_path / "queue")
    queue.submit("L01", compiled(t, fixture, tmp_path / "L01", tools), folder)
    queue._set("L01", state="RUNNING", sessions=1)
    folder.mkdir()
    (folder / name).write_text(text, encoding="utf-8")
    rows = queue.run(tools, lambda tid: vertical.ScriptedAgent(t["answers"]))
    assert rows[0]["state"] == "FAILED" and "RESUME_PLAN_MISMATCH" in rows[0]["error"]
    assert [p.name for p in folder.iterdir()] == [name] and (folder / name).read_text(encoding="utf-8") == text
