"""End-to-end vertical slice (roadmap batch 3): request -> task spec -> plan -> run -> report.

One attempt of one task:

1. intake: copy the template Work store, read it, and measure the named materials (every
   measurement leaves a receipt that carries the attempt's trace id);
2. compile the task spec; when routing could not separate two scenarios, the scripted agent picks
   one of the offered candidates (a counted judgment, exactly where a model would answer);
3. compile the plan, run its six static checks, and execute it with the scripted agent answering
   judgment nodes;
4. build the acceptance report, check it for over-reporting, generate the reply from it and run A6;
5. check the task's own expectations by measurement, check the fixture is byte-identical, and
   check that one trace id links the task record, plan, every receipt, the trace and the report.

The scripted agent only answers questions the plan asks, from fixed answers in the task file. It
stands in for a model so the program around it can be tested without keys; it proves nothing about
how well a model would answer.
"""

import copy
import json
import math
import time
from pathlib import Path

from harness import runtime_bridge
from harness.evals import vertical_fixtures as fixtures
from harness.intent import material_files, task_spec
from harness.plan import compile as plan_compile

TASKS_SCHEMA = "vertical-tasks/1"
ATTEMPT_SCHEMA = "vertical-attempt/1"
SUMMARY_SCHEMA = "vertical-summary/1"


class ScriptedAgent:
    """Answers judgment requests from a task's fixed answers and counts every call."""

    name = "scripted-agent/1"

    def __init__(self, answers):
        self.answers, self.calls = copy.deepcopy(answers or {}), []

    def __call__(self, request):
        self.calls.append({"op": request["op"], "node": request.get("node_id")})
        return copy.deepcopy(self.answers.get(request["op"]))


def _scenario_row(target):
    return {
        "id": "",
        "kind": "scenario",
        "target": target,
        "candidates": [],
        "params": {},
        "stage": task_spec.split.stage_of(target),
        "depends_on": [],
        "anchor": "none",
        "complete": True,
        "missing": [],
        "source": "agent:disambiguation",
    }


def resolve_scenario(spec, agent, *, work_exists, materials):
    """A disambiguation becomes one counted judgment: the agent picks one offered candidate."""
    offered = [c["id"] for c in spec["routing"]["candidates"] if c["source"] == "retrieval"][:4]
    answer = agent(
        {
            "op": "resolve-scenario",
            "node_id": "intake",
            "question": spec["ask"]["question"] if spec.get("ask") else None,
            "options": offered,
        }
    )
    if answer not in offered:
        raise plan_compile.CompileError("SCENARIO_ANSWER_NOT_OFFERED: " + str(answer))
    intents = [i for i in spec["intents"] if i["kind"] != "scenario" or i["target"]]
    intents.insert(0, _scenario_row(answer))
    spec = task_spec.reshape(
        spec, intents=intents, scenario=answer, resolved_by="model", work_exists=work_exists, materials=materials
    )
    return spec, {"node": "intake", "op": "resolve-scenario", "options": offered, "answer": answer, "by": agent.name}


# ---------------------------------------------------------------- measurement for expectations


def _power_mean_db(values):
    finite = [v for v in values if v is not None]
    if not finite:
        return None
    return 10 * math.log10(sum(10 ** (v / 10) for v in finite) / len(finite))


def _clip_window(rt, tools, document, clip_id):
    norm = rt.normalize_plan(copy.deepcopy(document["plan"]), tools)
    from fractions import Fraction

    fps = Fraction(norm["fps"])
    clip = next(c for c in norm["clips"] if c["id"] == clip_id)
    return float(Fraction(clip["output_start_frame"]) / fps), float(Fraction(clip["output_end_frame"]) / fps)


def _clip_rms(rt, tools, folder, video, document, clip_id, margin=0.15):
    start, end = _clip_window(rt, tools, document, clip_id)
    request = {
        "operation": "media-signal-scan",
        "source": video,
        "start": start + margin,
        "end": end - margin,
        "max_rows": 100000,
        "video": None,
        "audio": {"sample_rate": 16000, "window_samples": 1600, "rms_threshold_db": 0},
    }
    receipt = rt.run(request, folder, tools)
    if receipt["status"] != "SUCCEEDED":
        return None
    return _power_mean_db([w["rms_dbfs"] for w in receipt["result"]["audio"]["windows"]])


def check_expectations(task, run, folder, tools, rt, *, pre_judgments=0):
    """Task-specific checks measured from the run's own outputs; each is a pass/fail row."""
    expect = task.get("expect", {})
    outputs = (run or {}).get("outputs", {})
    rows = []

    def row(name, ok, **detail):
        rows.append({"id": name, "status": "passed" if ok else "failed", **detail})

    if "judgments" in expect:
        found = pre_judgments + len((run or {}).get("judgments", []))
        row("judgments", found == expect["judgments"], expected=expect["judgments"], found=found)
    if "inspect" in expect:
        media = outputs.get("inspect", {}).get("media") or {}
        video = next((s for s in media.get("streams", []) if s.get("codec_type") == "video"), {})
        found = {
            "width": video.get("width"),
            "height": video.get("height"),
            "audio": any(s.get("codec_type") == "audio" for s in media.get("streams", [])),
        }
        row("inspect", found == expect["inspect"], expected=expect["inspect"], found=found)
    diff = outputs.get("revise", {}).get("diff")
    if "changed_clip_ids" in expect:
        found = sorted((diff or {}).get("changed_clip_ids", []))
        row(
            "changed_clip_ids",
            found == sorted(expect["changed_clip_ids"]),
            expected=expect["changed_clip_ids"],
            found=found,
        )
    if "changed_audio_ids" in expect:
        found = sorted((diff or {}).get("audio_tracks", {}))
        row(
            "changed_audio_ids",
            found == sorted(expect["changed_audio_ids"]),
            expected=expect["changed_audio_ids"],
            found=found,
        )
    if "changed_caption_ids" in expect:
        found = sorted((diff or {}).get("captions", {}))
        row(
            "changed_caption_ids",
            found == sorted(expect["changed_caption_ids"]),
            expected=expect["changed_caption_ids"],
            found=found,
        )
    head = outputs.get("readback", {}).get("document")
    for clip_id, fields in expect.get("clip_fields", {}).items():
        clip = next((c for c in (head or {}).get("plan", {}).get("clips", []) if c["id"] == clip_id), {})
        found = {k: clip.get(k) for k in fields}
        row("clip_fields:" + clip_id, found == fields, expected=fields, found=found)
    for cue_id, text in expect.get("caption_text", {}).items():
        found = (head or {}).get("captions", {}).get(cue_id, {}).get("text")
        row("caption_text:" + cue_id, found == text, expected=text, found=found)
    for track_id, gain in expect.get("audio_gain_db", {}).items():
        found = (head or {}).get("audio_tracks", {}).get(track_id, {}).get("gain_db")
        row("audio_gain_db:" + track_id, found == gain, expected=gain, found=found)
    if "duration" in expect:
        video = outputs.get("render_head", {}).get("video")
        found = tools.probe(video["path"])["duration"] if video else None
        ok = found is not None and abs(found - expect["duration"]["value"]) <= expect["duration"]["tolerance"]
        row("duration", ok, expected=expect["duration"], found=found)
    if "rms_delta_db" in expect:
        spec = expect["rms_delta_db"]
        base_doc, head_doc = outputs.get("read_work", {}).get("document"), head
        base_video = outputs.get("render_base", {}).get("video")
        head_video = outputs.get("render_head", {}).get("video")
        found = None
        if base_doc and head_doc and base_video and head_video:
            before = _clip_rms(rt, tools, folder / "rms-base", base_video, base_doc, spec["clip"])
            after = _clip_rms(rt, tools, folder / "rms-head", head_video, head_doc, spec["clip"])
            found = None if before is None or after is None else round(after - before, 3)
        ok = found is not None and spec["min"] <= found <= spec["max"]
        row("rms_delta_db:" + spec["clip"], ok, expected=[spec["min"], spec["max"]], found=found)
    return rows


# ---------------------------------------------------------------- trace linkage


def check_linkage(folder, record, plan, run, report):
    """One trace id must link the task record, the plan, every receipt, the trace and the report."""
    trace_id = record["trace_id"]
    problems = []
    rt = runtime_bridge.load().rt
    if plan is not None:
        if plan["trace_id"] != trace_id:
            problems.append("plan")
        if (
            plan["task_spec_sha256"] != rt.fingerprint(record["spec"])
            or report["task_spec_digest"] != plan["task_spec_sha256"]
        ):
            problems.append("task-spec-digest")
    if report["trace_id"] not in (trace_id, None) or (plan is not None and report["trace_id"] != trace_id):
        problems.append("report")
    if run is not None:
        if run["trace_id"] != trace_id or run["plan_sha256"] != report["plan_digest"]:
            problems.append("run")
        rows = [json.loads(line) for line in (folder / "run" / "trace.jsonl").read_text(encoding="utf-8").splitlines()]
        if any(r["trace_id"] != trace_id for r in rows):
            problems.append("trace.jsonl")
    receipts = sorted(folder.rglob("receipt.json"))
    for path in receipts:
        data = json.loads(path.read_text(encoding="utf-8"))
        if (data.get("trace") or {}).get("trace_id") != trace_id:
            problems.append("receipt:" + str(path.relative_to(folder)))
    return {"status": "passed" if not problems else "failed", "receipts": len(receipts), "problems": problems}


# ---------------------------------------------------------------- one attempt


def _normalized(value, folder, trace_id):
    text = json.dumps(value, ensure_ascii=False, sort_keys=True)
    return json.loads(text.replace(str(folder), "<attempt>").replace(trace_id, "<trace>"))


CONTAINERS = (".mp4", ".mkv", ".mov")
# Rendered pictures go through multi-threaded x264, which on some machines is not bit-reproducible
# (the same raw frames re-encode to slightly different pictures about one time in ten; single-threaded
# encoding is). Replay therefore compares pictures frame by frame within this tolerance, and reports
# how many attempts were also bit-identical.
PICTURE_FRAME_MEAN_ABS_TOLERANCE = 1.0


def _decoded(tools, path, kind):
    if kind == "video":
        return tools.ff_bytes(["-i", str(path), "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
    return tools.ff_bytes(["-i", str(path), "-map", "0:a:0", "-f", "s16le", "-"])


def decoded_sound_digest(tools, path):
    """Digest of a rendered file's decoded sound (s16le) and its frame count; sound is reproducible."""
    import hashlib

    media = tools.probe(path)
    video = next((s for s in media["streams"] if s.get("codec_type") == "video"), {})
    frames = len(_decoded(tools, path, "video")) // (3 * video["width"] * video["height"])
    sound = (
        hashlib.sha256(_decoded(tools, path, "audio")).hexdigest()
        if any(s.get("codec_type") == "audio" for s in media["streams"])
        else None
    )
    return {"frames": frames, "sound": sound}


def picture_difference(tools, a, b):
    """Frame-by-frame comparison of two rendered files' decoded pictures (rgb24)."""
    x, y = _decoded(tools, a, "video"), _decoded(tools, b, "video")
    media = tools.probe(a)
    video = next(s for s in media["streams"] if s.get("codec_type") == "video")
    size = 3 * video["width"] * video["height"]
    if len(x) != len(y):
        return {"identical": False, "within_tolerance": False, "reason": "frame count differs"}
    worst_mean, worst_pixel = 0.0, 0
    for i in range(0, len(x), size):
        p, q = x[i : i + size], y[i : i + size]
        if p == q:
            continue
        diffs = [abs(u - v) for u, v in zip(p, q, strict=True)]
        worst_mean, worst_pixel = max(worst_mean, sum(diffs) / size), max(worst_pixel, max(diffs))
    return {
        "identical": x == y,
        "within_tolerance": worst_mean <= PICTURE_FRAME_MEAN_ABS_TOLERANCE,
        "max_frame_mean_abs": round(worst_mean, 4),
        "max_pixel_abs": worst_pixel,
    }


def _output_hashes(run, tools):
    """Stills and WAV by file digest (bit-exact); rendered files by decoded sound and frame count.

    Returns ``(digests, pictures)``: ``pictures`` maps each rendered output to its path so the batch
    can compare pictures across attempts.
    """
    hashes, pictures = {}, {}
    for node_id, values in (run or {}).get("outputs", {}).items():
        for key, value in values.items():
            if key not in ("video", "frames", "audio", "output"):
                continue
            refs = [
                r
                for r in (value if isinstance(value, list) else [value])
                if isinstance(r, dict) and "sha256" in r and "path" in r
            ]
            digests = []
            for r in refs:
                if Path(r["path"]).suffix in CONTAINERS:
                    digests.append(decoded_sound_digest(tools, r["path"]))
                    pictures[f"{node_id}.{key}"] = r["path"]
                else:
                    digests.append(r["sha256"])
            if digests:
                hashes[f"{node_id}.{key}"] = digests
    return hashes, pictures


def run_attempt(
    task,
    fixture,
    folder,
    tools,
    *,
    trace_id,
    profile_ids=("fast-path", "local-revision"),
    planners=None,
    answers=None,
    executor=None,
):
    """``planners`` maps a task's ``procedure`` to a function that writes its plan; ``answers`` adds
    task-specific programmatic answer rows. Both default to the batch-3 templates and expectations.
    ``executor(plan, directory, tools, judge=...)`` runs the plan; it defaults to the serial executor."""
    bridge = runtime_bridge.load()
    rt, acceptance = bridge.rt, bridge.acceptance
    folder = Path(folder).resolve()
    folder.mkdir(parents=True)
    started = time.monotonic()
    agent = ScriptedAgent(task.get("answers"))
    intake = rt.RUN_TRACE.set({"trace_id": trace_id, "node_id": "intake"})
    try:
        work = None
        if task.get("work"):
            store = fixtures.fresh_work(fixture, folder / "work")
            pre = rt.run(
                {"operation": "work-version", "action": "read", "store": str(store)}, folder / "intake" / "read", tools
            )
            if pre["status"] != "SUCCEEDED":
                raise RuntimeError("WORK_READ_FAILED: " + str(pre.get("error")))
            work = {"store": str(store), "state": pre["result"]}
        media = fixture["media"]
        paths = [media[name]["path"] for name in task.get("materials", [])]
        attachments = [media[name]["path"] for name in task.get("attachments", [])]
        brief, materials = (
            material_files.from_files(paths, folder / "intake" / "materials", tools, attachments=attachments)
            if paths or attachments
            else (None, [])
        )
    finally:
        rt.RUN_TRACE.reset(intake)
    spec = task_spec.compile_spec(task["utterance"], work={"exists": True} if work else None, brief=brief)
    pre_judgments, spec_errors, plan, plan_errors, run, blocked = [], [], None, [], None, None
    try:
        if spec["routing"]["decision"] == "disambiguate":
            spec, judged = resolve_scenario(spec, agent, work_exists=bool(work), materials=len(materials))
            pre_judgments.append(judged)
        task_spec.validate(spec)
    except plan_compile.CompileError as exc:
        blocked = {"code": exc.code, "question": exc.question}
    except ValueError as exc:
        spec_errors.append(str(exc))
    template = None
    procedure = task.get("procedure")
    if blocked is None and not spec_errors:
        try:
            template = "procedure/" + procedure if procedure else plan_compile.template_for(spec, work)
        except plan_compile.CompileError as exc:
            blocked = {"code": exc.code, "question": exc.question}
    profile = acceptance.load_profile(
        task.get("profile") or ("local-revision" if template == "local-revision" else "fast-path")
    )
    if blocked is None and not spec_errors:
        planning = rt.RUN_TRACE.set({"trace_id": trace_id, "node_id": "planning"})
        try:
            if procedure:
                plan = planners[procedure](
                    task,
                    spec,
                    fixture=fixture,
                    work=work,
                    materials=materials,
                    agent=agent,
                    folder=folder / "planning",
                    tools=tools,
                    trace_id=trace_id,
                    profile=profile,
                )
            else:
                plan = plan_compile.compile_plan(
                    spec, trace_id=trace_id, work=work, materials=materials, profile=profile
                )
        except plan_compile.CompileError as exc:
            blocked = {"code": exc.code, "question": exc.question}
        finally:
            rt.RUN_TRACE.reset(planning)
    record = {
        "schema": "vertical-task-record/1",
        "task_id": task["id"],
        "trace_id": trace_id,
        "utterance": task["utterance"],
        "spec": spec,
        "spec_digest": rt.fingerprint(spec),
        "pre_judgments": pre_judgments,
        "blocked": blocked,
        "fixture": {"version": fixture["work"]["version"], "document_sha256": fixture["work"]["document_sha256"]},
    }
    rt.write_json(folder / "task.json", record)
    if plan is not None:
        plan_errors = bridge.plan_check.check(plan)
        if not plan_errors:
            run = (executor or bridge.executor.execute)(plan, folder / "run", tools, judge=agent)
    report = acceptance.build_report(
        task_id=task["id"],
        spec=spec,
        plan=plan,
        plan_errors=plan_errors,
        run=run,
        profile=profile,
        spec_errors=spec_errors,
        knobs={"judge": agent.name, "template": template},
        downgrades=(plan or {}).get("downgrades", []),
    )
    if plan is None and report["trace_id"] is None:
        report["trace_id"] = trace_id
    report["cost"]["scripted_judgments"] += len(pre_judgments)
    report_problems = acceptance.check_report(report)
    reply = acceptance.reply_from_report(report)
    a6 = acceptance.gate_a6(reply, report)
    report["gates"]["A6"] = a6
    rt.write_json(folder / "acceptance-report.json", report)
    (folder / "reply.txt").write_text(reply + "\n", encoding="utf-8")
    measuring = rt.RUN_TRACE.set({"trace_id": trace_id, "node_id": "expectations"})
    try:
        expectations = check_expectations(task, run, folder / "expect", tools, rt, pre_judgments=len(pre_judgments))
        if answers is not None:
            expectations += answers(task, run, fixture, folder / "answers", tools)
    finally:
        rt.RUN_TRACE.reset(measuring)
    untouched = fixtures.unchanged(fixture)
    linkage = check_linkage(folder, record, plan, run, report)
    wanted = task.get("expect", {}).get("status", acceptance.PASSED)
    passed = (
        report["status"] == wanted
        and not report_problems
        and a6["status"] == "passed"
        and all(r["status"] == "passed" for r in expectations)
        and untouched["ok"]
        and linkage["status"] == "passed"
    )
    outputs, pictures = _output_hashes(run, tools)
    outcome = {
        "template": template,
        "status": report["status"],
        "blocked": blocked,
        "gates": {k: v["status"] for k, v in report["gates"].items()},
        "judgments": [j["answer"] for j in pre_judgments] + [j["answer"] for j in (run or {}).get("judgments", [])],
        "plan": _normalized({k: v for k, v in (plan or {}).items() if k != "trace_id"}, folder, trace_id),
        "committed_document_sha256": ((run or {}).get("outputs", {}).get("readback", {}).get("state") or {}).get(
            "document_sha256"
        ),
        "outputs": outputs,
        "expectations": [(r["id"], r["status"], r.get("found")) for r in expectations],
    }
    attempt = {
        "schema": ATTEMPT_SCHEMA,
        "task_id": task["id"],
        "trace_id": trace_id,
        "passed": passed,
        "status": report["status"],
        "expected_status": wanted,
        "report_problems": report_problems,
        "a6": a6["status"],
        "expectations": expectations,
        "fixture_unchanged": untouched,
        "linkage": linkage,
        "replay_digest": rt.fingerprint(outcome),
        "pictures": pictures,
        "calls": {
            "judgments": report["cost"]["scripted_judgments"],
            "agent_calls": len(agent.calls),
            "runtime_operations": report["cost"]["runtime_operations"],
            "tool_calls": report["cost"]["tool_calls"],
            "model_calls": 0,
        },
        "wall_seconds": round(time.monotonic() - started, 3),
        "failed_node": (run or {}).get("failed_node"),
        "error": next((n.get("error") for n in (run or {}).get("nodes", []) if n.get("error")), None),
    }
    rt.write_json(folder / "attempt.json", attempt)
    (folder / "outcome.json").write_text(
        json.dumps(outcome, ensure_ascii=False, indent=1, sort_keys=True), encoding="utf-8"
    )
    return attempt


# ---------------------------------------------------------------- batch


def load_tasks(path):
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("schema") != TASKS_SCHEMA:
        raise ValueError("TASKS_SCHEMA_UNSUPPORTED")
    ids = [t["id"] for t in data["tasks"]]
    if len(ids) != len(set(ids)):
        raise ValueError("TASK_ID_DUPLICATE")
    return data


EVIDENCE = (
    "synthetic fixture; scripted agent; program gates only (A5 content checks where the acceptance "
    "profile makes them blocking; no viewing or listening)"
)


def run_batch(
    tasks,
    out,
    *,
    repeat=3,
    only=None,
    tools=None,
    log=print,
    build=None,
    planners=None,
    answers=None,
    trace_prefix="vs",
    evidence=EVIDENCE,
    executor=None,
):
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    tools = tools or runtime_bridge.tools()
    started = time.monotonic()
    fixture = (build or fixtures.build)(out / "fixture", tools)
    run_id = runtime_bridge.load().rt.fingerprint({"out": str(out), "at": time.time()})[:12]
    results = []
    for task in tasks["tasks"]:
        if only and task["id"] not in only:
            continue
        attempts = []
        for n in range(1, repeat + 1):
            attempt = run_attempt(
                task,
                fixture,
                out / "tasks" / task["id"] / f"attempt-{n}",
                tools,
                trace_id=f"{trace_prefix}-{run_id}-{task['id']}-{n}",
                planners=planners,
                answers=answers,
                executor=executor(out, task, n) if executor else None,
            )
            attempts.append(attempt)
            log(
                f"{task['id']} #{n}: {'PASS' if attempt['passed'] else 'FAIL'} {attempt['status']} "
                f"{attempt['wall_seconds']}s" + (f" {attempt['error']}" if attempt.get("error") else "")
            )
        digests = {a["replay_digest"] for a in attempts}
        picture = {"compared": 0, "identical": 0, "within": 0, "within_tolerance": True, "max_frame_mean_abs": 0.0}
        for later in attempts[1:]:
            for key, path in attempts[0]["pictures"].items():
                if key not in later["pictures"]:
                    picture["within_tolerance"] = False
                    continue
                diff = picture_difference(tools, path, later["pictures"][key])
                picture["compared"] += 1
                picture["identical"] += diff["identical"]
                picture["within"] += diff["within_tolerance"]
                picture["within_tolerance"] &= diff["within_tolerance"]
                picture["max_frame_mean_abs"] = max(
                    picture["max_frame_mean_abs"], diff.get("max_frame_mean_abs", float("inf"))
                )
        folder = out / "tasks" / task["id"]
        results.append(
            {
                "id": task["id"],
                "suite": task["suite"],
                "utterance": task["utterance"],
                "pass_k": all(a["passed"] for a in attempts),
                "pass_at_k": any(a["passed"] for a in attempts),
                "passes": sum(a["passed"] for a in attempts),
                "replay_identical": len(digests) == 1,
                "replay_digest": sorted(digests),
                "picture_replay": picture,
                "reports": sum(
                    (folder / f"attempt-{n}" / "acceptance-report.json").is_file() for n in range(1, repeat + 1)
                ),
                "over_reports": sum(bool(a["report_problems"]) for a in attempts),
                "a6_failures": sum(a["a6"] != "passed" for a in attempts),
                "linkage_failures": sum(a["linkage"]["status"] != "passed" for a in attempts),
                "calls": attempts[0]["calls"],
                "wall_seconds": [a["wall_seconds"] for a in attempts],
                "statuses": [a["status"] for a in attempts],
            }
        )
    suites = {}
    for r in results:
        s = suites.setdefault(
            r["suite"],
            {
                "tasks": 0,
                "attempts": 0,
                "pass_k": 0,
                "pass_at_k": 0,
                "replay_identical": 0,
                "pictures_compared": 0,
                "pictures_identical": 0,
                "pictures_within_tolerance": 0,
                "max_frame_mean_abs": 0.0,
                "reports": 0,
                "over_reports": 0,
                "a6_failures": 0,
                "linkage_failures": 0,
                "judgments": 0,
                "runtime_operations": 0,
                "tool_calls": 0,
                "wall_seconds": 0.0,
            },
        )
        s["tasks"] += 1
        s["attempts"] += repeat
        s["pass_k"] += r["pass_k"]
        s["pass_at_k"] += r["pass_at_k"]
        s["replay_identical"] += r["replay_identical"]
        s["pictures_compared"] += r["picture_replay"]["compared"]
        s["pictures_identical"] += r["picture_replay"]["identical"]
        s["pictures_within_tolerance"] += r["picture_replay"]["within"]
        s["max_frame_mean_abs"] = max(s["max_frame_mean_abs"], r["picture_replay"]["max_frame_mean_abs"])
        for key in ("reports", "over_reports", "a6_failures", "linkage_failures"):
            s[key] += r[key]
        for key in ("judgments", "runtime_operations", "tool_calls"):
            s[key] += r["calls"][key]
        s["wall_seconds"] = round(s["wall_seconds"] + sum(r["wall_seconds"]), 3)
    summary = {
        "schema": SUMMARY_SCHEMA,
        "k": repeat,
        "fixture": {
            "version": fixture["work"]["version"],
            "document_sha256": fixture["work"]["document_sha256"],
            "files": len(fixture["hashes"]),
        },
        "fixture_unchanged_at_end": fixtures.unchanged(fixture)["ok"],
        "suites": {
            k: {
                **v,
                f"pass^{repeat}": round(v["pass_k"] / v["tasks"], 3),
                f"pass@{repeat}": round(v["pass_at_k"] / v["tasks"], 3),
            }
            for k, v in suites.items()
        },
        "tasks": results,
        "wall_seconds": round(time.monotonic() - started, 3),
        "model_calls": 0,
        "picture_tolerance": {"max_frame_mean_abs": PICTURE_FRAME_MEAN_ABS_TOLERANCE, "scale": "rgb24 0-255"},
        "evidence": evidence,
    }
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    return summary
