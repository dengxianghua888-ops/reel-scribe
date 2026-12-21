"""Numeric golden baselines: statistics, not pixels (engineering review 4.3; roadmap batch 5).

Four fixed cases on deterministic synthetic inputs record the numbers that a change in the renderer,
the caption path or FFmpeg would move:

==============  ==============================================================  =====================
case            what is measured                                                 compared as
==============  ==============================================================  =====================
render-clock    a fixed five-clip Work (one muted clip at 5/4): planned frames,  exact frames; seconds
                decoded frames, stream durations and start times, decoded       within a millisecond
                audio samples, audio end minus picture end                       or one AAC frame
render-colour   the same render against its source: per-clip median ΔE2000      absolute ΔE / codes
                (the A5 colour-cast measure) and the mean Y/U/V shift per clip
lut-readback    an eight-patch chart encoded BT.709 limited and graded by a     absolute ΔE
                fixed LUT through ``color-lut-apply``: the source encode's
                per-patch ΔE2000 and the operation's own readback median/p95
caption-layout  four cues (short CJK, CJK with explicit line breaks, wrapping   pixels; exact lines;
                Latin, mixed) through ``caption_layout.check``: glyph box,       relative coverage
                line count from the alpha rows and total alpha coverage
==============  ==============================================================  =====================

``measure`` runs every case; ``compare`` checks a measurement against the stored baseline and its
tolerances. One baseline holds for every FFmpeg in the CI matrix (6.1, 7.1 and 8.0); the tolerances are
written next to each value and a change to them is a reviewed change to this file's baseline.
Nothing here says whether a picture or caption looks right; it says the numbers did not move.
"""

import copy
import json
import math
import platform
import time
from fractions import Fraction
from pathlib import Path

from harness import runtime_bridge
from harness.evals import a5_fixture

SCHEMA = "numeric-golden/1"
CASES = ("render-clock", "render-colour", "lut-readback", "caption-layout")
BASELINE = Path(__file__).resolve().parents[2] / "evals" / "golden" / "numeric-baseline.json"
FONT_FAMILY = "Noto Sans CJK SC"
KEEP_UNITS = ("s1", "s2-b", "s3", "s4-b", "s6")
FAST_UNIT = "s4-b"
PAD = 0.1
CHART = (
    (200, 140, 110),
    (40, 80, 170),
    (60, 140, 70),
    (220, 200, 60),
    (128, 128, 128),
    (230, 230, 230),
    (30, 30, 30),
    (180, 60, 140),
)
CHART_SIZE = (320, 160)
CAPTIONS = (
    ("short-cjk", "这是一句短字幕", None),
    ("cjk-breaks", "这一句字幕比较长所以在逗号后面换行，后半句单独一行", "，"),
    ("latin-wrap", "Numbers should stay steady across every version of the renderer we support", None),
    ("mixed", "第3版 Version 3，共12项。", None),
)

# Tolerances: (kind, amount). "exact" for counts; "abs" for seconds, codes and ΔE; "rel" for coverage.
TOLERANCE = {
    "render-clock": {
        "plan_total_frames": ("exact", 0),
        "plan_clip_frames": ("exact", 0),
        "video_frames_decoded": ("exact", 0),
        "video_duration": ("abs", 0.001),
        "video_start_time": ("abs", 0.001),
        "audio_start_time": ("abs", 0.001),
        "audio_duration": ("abs", 0.0214),
        "audio_samples_decoded": ("abs", 1024),
        "audio_end_minus_video_end": ("abs", 0.0214),
    },
    "render-colour": {"clip_median_delta_e2000": ("abs", 0.3), "clip_mean_yuv_shift": ("abs", 1.0)},
    "lut-readback": {
        "source_patch_delta_e2000": ("abs", 0.3),
        "readback_median_delta_e2000": ("abs", 0.3),
        "readback_p95_delta_e2000": ("abs", 0.3),
    },
    "caption-layout": {"bbox": ("abs", 2), "lines": ("exact", 0), "alpha_coverage": ("rel", 0.03)},
}


# ---------------------------------------------------------------- inputs


def work_document(fixture):
    """Five kept units with 100 ms pads, frame-aligned; one clip at 5/4 speed; a caption per clip; music."""
    script = fixture["script_data"]
    words = {w["id"]: w for w in script["words"]}
    units = {u["id"]: u for u in script["units"]}
    fps = a5_fixture.FPS
    clips, captions = [], {}
    for n, unit_id in enumerate(KEEP_UNITS):
        unit = units[unit_id]
        first, last = words[unit["word_ids"][0]], words[unit["word_ids"][-1]]
        a = round(first["start"] - PAD, 3)
        frames = math.ceil((last["end"] + PAD - a) * fps)
        clip = {"id": f"c{n + 1}", "source_id": "talk", "start": a, "end": round(a + frames / fps, 4), "gain_db": 0}
        if unit_id == FAST_UNIT:  # muted: a sped-up voice needs the time-stretch helper, which CI does not build
            clip.update(speed="5/4", mute=True)
        clips.append(clip)
        length = (clip["end"] - a) / float(Fraction(clip.get("speed", "1")))
        captions[f"cap-{clip['id']}"] = {
            "clip_id": clip["id"],
            "start": 0.05,
            "end": round(length - 0.1, 3),
            "text": unit["text"],
        }
    media, (w, h) = fixture["media"], fixture["size"]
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
            "font": fixture["font"],
            "font_family": FONT_FAMILY,
            "font_size": 18,
            "margin_v": 16,
            "color_rgb": "FFFFFF",
        },
        "audio_tracks": {
            "music": {
                "source": media["music.wav"],
                "start": 1.0,
                "end": 6.0,
                "anchor_clip_id": "c1",
                "offset": 0,
                "gain_db": -6,
            }
        },
        "style_bindings": {},
        "notes": {},
    }


def caption_document(fixture):
    """One 16 s clip and four non-overlapping cues; the CJK cue carries explicit line-break offsets."""
    import hashlib

    media, (w, h) = fixture["media"], fixture["size"]
    captions = {}
    for n, (cue_id, text, break_after) in enumerate(CAPTIONS):
        cue = {"clip_id": "c1", "start": round(0.5 + 3.5 * n, 3), "end": round(3.5 + 3.5 * n, 3), "text": text}
        if break_after:
            cue["style_override"] = {
                "line_breaks": {
                    "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    "offsets": [text.index(break_after) + 1],
                }
            }
        captions[cue_id] = cue
    return {
        "schema": "work-document/1",
        "plan": {
            "schema": "execution-plan/1",
            "fps": str(a5_fixture.FPS),
            "width": w,
            "height": h,
            "fit": "contain",
            "sources": {"talk": media["talk.mkv"]},
            "clips": [{"id": "c1", "source_id": "talk", "start": 0, "end": 16, "gain_db": 0}],
        },
        "captions": captions,
        # Explicit line breaks bind libass to face 0 of the collection, whose family is the JP one.
        "caption_style": {
            "font": fixture["font"],
            "font_family": "Noto Sans CJK JP",
            "font_size": 18,
            "margin_v": 12,
            "color_rgb": "FFFFFF",
        },
        "audio_tracks": {},
        "style_bindings": {},
        "notes": {},
    }


LAYOUT = {
    "schema": "caption-layout/1",
    "canvas": {"width": 320, "height": 180},
    "subtitle_band": {"x": 0, "y": 72, "width": 320, "height": 108},
    "protected_regions": [{"id": "title", "rect": {"x": 0, "y": 0, "width": 320, "height": 40}}],
}


def chart_video(tools, folder):
    """Eight flat patches, 1 s at 25 fps, BT.709 limited range, tagged; near-lossless 4:4:4 like the colour tests."""
    w, h = CHART_SIZE
    cols, rows = 4, 2
    row = bytearray()
    for y in range(h):
        for x in range(w):
            row += bytes(CHART[(y * rows // h) * cols + x * cols // w])
    raw = folder / "chart.rgb"
    raw.write_bytes(bytes(row) * 25)
    out = folder / "chart.mp4"
    tags = "setparams=colorspace=bt709:color_primaries=bt709:color_trc=bt709:range=tv"
    tools.ff(
        [
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{w}x{h}",
            "-framerate",
            "25",
            "-i",
            str(raw),
            "-vf",
            f"scale=out_color_matrix=bt709:out_range=tv,format=yuv444p,{tags}",
            "-c:v",
            "libx264",
            "-qp",
            "0",
            "-preset",
            "ultrafast",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-color_range",
            "tv",
            str(out),
        ]
    )
    raw.unlink()
    return out


def grade_cube(bridge, folder):
    """A fixed grade (warmer, more contrast, more saturation) as a 33³ cube from the runtime's own grade compiler."""
    import color_adjust_ops
    import color_grade_ops
    import color_numerics as cn

    ops = color_adjust_ops.adjustment_ops({"warmth": 2, "contrast": 2, "saturation": 2})
    spec = color_grade_ops.normalize(
        {"schema": "color-grade/1", "id": "golden", "interpretation": "bt709-sdr-display", "ops": ops}
    )
    grid = cn.identity_table(33)
    table = color_grade_ops.evaluate(*spec, grid.reshape(-1, 3)).reshape(grid.shape)
    path = folder / "golden.cube"
    path.write_text(cn.cube_text(table, "golden"), encoding="utf-8")
    return path


# ---------------------------------------------------------------- cases


def _stream(tools, path, kind):
    probe = tools.probe(str(path))
    return next(s for s in probe["streams"] if s.get("codec_type") == kind)


def _decoded_frames(tools, path):
    out = tools.ff_bytes(["-i", str(path), "-map", "0:v:0", "-f", "framemd5", "-"]).decode()
    return sum(1 for line in out.splitlines() if line and not line.startswith("#"))


def _decoded_samples(tools, path):
    return len(tools.ff_bytes(["-i", str(path), "-map", "0:a:0", "-ac", "1", "-f", "f32le", "-"])) // 4


def _render(bridge, tools, document, folder):
    rt = bridge.rt
    store = folder / "work.sqlite"
    folder.mkdir(parents=True, exist_ok=True)
    init = rt.run(
        {
            "operation": "work-version",
            "action": "init",
            "store": str(store),
            "work_id": "golden",
            "document": document,
            "message": "numeric golden baseline",
            "author": "agent",
        },
        folder / "init",
        tools,
    )
    if init["status"] != "SUCCEEDED":
        raise RuntimeError("GOLDEN_INIT_FAILED: " + json.dumps(init.get("error"), ensure_ascii=False))
    out = rt.run(
        {"operation": "work-render", "store": str(store), "expected_version": init["result"]["version"]},
        folder / "render",
        tools,
    )
    if out["status"] != "SUCCEEDED":
        raise RuntimeError("GOLDEN_RENDER_FAILED: " + json.dumps(out.get("error"), ensure_ascii=False))
    return Path(out["result"]["video"]["path"])


def render_cases(bridge, tools, fixture, folder):
    rt, cc = bridge.rt, bridge.content_checks
    document = work_document(fixture)
    norm = rt.normalize_plan(copy.deepcopy(document["plan"]), tools)
    video = _render(bridge, tools, document, folder / "work")
    v, a = _stream(tools, video, "video"), _stream(tools, video, "audio")
    v_start, a_start = float(v.get("start_time", 0)), float(a.get("start_time", 0))
    v_dur, a_dur = float(v["duration"]), float(a["duration"])
    clock = {
        "plan_total_frames": norm["total_frames"],
        "plan_clip_frames": [[c["output_start_frame"], c["output_end_frame"]] for c in norm["clips"]],
        "video_frames_decoded": _decoded_frames(tools, video),
        "video_duration": round(v_dur, 4),
        "video_start_time": round(v_start, 4),
        "audio_start_time": round(a_start, 4),
        "audio_duration": round(a_dur, 4),
        "audio_samples_decoded": _decoded_samples(tools, video),
        "audio_end_minus_video_end": round(a_start + a_dur - v_start - v_dur, 4),
    }
    forced = {**cc.thresholds_of({}), "colour_delta_e_max": -1.0}  # every clip reports its own median
    rows = cc.colour_cast(tools, str(video), norm, forced)
    medians = {r["id"].split(":", 1)[1]: r["median_delta_e2000"] for r in rows if ":" in r["id"]}
    # Shifts, not levels: the synthetic source is itself a lossy encode that differs between FFmpeg builds.
    thumbs = cc.frames(tools, str(video), 64, 36)
    source = cc.frames(tools, norm["sources"]["talk"]["path"], 64, 36, fps=str(norm["fps"]))
    shifts = []
    for clip in norm["clips"]:
        mid = (clip["output_start_frame"] + clip["output_end_frame"]) // 2
        src = source[cc._source_frame(norm, clip, mid)]
        shifts.append([round(float(thumbs[mid][p, 4:25].mean()) - float(src[p, 4:25].mean()), 2) for p in range(3)])
    colour = {"clip_median_delta_e2000": [medians.get(c["id"]) for c in norm["clips"]], "clip_mean_yuv_shift": shifts}
    return {"render-clock": clock, "render-colour": colour}


def lut_case(bridge, tools, folder):
    import color_numerics as cn

    rt = bridge.rt
    np = cn.numpy()
    folder.mkdir(parents=True, exist_ok=True)
    chart = chart_video(tools, folder)
    w, h = CHART_SIZE
    rgb = (
        np.frombuffer(
            tools.ff_bytes(
                [
                    "-i",
                    str(chart),
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=in_color_matrix=bt709:in_range=tv,format=rgb24",
                    "-f",
                    "rawvideo",
                    "-",
                ]
            ),
            np.uint8,
        ).reshape(h, w, 3)
        / 255.0
    )
    patches = []
    for index, colour in enumerate(CHART):
        r, c = divmod(index, 4)
        cell = rgb[r * h // 2 + 8 : (r + 1) * h // 2 - 8, c * w // 4 + 8 : (c + 1) * w // 4 - 8].reshape(-1, 3)
        measured = cn.lab_from_rgb01(np.median(cell, axis=0)[None, :])[0]
        declared = cn.lab_from_rgb01(np.array([colour], float) / 255.0)[0]
        patches.append(round(float(cn.ciede2000(measured, declared)[0]), 3))
    cube = grade_cube(bridge, folder)
    receipt = rt.run(
        {
            "operation": "color-lut-apply",
            "source": {"path": str(chart), "sha256": rt.sha256(chart)},
            "input_color": {"space": "bt709-sdr", "range": "limited", "basis": "verified-metadata"},
            "interpolation": "tetrahedral",
            "layers": [{"lut": {"path": str(cube), "sha256": rt.sha256(cube)}, "ranges": [[0, 20]]}],
        },
        folder / "apply",
        tools,
    )
    if receipt["status"] != "SUCCEEDED":
        raise RuntimeError("GOLDEN_LUT_FAILED: " + json.dumps(receipt.get("error"), ensure_ascii=False))
    frames = _find(receipt["result"], "frames")
    return {
        "source_patch_delta_e2000": patches,
        "readback_median_delta_e2000": [f["delta_e2000_median"] for f in frames],
        "readback_p95_delta_e2000": [f["delta_e2000_p95"] for f in frames],
    }


def _find(value, key):
    """The readback rows, wherever the receipt nests them."""
    if isinstance(value, dict):
        if key in value and isinstance(value[key], list) and value[key] and "delta_e2000_median" in value[key][0]:
            return value[key]
        for item in value.values():
            found = _find(item, key)
            if found is not None:
                return found
    return None


def _lines(mask_path):
    """Horizontal glyph bands in the alpha mask: rows with any coverage, split by an empty row."""
    from PIL import Image

    mask = Image.open(mask_path).convert("L")
    w, h = mask.size
    data = mask.tobytes()
    rows = [any(data[y * w : (y + 1) * w]) for y in range(h)]
    lines, inside = 0, False
    for filled in rows:
        if filled and not inside:
            lines += 1
        inside = filled
    return lines, sum(data) / 255.0


def caption_case(bridge, tools, fixture, folder):
    import caption_layout

    document = caption_document(fixture)
    folder.mkdir(parents=True, exist_ok=True)
    result = caption_layout.check(document, copy.deepcopy(LAYOUT), folder / "layout", tools)
    cues = {}
    for row in result["observations"]:
        lines, coverage = _lines(row["mask"]["path"])
        cues[row["cue_id"]] = {"bbox": row["bbox"], "lines": lines, "alpha_coverage": round(coverage, 1)}
    return {name: cues[name] for name, _, _ in CAPTIONS}


# ---------------------------------------------------------------- run and compare


def environment(tools):
    doctor = tools.doctor()
    return {
        "ffmpeg": doctor.get("ffmpeg", {}).get("version"),
        "ffprobe": doctor.get("ffprobe", {}).get("version"),
        "python": platform.python_version(),
    }


def measure(out, *, cases=CASES, log=print):
    """Run the cases on a freshly built fixture under ``out``; returns {case: metrics} plus provenance."""
    bridge = runtime_bridge.load()
    tools = runtime_bridge.tools()
    out = Path(out).resolve()
    out.mkdir(parents=True, exist_ok=False)
    started = time.monotonic()
    fixture = a5_fixture.load(a5_fixture.build(out / "fixture", tools)["folder"])
    results = {}
    if {"render-clock", "render-colour"} & set(cases):
        both = render_cases(bridge, tools, fixture, out / "render")
        results.update({k: v for k, v in both.items() if k in cases})
        log("render cases measured")
    if "lut-readback" in cases:
        results["lut-readback"] = lut_case(bridge, tools, out / "lut")
        log("lut readback measured")
    if "caption-layout" in cases:
        results["caption-layout"] = caption_case(bridge, tools, fixture, out / "captions")
        log("caption layout measured")
    return {
        "schema": SCHEMA,
        "environment": environment(tools),
        "font_sha256": fixture["font"]["sha256"],
        "cases": results,
        "wall_seconds": round(time.monotonic() - started, 1),
    }


def baseline_from(measurement):
    """A baseline file body: each value with the tolerance it will be compared under."""
    cases = {}
    for case, metrics in measurement["cases"].items():
        if case == "caption-layout":
            cases[case] = {
                cue: {k: {"value": v, "tolerance": list(TOLERANCE[case][k])} for k, v in m.items()}
                for cue, m in metrics.items()
            }
        else:
            cases[case] = {k: {"value": v, "tolerance": list(TOLERANCE[case][k])} for k, v in metrics.items()}
    return {
        "schema": SCHEMA,
        "recorded_with": measurement["environment"],
        "font_sha256": measurement["font_sha256"],
        "evidence": "synthetic fixtures; statistics of program output, not a viewing judgement",
        "cases": cases,
    }


def _within(kind, amount, base, value):
    if isinstance(base, list):
        if not isinstance(value, list) or len(value) != len(base):
            return False, None
        checks = [_within(kind, amount, b, v) for b, v in zip(base, value, strict=True)]
        worst = max((d for _, d in checks if d is not None), default=0)
        return all(ok for ok, _ in checks), worst
    if base is None or value is None:
        return base == value, 0 if base == value else None
    delta = abs(value - base)
    if kind == "exact":
        return delta == 0, delta
    if kind == "rel":
        rel = delta / abs(base) if base else delta
        return rel <= amount + 1e-12, round(rel, 4)
    return delta <= amount + 1e-9, round(delta, 4)


def compare(measurement, baseline):
    """Rows of (case, metric, status, worst deviation, tolerance); status failed when outside tolerance."""
    rows = []
    if measurement["font_sha256"] != baseline["font_sha256"]:
        rows.append(
            {
                "case": "*",
                "metric": "font_sha256",
                "status": "failed",
                "detail": "caption font differs from the one the baseline was recorded with",
            }
        )
    for case, metrics in baseline["cases"].items():
        got = measurement["cases"].get(case)
        if got is None:
            rows.append({"case": case, "metric": "*", "status": "not_run"})
            continue
        flat = (
            [(f"{cue}.{k}", spec, got.get(cue, {}).get(k)) for cue, m in metrics.items() for k, spec in m.items()]
            if case == "caption-layout"
            else [(k, spec, got.get(k)) for k, spec in metrics.items()]
        )
        for name, spec, value in flat:
            kind, amount = spec["tolerance"]
            ok, worst = _within(kind, amount, spec["value"], value)
            rows.append(
                {
                    "case": case,
                    "metric": name,
                    "status": "passed" if ok else "failed",
                    "deviation": worst,
                    "tolerance": [kind, amount],
                    **({} if ok else {"baseline": spec["value"], "measured": value}),
                }
            )
    return rows


def load_baseline(path=BASELINE):
    return json.loads(Path(path).read_text(encoding="utf-8"))
