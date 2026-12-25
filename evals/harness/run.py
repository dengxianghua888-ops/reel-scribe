#!/usr/bin/env python3
"""Evaluation batch runner (H4 skeleton, architecture v2.1 work package R0.3).

Runs every task x arm x repeat from a frozen initial state in its own work directory,
with its own cache and temp directories, through a host command you configure (for
example a coding agent's non-interactive mode). It records what happened; it never
grades. Every attempt stays in the log, including timeouts and crashes, so that
reports keep the full denominator (evals/README.md rule 2).

  python3 evals/harness/run.py manifest.json --out runs/E1-2026-12-14
  python3 evals/harness/run.py manifest.json --out runs/E1-2026-12-14 --resume      # go on after a stop or a crash

Runs go round by round: every task and arm once, then all of them again. Within a round the arm that goes first
changes from task to task, so no arm always meets a cold cache or a quiet hour, and a batch stopped after a round
is still balanced (--rounds 1 stops there on purpose).

Manifest (eval-run-manifest/1):
  experiment, prereg            ids for the record
  repeats                       independent runs per task and arm (v2: at least 3)
  fixed                         model, reasoning effort, toolset, card versions ... (copied to every record)
  host.command                  argv list; {workdir} {run_dir} {prompt_file} {arm} {task} {card} {repeat}
                                {manifest_dir} are substituted ({card}: the task's "card", or empty; commands run inside the work directory, so refer to repository
                                files through {manifest_dir})
  host.setup                    optional argv list run in the work directory before the host, with the same
                                substitutions; it builds per-run state (e.g. a local Work) and may keep reference
                                files in {run_dir}, outside the agent's work directory. Failure: status "setup-error"
  host.timeout_s, host.env      per-run timeout and extra environment
  host.usage                    how to read usage from stdout: "codex-jsonl" (codex exec --json),
                                "claude-json" (claude -p --output-format json or stream-json),
                                "stdout-json" (generic: last JSON object's "usage"); otherwise none
  stop                          optional {max_tokens, faults}: start no further run once input plus output exceed
                                max_tokens, or after that many runs in a row that ended in setup-error, host-error,
                                crash or timeout. A named fault of the host's setup (a refused approval, a server that
                                did not start) stops at once. --resume puts the failed runs that caused such a stop
                                aside (set-aside.jsonl, kept) and repeats them; timeouts stay in the log
  arms[]                        {id, env}: what differs between groups (e.g. which cards are given)
  tasks[]                       {id, prompt, initial_state, tree_sha256}: initial_state is a directory
                                copied fresh for every run; tree_sha256 pins it
"""

import argparse
import hashlib
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

NOT_RECORDED = "NOT_RECORDED"


class HarnessError(Exception):
    pass


class _Skip(Exception):
    """Internal: the host is not started because setup failed."""


def tree_sha256(root):
    """Hash of relative paths and file bytes, independent of mtimes and walk order."""
    root = Path(root)
    h = hashlib.sha256()
    for path in sorted(p for p in root.rglob("*") if p.is_file()):
        h.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0")
        h.update(hashlib.sha256(path.read_bytes()).digest())
    return h.hexdigest()


def load_manifest(path):
    manifest = json.loads(Path(path).read_text(encoding="utf-8"))
    if manifest.get("schema") != "eval-run-manifest/1":
        raise HarnessError("MANIFEST_SCHEMA_INVALID")
    for key in ("experiment", "repeats", "fixed", "host", "arms", "tasks"):
        if key not in manifest:
            raise HarnessError("MANIFEST_FIELD_MISSING:" + key)
    if not isinstance(manifest["repeats"], int) or manifest["repeats"] < 1:
        raise HarnessError("MANIFEST_REPEATS_INVALID")
    base = Path(path).resolve().parent
    manifest["_base"] = base
    for task in manifest["tasks"]:
        state = (base / task["initial_state"]).resolve()
        if not state.is_dir():
            raise HarnessError("INITIAL_STATE_MISSING:" + task["id"])
        if tree_sha256(state) != task["tree_sha256"]:
            raise HarnessError("INITIAL_STATE_CHANGED:" + task["id"])
        task["_state"] = state
    return manifest


# Codex `codex exec --json` item types that are tool work (codex-rs/exec/src/exec_events.rs,
# openai/codex main read 2026-11-30, file sha256 dafa872d...d1e5).
CODEX_TOOL_ITEMS = ("command_execution", "file_change", "mcp_tool_call", "collab_tool_call", "web_search")
USAGE_KEYS = (
    "input_tokens",
    "output_tokens",
    "cached_input_tokens",
    "reasoning_output_tokens",
    "tool_calls",
    "mcp_tool_calls",
    "mcp_tool_calls_failed",
    "num_turns",
    "total_cost_usd",
)


def _json_lines(stdout):
    for line in stdout.splitlines():
        try:
            data = json.loads(line)
        except ValueError:
            continue
        if isinstance(data, dict):
            yield data


def _count(value):
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


def _amount(value):
    """A money amount such as total_cost_usd: any non-negative number, fractions included."""
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) and value >= 0


def parse_usage(stdout, mode):
    """Read what the host reports; anything it does not report stays NOT_RECORDED."""
    usage = {key: NOT_RECORDED for key in USAGE_KEYS}
    if mode == "stdout-json":
        objects = list(_json_lines(stdout))
        found = objects[-1].get("usage") if objects else None
        if isinstance(found, dict):
            for key in usage:
                if (_amount if key == "total_cost_usd" else _count)(found.get(key)):
                    usage[key] = found[key]
    elif mode == "codex-jsonl":
        turns, totals, tools, mcp, mcp_failed = 0, {}, 0, 0, 0
        for event in _json_lines(stdout):
            if event.get("type") == "turn.completed" and isinstance(event.get("usage"), dict):
                turns += 1
                for key in ("input_tokens", "output_tokens", "cached_input_tokens", "reasoning_output_tokens"):
                    if _count(event["usage"].get(key)):
                        totals[key] = totals.get(key, 0) + event["usage"][key]
            elif event.get("type") == "item.completed" and isinstance(event.get("item"), dict):
                kind = event["item"].get("type")
                tools += kind in CODEX_TOOL_ITEMS
                mcp += kind == "mcp_tool_call"
                # A host that refuses a call without a person to approve it still exits 0; only this count shows it.
                mcp_failed += kind == "mcp_tool_call" and event["item"].get("status") == "failed"
        if turns:
            usage.update(
                totals, num_turns=turns, tool_calls=tools, mcp_tool_calls=mcp, mcp_tool_calls_failed=mcp_failed
            )
    elif mode == "claude-json":
        # Claude Code `-p --output-format json|stream-json`: the final object (type "result" in stream-json)
        # totals the run. Fields read from real output of CLI 2.1.357. Only stream-json shows the tool calls.
        events = list(_json_lines(stdout))
        objects = [o for o in events if o.get("type") == "result" or "total_cost_usd" in o]
        if objects:
            result = objects[-1]
            found = result.get("usage") if isinstance(result.get("usage"), dict) else {}
            if _count(found.get("output_tokens")):
                usage["output_tokens"] = found["output_tokens"]
            if _count(found.get("input_tokens")):
                # Reported without the cached part; Codex includes it, and budgets add input and output.
                cached = [found.get(k) for k in ("cache_creation_input_tokens", "cache_read_input_tokens")]
                usage["input_tokens"] = found["input_tokens"] + sum(n for n in cached if _count(n))
            if _count(found.get("cache_read_input_tokens")):
                usage["cached_input_tokens"] = found["cache_read_input_tokens"]
            if _count(result.get("num_turns")):
                usage["num_turns"] = result["num_turns"]
            if _amount(result.get("total_cost_usd")):
                usage["total_cost_usd"] = result["total_cost_usd"]
            if any(o.get("type") == "system" for o in events):
                calls, failed = _claude_calls(events)
                mcp = {i for i, name in calls.items() if name.startswith("mcp__")}
                usage.update(tool_calls=len(calls), mcp_tool_calls=len(mcp), mcp_tool_calls_failed=len(mcp & failed))
    return usage


def _claude_calls(events):
    """({call id: tool name}, ids whose result is an error, a refused permission included) from stream-json."""
    calls, failed = {}, set()
    for event in events:
        content = event["message"].get("content") if isinstance(event.get("message"), dict) else None
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use":
                calls[block["id"]] = block["name"]
            elif block.get("type") == "tool_result" and block.get("is_error"):
                failed.add(block["tool_use_id"])
    return calls, failed


def host_fault(stdout, mode):
    """Why a run that exited 0 still had no chance: Claude Code carries on without an MCP server that did not start,
    and `codex exec` refuses every call that needs an approval its configuration does not give."""
    for event in _json_lines(stdout):
        item = event.get("item") or {}
        if mode == "codex-jsonl" and item.get("type") == "mcp_tool_call" and item.get("status") == "failed":
            if "approval" in ((item.get("error") or {}).get("message") or ""):
                return f"MCP_APPROVAL_REFUSED: {item.get('tool')}"
        if mode == "claude-json" and event.get("type") == "system" and event.get("subtype") == "init":
            down = [s["name"] for s in event.get("mcp_servers", []) if s.get("status") != "connected"]
            return "MCP_SERVER_NOT_CONNECTED: " + ", ".join(down) if down else None
    return None


def run_one(manifest, task, arm, repeat, out):
    run_dir = out / "runs" / task["id"] / arm["id"] / ("r" + str(repeat))
    if run_dir.exists():
        raise HarnessError("RUN_DIRECTORY_EXISTS:" + str(run_dir))
    workdir = run_dir / "work"
    shutil.copytree(task["_state"], workdir)
    for name in ("cache", "tmp", "home"):
        (run_dir / name).mkdir()
    prompt_file = run_dir / "prompt.txt"
    prompt_file.write_text(task["prompt"], encoding="utf-8")
    values = {
        "workdir": str(workdir),
        "run_dir": str(run_dir),
        "prompt_file": str(prompt_file),
        "arm": arm["id"],
        "task": task["id"],
        "card": task.get("card", ""),
        "repeat": str(repeat),
        "manifest_dir": str(manifest["_base"]),
    }
    command = [part.format(**values) for part in manifest["host"]["command"]]
    env = {key: value for key, value in os.environ.items() if key in ("PATH", "LANG", "LC_ALL")}
    env.update(manifest["host"].get("env", {}))
    env.update(arm.get("env", {}))
    env.update(
        {
            "XDG_CACHE_HOME": str(run_dir / "cache"),
            "TMPDIR": str(run_dir / "tmp"),
            "HOME": str(run_dir / "home"),
            "EVAL_RUN_ID": "/".join((task["id"], arm["id"], str(repeat))),
        }
    )
    started = time.time()
    status, code, stdout, stderr, fault = "completed", None, "", "", None
    if manifest["host"].get("setup"):
        setup = [part.format(**values) for part in manifest["host"]["setup"]]
        limit = manifest["host"].get("setup_timeout_s", 300)
        try:
            setup_code, setup_out, setup_err = _run_owned(setup, workdir, env, limit)
            (run_dir / "setup.txt").write_text(setup_out + setup_err, encoding="utf-8")
            if setup_code is None:
                status, stderr = "setup-error", f"SETUP_TIMEOUT after {limit} s"
            elif setup_code != 0:
                status, code = "setup-error", setup_code
        except OSError as exc:
            status, stderr = "setup-error", repr(exc)
    try:
        if status == "setup-error":
            raise _Skip()
        code, stdout, stderr = _run_owned(command, workdir, env, manifest["host"].get("timeout_s", 600))
        if code is None:
            status = "timeout"
        elif code != 0:
            status = "host-error"
        elif fault := host_fault(stdout, manifest["host"].get("usage")):
            status, stderr = "host-error", stderr + "\n" + fault
    except _Skip:
        pass
    except OSError as exc:
        status, stderr = "crash", repr(exc)
    duration = round(time.time() - started, 3)
    (run_dir / "stdout.txt").write_text(stdout, encoding="utf-8")
    (run_dir / "stderr.txt").write_text(stderr, encoding="utf-8")
    return {
        "schema": "eval-run-record/1",
        "experiment": manifest["experiment"],
        "prereg": manifest.get("prereg"),
        "task": task["id"],
        "arm": arm["id"],
        "repeat": repeat,
        "fixed": manifest["fixed"],
        "initial_state_sha256": task["tree_sha256"],
        "status": status,
        "fault": fault,
        "exit_code": code,
        "duration_s": duration,
        "usage": parse_usage(stdout, manifest["host"].get("usage")),
        "workdir": str(workdir.relative_to(out)),
        "final_state_sha256": tree_sha256(workdir),
        "verdict": None,
    }


# macOS answers EPERM rather than ESRCH when a group holds only zombies (the leader is reaped later, by
# communicate()); either way nothing in it can run again.
_GROUP_GONE = (ProcessLookupError, PermissionError)


def _stop_group(pgid, grace=2.0, reap=lambda: None):
    """SIGTERM the process group, then SIGKILL whatever is still in it after `grace` seconds. `reap` collects the
    leader: until then Linux counts it as a member, and the wait would always last the full time."""
    for sig, wait in ((signal.SIGTERM, grace), (signal.SIGKILL, grace)):
        try:
            os.killpg(pgid, sig)
        except _GROUP_GONE:
            return
        deadline = time.monotonic() + wait
        while time.monotonic() < deadline:
            reap()
            try:
                os.killpg(pgid, 0)
            except _GROUP_GONE:
                return
            time.sleep(0.05)


def _run_owned(command, cwd, env, timeout):
    """(exit code, or None on timeout; stdout; stderr). The command gets its own process group, which is stopped
    on timeout and again after it exits, so nothing it started keeps editing the work directory after the run
    is recorded and hashed. Its stdin is empty: `codex exec` reads an open stdin to the end before it starts,
    so a pipe inherited from whatever launched the batch would hold every run until it times out."""
    proc = subprocess.Popen(
        command,
        cwd=cwd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        start_new_session=True,
    )
    try:
        stdout, stderr = proc.communicate(timeout=timeout)
        code = proc.returncode
    except subprocess.TimeoutExpired:
        _stop_group(proc.pid, reap=proc.poll)
        stdout, stderr = proc.communicate()
        code = None
    except BaseException:  # the batch itself is being stopped: its own session would let the host run on unseen
        _stop_group(proc.pid, reap=proc.poll)
        raise
    _stop_group(proc.pid, reap=proc.poll)
    return code, stdout or "", stderr or ""


FAULTS = ("setup-error", "host-error", "crash", "timeout")


def schedule(manifest, rounds=None):
    """(task, arm, repeat) in the order they run: see the module docstring."""
    arms = manifest["arms"]
    for repeat in range(1, min(rounds or manifest["repeats"], manifest["repeats"]) + 1):
        for n, task in enumerate(manifest["tasks"]):
            first = (n + repeat - 1) % len(arms)
            for arm in arms[first:] + arms[:first]:
                yield task, arm, repeat


def tokens(records):
    counts = [r["usage"][key] for r in records for key in ("input_tokens", "output_tokens")]
    return sum(n for n in counts if _count(n))


def _read(path):
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.is_file() else []


def _append(path, record):
    with path.open("a", encoding="utf-8") as log:
        log.write(json.dumps(record, ensure_ascii=False) + "\n")


def _put_away(out, folder, run_dir):
    """Move one run's directory out of the way, keeping it; returns where it went."""
    target = out / folder / "-".join(run_dir.relative_to(out / "runs").parts)
    n = 1
    while target.with_name(f"{target.name}-{n}").exists():
        n += 1
    target = target.with_name(f"{target.name}-{n}")
    target.parent.mkdir(exist_ok=True)
    run_dir.rename(target)
    return target


def _reopen(out, stopped):
    """Records that stand when a batch goes on. The failed runs behind a stop for faults are put aside."""
    records, redo = _read(out / "runs.jsonl"), []
    while stopped.startswith("FAULT") and records and (records[-1]["fault"] or records[-1]["status"] in FAULTS):
        redo.append(records.pop())
    records += [r for r in reversed(redo) if r["status"] == "timeout"]
    for record in reversed([r for r in redo if r["status"] != "timeout"]):
        moved = _put_away(out, "set-aside", out / Path(record["workdir"]).parent)
        _append(out / "set-aside.jsonl", {**record, "workdir": str((moved / "work").relative_to(out))})
    (out / "runs.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8"
    )
    kept = {out / Path(r["workdir"]).parent for r in records}
    for run_dir in sorted((out / "runs").glob("*/*/r*")):
        if run_dir not in kept:  # it was running when the batch was cut off, so nothing was recorded
            _put_away(out, "interrupted", run_dir)
    return records


def run(manifest_path, out, *, resume=False, rounds=None, only=(), report=None):
    manifest = load_manifest(manifest_path)
    if unknown := set(only) - {t["id"] for t in manifest["tasks"]}:
        raise HarnessError("TASK_UNKNOWN:" + ",".join(sorted(unknown)))
    manifest["tasks"] = [t for t in manifest["tasks"] if not only or t["id"] in only]
    # What a resumed batch must share with its first part; a stop limit may be raised in between.
    frozen = {k: v for k, v in manifest.items() if k not in ("_base", "stop")}
    digest = hashlib.sha256(json.dumps(frozen, sort_keys=True, default=str).encode("utf-8")).hexdigest()
    # Absolute: setup and host commands run with cwd=workdir, so relative paths handed to them would not resolve.
    out = Path(out).resolve()
    state, records = out / "batch.json", []
    if resume:
        if not state.is_file():
            raise HarnessError("NOTHING_TO_RESUME")
        before = json.loads(state.read_text(encoding="utf-8"))
        if before["manifest_sha256"] != digest:
            raise HarnessError("MANIFEST_CHANGED_SINCE_START")
        records = _reopen(out, before["stopped"] or "")
    elif out.exists() and any(out.iterdir()):
        raise HarnessError("OUTPUT_NOT_EMPTY")
    out.mkdir(parents=True, exist_ok=True)

    def note(stopped):
        state.write_text(json.dumps({"manifest_sha256": digest, "stopped": stopped}) + "\n", encoding="utf-8")

    note(None)
    limits, stopped, in_a_row = manifest.get("stop") or {}, None, 0
    spent = tokens(records) + tokens(_read(out / "set-aside.jsonl"))
    done = {(r["task"], r["arm"], r["repeat"]) for r in records}
    total = len(manifest["tasks"]) * len(manifest["arms"]) * manifest["repeats"]
    for task, arm, repeat in schedule(manifest, rounds):
        if (task["id"], arm["id"], repeat) in done:
            continue
        if limits.get("max_tokens") and spent > limits["max_tokens"]:
            stopped = f"MAX_TOKENS: {spent} used, limit {limits['max_tokens']}"
            break
        record = run_one(manifest, task, arm, repeat, out)
        _append(out / "runs.jsonl", record)
        records.append(record)
        spent += tokens([record])
        if report:
            head = f"{len(records)}/{total} {record['task']} {record['arm']} r{repeat} {record['status']}"
            report(f"{head} {record['duration_s']}s {tokens([record])} tokens, {spent} in all {record['fault'] or ''}")
        in_a_row = in_a_row + 1 if record["status"] in FAULTS else 0
        if limits and record["fault"]:
            stopped = "FAULT: " + record["fault"]
        elif limits.get("faults") and in_a_row >= limits["faults"]:
            stopped = f"FAULTS_IN_A_ROW: {in_a_row}, the last one {record['status']}"
        if stopped:
            break
    note(stopped)
    for task in manifest["tasks"]:
        if tree_sha256(task["_state"]) != task["tree_sha256"]:
            raise HarnessError("INITIAL_STATE_MODIFIED_DURING_RUN:" + task["id"])
    summary = {}
    for record in records:
        arm = summary.setdefault(record["arm"], {"attempts": 0, "by_status": {}})
        arm["attempts"] += 1
        arm["by_status"][record["status"]] = arm["by_status"].get(record["status"], 0) + 1
    whole = {"experiment": manifest["experiment"], "stopped": stopped, "runs": len(records), "planned": total}
    (out / "summary.json").write_text(
        json.dumps({**whole, "tokens": spent, "arms": summary}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8"
    )
    return records, summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("manifest", help="the run manifest, or with --hash-state the initial-state directory")
    ap.add_argument("--out", help="empty output directory (required unless --hash-state)")
    ap.add_argument(
        "--resume", action="store_true", help="go on with the batch in --out; the manifest must be the same"
    )
    ap.add_argument("--rounds", type=int, help="stop after this many rounds; --resume goes on from there")
    ap.add_argument("--only", action="append", default=[], metavar="TASK", help="this task only, for a trial run")
    ap.add_argument("--hash-state", action="store_true", help="print the tree_sha256 of a directory and exit")
    args = ap.parse_args(argv)
    if args.hash_state:
        print(tree_sha256(args.manifest))
        return 0
    if not args.out or (args.rounds is not None and args.rounds < 1):
        ap.error("--out is required" if not args.out else "--rounds starts at 1")
    try:
        _, summary = run(
            args.manifest,
            args.out,
            resume=args.resume,
            rounds=args.rounds,
            only=args.only,
            report=lambda line: print(line, file=sys.stderr, flush=True),
        )
    except HarnessError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    stopped = json.loads((Path(args.out) / "summary.json").read_text(encoding="utf-8"))["stopped"]
    print(json.dumps({"status": "STOPPED" if stopped else "DONE", "stopped": stopped, "arms": summary}))
    return 3 if stopped else 0


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))  # so that the running host is stopped as well
    sys.exit(main())
