"""X2 and X3: the task set judged by a real model with its guardrails set in different ways (batch 8.3).

The questions, the answers and the judge are those of ``tier_batch``; only the model is real. One
group changes one thing:

- ``off``: the knobs of the strong tier, which is what "guardrails off" means here;
- ``default``: the knobs of the tier the model starts from;
- ``pick``: ``default`` plus numbered choices instead of free answers (K5);
- ``quick``: ``default`` with thinking turned off (K13).

``decisions`` repeats every judgment without media; ``end_to_end`` edits synthetic media with the
default knobs. Neither says anything about how a cut looks or sounds.
"""

import multiprocessing
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from harness.evals import check_names, live, tier_batch, vertical_fixtures
from harness.intent import cards
from harness.models import judge, tiers

GROUPS = ("off", "default", "pick", "quick")


def overrides(group, tier, config=None):
    """Knob values that make a model of this tier run as the group."""
    config = config or tiers.load()
    if group == "off":
        return {k: dict(config["knobs"][k]["T1"]) for k in ("K4", "K5", "K6", "K7", "K8", "K11", "K12")}
    if group == "pick":
        return {"K5": {"edits": "candidates"}}
    if group == "quick":
        return {"K13": {"judgment": "off", "format": "off"}}
    if group == "default":
        return {}
    raise ValueError("GROUP_UNKNOWN: " + group)


def make_judge(gate, model, group):
    """A judge that starts from the model's current tier and differs from it only by the group's knobs."""
    info = tiers.tier_of(model, doc=gate.doc)
    made = judge.ModelJudge(gate, {"primary": model})
    made.seat.knobs = tiers.knobs_for(info["tier"], {**info["overrides"], **overrides(group, info["tier"])})
    return made


def questions(folder, tasks=None, workers=4):
    """What a perfect run of every task asks: ``{task id: {"asked", "document"}}``. Renders media."""
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    tasks = [t for t in (tasks or tier_batch.load_tasks()) if t["suite"] != "fast-path" and not t["needs"]]
    cards.load_index()
    tier_batch.build_fixtures(folder, tasks)
    jobs = [(t, 0, "perfect", tier_batch.MIDDLE, str(folder / "perfect" / t["id"])) for t in tasks]
    (folder / "perfect").mkdir()
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        rows = pool.map(tier_batch._one, jobs, chunksize=1)
    return {r["task"]: r["known"] for r in rows if r["known"]["asked"]}


def decisions(meter, gate, model, known, *, groups=GROUPS, trials=2, workers=8):
    """Every judgment of every task, ``trials`` times per group."""
    tasks = {t["id"]: t for t in tier_batch.load_tasks()}
    jobs = [(g, tasks[name], n) for g in groups for name in sorted(known) for n in range(trials)]

    def one(job):
        group, task, n = job
        made = make_judge(gate, model, group)
        with meter.repetition(f"{group}/{task['id']}/{n}"):
            row = tier_batch.decide(task, known[task["id"]], "live", n, model, made)
        return {**row, "group": group, "task": task["id"], "trial": n, "tokens": made.tokens, "calls": made.calls}

    with ThreadPoolExecutor(workers) as pool:
        rows = list(pool.map(one, jobs))
    return rows


def summarize(rows):
    out = {}
    for group in dict.fromkeys(r["group"] for r in rows):
        mine = [r for r in rows if r["group"] == group]
        steps = [s for r in mine for s in r["steps"]]
        first = [s["attempts"] == 1 and s["status"] == "answered" for s in steps]
        out[group] = {
            "tasks_right": live.rate(r["result"] == "right" for r in mine),
            "wrong_accepted": sum(r["result"] == "wrong" for r in mine),
            "no_answer": sum(r["result"] == "no-answer" for r in mine),
            "judgments": len(steps),
            "first_attempt_accepted": live.rate(first),
            "failures": dict(Counter(f for s in steps for f in s["failures"])),
            "tokens_per_task": round(sum(r["tokens"] for r in mine) / len(mine), 1),
        }
    return out


def compare(rows, a, b):
    """Group ``a`` minus group ``b`` on the same tasks and trials."""
    right = {(r["group"], r["task"], r["trial"]): r["result"] == "right" for r in rows}
    keys = sorted({k[1:] for k in right})
    return live.paired([right[(a, *k)] for k in keys], [right[(b, *k)] for k in keys])


def end_to_end(folder, meter, make_gate, model, *, seeds=1, workers=4, only=None):
    """Whole attempts on synthetic media, one judge per attempt; the same checks as the tier batch."""
    tasks = tier_batch.load_tasks()
    check_names(only, (t["id"] for t in tasks))
    tasks = [t for t in tasks if not only or t["id"] in only]
    folder = Path(folder).resolve()
    folder.mkdir(parents=True, exist_ok=False)
    cards.load_index()
    tier_batch.build_fixtures(folder, tasks)
    tier_batch._SHARED["live"] = {"live": lambda task, seed: _in_repetition(meter, make_gate(), model, task, seed)}
    jobs = [(t, n, "live", model, str(folder / t["id"] / f"seed-{n}")) for t in tasks for n in range(1, seeds + 1)]
    with multiprocessing.get_context("fork").Pool(workers) as pool:
        rows = pool.map(tier_batch._one, jobs, chunksize=1)
    unchanged = all(vertical_fixtures.unchanged(f)["ok"] for f in tier_batch._SHARED["fixtures"].values())
    readable = [r for r in rows if r["suite"] != "needs-eyes"]
    return {
        "attempts": rows,
        "completed": live.rate(r["kind"] == "completed" for r in readable),
        "covered": live.rate(r["kind"] in ("completed", "downgraded") for r in rows),
        "kinds": dict(Counter(r["kind"] for r in rows)),
        "invariant_breaches": sum(len(r["breaches"]) for r in rows),
        "fixtures_unchanged": unchanged,
    }


def _in_repetition(meter, gate, model, task, seed):
    made = make_judge(gate, model, "default")
    ask = made.ask

    def asked(request, **options):
        with meter.repetition(f"e2e/{task['id']}/{seed}/{request['node_id']}"):
            return ask(request, **options)

    made.ask = asked
    return made
