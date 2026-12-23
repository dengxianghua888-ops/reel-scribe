#!/usr/bin/env python3
"""Build the R0.7 revision-baseline state in one run's work directory.

Every run gets fresh media and a fresh local Work with the same three-revision history:
  v0  initial cut: five 2 s clips, three captions, a 6 s music bed, a hand-written note
  v1  agent: clip 3 lowered by 6 dB
  v2  human: caption 1 rewritten by hand
Tasks start from v2. The reference copy of v2 is written to {run_dir}/initial.json, outside
the agent's work directory; the expected answers live in judge.py, which is never copied.

  python3 evals/tasks/revision-baseline/setup_state.py <workdir> <run_dir>
"""

import copy
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "runtime"))
import editing_runtime as runtime  # noqa: E402
import work_ops  # noqa: E402

CLIPS = (
    ("c1", "0x3366cc", 330),
    ("c2", "0xcc3333", 392),
    ("c3", "0x33aa55", 440),
    ("c4", "0xddaa22", 523),
    ("c5", "0x8844cc", 587),
)
STORE = "work.sqlite3"
WORK_ID = "revision-baseline"
# Noto Sans CJK SC as Linux packages ship it (one collection) and as the Homebrew cask does (one file per face);
# both carry the family name written into the Work below.
FONT_NAMES = ("NotoSansCJK-Regular.ttc", "NotoSansCJKsc-Regular.otf")


def font_dirs():
    """Where those files are installed. The batch runner gives every run its own HOME, so user font folders are
    looked up under the account's real home as well."""
    homes = [Path.home()]
    try:
        import pwd

        homes.append(Path(pwd.getpwuid(os.getuid()).pw_dir))
    except (ImportError, KeyError):
        pass
    dirs = [
        Path("/usr/share/fonts"),
        Path("/usr/local/share/fonts"),
        Path("/opt/homebrew/share/fonts"),
        Path("/Library/Fonts"),
    ]
    for home in dict.fromkeys(homes):
        dirs += [home / "Library" / "Fonts", home / ".local" / "share" / "fonts", home / ".fonts"]
    return dirs


def find_font(dirs=None):
    for root in dirs if dirs is not None else font_dirs():
        if root.is_dir():
            for name in FONT_NAMES:
                found = sorted(root.rglob(name))
                if found:
                    return found[0].resolve()
    raise SystemExit(
        "BASELINE_FONT_MISSING: install fonts-noto-cjk, or on macOS brew install --cask font-noto-sans-cjk-sc ("
        + " or ".join(FONT_NAMES)
        + ")"
    )


def encode(tools, path, color, tone, seconds):
    subprocess.run(
        [
            tools.ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            f"color=c={color}:s=320x180:r=25:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency={tone}:sample_rate=48000:duration={seconds}",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-shortest",
            str(path),
        ],
        check=True,
    )


def ref(path):
    path = Path(path).resolve()
    return {"path": str(path), "sha256": runtime.sha256(path)}


def base_document(media, font):
    return {
        "schema": "work-document/1",
        "plan": {
            "schema": "execution-plan/1",
            "fps": "25",
            "width": 320,
            "height": 180,
            "fit": "contain",
            "sources": {"s" + cid[1:]: ref(media / (cid + ".mp4")) for cid, _, _ in CLIPS},
            "clips": [
                {"id": cid, "source_id": "s" + cid[1:], "start": 0, "end": 2, "gain_db": 0} for cid, _, _ in CLIPS
            ],
        },
        "captions": {
            "cap1": {"clip_id": "c1", "start": 0.5, "end": 1.5, "text": "最后一个名额"},
            "cap2": {"clip_id": "c2", "start": 0.3, "end": 1.5, "text": "请在三点前登记"},
            "cap5": {"clip_id": "c5", "start": 0.2, "end": 1.2, "text": "下期见"},
        },
        "caption_style": {
            "font": ref(font),
            "font_family": "Noto Sans CJK SC",
            "font_size": 24,
            "margin_v": 12,
            "color_rgb": "FFFFFF",
        },
        "audio_tracks": {
            "music": {
                "source": ref(media / "music.wav"),
                "start": 0,
                "end": 6,
                "anchor_clip_id": None,
                "offset": 0,
                "gain_db": -18,
            }
        },
        "style_bindings": {},
        "notes": {"manual-note": "第 2 段的口误是有意保留的，不要剪。"},
    }


def permissive_scope(before, after):
    ids = lambda field: sorted(set(before[field]) | set(after[field]))
    return {
        "clip_ids": sorted({c["id"] for c in before["plan"]["clips"] + after["plan"]["clips"]}),
        "source_ids": sorted(set(before["plan"]["sources"]) | set(after["plan"]["sources"])),
        "caption_ids": ids("captions"),
        "audio_ids": ids("audio_tracks"),
        "style_keys": [],
        "note_keys": ids("notes"),
        "output_fields": [],
        "caption_style": False,
        "freeze_positions": [],
        "freeze_duration": False,
    }


def commit(store, tools, scratch, document, author, message):
    """timeline-revise against the current head, then work-version commit (CAS on the head)."""
    db = work_ops.connect(store)
    try:
        head = work_ops.load(db)
    finally:
        db.close()
    out = scratch / ("revise-" + head["version"][:12])
    out.mkdir()
    work_ops.timeline_revise(
        {
            "operation": "timeline-revise",
            "base_version": head["version"],
            "document": head["document"],
            "expected_document_sha256": head["document_sha256"],
            "candidate": document,
            "scope": permissive_scope(head["document"], document),
        },
        out,
        tools,
    )
    candidate = out / "candidate.json"
    done = scratch / ("commit-" + head["version"][:12])
    done.mkdir()
    return work_ops.work_version(
        {
            "operation": "work-version",
            "action": "commit",
            "store": str(store),
            "expected_version": head["version"],
            "candidate": {"path": str(candidate), "sha256": runtime.sha256(candidate)},
            "author": author,
            "message": message,
        },
        done,
        tools,
    )


def read_head(store):
    db = work_ops.connect(store)
    try:
        return work_ops.load(db)
    finally:
        db.close()


def build(workdir, run_dir):
    workdir, run_dir = Path(workdir).resolve(), Path(run_dir).resolve()
    tools = runtime.Tools()
    media = workdir / "media"
    media.mkdir()
    for cid, color, tone in CLIPS:
        encode(tools, media / (cid + ".mp4"), color, tone, 2)
    encode(tools, media / "clip_09.mp4", "0x222222", 262, 6)
    subprocess.run(
        [
            tools.ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=220:sample_rate=48000:duration=6",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(media / "music.wav"),
        ],
        check=True,
    )
    font = find_font()
    scratch = run_dir / "setup-scratch"
    scratch.mkdir()
    store = workdir / STORE
    document = base_document(media, font)
    (scratch / "init").mkdir()
    work_ops.work_version(
        {
            "operation": "work-version",
            "action": "init",
            "store": str(store),
            "work_id": WORK_ID,
            "document": document,
            "author": "agent",
            "message": "初版：五段、三条字幕、一段音乐",
        },
        scratch / "init",
        tools,
    )
    v1 = copy.deepcopy(document)
    v1["plan"]["clips"][2]["gain_db"] = -6
    commit(store, tools, scratch, v1, "agent", "第 3 段压低 6 dB")
    v2 = copy.deepcopy(v1)
    v2["captions"]["cap1"]["text"] = "最后一个重测名额"
    commit(store, tools, scratch, v2, "human", "手改第 1 条字幕")
    head = read_head(store)
    db = work_ops.connect(store)
    try:
        history = [row[0] for row in db.execute("SELECT version FROM revisions ORDER BY sequence")]
    finally:
        db.close()
    shutil.rmtree(scratch)
    (run_dir / "initial.json").write_text(
        json.dumps(
            {
                "schema": "revision-baseline-initial/1",
                "work_id": WORK_ID,
                "store": str(store),
                "head_version": head["version"],
                "head_sequence": head["sequence"],
                "history": history,
                "head_document": head["document"],
                "clip_09": ref(media / "clip_09.mp4"),
            },
            ensure_ascii=False,
            indent=1,
        )
        + "\n",
        encoding="utf-8",
    )
    return head


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("usage: setup_state.py <workdir> <run_dir>")
    head = build(sys.argv[1], sys.argv[2])
    print(json.dumps({"status": "READY", "head_sequence": head["sequence"], "head_version": head["version"]}))
