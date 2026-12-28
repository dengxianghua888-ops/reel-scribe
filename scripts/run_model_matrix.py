#!/usr/bin/env python3
"""Measure real models: routing (X1), the three entries, capability probes, guardrail groups (X2, X3) and whole tasks.

    python3 scripts/run_model_matrix.py --out /tmp/matrix --limit 10 --model deepseek/deepseek-flash --part probes

Every part is resumable: replies are kept in ``--out`` and not asked for twice. ``--limit`` is a hard cap
in CNY over everything in that folder, counted at the ceiling prices in ``harness/evals/live.py``. Keys
come from the environment (docs/architecture-v3/07); ``--dry-run`` shows the size of a part and sends
nothing. Preregistrations: evals/prereg/X-batch8.md and X-batch8-openai.md; for ``--part entries``,
evals/prereg/entry-choice.md.
"""

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from harness import config as harness_config  # noqa: E402
from harness.evals import entry_choice, live, matrix, probes, routing_live  # noqa: E402

PARTS = ("routing", "entries", "probes", "decisions", "tasks")


def routing(args, meter, gate, log):
    entries = args.part == "entries"
    rows = routing_live.entry_cases() if entries else routing_live.cases()
    if args.cases:
        rows = routing_live.fewer(rows, args.cases)
    out = {}
    for group in args.groups or (entry_choice.STAGE_ONE if entries else routing_live.GROUPS):
        done = routing_live.run_group(
            group,
            rows,
            chat=lambda request: gate.chat(request, ["utterance"]),
            make_judge=routing_live.judge_factory(gate, args.model),
            model=args.model,
            effort=args.effort,
            workers=args.workers,
        )
        out[group] = {"summary": routing_live.summarize(done), "rows": done}
        log(f"{args.model} {group}: {out[group]['summary']['overall']} errors {out[group]['summary']['errors']}")
    return out


def decisions(args, meter, gate, log):
    path = meter.folder / "questions.json"
    if not path.is_file():
        path.write_text(json.dumps(matrix.questions(meter.folder / "questions"), ensure_ascii=False), encoding="utf-8")
    known = json.loads(path.read_text(encoding="utf-8"))
    if args.cases:
        known = dict(list(known.items())[: args.cases])
    groups = args.groups or matrix.GROUPS
    rows = matrix.decisions(meter, gate, args.model, known, groups=groups, trials=args.trials, workers=args.workers)
    out = {"summary": matrix.summarize(rows), "rows": rows}
    pairs = [("default", "off"), ("pick", "default"), ("quick", "default")]
    out["paired"] = {f"{a}-{b}": matrix.compare(rows, a, b) for a, b in pairs if a in groups and b in groups}
    log(json.dumps({"summary": out["summary"], "paired": out["paired"]}, ensure_ascii=False, indent=1))
    return out


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--out", required=True, help="run folder; keep it outside the repository")
    parser.add_argument("--limit", type=float, required=True, help="hard cap in CNY for the whole folder")
    parser.add_argument("--model", required=True)
    parser.add_argument("--part", choices=PARTS, required=True)
    parser.add_argument("--groups", nargs="*")
    parser.add_argument("--only", nargs="*", help="probe names or task ids")
    parser.add_argument("--effort", default="high")
    parser.add_argument("--trials", type=int, default=2)
    parser.add_argument("--cases", type=int, help="use only this many cases")
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--timeout", type=float, default=300, help="seconds per request; a lost one is still charged")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    log = lambda line: print(line, flush=True)  # noqa: E731
    if args.dry_run:
        log(
            json.dumps(
                {
                    "routing_cases": len(routing_live.cases()),
                    "entry_cases": len(routing_live.entry_cases()),
                    "probes": {k: len(f()) for k, f in probes.SUITE.items()},
                }
            )
        )
        return 0
    meter = live.Meter(args.out, args.limit, timeout=args.timeout)
    settings = harness_config.load()
    gate = live.gate(meter, settings)
    before = meter.spent()
    if args.part in ("routing", "entries"):
        result = routing(args, meter, gate, log)
    elif args.part == "probes":
        result = probes.run(
            args.model,
            lambda request: gate.chat(request, ["utterance"]),
            only=args.only,
            effort=args.effort,
            workers=args.workers,
            log=log,
        )
    elif args.part == "decisions":
        result = decisions(args, meter, gate, log)
    else:
        folder = meter.folder / f"tasks-{args.model.replace('/', '-')}"
        result = matrix.end_to_end(folder, meter, lambda: live.gate(meter, settings), args.model, only=args.only)
        log(json.dumps({k: v for k, v in result.items() if k != "attempts"}, ensure_ascii=False))
    name = "-".join([args.part, args.model.replace("/", "-"), *(args.groups or []), *(args.only or [])])
    path = meter.folder / f"{name}{f'-{args.cases}' if args.cases else ''}.json"
    path.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    after = meter.spent()
    log(
        json.dumps(
            {
                "result": str(path),
                "spent_cny_at_ceiling": after,
                "this_run": round(after.get("cny", 0) - before.get("cny", 0), 4),
            }
        )
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
