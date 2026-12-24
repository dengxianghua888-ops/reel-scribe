#!/usr/bin/env python3
"""Blind annotation sheets for the routing set, and Cohen's kappa between two annotators.

  python3 evals/routing/annotate.py sheet --annotator A --out sheet-A.csv
  python3 evals/routing/annotate.py kappa sheet-A.csv sheet-B.csv

The sheet hides the design category and uses a per-annotator order, so neither the
author's bucket nor the other annotator's order steers a label. Kappa is reported per
field; the set is usable for E1 only when every field reaches 0.70 (evals/README.md).
"""

import argparse
import csv
import hashlib
import json
import random
import sys
from collections import Counter
from pathlib import Path

CASES = Path(__file__).resolve().parents[1] / "query-cases.jsonl"
LABELS = ("delivery_mode", "scenario", "skills", "should_ask", "missing", "refusal", "frozen", "confidence")
KAPPA_FIELDS = ("delivery_mode", "scenario", "should_ask", "refusal")
THRESHOLD = 0.70


def load_cases(path=CASES):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def sheet_rows(cases, annotator):
    seed = int(hashlib.sha256(annotator.encode("utf-8")).hexdigest()[:16], 16)
    order = list(cases)
    random.Random(seed).shuffle(order)
    return [
        {
            "id": c["id"],
            "query": c["query"],
            "context": json.dumps(c["context"], ensure_ascii=False),
            **{label: "" for label in LABELS},
        }
        for c in order
    ]


def write_sheet(rows, out):
    with open(out, "w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=["id", "query", "context", *LABELS])
        writer.writeheader()
        writer.writerows(rows)


def read_labels(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {row["id"]: row for row in csv.DictReader(f)}


def normalise(value):
    return (value or "").strip().lower()


def cohen_kappa(a, b):
    if len(a) != len(b) or not a:
        raise ValueError("KAPPA_NEEDS_PAIRED_LABELS")
    n = len(a)
    observed = sum(x == y for x, y in zip(a, b)) / n
    ca, cb = Counter(a), Counter(b)
    expected = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / (n * n)
    if expected == 1:
        return 1.0
    return (observed - expected) / (1 - expected)


def kappa_report(sheet_a, sheet_b):
    a, b = read_labels(sheet_a), read_labels(sheet_b)
    ids = sorted(set(a) & set(b))
    report = {
        "items": len(ids),
        "missing_in_a": sorted(set(b) - set(a)),
        "missing_in_b": sorted(set(a) - set(b)),
        "fields": {},
        "disagreements": [],
    }
    for field in KAPPA_FIELDS:
        xa = [normalise(a[i][field]) for i in ids]
        xb = [normalise(b[i][field]) for i in ids]
        unlabelled = sum(not x or not y for x, y in zip(xa, xb))
        report["fields"][field] = {"kappa": round(cohen_kappa(xa, xb), 3), "unlabelled": unlabelled}
        report["disagreements"] += [{"id": i, "field": field, "a": x, "b": y} for i, x, y in zip(ids, xa, xb) if x != y]
    ok = (
        not report["missing_in_a"]
        and not report["missing_in_b"]
        and all(v["kappa"] >= THRESHOLD and v["unlabelled"] == 0 for v in report["fields"].values())
    )
    report["usable"] = ok
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sheet")
    s.add_argument("--annotator", required=True)
    s.add_argument("--out", required=True)
    s.add_argument("--cases", default=str(CASES))
    k = sub.add_parser("kappa")
    k.add_argument("sheet_a")
    k.add_argument("sheet_b")
    args = ap.parse_args(argv)
    if args.cmd == "sheet":
        write_sheet(sheet_rows(load_cases(args.cases), args.annotator), args.out)
        return 0
    report = kappa_report(args.sheet_a, args.sheet_b)
    print(json.dumps(report, ensure_ascii=False, indent=1))
    return 0 if report["usable"] else 1


if __name__ == "__main__":
    sys.exit(main())
