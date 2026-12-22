"""Synthetic end-to-end task set with programmatic answers (roadmap batch 5, M4.5; 05-acceptance 二.2).

Five scenarios, each answer decided by a program, each task run three times (pass@3 and pass^3):

==============  ===========================================  =========================================
scenario        synthetic material                            programmatic answer
==============  ===========================================  =========================================
talk cleanup    speech-like talk with an unfinished take, a   kept units and removed intervals; the
                repeated take, fillers and long pauses        rendered plan equals speech-plan-compile's
local revision  a prebuilt Work with a known shot table       changed ids, fields and measured gain;
                                                              frozen intervals unchanged (A3, A5)
fast path       test pattern with a 440 Hz tone               output properties measured from files
highlights      loudness spikes and white flashes at known    every true event inside a kept segment;
                times                                         total duration
captions        the talk's known words and times              cue text equals the words, timing inside
                                                              the words, layout clear of the title
==============  ===========================================  =========================================

Every task compiles from a template (``harness/plan/compile.py``): local revision and fast path
since batch 3, talk cleanup, highlights and captions since batch 6. In those three a mechanical node
lists what the material offers, one ``select`` judgment picks, and another node builds the new Work
from the pick; before batch 6 a scripted procedure here wrote those plans. Negative tasks give the
scripted agent a known wrong pick and pass only when the report says the work failed on the named
check.

Everything is synthetic and the agent is scripted: this measures the program around a model, not a
model, and not how any output looks or sounds. No TTS or ASR is available here, so the talk is a
generated speech-like signal with exact word times and kept text is checked by word ids, not by
re-recognition.
"""

import json
import math
from pathlib import Path

from harness import runtime_bridge
from harness.evals import a5_fixture, vertical, vertical_fixtures

TASKS = Path(__file__).resolve().parents[2] / "evals" / "tasks" / "acceptance-set.json"
TASKS_SCHEMA = vertical.TASKS_SCHEMA
FPS = a5_fixture.FPS
SIZE = a5_fixture.SIZE
FONT_FAMILY = "Noto Sans CJK SC"

# Highlights: events at known times; a loudness spike is a 1.2 s crowd burst, a flash two white frames.
MATCH_SECONDS = 30.0
MATCH_EVENTS = (
    {"id": "e1", "at": 5.0, "loudness": True, "flash": True},
    {"id": "e2", "at": 12.0, "loudness": True, "flash": False},
    {"id": "e3", "at": 19.5, "loudness": False, "flash": True},
    {"id": "e4", "at": 26.0, "loudness": True, "flash": True},
)
BURST_SECONDS, FLASH_DELAY, FLASH_FRAMES = 1.2, 0.2, 2
CROWD_DBFS, BURST_DBFS = -40.0, -14.0
PATTERN_SECONDS, TONE_HZ, TONE_PEAK = 8.0, 440, 0.1


# ---------------------------------------------------------------- fixtures


def _np():
    import numpy

    return numpy


def match_samples():
    """Crowd bed with bursts at the loudness events (mono, 48 kHz)."""
    np = _np()
    rate = a5_fixture.RATE
    rng = np.random.default_rng(a5_fixture.SEED + 7)
    n = int(MATCH_SECONDS * rate)
    bed = np.convolve(rng.standard_normal(n), np.ones(8) / 8, mode="same")
    bed *= 10 ** (CROWD_DBFS / 20) / math.sqrt(float(np.mean(bed**2)))
    for event in MATCH_EVENTS:
        if not event["loudness"]:
            continue
        a, length = int(event["at"] * rate), int(BURST_SECONDS * rate)
        burst = np.convolve(rng.standard_normal(length), np.ones(4) / 4, mode="same")
        envelope = np.minimum(1.0, np.arange(length) / (0.05 * rate)) * np.minimum(
            1.0, (length - np.arange(length)) / (0.3 * rate)
        )
        burst *= envelope * 10 ** (BURST_DBFS / 20) / math.sqrt(float(np.mean(burst**2)))
        bed[a : a + length] += burst
    return np.clip(bed, -1, 1)


def _flash_condition():
    frames = [int(round((e["at"] + FLASH_DELAY) * FPS)) for e in MATCH_EVENTS if e["flash"]]
    return "+".join(f"between(N,{f},{f + FLASH_FRAMES - 1})" for f in frames)


def build_match(tools, path, work):
    a5_fixture.write_wav(work / "match.wav", match_samples())
    w, h = SIZE
    flash = _flash_condition()
    lum = f"if({flash},235,70+30*sin(2*PI*(X/W*1.2-0.35*T))+12*sin(2*PI*(Y/H*0.8+0.21*T)))"
    chroma = f"if({flash},128,128+14*sin(2*PI*(0.15*T+X/W*0.4)))"
    tools.ff(
        [
            "-f",
            "lavfi",
            "-i",
            f"color=c=gray:s={w}x{h}:r={FPS}:d={MATCH_SECONDS},format=yuv444p",
            "-i",
            str(work / "match.wav"),
            "-filter_complex",
            f"[0:v]geq=lum='{lum}':cb='{chroma}':cr='{chroma}',format=yuv420p[v]",
            "-map",
            "[v]",
            "-map",
            "1:a",
            "-t",
            str(MATCH_SECONDS),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "1",
            "-threads",
            "1",
            *vertical_fixtures.TAGS,
            "-c:a",
            "pcm_s16le",
            *vertical_fixtures.BITEXACT,
            str(path),
        ]
    )
    (work / "match.wav").unlink()


def build_pattern(tools, path):
    w, h = SIZE
    tools.ff(
        [
            "-f",
            "lavfi",
            "-i",
            f"testsrc2=s={w}x{h}:r={FPS}:d={PATTERN_SECONDS}",
            # aevalsrc, not sine: the sine source has a fixed 1/8 amplitude, and the answer needs the true peak
            "-f",
            "lavfi",
            "-i",
            f"aevalsrc={TONE_PEAK}*sin(2*PI*{TONE_HZ}*t):s=48000:d={PATTERN_SECONDS}",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-t",
            str(PATTERN_SECONDS),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-g",
            "1",
            "-threads",
            "1",
            *vertical_fixtures.TAGS,
            "-c:a",
            "pcm_s16le",
            *vertical_fixtures.BITEXACT,
            str(path),
        ]
    )


def shot_table(script, pad=0.12):
    """The prebuilt Work: one clip per unit the cleanup rule keeps, frame-aligned, 120 ms pads."""
    words = {w["id"]: w for w in script["words"]}
    units = {u["id"]: u for u in script["units"]}
    clips = []
    for n, unit_id in enumerate(script["expected_keep"]):
        unit = units[unit_id]
        a = round(words[unit["word_ids"][0]]["start"] - pad, 3)
        frames = math.ceil((words[unit["word_ids"][-1]]["end"] + pad - a) * FPS)
        clips.append(
            {"id": f"c{n + 1}", "unit": unit_id, "start": a, "end": round(a + frames / FPS, 4), "text": unit["text"]}
        )
    return clips


def talk_work_document(talk, table):
    w, h = SIZE
    return {
        "schema": "work-document/1",
        "plan": {
            "schema": "execution-plan/1",
            "fps": str(FPS),
            "width": w,
            "height": h,
            "fit": "contain",
            "sources": {"talk": talk["media"]["talk.mkv"]},
            "clips": [
                {"id": c["id"], "source_id": "talk", "start": c["start"], "end": c["end"], "gain_db": 0} for c in table
            ],
        },
        "captions": {
            f"cap-{c['id']}": {
                "clip_id": c["id"],
                "start": 0.06,
                "end": round(c["end"] - c["start"] - 0.06, 3),
                "text": c["text"],
            }
            for c in table
        },
        "caption_style": {
            "font": talk["font"],
            "font_family": FONT_FAMILY,
            "font_size": 18,
            "margin_v": 16,
            "color_rgb": "FFFFFF",
        },
        "audio_tracks": {
            "music": {
                "source": talk["media"]["music.wav"],
                "start": 0,
                "end": 8.0,
                "anchor_clip_id": "c1",
                "offset": 0,
                "gain_db": -8,
            }
        },
        "style_bindings": {},
        "notes": {},
    }


def build(folder, tools=None):
    """Talk, match, pattern and the prebuilt talk Work; the record has the vertical fixture's shape."""
    bridge = runtime_bridge.load()
    rt = bridge.rt
    tools = tools or runtime_bridge.tools()
    folder = Path(folder).resolve()
    folder.mkdir(parents=True)
    talk = a5_fixture.load(a5_fixture.build(folder / "talk", tools)["folder"])
    media, scratch = folder / "media", folder / "build"
    media.mkdir()
    scratch.mkdir()
    build_match(tools, media / "match.mkv", scratch)
    build_pattern(tools, media / "pattern.mkv")
    scratch.rmdir()
    # the caption font goes in as an attachment, under a fixed name whatever font the machine has
    refs = {**talk["media"], "transcript.json": talk["transcript"], "caption-font": talk["font"]}
    refs.update({p.name: {"path": str(p), "sha256": rt.sha256(p)} for p in sorted(media.iterdir())})
    table = shot_table(talk["script_data"])
    document = talk_work_document(talk, table)
    (folder / "work").mkdir()
    receipt = rt.run(
        {
            "operation": "work-version",
            "action": "init",
            "store": str(folder / "work" / "template.sqlite"),
            "work_id": "acceptance-talk",
            "document": document,
            "message": "synthetic shot table",
            "author": "agent",
        },
        folder / "setup" / "init",
        tools,
    )
    if receipt["status"] != "SUCCEEDED":
        raise RuntimeError("FIXTURE_INIT_FAILED: " + str(receipt.get("error")))
    state = receipt["result"]
    record = {
        "schema": "acceptance-fixture/1",
        "folder": str(folder),
        "media": refs,
        "font": talk["font"],
        "talk_folder": talk["folder"],
        "shot_table": table,
        "match_events": [dict(e) for e in MATCH_EVENTS],
        "work": {
            "template": str(folder / "work" / "template.sqlite"),
            "version": state["version"],
            "document_sha256": state["document_sha256"],
        },
        "hashes": {k: v for k, v in vertical_fixtures.file_hashes(folder).items() if not k.startswith("setup/")},
        "note": "synthetic material with exact ground truth; not speech, footage or a viewing judgement",
    }
    rt.write_json(folder / "fixture.json", record)
    return record


def _talk(fixture):
    return a5_fixture.load(fixture["talk_folder"])


# ---------------------------------------------------------------- programmatic answers


def _row(name, ok, **detail):
    return {"id": name, "status": "passed" if ok else "failed", **detail}


def _covers(clips, t):
    return any(c["start"] <= t <= c["end"] for c in clips)


def answers(task, run, fixture, folder, tools):
    """Rows checked against the generator's own ground truth (never against the agent's reading)."""
    want = task.get("answer") or {}
    outputs = (run or {}).get("outputs", {})
    head = outputs.get("readback", {}).get("document")
    clips = (head or {}).get("plan", {}).get("clips", [])
    rows = []
    if "kept_units" in want:
        script = _talk(fixture)["script_data"]
        units = {u["id"]: u for u in script["units"]}
        words = {w["id"]: w for w in script["words"]}
        found = [
            u
            for u in script["units"]
            if any(_covers(clips, (words[i]["start"] + words[i]["end"]) / 2) for i in u["word_ids"])
        ]
        found_ids = [u["id"] for u in found]
        expected = script["expected_keep"] if want["kept_units"] == "rule" else want["kept_units"]
        rows.append(_row("kept_units", found_ids == expected, expected=expected, found=found_ids))
        removed = [u for u in units if u not in expected]
        leaked = [
            u
            for u in removed
            if any(
                _covers(clips, words[i]["start"] + 0.02) or _covers(clips, words[i]["end"] - 0.02)
                for i in units[u]["word_ids"]
            )
        ]
        rows.append(_row("removed_units_absent", not leaked, leaked=leaked))
        compiled = outputs.get("compile", {}).get("plan")
        rows.append(
            _row("plan_equals_compiled", compiled is not None and head is not None and compiled == head["plan"])
        )
    if "longest_internal_silence" in want:
        video = outputs.get("render_head", {}).get("video")
        gap = _longest_silence(tools, video["path"]) if video else None
        rows.append(
            _row(
                "longest_internal_silence",
                gap is not None and gap <= want["longest_internal_silence"],
                limit=want["longest_internal_silence"],
                found=gap,
            )
        )
    if "events_covered" in want:
        events = fixture["match_events"]
        times = [e["at"] + (FLASH_DELAY if e["flash"] and not e["loudness"] else 0.3) for e in events]
        missing = [e["id"] for e, t in zip(events, times, strict=True) if not _covers(clips, t)]
        expected_missing = want["events_covered"].get("missing", [])
        rows.append(
            _row("events_covered", missing == expected_missing, expected_missing=expected_missing, missing=missing)
        )
    if "duration" in want:
        video = outputs.get("render_head", {}).get("video")
        found = tools.probe(video["path"])["duration"] if video else None
        ok = found is not None and abs(found - want["duration"]["value"]) <= want["duration"]["tolerance"]
        rows.append(_row("duration", ok, expected=want["duration"], found=found))
    if "caption_text" in want:
        words = _talk(fixture)["script_data"]["words"]
        cues = sorted((head or {}).get("captions", {}).values(), key=lambda c: c["start"])
        joined, truth = "".join(c["text"] for c in cues), "".join(w["text"] for w in words)
        rows.append(_row("caption_text", joined == truth, expected_chars=len(truth), found_chars=len(joined)))
        inside = all(
            any(w["start"] >= c["start"] - 0.05 and w["end"] <= c["end"] + 0.05 for c in cues if w["text"] in c["text"])
            for w in words
        )
        rows.append(_row("caption_times_cover_words", inside))
    if "failed_checks" in want:
        report = json.loads((Path(folder).parent / "acceptance-report.json").read_text(encoding="utf-8"))
        failed = sorted(
            {
                c["id"].split(":")[0]
                for g in report["gates"].values()
                for c in g.get("checks", [])
                if c.get("status") == "failed"
            }
        )
        missing = [c for c in want["failed_checks"] if c not in failed]
        rows.append(_row("failed_checks", not missing, expected=want["failed_checks"], found=failed))
    if "wav" in want:
        audio = outputs.get("extract", {}).get("audio")
        rows += _wav_answer(tools, audio, want["wav"]) if audio else [_row("wav", False, reason="no output")]
    if "frame_matches_source" in want:
        frames = outputs.get("frames", {}).get("frames") or []
        rows.append(_frame_answer(tools, fixture, frames, want["frame_matches_source"]))
    return rows


def _longest_silence(tools, path, floor_dbfs=-50.0, step=0.02):
    """Longest run of quiet 20 ms windows between the first and last sound in a rendered file."""
    from harness.evals.defects import _np as numpy_loader

    np = numpy_loader()
    raw = tools.ff_bytes(["-i", str(path), "-map", "0:a:0", "-ac", "1", "-ar", "48000", "-f", "f32le", "-"])
    x = np.frombuffer(raw, "<f4").astype(float)
    hop = int(48000 * step)
    level = 20 * np.log10(np.sqrt(np.mean(x[: len(x) // hop * hop].reshape(-1, hop) ** 2, axis=1)) + 1e-12)
    loud = np.flatnonzero(level > floor_dbfs)
    if not len(loud):
        return None
    longest, run = 0, 0
    for quiet in level[loud[0] : loud[-1] + 1] <= floor_dbfs:
        run = run + 1 if quiet else 0
        longest = max(longest, run)
    return round(longest * step, 3)


def _wav_answer(tools, audio, want):
    import wave

    with wave.open(audio["path"], "rb") as handle:
        rate, channels, frames = handle.getframerate(), handle.getnchannels(), handle.getnframes()
        data = handle.readframes(frames)
    np = _np()
    x = np.frombuffer(data, "<i2").astype(float) / 32768
    rms = 20 * math.log10(math.sqrt(float(np.mean(x**2))) + 1e-12)
    return [
        _row("wav_format", (rate, channels) == (want["rate"], want["channels"]), found=[rate, channels]),
        _row("wav_samples", frames == want["samples"], expected=want["samples"], found=frames),
        _row("wav_tone_rms_dbfs", abs(rms - want["rms_dbfs"]) <= 0.5, expected=want["rms_dbfs"], found=round(rms, 2)),
    ]


def _frame_answer(tools, fixture, frames, want):
    """The still equals the source frame at that time, decoded independently (mean abs difference)."""
    if len(frames) != 1:
        return _row("frame_matches_source", False, found=len(frames))
    np = _np()
    w, h = SIZE
    source = fixture["media"][want["source"]]["path"]
    a = np.frombuffer(tools.ff_bytes(["-i", frames[0]["path"], "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]), np.uint8)
    b = np.frombuffer(
        tools.ff_bytes(
            ["-ss", str(want["time"]), "-i", source, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"]
        ),
        np.uint8,
    )
    diff = float(np.mean(np.abs(a.astype(int) - b.astype(int)))) if a.size == b.size == w * h * 3 else None
    return _row("frame_matches_source", diff is not None and diff <= 1.0, mean_abs=diff)


# ---------------------------------------------------------------- batch


def run(out, *, repeat=3, only=None, log=print, tasks_path=TASKS, executor=None):
    return vertical.run_batch(
        vertical.load_tasks(tasks_path),
        out,
        repeat=repeat,
        only=only,
        log=log,
        build=build,
        answers=answers,
        trace_prefix="at",
        executor=executor,
        evidence="synthetic material; scripted agent; program gates "
        "A0–A6 with A5 content checks; no TTS, ASR, viewing or listening",
    )
