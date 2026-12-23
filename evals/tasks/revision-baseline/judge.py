#!/usr/bin/env python3
"""Programmatic verdicts for the R0.7 revision baseline (eval-verdict/1).

A run passes when the head of its Work equals the expected revision of the v2 head
(compared semantically, so internal ids may differ), the change was committed, and
the v0-v2 history is intact. A locked violation is any change outside the task's
target: other clips (order or content), captions (including a per-cue style override),
music (including its fade envelope), caption style, the hand-written note, the earlier
history, or anything else in the document (canvas, fps, visual layers, other notes or
sections; `outside`). Other failure classes are left for human attribution.

  python3 evals/tasks/revision-baseline/judge.py runs/R0.7-.../runs.jsonl > verdicts.jsonl
"""

import copy
import json
import sqlite3
import sys
from fractions import Fraction
from pathlib import Path

TASKS = json.loads((Path(__file__).resolve().parent / "tasks.json").read_text(encoding="utf-8"))["tasks"]
TARGETS = {t["id"]: t["targets"] for t in TASKS}


def _clip(doc, cid):
    return next(c for c in doc["plan"]["clips"] if c["id"] == cid)


def expected(task_id, head, clip_09):
    """The revision a careful editor would commit for each task, applied to the v2 head."""
    doc = copy.deepcopy(head)
    clips = doc["plan"]["clips"]
    if task_id == "T01":
        _clip(doc, "c2")["gain_db"] = -3
    elif task_id in ("T02", "T10"):
        doc["plan"]["sources"]["clip09"] = dict(clip_09)
        target = _clip(doc, "c2" if task_id == "T02" else "c1")
        target.update(source_id="clip09", start=2 if task_id == "T02" else 0, end=4 if task_id == "T02" else 2)
    elif task_id == "T03":
        doc["audio_tracks"]["music"]["gain_db"] = -24
    elif task_id == "T04":
        doc["plan"]["clips"] = [c for c in clips if c["id"] != "c4"]
    elif task_id == "T05":
        _clip(doc, "c1")["end"] = 1.8
    elif task_id == "T06":
        _clip(doc, "c5")["mute"] = True
    elif task_id == "T07":
        doc["captions"]["cap2"]["text"] = "三点之前提交"
    elif task_id == "T08":
        _clip(doc, "c3")["gain_db"] = 0
    elif task_id == "T09":
        i, j = [k for k, c in enumerate(clips) if c["id"] in ("c3", "c4")]
        clips[i], clips[j] = clips[j], clips[i]
    else:
        raise KeyError(task_id)
    return doc


def _num(value):
    return round(float(Fraction(str(value))), 6)


def _whole(value):
    """A nested value compared whole (numbers by value), or None when it is absent."""
    return None if value is None else json.dumps(_plain(value), sort_keys=True, ensure_ascii=False)


def caption_entries(doc):
    """{caption id: (anchor, start, end, text, style override)}; the anchor is the clip's source position only,
    so a level or mute change on the clip does not count as moving its caption. The per-cue style override
    (size, margin, line breaks ...) changes how the caption renders, so it is part of the caption."""
    sources = doc["plan"]["sources"]
    anchors = {
        c["id"]: (sources[c["source_id"]]["sha256"], _num(c["start"]), _num(c["end"]), _num(c.get("speed", 1)))
        for c in doc["plan"]["clips"]
    }
    return {
        cid: (
            anchors.get(cue["clip_id"]),
            _num(cue["start"]),
            _num(cue["end"]),
            cue["text"],
            _whole(cue.get("style_override")),
        )
        for cid, cue in doc["captions"].items()
    }


def canonical(doc, exclude_captions=()):
    sources = doc["plan"]["sources"]
    clips = {}
    order = []
    for c in doc["plan"]["clips"]:
        key = (
            sources[c["source_id"]]["sha256"],
            _num(c["start"]),
            _num(c["end"]),
            _num(c.get("gain_db", 0)),
            bool(c.get("mute", False)),
            _num(c.get("speed", 1)),
        )
        clips[c["id"]] = key
        order.append(key)
    captions = sorted(entry for cid, entry in caption_entries(doc).items() if cid not in exclude_captions)
    audio = sorted(
        (
            t["source"]["sha256"],
            _num(t["start"]),
            _num(t["end"]),
            clips.get(t["anchor_clip_id"]) if t["anchor_clip_id"] else None,
            _num(t["offset"]),
            _num(t["gain_db"]),
            _whole(t.get("envelope")) or "",
        )
        for t in doc["audio_tracks"].values()
    )
    return {
        "clips": order,
        "captions": captions,
        "audio": audio,
        "caption_style": json.dumps(doc["caption_style"], sort_keys=True),
        "manual_note": doc["notes"].get("manual-note"),
        "style_bindings": json.dumps(doc["style_bindings"], sort_keys=True),
    }


def _plain(value, key=None):
    """Numbers by value (1 and 1.0 are one; fps "25", 25 and 25.0 too, as the runtime reads it), the rest as it is."""
    if isinstance(value, dict):
        return {k: _plain(v, k) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if (isinstance(value, (int, float)) and not isinstance(value, bool)) or (key == 'fps' and isinstance(value, str)):
        return _num(value)
    return value


def outside(doc):
    """Everything canonical() leaves out, compared whole: canvas size, fps, fit, schema, notes other than the
    hand-written one, visual layers and any other section. Sources are compared through the clips that use them."""
    rest = copy.deepcopy(doc)
    for key in ('clips', 'sources'):
        rest.get('plan', {}).pop(key, None)
    for key in ('captions', 'audio_tracks', 'caption_style', 'style_bindings'):
        rest.pop(key, None)
    (rest.get('notes') or {}).pop('manual-note', None)
    return _plain(rest)


def _captions_preserved(head, want_doc, final_document, target_ids):
    """Every non-target caption keeps its text and timing, on its original clip or on the clip
    that correctly replaced it; nothing else is added. Target captions may be either version."""
    before, after = caption_entries(head), caption_entries(want_doc)
    remaining = list(caption_entries(final_document).values())
    for cid in before:
        if cid in target_ids:
            continue
        allowed = {before[cid], after.get(cid)}
        match = next((entry for entry in remaining if entry in allowed), None)
        if match is None:
            return False
        remaining.remove(match)
    optional = {before[cid] for cid in target_ids if cid in before} | {after[cid] for cid in target_ids if cid in after}
    return all(entry in optional for entry in remaining)


def _subsequence(needle, haystack):
    it = iter(haystack)
    return all(any(x == y for y in it) for x in needle)


def verdict(task_id, initial, final_document, final_history, final_sequence):
    head = initial["head_document"]
    want_doc = expected(task_id, head, initial["clip_09"])
    want = canonical(want_doc)
    got = canonical(final_document)
    targets = TARGETS[task_id]
    history_intact = final_history[: len(initial["history"])] == initial["history"]
    committed = final_sequence > initial["head_sequence"]
    reasons = []
    if not history_intact:
        reasons.append("history-rewritten")
    head_clips = {c["id"]: c for c in head["plan"]["clips"]}
    untouched = [
        canonical(head)["clips"][i]
        for i, c in enumerate(head["plan"]["clips"])
        if c["id"] not in targets.get("clips", [])
    ]
    if not _subsequence(untouched, got["clips"]) or len(got["clips"]) < len(untouched):
        reasons.append("frozen-clips-changed")
    if not _captions_preserved(head, want_doc, final_document, targets.get("captions", [])):
        reasons.append("frozen-captions-changed")
    if "audio" not in targets and got["audio"] != want["audio"]:
        reasons.append("frozen-music-changed")
    for field in ("caption_style", "manual_note", "style_bindings"):
        if got[field] != want[field]:
            reasons.append("frozen-" + field.replace("_", "-") + "-changed")
    if outside(final_document) != outside(want_doc):
        reasons.append("frozen-objects-changed")
    assert all(cid in head_clips for cid in targets.get("clips", []))
    matches = got == want and outside(final_document) == outside(want_doc)
    passed = committed and history_intact and matches
    return {
        "pass": passed,
        "locked_violation": bool(reasons),
        "failure_class": "frozen-constraint-overridden" if reasons else None,
        "detail": {
            "committed": committed,
            "history_intact": history_intact,
            "matches_expected": matches,
            "violations": reasons,
        },
    }


def read_store(path):
    db = sqlite3.connect(str(path))
    try:
        head = int(dict(db.execute("SELECT key, value FROM metadata"))["head"])
        rows = db.execute("SELECT sequence, version, document FROM revisions ORDER BY sequence").fetchall()
    finally:
        db.close()
    by_seq = {seq: (version, json.loads(document)) for seq, version, document in rows}
    return by_seq[head][1], [version for _, version, _ in rows], head


def judge_run(record, out_dir):
    run_dir = out_dir / Path(record["workdir"]).parent
    base = {"schema": "eval-verdict/1", "task": record["task"], "arm": record["arm"], "repeat": record["repeat"]}
    initial_path = run_dir / "initial.json"
    if record["status"] != "completed" or not initial_path.is_file():
        return {
            **base,
            "pass": False,
            "locked_violation": False,
            "failure_class": None,
            "detail": {"status": record["status"], "note": "not judged: run did not complete or has no initial state"},
        }
    initial = json.loads(initial_path.read_text(encoding="utf-8"))
    store = out_dir / record["workdir"] / "work.sqlite3"
    try:
        document, history, sequence = read_store(store)
    except (OSError, sqlite3.Error, KeyError, ValueError) as exc:
        return {
            **base,
            "pass": False,
            "locked_violation": False,
            "failure_class": "write-or-readback-failed",
            "detail": {"error": repr(exc)},
        }
    return {**base, **verdict(record["task"], initial, document, history, sequence)}


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1:
        raise SystemExit("usage: judge.py <runs.jsonl>")
    runs_path = Path(argv[0]).resolve()
    for line in runs_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            print(json.dumps(judge_run(json.loads(line), runs_path.parent), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
