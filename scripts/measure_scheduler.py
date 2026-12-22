#!/usr/bin/env python3
"""Batch-6 release measurements for the scheduler (X4, reuse, resume, duplicate writes).

Everything runs on the synthetic fixtures with the scripted agent: program behaviour only.

- ``x4``: every task of the vertical slice (20) and the acceptance task set (12), ``--repeat`` times,
  once with the serial executor and once with the scheduler (no memo index, so each attempt starts
  cold; renders executed earlier in the same attempt may still be adopted), and one attempt per task with
  the scheduler but no render adoption. Reports pass^k per suite and the summed wall time of the plan
  runs and of whole attempts, and the drop per kind of task with a 95% interval over tasks.
- ``reuse``: each local-revision task runs twice on one fixture against one memo index; the second
  run's share of read-only producer nodes served by reuse (renders, edit proposals, timeline
  revisions), with gates, observations, decisions and writes listed separately because they always
  run.
- ``resume``: one task (``--task``; a local revision commits, a new Work inits) interrupted before and
  after every node (or only ``--nodes``), then resumed; each attempt must pass with exactly one write to
  the Work. ``--kill`` also kills a scheduler process with SIGKILL at chosen nodes and resumes it in
  this process. The cases are independent and run ``--workers`` at a time.

Writes ``measurements.json``; exit status 1 when a release condition of a part that ran does not hold.
Run ``x4`` alone on an idle machine: it compares wall times.

    python3 scripts/measure_scheduler.py --out /tmp/b6-x4 x4
    python3 scripts/measure_scheduler.py --out /tmp/b6 reuse resume --kill commit preview
"""

import argparse
import concurrent.futures as futures
from contextlib import closing
import functools
import json
import os
from pathlib import Path
import random
import signal
import sqlite3
import statistics
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import runtime_bridge  # noqa: E402
from harness.evals import acceptance_tasks, vertical, vertical_fixtures  # noqa: E402

bridge = runtime_bridge.load()
scheduler, memo_cache = bridge.scheduler, bridge.memo_cache
PRODUCERS = ("produce", "render")


def _plan_runs(out):
    rows = []
    for path in sorted(Path(out).glob("tasks/*/attempt-*/run/plan-run.json")):
        rows.append(json.loads(path.read_text(encoding="utf-8")))
    return rows


def _suite_row(summary, out):
    runs = _plan_runs(out)
    return {
        "suites": {
            k: {"tasks": v["tasks"], "pass_k": v["pass_k"], f"pass^{summary['k']}": v[f"pass^{summary['k']}"]}
            for k, v in summary["suites"].items()
        },
        "attempt_wall_seconds": round(sum(v["wall_seconds"] for v in summary["suites"].values()), 3),
        "plan_wall_seconds": round(sum(r["wall_seconds"] for r in runs), 3),
        "plan_wall_by_template": {
            t: round(sum(r["wall_seconds"] for r in runs if r["template"] == t), 3)
            for t in sorted({r["template"] for r in runs})
        },
        "replay_identical": all(t["replay_identical"] for t in summary["tasks"]),
        "pictures_within_tolerance": all(t["picture_replay"]["within_tolerance"] for t in summary["tasks"]),
        "fixture_unchanged": summary["fixture_unchanged_at_end"],
        "reused": {
            k: sum(r.get("counts", {}).get("reused", {}).get(k, 0) for r in runs)
            for k in ("memo", "render", "recovered")
        },
    }


def _scheduled(memo_path=None, reuse_renders=True):
    def factory(out, task, n):
        memo = memo_cache.MemoIndex(memo_path) if memo_path else None
        return functools.partial(scheduler.execute, memo=memo, reuse_renders=reuse_renders)

    return factory


KINDS = {
    "local-revision": "revises-a-work",
    "fast-path/timeline-patch": "revises-a-work",
    "speech-cleanup": "makes-a-new-work",
    "highlights": "makes-a-new-work",
    "captions": "makes-a-new-work",
}


def task_drops(folder, resamples=10000, seed=2026):
    """Plan wall drop over tasks, overall and by kind, with a 95% interval that resamples whole tasks.

    ``folder`` holds ``<suite>/<arm>/tasks/<id>/attempt-<n>``; a task's wall is the mean of its attempts.
    """
    walls, kinds = {}, {}
    for path in sorted(Path(folder).glob("*/*/tasks/*/attempt-*/run/plan-run.json")):
        suite, arm, task_id = path.parts[-7], path.parts[-6], path.parts[-4]
        run = json.loads(path.read_text(encoding="utf-8"))
        walls.setdefault((suite, task_id), {}).setdefault(arm, []).append(run["wall_seconds"])
        kinds[suite, task_id] = KINDS.get(run["template"], "read-only")
    means = {t: {arm: statistics.fmean(v) for arm, v in arms.items()} for t, arms in walls.items()}

    def drop(tasks, arm="scheduler"):
        return 1 - sum(means[t][arm] for t in tasks) / sum(means[t]["serial"] for t in tasks)

    rows = {}
    for kind in ("all", *sorted(set(kinds.values()))):
        tasks = [t for t in means if kind in ("all", kinds[t])]
        rng = random.Random(seed)
        spread = sorted(drop(rng.choices(tasks, k=len(tasks))) for _ in range(resamples))
        rows[kind] = {
            "tasks": len(tasks),
            "drop": round(drop(tasks), 4),
            "interval_95": [round(spread[int(resamples * q)], 4) for q in (0.025, 0.975)],
            "drop_threads_only": round(drop(tasks, "scheduler-no-adoption"), 4),
            "serial_seconds_per_task": round(statistics.fmean(means[t]["serial"] for t in tasks), 3),
            "scheduler_seconds_per_task": round(statistics.fmean(means[t]["scheduler"] for t in tasks), 3),
        }
    return rows


def x4(out, repeat, log):
    result = {}
    tasks = vertical.load_tasks(ROOT / "evals" / "tasks" / "vertical-slice.json")
    for name, run in (
        ("vertical", lambda o, ex, k: vertical.run_batch(tasks, o, repeat=k, log=log, executor=ex)),
        ("acceptance", lambda o, ex, k: acceptance_tasks.run(o, repeat=k, log=log, executor=ex)),
    ):
        arms = {}
        # the third arm separates the two effects (threads alone, without render adoption); it decides
        # nothing, so one attempt per task is enough
        for arm, executor, k in (
            ("serial", lambda out, task, n: bridge.executor.execute, repeat),
            ("scheduler", _scheduled(), repeat),
            ("scheduler-no-adoption", _scheduled(reuse_renders=False), 1),
        ):
            folder = out / "x4" / name / arm
            log(f"== x4 {name} {arm}")
            arms[arm] = {"repeat": k, **_suite_row(run(folder, executor, k), folder)}
        s, p, threads = arms["serial"], arms["scheduler"], arms["scheduler-no-adoption"]
        arms["drop"] = {
            "plan_wall": round(1 - p["plan_wall_seconds"] / s["plan_wall_seconds"], 4),
            "attempt_wall": round(1 - p["attempt_wall_seconds"] / s["attempt_wall_seconds"], 4),
            "pass_k_not_lower": all(p["suites"][k]["pass_k"] >= s["suites"][k]["pass_k"] for k in s["suites"]),
            "plan_wall_threads_only": round(
                1 - (threads["plan_wall_seconds"] / threads["repeat"]) / (s["plan_wall_seconds"] / s["repeat"]), 4
            ),
            "plan_wall_by_template": {
                t: round(1 - p["plan_wall_by_template"][t] / v, 4) for t, v in s["plan_wall_by_template"].items()
            },
        }
        result[name] = arms
    serial = sum(result[n]["serial"]["plan_wall_seconds"] for n in result)
    parallel = sum(result[n]["scheduler"]["plan_wall_seconds"] for n in result)
    serial_attempts = sum(result[n]["serial"]["attempt_wall_seconds"] for n in result)
    parallel_attempts = sum(result[n]["scheduler"]["attempt_wall_seconds"] for n in result)
    result["total"] = {
        "plan_wall_drop": round(1 - parallel / serial, 4),
        "attempt_wall_drop": round(1 - parallel_attempts / serial_attempts, 4),
        "pass_k_not_lower": all(result[n]["drop"]["pass_k_not_lower"] for n in ("vertical", "acceptance")),
    }
    result["by_task_kind"] = task_drops(out / "x4")
    return result


def reuse(out, log):
    """Every local-revision task twice on one fixture with one memo index; the rerun's reuse share."""
    tasks = vertical.load_tasks(ROOT / "evals" / "tasks" / "vertical-slice.json")
    revisions = [t for t in tasks["tasks"] if t["suite"] == "local-revision"]
    tools = runtime_bridge.tools()
    fixture = vertical_fixtures.build(out / "reuse" / "fixture", tools)
    memo = out / "reuse" / "memo.sqlite"
    rows = {}
    for label in ("first", "rerun"):
        log(f"== reuse {label}")
        classes, passed, walls = {}, [], []
        for task in revisions:
            folder = out / "reuse" / label / task["id"]
            attempt = vertical.run_attempt(
                task,
                fixture,
                folder,
                tools,
                trace_id=f"reuse-{label}-{task['id']}",
                executor=functools.partial(scheduler.execute, memo=memo_cache.MemoIndex(memo)),
            )
            passed.append(attempt["passed"])
            run = json.loads((folder / "run" / "plan-run.json").read_text(encoding="utf-8"))
            plan = json.loads((folder / "run" / "plan.json").read_text(encoding="utf-8"))
            walls.append(run["wall_seconds"])
            nodes = {n["id"]: n for n in plan["nodes"]}
            for record in run["nodes"]:
                row = classes.setdefault(memo_cache.policy(nodes[record["id"]]), {"nodes": 0, "reused": 0})
                row["nodes"] += 1
                row["reused"] += record.get("reuse") in ("memo", "render")
            log(f"{task['id']} {label}: {'PASS' if attempt['passed'] else 'FAIL'} plan {run['wall_seconds']}s")
        produced = sum(classes.get(c, {}).get("nodes", 0) for c in PRODUCERS)
        reused = sum(classes.get(c, {}).get("reused", 0) for c in PRODUCERS)
        everything = sum(v["nodes"] for v in classes.values())
        rows[label] = {
            "tasks": len(revisions),
            "passed": all(passed),
            "by_class": classes,
            "producer_reuse": round(reused / produced, 4) if produced else None,
            "reuse_over_all_nodes": round(reused / everything, 4) if everything else None,
            "plan_wall_seconds": round(sum(walls), 3),
        }
    rows["memo_entries"] = memo_cache.MemoIndex(memo).counts()
    rows["fixture_unchanged"] = vertical_fixtures.unchanged(fixture)["ok"]
    return rows


def _history(folder):
    with closing(sqlite3.connect(folder / "work" / "work.sqlite")) as db:
        return [r[0] for r in db.execute("SELECT sequence FROM revisions ORDER BY sequence")]


def _resume_executor(node_id, phase, judged, crashed):
    def hook(current, when):
        if current == node_id and when == phase:
            raise scheduler.Interrupted(node_id)

    def execute(plan, directory, tools, *, judge):
        def counted(request):
            judged.append(request["node_id"])
            return judge(request)

        counted.name = judge.name
        try:
            scheduler.execute(plan, directory, tools, judge=counted, interrupt=hook)
        except scheduler.Interrupted:
            crashed.append(node_id)
        judged.clear()  # count only what is asked after the crash
        return scheduler.execute(plan, directory, tools, judge=counted, resume=True)

    return execute


KILL_CHILD = """
import json, sys
sys.path.insert(0, {root!r})
from harness import runtime_bridge
from harness.evals.vertical import ScriptedAgent
bridge = runtime_bridge.load()
plan = json.loads(open({plan!r}, encoding='utf-8').read())
bridge.scheduler.execute(plan, {directory!r}, runtime_bridge.tools(), judge=ScriptedAgent(json.loads({answers!r})))
"""


def _kill_executor(node_id, task, judged, crashed):
    def execute(plan, directory, tools, *, judge):
        directory = Path(directory)
        plan_file = directory.parent / "plan-for-child.json"
        plan_file.write_text(json.dumps(plan, ensure_ascii=False), encoding="utf-8")
        child = subprocess.Popen(
            [
                sys.executable,
                "-c",
                KILL_CHILD.format(
                    root=str(ROOT),
                    plan=str(plan_file),
                    directory=str(directory),
                    answers=json.dumps(task.get("answers") or {}),
                ),
            ]
        )
        trace = directory / "trace.jsonl"
        deadline = time.monotonic() + 300
        while time.monotonic() < deadline and child.poll() is None:
            if trace.is_file() and any(
                json.loads(line).get("event") == "node-started" and json.loads(line).get("node") == node_id
                for line in trace.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ):
                time.sleep(0.2)  # let the node get going before the kill
                os.kill(child.pid, signal.SIGKILL)
                break
            time.sleep(0.02)
        child.wait()
        if child.returncode == -signal.SIGKILL:
            crashed.append(node_id)

        def counted(request):
            judged.append(request["node_id"])
            return judge(request)

        counted.name = judge.name
        return scheduler.execute(plan, directory, tools, judge=counted, resume=True)

    return execute


def resume(out, log, task_id, kill_nodes, only_nodes=None, workers=2):
    """Independent cases, each in its own folder with its own Work; ``workers`` of them run at a time."""
    slices = {"vertical": ROOT / "evals" / "tasks" / "vertical-slice.json", "acceptance": acceptance_tasks.TASKS}
    found = [(k, t) for k, path in slices.items() for t in vertical.load_tasks(path)["tasks"] if t["id"] == task_id]
    if len(found) != 1:
        raise SystemExit(f"task {task_id} matches {len(found)} tasks")
    kind, task = found[0]
    tools = runtime_bridge.tools()
    build = vertical_fixtures.build if kind == "vertical" else acceptance_tasks.build
    attempt_with = functools.partial(
        vertical.run_attempt, answers=None if kind == "vertical" else acceptance_tasks.answers
    )
    fixture = build(out / "resume" / "fixture", tools)
    existing = 1 if task.get("work") else 0  # revisions the fixture's Work already holds
    probe = out / "resume" / "probe"
    first = attempt_with(task, fixture, probe, tools, trace_id="probe", executor=scheduler.execute)
    plan_nodes = [n["id"] for n in json.loads((probe / "run" / "plan.json").read_text(encoding="utf-8"))["nodes"]]
    unknown = sorted((set(only_nodes or ()) | set(kill_nodes)) - set(plan_nodes))
    if unknown:
        raise SystemExit(f"unknown nodes {unknown}; the plan has {plan_nodes}")
    swept = plan_nodes if only_nodes is None else [n for n in plan_nodes if n in only_nodes]
    cases = [(n, p, "interrupt") for n in swept for p in ("before", "after")]
    cases += [(n, "running", "sigkill") for n in kill_nodes]

    def one(case):
        node_id, phase, how = case
        judged, crashed = [], []
        folder = out / "resume" / f"{how}-{node_id}-{phase}"
        executor = (
            _resume_executor(node_id, phase, judged, crashed)
            if how == "interrupt"
            else _kill_executor(node_id, task, judged, crashed)
        )
        attempt = attempt_with(task, fixture, folder, tools, trace_id=f"r-{how}-{node_id}-{phase}", executor=executor)
        row = {
            "node": node_id,
            "phase": phase,
            "how": how,
            "crashed": bool(crashed),
            "passed": attempt["passed"],
            "linkage": attempt["linkage"]["status"],
            "writes": len(_history(folder)) - existing,
            "judgments_asked_after_crash": len(judged),
        }
        row["ok"] = row["crashed"] and row["passed"] and row["linkage"] == "passed" and row["writes"] == 1
        log(f"{how} {node_id} {phase}: {'PASS' if row['ok'] else 'FAIL'} writes={row['writes']}")
        return row

    with futures.ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        rows = list(pool.map(one, cases))
    return {
        "task": task_id,
        "nodes": swept,
        "probe_passed": first["passed"],
        "cases": rows,
        "all_passed": first["passed"] and all(r["ok"] for r in rows),
        "duplicate_writes": sum(max(0, r["writes"] - 1) for r in rows),
        "fixture_unchanged": vertical_fixtures.unchanged(fixture)["ok"],
    }


def releasable(report):
    """The batch-6 release conditions, for the parts that ran."""
    checks = {}
    if "x4" in report:
        total = report["x4"]["total"]
        checks["x4_plan_wall_drop_at_least_30_percent"] = total["plan_wall_drop"] >= 0.30
        checks["x4_pass_k_not_lower"] = total["pass_k_not_lower"]
    if "reuse" in report:
        rerun = report["reuse"]["rerun"]
        checks["rerun_reuse_at_least_70_percent"] = rerun["passed"] and rerun["producer_reuse"] >= 0.70
    if "resume" in report:
        checks["resume_passes_everywhere"] = report["resume"]["all_passed"]
        checks["no_duplicate_writes"] = report["resume"]["duplicate_writes"] == 0
    return checks


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, help="new folder for every run")
    parser.add_argument("--repeat", type=int, default=3)
    parser.add_argument("--task", default="L01", help="task for the resume sweep")
    parser.add_argument("--kill", nargs="*", default=[], help="nodes at which to SIGKILL a scheduler process")
    parser.add_argument("--nodes", nargs="*", help="interrupt only at these nodes (default: every node)")
    parser.add_argument("--workers", type=int, default=2, help="resume cases run at a time; X4 is never parallel")
    parser.add_argument("parts", nargs="+", choices=["x4", "reuse", "resume"])
    args = parser.parse_args(argv)
    out = Path(args.out).resolve()
    out.mkdir(parents=True, exist_ok=False)

    def log(line):
        print(line, flush=True)

    report = {"schema": "scheduler-measurements/1", "cpu_count": os.cpu_count(), "repeat": args.repeat}
    if "x4" in args.parts:
        report["x4"] = x4(out, args.repeat, log)
    if "reuse" in args.parts:
        report["reuse"] = reuse(out, log)
    if "resume" in args.parts:
        report["resume"] = resume(out, log, args.task, args.kill, args.nodes, args.workers)
    report["release"] = releasable(report)
    (out / "measurements.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({k: v for k, v in report.items() if k != "resume"}, ensure_ascii=False, indent=2))
    if "resume" in report:
        r = report["resume"]
        print(json.dumps({k: r[k] for k in ("all_passed", "duplicate_writes", "fixture_unchanged")}, indent=2))
    return 0 if all(report["release"].values()) else 1


if __name__ == "__main__":
    sys.exit(main())
