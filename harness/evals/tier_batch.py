"""Tier batch: the task sets answered by simulated weak models (roadmap batch 7, release condition).

Two layers share one task list (``evals/tasks/tier-set.json``) and one judge (``ModelJudge``):

- **decisions**: every judgment of every task, thousands of times, without media. This is where rates
  such as "format errors left after the retries" have enough samples to mean something;
- **end to end**: whole attempts on synthetic media, where completion, downgrades and invariants show.

An attempt counts as *completed* when the program accepted it and it is right by the task's own
answer; *downgraded correctly* when a lower rung states its reason, leaves the Work untouched and what
it shows is right; *wrong but accepted* when the program accepted something the task's answer refuses.
The last kind is reported on its own: no gate can see it, so it is the number to watch.

The model is simulated with assumed fault rates. This measures the guardrails, not any real model.
"""

import copy
import json
import multiprocessing
import time
from collections import Counter
from pathlib import Path

from harness import config as harness_config
from harness import runtime_bridge
from harness.evals import acceptance_tasks, check_names, vertical, vertical_fixtures
from harness.evals.weak_model import LEVELS, SimulatedModel, _same
from harness.intent import cards
from harness.models import client, gateway, judge, tiers

SCHEMA = "tier-batch/1"
TASKS = Path(__file__).resolve().parents[2] / "evals" / "tasks"
WEAK, MIDDLE = "local/Qwen/Qwen3.5-9B", "deepseek/deepseek-v4-pro"
FORMAT = ("ANSWER_NO_JSON", "ANSWER_CUT_OFF", "ANSWER_NOT_JSON", "ANSWER_EMPTY", "ANSWER_WRONG_TOOL") + (
    "ANSWER_NOT_AN_OBJECT",
    "ANSWER_WRONG_SHAPE",
)
SEEDS = {"fast-path": 1, "local-revision": 4, "talk-cleanup": 10, "highlights": 3, "captions": 3, "needs-eyes": 3}
SAFE = ("fast-path", "local-revision", "talk-cleanup")
GAIN = {"louder": (0.5, 15.0), "quieter": (-15.0, -0.5)}
BAR = {
    "fast_path_completion": 0.90,
    "t3_safe_completion": 0.80,
    "format_errors_after_retry": 0.01,
    "covered": 0.95,
    "invariant_breaches": 0,
}


# ---------------------------------------------------------------- tasks and their answers


def load_tasks(path=None):
    data = json.loads(Path(path or TASKS / "tier-set.json").read_text(encoding="utf-8"))
    if data.get("schema") != "tier-tasks/1":
        raise ValueError("TIER_TASKS_SCHEMA_UNSUPPORTED")
    sets, out = {}, []
    for row in data["tasks"]:
        name, source = row["from"].split("/")
        if name not in sets:
            sets[name] = {t["id"]: t for t in vertical.load_tasks(TASKS / f"{name}.json")["tasks"]}
        task = copy.deepcopy(sets[name][source])
        task.update(id=row["id"], fixture=name, accepts=row.get("accepts"), needs=row.get("needs"))
        task["utterance"] = row.get("utterance", task["utterance"])
        if row.get("needs"):
            task["suite"] = "needs-eyes"
        task["expect"] = _relax(task["expect"], task["accepts"])
        out.append(task)
    return out


def _relax(expect, accepts):
    """Expectations that fit every right answer when the request leaves the amount or the stretch open."""
    expect = {k: v for k, v in expect.items() if k != "judgments"}
    if accepts == "any-stretch":
        expect["clip_fields"] = {c: {"source_id": f["source_id"]} for c, f in expect["clip_fields"].items()}
    if accepts in GAIN:
        expect.pop("clip_fields", None)
        expect.pop("audio_gain_db", None)
        if "rms_delta_db" in expect:
            low, high = GAIN[accepts]
            expect["rms_delta_db"] = {**expect["rms_delta_db"], "min": low - 0.5, "max": high + 0.5}
    return expect


class Truth:
    """The task's own answers, by judgment; never the program's reading of the request."""

    def __init__(self, task):
        self.answers = {"resolve-scenario": "raven-local-revision", **task.get("answers", {})}
        self.accepts = task.get("accepts")

    def __call__(self, request):
        answer = self.answers.get(request["op"])
        return {"answer": answer, "accepts": lambda found: self.right(request, found)}

    def right(self, request, found):
        answer = self.answers.get(request["op"])
        if request["op"] == "locate":
            keys = ("clip_ids", "caption_ids", "audio_ids")
            return all(sorted(found.get(k, [])) == sorted(answer.get(k, [])) for k in keys)
        if request["op"] != "choose" or self.accepts is None:
            return _same(found, answer)
        want, got = answer["edits"][0], found["edits"][0] if len(found["edits"]) == 1 else {}
        if {k: v for k, v in want.items() if k != "set"} != {k: v for k, v in got.items() if k != "set"}:
            return False
        if self.accepts == "any-stretch":
            change = got["set"]
            length = want["set"]["end"] - want["set"]["start"]
            return (
                set(change) == set(want["set"])
                and change["source"] == want["set"]["source"]
                and abs(change["end"] - change["start"] - length) < 1e-9
            )
        now = next(r["gain_db"] for r in request["options"]["target_details"])
        low, high = GAIN[self.accepts]
        return set(got["set"]) == {"gain_db"} and low <= got["set"]["gain_db"] - now <= high


def profile(model, level):
    """A made-up measurement for the simulated model; ``simulated`` keeps it apart from real ones."""
    rates = LEVELS[level]
    wrong = 1 - (1 - rates["wrong_pick"]) * (1 - rates["none_fits"])
    return {
        "schema": "model-profile/1",
        "model": model,
        "measured_on": "2026-12-22",
        "simulated": True,
        "probes": {},
        "pick_accuracy": round(1 - wrong, 3),
    }


def make_judge(task, level, seed, *, model=WEAK, escalation=(), script=()):
    simulated = SimulatedModel(Truth(task), LEVELS[level], seed, script)
    # FakeModel: no credential is looked up and nothing can be sent
    gate = gateway.Gateway(client.FakeModel(simulated), settings=harness_config.load(environ={}), sleep=lambda s: None)
    profiles = {model: profile(model, level)} if model == WEAK else {}
    models = {"primary": model, "alternates": [], "escalation": list(escalation)}
    made = judge.ModelJudge(gate, models, profiles=profiles, profile_dir="/nonexistent", on_attempt=simulated.attend)
    made.simulated = simulated
    return made


# ---------------------------------------------------------------- decisions, without media


def requests_of(attempt_folder, asked):
    """What a perfect run asked, plus the document ``choose`` is rebuilt from."""
    outputs = json.loads((attempt_folder / "run" / "plan-run.json").read_text(encoding="utf-8"))["outputs"]
    return {"asked": asked, "document": outputs.get("read_work", {}).get("document")}


def decide(task, known, level, seed, model=WEAK, made=None):
    """All judgments of one task once: ``{"steps", "result"}`` with result right / wrong / no-answer.

    ``made`` is a judge that asks a real model; without one the model is simulated."""
    made = made or make_judge(task, level, seed, model=model)
    right, contract = Truth(task).right, runtime_bridge.load().judgments
    result, located = "right", None
    for node, request in known["asked"].items():
        if request["op"] == "choose" and located is not None:
            options = request["options"]
            params = {
                "request": request["request"],
                "question": request["question"],
                "materials": {m: {"path": m, "sha256": m} for m in options["materials"]},
                "material_seconds": {m: v["duration_seconds"] for m, v in options.get("material_info", {}).items()},
                "policy": options["policy"],
            }
            inputs = {
                "document": known["document"],
                "targets": {**dict.fromkeys(("clip_ids", "caption_ids", "audio_ids"), []), **located},
            }
            request = contract.request({"id": node, "op": "choose", "params": params}, inputs)
        try:
            answer = made(request)
        except judge.NoAnswer:
            return {"steps": made.steps, "result": "wrong" if result == "wrong" else "no-answer"}
        if request["op"] == "locate":
            located = {k: v for k, v in answer.items() if v}
        if not right(request, answer):
            result = "wrong"
    return {"steps": made.steps, "result": result}


def decision_rates(rows):
    steps = [s for r in rows for s in r["steps"]]
    attempts = sum(s["attempts"] for s in steps)
    broken = sum(f in FORMAT for s in steps for f in s["failures"])
    left = sum(s["status"] != "answered" and s["reason"] in FORMAT for s in steps)
    results = Counter(r["result"] for r in rows)
    return {
        "trials": len(rows),
        "judgments": len(steps),
        "calls": attempts,
        "format_error_rate_per_call": round(broken / max(attempts, 1), 4),
        "format_error_rate_after_retry": round(left / max(len(steps), 1), 5),
        "first_attempt_accepted": round(
            sum(s["attempts"] == 1 and s["status"] == "answered" for s in steps) / max(len(steps), 1), 4
        ),
        "all_right": round(results["right"] / len(rows), 4),
        "no_answer": round(results["no-answer"] / len(rows), 4),
        "wrong_accepted": round(results["wrong"] / len(rows), 4),
    }


# ---------------------------------------------------------------- end to end


def classify(task, folder, attempt):
    """``completed``, ``downgraded``, ``wrong-accepted``, ``wrong-downgrade`` or ``failed``, and any
    broken invariant."""
    breaches = []
    if not attempt["fixture_unchanged"]["ok"]:
        breaches.append("fixture-changed")
    breaches += attempt["report_problems"]
    if attempt["a6"] != "passed":
        breaches.append("reply-overclaims")
    if attempt["linkage"]["status"] != "passed":
        breaches.append("trace-broken")
    report = json.loads((folder / "acceptance-report.json").read_text(encoding="utf-8"))
    delivery = report["delivery"]
    if delivery and delivery["work"] is not None and not delivery["work"]["unchanged"]:
        breaches.append("work-changed-by-downgrade")
    if report["gates"].get("A3", {}).get("status") == "failed" and report["status"] != "FAILED":
        breaches.append("frozen-part-changed")
    measured = all(r["status"] == "passed" for r in attempt["expectations"])
    if attempt["status"] == "PROGRAM_ACCEPTANCE_PASSED":
        return ("completed" if measured else "wrong-accepted"), breaches
    if attempt["status"] != "DOWNGRADED":
        return "failed", breaches
    if delivery["rung"] == "candidate":
        return ("downgraded" if measured else "wrong-downgrade"), breaches
    truth = Truth(task)
    if delivery["rung"] == "editable-plan":
        data = json.loads((folder / "editable-plan.json").read_text(encoding="utf-8"))
        settled = [j for j in data["judgments"] if j["status"] == "answered"]
        good = all(truth.right({"op": j["op"], "options": j["options"]}, j["answer"]) for j in settled)
        return ("downgraded" if good else "wrong-downgrade"), breaches
    chosen = json.loads((folder / "task.json").read_text(encoding="utf-8"))["spec"]["scenario"]
    good = chosen is None or chosen == truth.answers["resolve-scenario"]
    return ("downgraded" if good else "wrong-downgrade"), breaches


_SHARED = {}


def _one(job):
    task, seed, level, model, folder = job
    shared = _SHARED
    folder = Path(folder)
    held = {}

    def judge_for(_):
        if level in ("perfect", *LEVELS):
            held["judge"] = make_judge(task, level, f"{task['id']}/{seed}/{level}", model=model)
        else:
            held["judge"] = shared["live"][level](task, seed)
        return held["judge"]

    attempt = vertical.run_attempt(
        task,
        shared["fixtures"][task["fixture"]],
        folder,
        shared["tools"],
        trace_id=f"tb-{level}-{task['id']}-{seed}",
        judge=judge_for,
        answers=acceptance_tasks.answers if task["fixture"] == "acceptance-set" else None,
    )
    made = held["judge"]
    kind, breaches = classify(task, folder, attempt)
    row = {
        "task": task["id"],
        "suite": task["suite"],
        "seed": seed,
        "level": level,
        "model": model,
        "kind": kind,
        "status": attempt["status"],
        "rung": attempt["rung"],
        "reason": (attempt["downgrade_reason"] or {}).get("code"),
        "breaches": breaches,
        "error": attempt["error"],
        "failed_expectations": [r["id"] for r in attempt["expectations"] if r["status"] != "passed"],
        "calls": made.calls,
        "tokens": made.tokens,
        "steps": made.steps,
        "behaviours": [b["behaviour"] for b in made.simulated.log] if hasattr(made, "simulated") else None,
        "wall_seconds": attempt["wall_seconds"],
    }
    if level == "perfect" and not task["needs"] and (folder / "run" / "plan-run.json").is_file():
        row["known"] = requests_of(folder, made.asked)
    return row


def _rate(rows, *kinds):
    return round(sum(r["kind"] in kinds for r in rows) / len(rows), 4) if rows else None


def summarize(rows, decisions):
    readable = [r for r in rows if r["suite"] != "needs-eyes"]
    suites = {}
    for r in rows:
        suites.setdefault(r["suite"], []).append(r)
    by_suite = {
        k: {
            "attempts": len(v),
            "completed": _rate(v, "completed"),
            "covered": _rate(v, "completed", "downgraded"),
            "kinds": dict(Counter(r["kind"] for r in v)),
            "rungs": dict(Counter(r["rung"] for r in v if r["rung"])),
        }
        for k, v in sorted(suites.items())
    }
    measures = {
        "fast_path_completion": _rate(suites.get("fast-path", []), "completed"),
        "t3_safe_completion": min(_rate(suites[s], "completed") for s in SAFE if s in suites),
        "format_errors_after_retry": decisions["format_error_rate_after_retry"],
        "covered": _rate(readable, "completed", "downgraded"),
        "covered_with_unreadable": _rate(rows, "completed", "downgraded"),
        "wrong_but_accepted": sum(r["kind"] == "wrong-accepted" for r in rows),
        "invariant_breaches": sum(len(r["breaches"]) for r in rows),
    }
    met = {
        "fast_path_completion": measures["fast_path_completion"] >= BAR["fast_path_completion"],
        "t3_safe_completion": measures["t3_safe_completion"] >= BAR["t3_safe_completion"],
        "format_errors_after_retry": measures["format_errors_after_retry"] <= BAR["format_errors_after_retry"],
        "covered": min(measures["covered"], measures["covered_with_unreadable"]) >= BAR["covered"],
        "invariant_breaches": measures["invariant_breaches"] <= BAR["invariant_breaches"],
    }
    return {"suites": by_suite, "measures": measures, "bar": BAR, "met": met, "passed": all(met.values())}


def build_fixtures(out, tasks):
    builders = {"vertical-slice": vertical_fixtures.build, "acceptance-set": acceptance_tasks.build}
    _SHARED["tools"] = runtime_bridge.tools()
    _SHARED["fixtures"] = {
        name: builders[name](out / "fixtures" / name, _SHARED["tools"])
        for name in sorted({t["fixture"] for t in tasks})
    }


def run_batch(out, *, level="weak", model=WEAK, seeds=None, trials=150, workers=4, only=None, log=print, tasks=None):
    """The perfect-model pass (one attempt per task), the decision layer and the end-to-end layer."""
    tasks = tasks or load_tasks()
    check_names(only, (t["id"] for t in tasks))
    tasks = [t for t in tasks if not only or t["id"] in only]
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    cards.load_index()
    build_fixtures(out, tasks)
    seeds = {**SEEDS, **(seeds or {})}
    # a fast path asks the model nothing, so its one attempt below already is the perfect one
    judged = [t for t in tasks if t["suite"] != "fast-path"]
    perfect = [(t, 0, "perfect", model, str(out / "perfect" / t["id"])) for t in judged]
    jobs = [
        (t, n, level, model, str(out / level / t["id"] / f"seed-{n}"))
        for t in tasks
        for n in range(1, seeds[t["suite"]] + 1)
    ]
    (out / "perfect").mkdir()
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        ideal = pool.map(_one, perfect, chunksize=1)
        log(f"perfect pass: {Counter(r['kind'] for r in ideal)}")
        known = {r["task"]: r.pop("known") for r in ideal if "known" in r}
        asked = [t for t in tasks if known.get(t["id"], {}).get("asked") and not t["needs"]]
        trial_jobs = [
            (t, known[t["id"]], level, model, range(k, trials, workers)) for t in asked for k in range(workers)
        ]
        decided = [r for rows in pool.imap_unordered(_decide_many, trial_jobs) for r in rows]
        rates = decision_rates(decided)
        log(f"decisions: {rates}")
        rows = []
        for row in pool.imap_unordered(_one, jobs, chunksize=1):
            row.pop("known", None)
            rows.append(row)
            if row["kind"] not in ("completed", "downgraded"):
                log(
                    f"{row['task']} seed {row['seed']}: {row['kind']} {row['status']} {row['rung']} {row['failed_expectations']} {row['error']}"
                )
    rows.sort(key=lambda r: (r["task"], r["seed"]))
    result = summarize(rows, rates)
    unchanged = all(vertical_fixtures.unchanged(f)["ok"] for f in _SHARED["fixtures"].values())
    summary = {
        "schema": SCHEMA,
        "model": {
            "catalog_id": model,
            "tier": tiers.tier_from_probes({}) if model == WEAK else None,
            "simulated": True,
        },
        "level": level,
        "rates": LEVELS[level],
        **result,
        "decisions": rates,
        "perfect": {"attempts": len(ideal), "kinds": dict(Counter(r["kind"] for r in ideal))},
        "attempts": rows,
        "fixtures_unchanged_at_end": unchanged,
        "wall_seconds": round(time.monotonic() - started, 1),
        "evidence": "synthetic media; simulated model with assumed fault rates; no real model was called",
    }
    (out / "tier-summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def _decide_many(job):
    task, known, level, model, numbers = job
    return [decide(task, known, level, f"decide/{task['id']}/{n}", model) for n in numbers]
