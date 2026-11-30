#!/usr/bin/env python3
"""Evaluation batch runner (H4 skeleton, architecture v2.1 work package R0.3).

Runs every task x arm x repeat from a frozen initial state in its own work directory,
with its own cache and temp directories, through a host command you configure (for
example a coding agent's non-interactive mode). It records what happened; it never
grades. Every attempt stays in the log, including timeouts and crashes, so that
reports keep the full denominator (evals/README.md rule 2).

  python3 evals/harness/run.py manifest.json --out runs/E1-2026-12-14

Manifest (eval-run-manifest/1):
  experiment, prereg            ids for the record
  repeats                       independent runs per task and arm (v2: at least 3)
  fixed                         model, reasoning effort, toolset, card versions ... (copied to every record)
  host.command                  argv list; {workdir} {prompt_file} {arm} {task} {repeat} are substituted
  host.timeout_s, host.env      per-run timeout and extra environment
  host.usage                    "stdout-json" to read usage.input_tokens / usage.output_tokens /
                                usage.tool_calls from the last JSON object on stdout; otherwise none
  arms[]                        {id, env}: what differs between groups (e.g. which cards are given)
  tasks[]                       {id, prompt, initial_state, tree_sha256}: initial_state is a directory
                                copied fresh for every run; tree_sha256 pins it
"""
import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

NOT_RECORDED = "NOT_RECORDED"


class HarnessError(Exception):
    pass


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
    for task in manifest["tasks"]:
        state = (base / task["initial_state"]).resolve()
        if not state.is_dir():
            raise HarnessError("INITIAL_STATE_MISSING:" + task["id"])
        if tree_sha256(state) != task["tree_sha256"]:
            raise HarnessError("INITIAL_STATE_CHANGED:" + task["id"])
        task["_state"] = state
    return manifest


def parse_usage(stdout, mode):
    usage = {"input_tokens": NOT_RECORDED, "output_tokens": NOT_RECORDED, "tool_calls": NOT_RECORDED}
    if mode != "stdout-json":
        return usage
    for line in reversed(stdout.strip().splitlines()):
        try:
            data = json.loads(line)
        except ValueError:
            continue
        found = data.get("usage") if isinstance(data, dict) else None
        if isinstance(found, dict):
            for key in usage:
                if isinstance(found.get(key), int) and found[key] >= 0:
                    usage[key] = found[key]
        break
    return usage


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
    values = {"workdir": str(workdir), "prompt_file": str(prompt_file), "arm": arm["id"],
              "task": task["id"], "repeat": str(repeat)}
    command = [part.format(**values) for part in manifest["host"]["command"]]
    env = {key: value for key, value in os.environ.items() if key in ("PATH", "LANG", "LC_ALL")}
    env.update(manifest["host"].get("env", {}))
    env.update(arm.get("env", {}))
    env.update({"XDG_CACHE_HOME": str(run_dir / "cache"), "TMPDIR": str(run_dir / "tmp"),
                "HOME": str(run_dir / "home"), "EVAL_RUN_ID": "/".join((task["id"], arm["id"], str(repeat)))})
    started = time.time()
    status, code, stdout, stderr = "completed", None, "", ""
    try:
        done = subprocess.run(command, cwd=workdir, env=env, capture_output=True, text=True,
                              timeout=manifest["host"].get("timeout_s", 600))
        code, stdout, stderr = done.returncode, done.stdout, done.stderr
        if code != 0:
            status = "host-error"
    except subprocess.TimeoutExpired as exc:
        status = "timeout"
        stdout = exc.stdout.decode("utf-8", "replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
        stderr = exc.stderr.decode("utf-8", "replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
    except OSError as exc:
        status, stderr = "crash", repr(exc)
    duration = round(time.time() - started, 3)
    (run_dir / "stdout.txt").write_text(stdout, encoding="utf-8")
    (run_dir / "stderr.txt").write_text(stderr, encoding="utf-8")
    return {"schema": "eval-run-record/1", "experiment": manifest["experiment"],
            "prereg": manifest.get("prereg"), "task": task["id"], "arm": arm["id"], "repeat": repeat,
            "fixed": manifest["fixed"], "initial_state_sha256": task["tree_sha256"],
            "status": status, "exit_code": code, "duration_s": duration,
            "usage": parse_usage(stdout, manifest["host"].get("usage")),
            "workdir": str(workdir.relative_to(out)), "final_state_sha256": tree_sha256(workdir),
            "verdict": None}


def run(manifest_path, out):
    manifest = load_manifest(manifest_path)
    out = Path(out)
    if out.exists() and any(out.iterdir()):
        raise HarnessError("OUTPUT_NOT_EMPTY")
    out.mkdir(parents=True, exist_ok=True)
    records = []
    with (out / "runs.jsonl").open("w", encoding="utf-8") as log:
        for task in manifest["tasks"]:
            for arm in manifest["arms"]:
                for repeat in range(1, manifest["repeats"] + 1):
                    record = run_one(manifest, task, arm, repeat, out)
                    log.write(json.dumps(record, ensure_ascii=False) + "\n")
                    log.flush()
                    records.append(record)
    for task in manifest["tasks"]:
        if tree_sha256(task["_state"]) != task["tree_sha256"]:
            raise HarnessError("INITIAL_STATE_MODIFIED_DURING_RUN:" + task["id"])
    summary = {}
    for record in records:
        arm = summary.setdefault(record["arm"], {"attempts": 0, "by_status": {}})
        arm["attempts"] += 1
        arm["by_status"][record["status"]] = arm["by_status"].get(record["status"], 0) + 1
    (out / "summary.json").write_text(json.dumps({"experiment": manifest["experiment"], "arms": summary},
                                                 ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return records, summary


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("manifest")
    ap.add_argument("--out", required=True)
    ap.add_argument("--hash-state", action="store_true", help="print the tree_sha256 of a directory and exit")
    args = ap.parse_args(argv)
    if args.hash_state:
        print(tree_sha256(args.manifest))
        return 0
    try:
        _, summary = run(args.manifest, args.out)
    except HarnessError as exc:
        print(json.dumps({"status": "FAILED", "error": str(exc)}))
        return 1
    print(json.dumps({"status": "DONE", "arms": summary}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
