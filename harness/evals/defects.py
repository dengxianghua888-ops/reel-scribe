"""Defect injection: calibrate the A5 program checks (architecture v3 §05 五.3; roadmap batch 5, M4.4).

For each seeded clean edit of the synthetic talk (``a5_fixture``) the harness renders a Work, then
makes one defective copy per class and runs every A5 check on the clean render, on clean copies that
went through the same decode/re-encode path as the defects (null injections), and on each defect:

====================  =================================================  =========================
class                 how it is injected                                 check that must fail
====================  =================================================  =========================
mid-word-cut          a clip edge moved 60 ms+ into a word (re-render)   ``a5.cut-in-word``
flash-frame           1–2 frames from b-roll, another time or white      ``a5.flash-frames``
cut-click             a decaying step or a short spike at a cut          ``a5.cut-clicks``
av-offset             sound 120 ms late or early (baked or container)    ``a5.av-offset``
caption-overlap       one cue starts before the previous one ends        ``a5.caption-overlap``
caption-safe-area     margin near the edge, oversize font or long line   ``a5.caption-safe-area``
loudness              whole-mix gain 2.5–8 dB either way                 ``a5.loudness``
frozen-music-gain     music +1 dB in a revision that only changed one    ``a5.frozen-interval``
                      clip's gain (re-render)
black-frame           1–6 frames replaced with black                     ``a5.black-frames``
colour-cast           chroma shift on the whole render or one clip       ``a5.colour-cast``
====================  =================================================  =========================

Detection rate per class = defects whose designated check failed; false-positive rate per check =
clean samples on which it failed. Release needs ≥ 95 % and ≤ 2 % (roadmap batch 5). Everything here
is synthetic: rates measured on it calibrate the program, they do not say how often a real edit has
these defects or whether a person would notice them.
"""

import copy
import json
import math
import time
from pathlib import Path

from harness import runtime_bridge
from harness.evals import a5_fixture

CLASSES = (
    "mid-word-cut",
    "flash-frame",
    "cut-click",
    "av-offset",
    "caption-overlap",
    "caption-safe-area",
    "loudness",
    "frozen-music-gain",
    "black-frame",
    "colour-cast",
)
DETECTOR = {
    "mid-word-cut": "a5.cut-in-word",
    "flash-frame": "a5.flash-frames",
    "cut-click": "a5.cut-clicks",
    "av-offset": "a5.av-offset",
    "caption-overlap": "a5.caption-overlap",
    "caption-safe-area": "a5.caption-safe-area",
    "loudness": "a5.loudness",
    "frozen-music-gain": "a5.frozen-interval",
    "black-frame": "a5.black-frames",
    "colour-cast": "a5.colour-cast",
}
PROFILE = {"loudness_target_lufs": -16.0, "loudness_tolerance_lu": 1.5}
CLIP_GAIN_DB = 5.0
LONG_LINE = "这一句字幕特别长而且没有任何断行所以会越出画面"
FONT_FAMILY = "Noto Sans CJK SC"
MIN_DETECTION = 0.95
MAX_FALSE_POSITIVE = 0.02


def _np():
    import numpy

    return numpy


# ---------------------------------------------------------------- clean samples


def _gap_before(words, word_id):
    index = next(i for i, w in enumerate(words) if w["id"] == word_id)
    return words[index]["start"] - (words[index - 1]["end"] if index else 0.0)


def _gap_after(words, word_id, duration):
    index = next(i for i, w in enumerate(words) if w["id"] == word_id)
    return (words[index + 1]["start"] if index + 1 < len(words) else duration) - words[index]["end"]


def sample_document(fixture, rng):
    """A random clean edit: 3–6 kept units in order, cuts in the gaps, one caption per clip, a music bed."""
    script = fixture["script_data"]
    words, units = script["words"], [u for u in script["units"] if u["kind"] != "filler"]
    fps = a5_fixture.FPS
    count = int(rng.integers(3, min(6, len(units)) + 1))
    chosen = sorted(rng.choice(len(units), size=count, replace=False))
    clips, captions = [], {}
    for n, index in enumerate(chosen):
        unit = units[index]
        first, last = unit["word_ids"][0], unit["word_ids"][-1]
        start_word = next(w for w in words if w["id"] == first)
        end_word = next(w for w in words if w["id"] == last)
        room_in = min(0.2, _gap_before(words, first) - 0.06)
        room_out = min(0.2, _gap_after(words, last, script["duration"]) - 0.06)
        a = round(start_word["start"] - float(rng.uniform(0.04, max(0.041, room_in))), 3)
        frames = int((end_word["end"] + float(rng.uniform(0.04, max(0.041, room_out))) - a) * fps)
        b = round(a + frames / fps, 4)
        if b < end_word["end"] + 0.035:
            frames += 1
            b = round(a + frames / fps, 4)
        clip_id = f"c{n + 1}"
        clips.append({"id": clip_id, "source_id": "talk", "start": a, "end": b, "gain_db": CLIP_GAIN_DB})
        captions[f"cap-{clip_id}"] = {
            "clip_id": clip_id,
            "start": 0.05,
            "end": round(b - a - 0.05, 3),
            "text": unit["text"],
        }
    total = sum(c["end"] - c["start"] for c in clips)
    music_start = round(float(rng.uniform(0, 3)), 3)
    media, font = fixture["media"], fixture["font"]
    w, h = fixture["size"]
    return {
        "schema": "work-document/1",
        "plan": {
            "schema": "execution-plan/1",
            "fps": str(fps),
            "width": w,
            "height": h,
            "fit": "contain",
            "sources": {"talk": media["talk.mkv"]},
            "clips": clips,
        },
        "captions": captions,
        "caption_style": {
            "font": font,
            "font_family": FONT_FAMILY,
            "font_size": 18,
            "margin_v": 16,
            "color_rgb": "FFFFFF",
        },
        "audio_tracks": {
            "music": {
                "source": media["music.wav"],
                "start": music_start,
                "end": music_start + int(total * 1000) / 1000,
                "anchor_clip_id": "c1",
                "offset": 0,
                "gain_db": 0,
            }
        },
        "style_bindings": {},
        "notes": {},
    }


def render(document, folder, tools, rt):
    """Initialise a store with ``document`` and render it; returns the rendered media ref."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    store = folder / "work.sqlite"
    init = rt.run(
        {
            "operation": "work-version",
            "action": "init",
            "store": str(store),
            "work_id": folder.name,
            "document": document,
            "message": "defect calibration",
            "author": "agent",
        },
        folder / "init",
        tools,
    )
    if init["status"] != "SUCCEEDED":
        raise RuntimeError("SAMPLE_INIT_FAILED: " + json.dumps(init.get("error"), ensure_ascii=False))
    out = rt.run(
        {"operation": "work-render", "store": str(store), "expected_version": init["result"]["version"]},
        folder / "render",
        tools,
    )
    if out["status"] != "SUCCEEDED":
        raise RuntimeError("SAMPLE_RENDER_FAILED: " + json.dumps(out.get("error"), ensure_ascii=False))
    return out["result"]["video"]


# ---------------------------------------------------------------- media rewrites (same path for clean and defect)


def _probe_video(tools, path):
    return next(s for s in tools.probe(str(path))["streams"] if s.get("codec_type") == "video")


def rewrite_video(tools, source, target, change=None):
    """Decode to yuv420p, apply ``change(frames)`` (None: unchanged), re-encode like the renderer, copy the sound."""
    np = _np()
    v = _probe_video(tools, source)
    w, h = v["width"], v["height"]
    raw = tools.ff_bytes(["-i", str(source), "-map", "0:v:0", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-"])
    size = w * h * 3 // 2
    data = np.frombuffer(raw, np.uint8).reshape(-1, size).copy()
    if change is not None:
        change(data, w, h)
    staged = Path(target).with_suffix(".yuv")
    staged.write_bytes(data.tobytes())
    # The raw frames are tagged as what they are (BT.709, limited range). Untagged, FFmpeg 7.1 and 8.0
    # insert a range conversion to reach the tagged output and the "null" copy gains contrast
    # (luma 31–205 became 4–238 on 8.0); 6.1 converted nothing, so its output is byte-identical.
    tags = ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv"]
    try:
        tools.ff(
            [
                "-f",
                "rawvideo",
                "-pix_fmt",
                "yuv420p",
                "-s",
                f"{w}x{h}",
                "-r",
                str(a5_fixture.FPS),
                *tags,
                "-i",
                str(staged),
                "-i",
                str(source),
                "-map",
                "0:v",
                "-map",
                "1:a?",
                "-c:v",
                "libx264",
                "-crf",
                "18",
                "-preset",
                "medium",
                "-pix_fmt",
                "yuv420p",
                *tags,
                "-c:a",
                "copy",
                str(target),
            ]
        )
    finally:
        staged.unlink()
    return target


def rewrite_audio(tools, source, target, change=None, *, offset=None):
    """Decode the sound (48 kHz stereo float), apply ``change``, re-encode AAC 192k; ``offset`` delays it by container time."""
    np = _np()
    raw = tools.ff_bytes(["-i", str(source), "-map", "0:a:0", "-ac", "2", "-ar", "48000", "-f", "f32le", "-"])
    data = np.frombuffer(raw, "<f4").reshape(-1, 2).astype(np.float64)
    if change is not None:
        data = change(data)
    staged = Path(target).with_suffix(".f32")
    staged.write_bytes(np.clip(data, -1, 1).astype("<f4").tobytes())
    try:
        audio_in = (["-itsoffset", str(offset)] if offset else []) + [
            "-f",
            "f32le",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-i",
            str(staged),
        ]
        tools.ff(
            [
                "-i",
                str(source),
                *audio_in,
                "-map",
                "0:v",
                "-map",
                "1:a",
                "-c:v",
                "copy",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                str(target),
            ]
        )
    finally:
        staged.unlink()
    return target


def _planes(data, w, h):
    y = data[:, : w * h].reshape(-1, h, w)
    u = data[:, w * h : w * h + w * h // 4].reshape(-1, h // 2, w // 2)
    v = data[:, w * h + w * h // 4 :].reshape(-1, h // 2, w // 2)
    return y, u, v


# ---------------------------------------------------------------- injections


def _ref(rt, path):
    return {"path": str(path), "sha256": rt.sha256(path)}


def inject_mid_word(ctx, rng):
    document = copy.deepcopy(ctx["document"])
    words = ctx["fixture"]["script_data"]["words"]
    clips = document["plan"]["clips"]
    order = list(rng.permutation(len(clips)))
    for index in order:
        clip = clips[index]
        inside = [w for w in words if clip["start"] < w["start"] and w["end"] < clip["end"]]
        outside_before = [w for w in words if w["end"] <= clip["start"]]
        outside_after = [w for w in words if w["start"] >= clip["end"]]
        options = []
        if inside:
            options += [("in", "truncate", inside[0]), ("out", "truncate", inside[-1])]
        if outside_before and (index == 0 or clips[index - 1]["end"] <= outside_before[-1]["start"]):
            options.append(("in", "extend", outside_before[-1]))
        if outside_after and (index == len(clips) - 1 or clips[index + 1]["start"] >= outside_after[0]["end"]):
            options.append(("out", "extend", outside_after[0]))
        if not options:
            continue
        edge, how, word = options[int(rng.integers(len(options)))]
        length = word["end"] - word["start"]
        depth = float(rng.uniform(0.06, max(0.061, length / 2)))
        old = clip["end"] - clip["start"]
        if edge == "in":
            clip["start"] = round(word["start"] + depth if how == "truncate" else word["end"] - depth, 4)
        else:
            clip["end"] = round(word["end"] - depth if how == "truncate" else word["start"] + depth, 4)
        cue = document["captions"]["cap-" + clip["id"]]
        cue["end"] = round(min(cue["end"], clip["end"] - clip["start"] - 0.05), 3)
        if cue["end"] - cue["start"] < 0.2:
            cue["end"] = round(cue["start"] + 0.2, 3)
        music = document["audio_tracks"]["music"]
        music["end"] = (
            music["start"]
            + int((music["end"] - music["start"] + clip["end"] - clip["start"] - old - 0.04) * 1000) / 1000
        )
        video = render(document, ctx["folder"] / "mid-word", ctx["tools"], ctx["rt"])
        return {
            "document": document,
            "video": video,
            "detail": {"clip": clip["id"], "edge": edge, "how": how, "word": word["id"], "depth": round(depth, 3)},
        }
    raise RuntimeError("NO_MID_WORD_OPTION")


def inject_flash(ctx, rng):
    np = _np()
    n = ctx["frames"]
    length = int(rng.integers(1, 3))
    at = int(rng.integers(2, n - length - 2))
    kind = ["broll", "elsewhere", "white"][int(rng.integers(3))]
    tools = ctx["tools"]
    donor = None
    if kind == "broll":
        raw = tools.ff_bytes(
            [
                "-i",
                ctx["fixture"]["media"]["broll.mkv"]["path"],
                "-map",
                "0:v:0",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "yuv420p",
                "-",
            ]
        )
        frames = np.frombuffer(raw, np.uint8).reshape(-1, ctx["width"] * ctx["height"] * 3 // 2)
        donor = frames[int(rng.integers(len(frames)))]

    def change(data, w, h):
        y, u, v = _planes(data, w, h)
        for k in range(at, at + length):
            if kind == "white":
                y[k], u[k], v[k] = 235, 128, 128
            elif kind == "broll":
                data[k] = donor
            else:
                far = [f for f in range(n) if abs(f - k) >= 50]
                data[k] = data[far[int(rng.integers(len(far)))]].copy()

    target = ctx["folder"] / "flash.mp4"
    rewrite_video(tools, ctx["video"]["path"], target, change)
    return {"video": _ref(ctx["rt"], target), "detail": {"frame": at, "frames": length, "kind": kind}}


def inject_black(ctx, rng):
    length = int(rng.integers(1, 7))
    at = int(rng.integers(1, ctx["frames"] - length - 1))

    def change(data, w, h):
        y, u, v = _planes(data, w, h)
        y[at : at + length], u[at : at + length], v[at : at + length] = 16, 128, 128

    target = ctx["folder"] / "black.mp4"
    rewrite_video(ctx["tools"], ctx["video"]["path"], target, change)
    return {"video": _ref(ctx["rt"], target), "detail": {"frame": at, "frames": length}}


def inject_colour(ctx, rng):
    np = _np()
    magnitude = float(rng.uniform(7, 14))
    angle = float(rng.uniform(0, 2 * np.pi))
    du, dv = magnitude * np.cos(angle), magnitude * np.sin(angle)
    clips = ctx["norm"]["clips"]
    whole = bool(rng.integers(2))
    clip = clips[int(rng.integers(len(clips)))]
    span = (0, ctx["frames"]) if whole else (clip["output_start_frame"], clip["output_end_frame"])

    def change(data, w, h):
        _, u, v = _planes(data, w, h)
        a, b = span
        u[a:b] = np.clip(u[a:b].astype(np.int16) + int(round(du)), 16, 240).astype(np.uint8)
        v[a:b] = np.clip(v[a:b].astype(np.int16) + int(round(dv)), 16, 240).astype(np.uint8)

    target = ctx["folder"] / "colour.mp4"
    rewrite_video(ctx["tools"], ctx["video"]["path"], target, change)
    return {
        "video": _ref(ctx["rt"], target),
        "detail": {"du": round(du, 2), "dv": round(dv, 2), "scope": "whole" if whole else clip["id"]},
    }


def inject_click(ctx, rng):
    np = _np()
    cuts = ctx["cuts"]
    at = cuts[int(rng.integers(len(cuts)))] + float(rng.uniform(-0.002, 0.002))
    kind = ["step", "spike"][int(rng.integers(2))]
    amplitude = float(rng.uniform(0.03, 0.25) if kind == "step" else rng.uniform(0.1, 0.5)) * (
        1 if rng.integers(2) else -1
    )

    def change(data):
        n = int(round(at * 48000))
        if kind == "step":
            k = np.arange(min(len(data) - n, 48000 // 20))
            data[n : n + len(k)] += (amplitude * np.exp(-k / (0.003 * 48000)))[:, None]
        else:
            width = int(rng.integers(1, 4))
            data[n : n + width] += amplitude
        return data

    target = ctx["folder"] / "click.mp4"
    rewrite_audio(ctx["tools"], ctx["video"]["path"], target, change)
    return {
        "video": _ref(ctx["rt"], target),
        "detail": {"at": round(at, 4), "kind": kind, "amplitude": round(amplitude, 3)},
    }


def inject_av(ctx, rng):
    np = _np()
    shift = 0.12 * (1 if rng.integers(2) else -1)
    container = shift > 0 and bool(rng.integers(2))
    n = int(round(abs(shift) * 48000))

    def change(data):
        pad = np.zeros((n, data.shape[1]))
        return np.concatenate([pad, data[:-n]]) if shift > 0 else np.concatenate([data[n:], pad])

    target = ctx["folder"] / "av.mp4"
    if container:
        rewrite_audio(ctx["tools"], ctx["video"]["path"], target, None, offset=shift)
    else:
        rewrite_audio(ctx["tools"], ctx["video"]["path"], target, change)
    return {
        "video": _ref(ctx["rt"], target),
        "detail": {"shift": shift, "how": "container" if container else "samples"},
    }


def inject_loudness(ctx, rng):
    """Off target by 2.5–8 LU either way: the gain is set from the clean render's own measured loudness."""
    deviation = float(rng.uniform(2.5, 8.0)) * (1 if rng.integers(2) else -1)
    measured = ctx["cc"].integrated_loudness(ctx["tools"], ctx["video"]["path"], ctx["folder"] / "loudness-clean")
    gain = PROFILE["loudness_target_lufs"] + deviation - measured
    target = ctx["folder"] / "loud.mp4"
    rewrite_audio(ctx["tools"], ctx["video"]["path"], target, lambda d: d * 10 ** (gain / 20))
    return {
        "video": _ref(ctx["rt"], target),
        "detail": {"deviation_lu": round(deviation, 2), "gain_db": round(gain, 2)},
    }


def inject_overlap(ctx, rng):
    document = copy.deepcopy(ctx["document"])
    cues = sorted(document["captions"].items(), key=lambda kv: int(kv[1]["clip_id"][1:]))
    index = int(rng.integers(1, len(cues)))
    previous_clip = next(c for c in ctx["norm"]["clips"] if c["id"] == cues[index - 1][1]["clip_id"])
    this_clip = next(c for c in ctx["norm"]["clips"] if c["id"] == cues[index][1]["clip_id"])
    previous_end = previous_clip["output_start"] + cues[index - 1][1]["end"]
    overlap = float(rng.uniform(0.15, 0.6))
    cues[index][1]["start"] = round(previous_end - overlap - this_clip["output_start"], 3)
    return {
        "document": document,
        "video": ctx["video"],
        "detail": {"cue": cues[index][0], "overlap": round(overlap, 3)},
    }


def inject_safe_area(ctx, rng):
    document = copy.deepcopy(ctx["document"])
    longest = max(len(c["text"]) for c in document["captions"].values())
    options = ["margin", "line", "size"]
    kind = options[int(rng.integers(len(options)))]
    if kind == "margin":
        document["caption_style"]["margin_v"] = int(rng.integers(0, 5))
        detail = {"margin_v": document["caption_style"]["margin_v"]}
    elif kind == "size":
        # CJK glyphs advance about 0.7 of the font size here; overshoot the safe width by 5–30 %.
        width = document["plan"]["width"] * 0.9
        document["caption_style"]["font_size"] = int(math.ceil(width / (0.7 * longest) * float(rng.uniform(1.05, 1.3))))
        detail = {"font_size": document["caption_style"]["font_size"]}
    else:
        cue_id = sorted(document["captions"])[int(rng.integers(len(document["captions"])))]
        document["captions"][cue_id]["text"] = LONG_LINE
        detail = {"cue": cue_id, "characters": len(LONG_LINE)}
    return {"document": document, "video": ctx["video"], "detail": {"kind": kind, **detail}}


def inject_frozen_music(ctx, rng):
    clips = ctx["document"]["plan"]["clips"]
    target = clips[int(rng.integers(len(clips)))]["id"]
    delta = float(rng.uniform(-4, -2))
    clean = copy.deepcopy(ctx["document"])
    next(c for c in clean["plan"]["clips"] if c["id"] == target)["gain_db"] = round(CLIP_GAIN_DB + delta, 2)
    defect = copy.deepcopy(clean)
    defect["audio_tracks"]["music"]["gain_db"] = 1.0
    return {
        "clean": render(clean, ctx["folder"] / "frozen-clean", ctx["tools"], ctx["rt"]),
        "video": render(defect, ctx["folder"] / "frozen-defect", ctx["tools"], ctx["rt"]),
        "document": defect,
        "writes": [target],
        "detail": {"authorized_clip": target, "clip_gain_change": round(delta, 2), "music_gain_db": 1.0},
    }


INJECT = {
    "mid-word-cut": inject_mid_word,
    "flash-frame": inject_flash,
    "cut-click": inject_click,
    "av-offset": inject_av,
    "caption-overlap": inject_overlap,
    "caption-safe-area": inject_safe_area,
    "loudness": inject_loudness,
    "frozen-music-gain": inject_frozen_music,
    "black-frame": inject_black,
    "colour-cast": inject_colour,
}


# ---------------------------------------------------------------- checks


def frozen_pairs(norm_base, norm_candidate, writes, margin=0.12):
    pairs = []
    for clip in norm_base["clips"]:
        if clip["id"] in writes:
            continue
        other = next((c for c in norm_candidate["clips"] if c["id"] == clip["id"]), None)
        if other is None:
            continue
        a = (clip["output_start"] + margin, clip["output_end"] - margin)
        b = (other["output_start"] + margin, other["output_end"] - margin)
        if a[1] - a[0] >= 0.2 and abs((a[1] - a[0]) - (b[1] - b[0])) < 1e-3:
            pairs.append((clip["id"], a, b))
    return pairs


_MEMO: dict = {}


def _memo(key, make):
    """Same inputs, same answer: plan normalisation and caption layout are reused across one sample's copies."""
    if key not in _MEMO:
        if len(_MEMO) > 64:
            _MEMO.clear()
        _MEMO[key] = make()
    return copy.deepcopy(_MEMO[key])


def run_checks(bridge, tools, fixture, document, video, folder, thresholds, *, base=None):
    """Every A5 check on one rendered sample; ``base`` = (document, video, writes) adds the frozen-interval check."""
    cc, rt = bridge.content_checks, bridge.rt
    norm = _memo(
        ("norm", rt.fingerprint(document["plan"])), lambda: rt.normalize_plan(copy.deepcopy(document["plan"]), tools)
    )
    transcripts = {"talk": fixture["transcript_data"]}
    path = video["path"]
    folder = Path(folder)
    rows = []
    rows += cc.cut_in_word(norm, transcripts, thresholds)
    rows += cc.flash_frames(
        cc.frames(tools, path, 32, 18),
        [c["output_start_frame"] for c in norm["clips"][1:]],
        thresholds,
        planned=_memo(("planned", rt.fingerprint(document["plan"])), lambda: cc.planned_frames(tools, norm, 32, 18)),
    )
    rows += cc.black_frames(tools, path, norm, thresholds)
    rows += cc.colour_cast(tools, path, norm, thresholds)
    rows += cc.cut_clicks(cc.sound(tools, path, 48000), 48000, cc.cut_times(norm), thresholds)
    rows += cc.av_offset(tools, path, norm, thresholds)
    rows += cc.loudness(tools, path, folder / "loudness", thresholds)
    rows += cc.caption_timing(cc.document_cues(document, norm), thresholds)
    layout_key = rt.fingerprint({k: document[k] for k in ("plan", "captions", "caption_style")})
    rows += _memo(
        ("layout", layout_key),
        lambda: cc.caption_safe_area(tools, document, folder / ("layout-" + layout_key[:12]), thresholds),
    )
    if base is not None:
        base_document, base_video, writes = base
        base_norm = _memo(
            ("norm", rt.fingerprint(base_document["plan"])),
            lambda: rt.normalize_plan(copy.deepcopy(base_document["plan"]), tools),
        )
        rows += cc.frozen_interval(
            tools, base_video["path"], path, frozen_pairs(base_norm, norm, writes), thresholds, fps=norm["fps"]
        )
    return rows


def failed(rows, prefix):
    return any(r["status"] == "failed" and (r["id"] == prefix or r["id"].startswith(prefix + ":")) for r in rows)


def check_ids(rows):
    return sorted({r["id"].split(":")[0] for r in rows if r["status"] == "failed"})


# ---------------------------------------------------------------- batch


def measure_sample(out, fixture_folder, n, seed, classes, keep_media=False):
    """One clean edit, its null re-encodes and one defect per class. Its own random stream: ``(seed, n)``."""
    np = _np()
    bridge = runtime_bridge.load()
    rt, cc = bridge.rt, bridge.content_checks
    tools = runtime_bridge.tools()
    fixture = a5_fixture.load(fixture_folder)
    thresholds = cc.thresholds_of(PROFILE)
    rng = np.random.default_rng([seed, n])
    folder = Path(out) / "samples" / f"s{n:03d}"
    document = sample_document(fixture, rng)
    video = render(document, folder / "clean", tools, rt)
    norm = rt.normalize_plan(copy.deepcopy(document["plan"]), tools)
    ctx = {
        "fixture": fixture,
        "document": document,
        "video": video,
        "norm": norm,
        "folder": folder,
        "tools": tools,
        "rt": rt,
        "frames": norm["total_frames"],
        "width": norm["width"],
        "height": norm["height"],
        "cuts": cc.cut_times(norm),
        "cc": cc,
    }
    clean = {"render": run_checks(bridge, tools, fixture, document, video, folder / "checks-clean", thresholds)}
    null_v = rewrite_video(tools, video["path"], folder / "null-video.mp4")
    clean["video-reencode"] = run_checks(
        bridge, tools, fixture, document, _ref(rt, null_v), folder / "checks-null-v", thresholds
    )
    null_a = rewrite_audio(tools, video["path"], folder / "null-audio.mp4")
    clean["audio-reencode"] = run_checks(
        bridge, tools, fixture, document, _ref(rt, null_a), folder / "checks-null-a", thresholds
    )
    record = {
        "sample": n,
        "clips": len(document["plan"]["clips"]),
        "clean": {k: check_ids(v) for k, v in clean.items()},
        "clean_measures": {k: _measures(v) for k, v in clean.items()},
        "defects": {},
    }
    for name in classes:
        injected = INJECT[name](ctx, rng)
        doc = injected.get("document", document)
        base = (document, video, injected["writes"]) if name == "frozen-music-gain" else None
        if base is not None:
            rows_clean = run_checks(
                bridge, tools, fixture, doc, injected["clean"], folder / "checks-frozen-clean", thresholds, base=base
            )
            record["clean"]["frozen-revision"] = check_ids(rows_clean)
            record["clean_measures"]["frozen-revision"] = _measures(rows_clean)
        rows = run_checks(
            bridge, tools, fixture, doc, injected["video"], folder / f"checks-{name}", thresholds, base=base
        )
        record["defects"][name] = {
            "detected": failed(rows, DETECTOR[name]),
            "failed_checks": check_ids(rows),
            "detail": injected["detail"],
            "measure": next((r for r in rows if r["id"].startswith(DETECTOR[name])), None),
        }
    if not keep_media:
        for path in folder.rglob("*.mp4"):
            path.unlink()
    return record


def _measure_or_error(out, fixture_folder, n, seed, classes, keep_media=False):
    """A sample that cannot be measured is reported, never dropped and never counted as a detection."""
    try:
        return measure_sample(out, fixture_folder, n, seed, classes, keep_media)
    except Exception as exc:  # noqa: BLE001 - the batch reports every failure and goes on
        return {"sample": n, "error": f"{type(exc).__name__}: {exc}"[:2000]}


def _measures(rows):
    """The numbers behind each passed or failed check, kept so thresholds can be reviewed."""
    keep = (
        "worst_ratio",
        "worst_curvature_ratio",
        "worst_offset",
        "integrated_lufs",
        "max_median_delta_e2000",
        "median_delta_e2000",
        "spectral_change_db",
        "phash_bits",
        "mean_level_delta",
        "union_bbox",
        "count",
    )
    return [{"id": r["id"], "status": r["status"], **{k: r[k] for k in keep if k in r}} for r in rows]


def measure(out, *, samples=50, seed=7, classes=CLASSES, workers=1, log=print, keep_media=False):
    """Run ``samples`` clean edits through every class; write ``defect-calibration.json`` under ``out``."""
    from concurrent.futures import ProcessPoolExecutor

    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    fixture_folder = a5_fixture.build(out / "fixture", runtime_bridge.tools())["folder"]
    records = []
    partial = out / "records.jsonl"

    def keep(record):
        records.append(record)
        with partial.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        _log_record(log, record)

    if workers > 1:
        with ProcessPoolExecutor(max_workers=workers) as pool:
            jobs = [
                pool.submit(_measure_or_error, out, fixture_folder, n, seed, tuple(classes), keep_media)
                for n in range(samples)
            ]
            for job in jobs:
                keep(job.result())
    else:
        for n in range(samples):
            keep(_measure_or_error(out, fixture_folder, n, seed, tuple(classes), keep_media))
    bridge = runtime_bridge.load()
    thresholds = bridge.content_checks.thresholds_of(PROFILE)
    summary = summarize(records, classes)
    summary.update(
        samples=samples,
        seed=seed,
        wall_seconds=round(time.monotonic() - started, 1),
        fixture=a5_fixture.load(fixture_folder)["hashes"],
        thresholds={k: thresholds[k] for k in sorted(thresholds)},
        evidence="synthetic speech-like talk and moving pattern; program checks only; rates calibrate "
        "the program, not how often real edits have these defects or whether a person notices them",
    )
    (out / "defect-calibration.json").write_text(
        json.dumps({**summary, "records": records}, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    return summary


def _log_record(log, record):
    if "error" in record:
        log(f"s{record['sample']:03d}: ERROR {record['error'][:300]}")
        return
    missed = [k for k, v in record["defects"].items() if not v["detected"]]
    flagged = sorted({c for v in record["clean"].values() for c in v})
    log(f"s{record['sample']:03d}: clips={record['clips']} missed={missed or '-'} clean_flags={flagged or '-'}")


def summarize(records, classes=CLASSES):
    errors = [{"sample": r["sample"], "error": r["error"]} for r in records if "error" in r]
    records = [r for r in records if "error" not in r]
    detection = {}
    for name in classes:
        hits = [r["defects"][name]["detected"] for r in records if name in r["defects"]]
        detection[name] = {
            "detected": sum(hits),
            "injected": len(hits),
            "rate": round(sum(hits) / len(hits), 4) if hits else None,
        }
    clean_sets = [ids for r in records for ids in r["clean"].values()]
    checks = sorted({DETECTOR[c] for c in classes} | {c for ids in clean_sets for c in ids})
    false_positive = {
        c: {
            "flagged": sum(c in ids for ids in clean_sets),
            "clean_samples": len(clean_sets),
            "rate": round(sum(c in ids for ids in clean_sets) / len(clean_sets), 4) if clean_sets else None,
        }
        for c in checks
    }
    any_flag = sum(bool(ids) for ids in clean_sets)
    weak_classes = sorted(c for c, d in detection.items() if d["rate"] is None or d["rate"] < MIN_DETECTION)
    noisy_checks = sorted(c for c, f in false_positive.items() if f["rate"] is None or f["rate"] > MAX_FALSE_POSITIVE)
    observation = sorted({DETECTOR[c] for c in weak_classes} | set(noisy_checks))
    return {
        "schema": "defect-calibration/1",
        "detection": detection,
        "false_positive": false_positive,
        "clean_samples_flagged_by_any_check": {
            "flagged": any_flag,
            "clean_samples": len(clean_sets),
            "rate": round(any_flag / len(clean_sets), 4) if clean_sets else None,
        },
        "release_condition": f"every class detected >= {MIN_DETECTION:.0%}, "
        f"every check flags <= {MAX_FALSE_POSITIVE:.0%} of clean samples",
        "errored_samples": errors,
        "release_condition_met": not observation and not errors,
        # Roadmap turn-down rule: a check that misses its class or flags clean edits only observes.
        "observation_only": observation,
        "weak_classes": weak_classes,
        "noisy_checks": noisy_checks,
    }
