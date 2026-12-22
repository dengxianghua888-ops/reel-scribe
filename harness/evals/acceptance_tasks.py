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

Template tasks (local revision, fast path) compile from the batch-3 templates. Talk cleanup,
highlights and captions have no template until batch 6: for them a scripted procedure reads the
material the way an agent would and writes a ``plan-graph/1`` itself, which then goes through the
same six static checks, executor, gates (A2–A5), report, reply and A6 as a template plan. Negative
tasks give the procedure a known mistake and pass only when the report says the work failed.

Everything is synthetic and the agent is scripted: this measures the program around a model, not a
model, and not how any output looks or sounds. No TTS or ASR is available here, so the talk is a
generated speech-like signal with exact word times and kept text is checked by word ids, not by
re-recognition.
"""

import copy
import json
import math
from pathlib import Path

from harness import runtime_bridge
from harness.evals import a5_fixture, vertical, vertical_fixtures
from harness.plan.compile import Builder, _in, _out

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

# Scripted agent knowledge: words it treats as fillers, the gap that separates phrases.
FILLERS = ("嗯", "啊", "呃", "那个", "就是")
PHRASE_GAP = 0.18
TITLE = {"x": 0, "y": 0, "width": 320, "height": 40}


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
    refs = {**talk["media"], "transcript.json": talk["transcript"]}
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


# ---------------------------------------------------------------- scripted agent: reading material


def phrases(words):
    """Split the transcript where the silence between words is at least ``PHRASE_GAP``."""
    groups, current = [], []
    for word in words:
        if current and word["start"] - current[-1]["end"] >= PHRASE_GAP:
            groups.append(current)
            current = []
        current.append(word)
    return groups + ([current] if current else [])


def cleanup_selection(words):
    """The stated rule: drop fillers; of phrases that start alike, keep only the last (complete) one."""
    spoken = [p for p in phrases(words) if not all(w["text"] in FILLERS for w in p)]
    keep = []
    for n, phrase in enumerate(spoken):
        following = spoken[n + 1] if n + 1 < len(spoken) else None
        if following is not None and following[0]["text"] == phrase[0]["text"]:
            continue  # an earlier take of the next phrase
        keep.append(phrase)
    return keep


def _segments(words, keep, duration, fps=FPS, pad=0.12, margin=0.08):
    """Frame-aligned spans around each kept phrase that never reach a neighbouring word."""
    index = {w["id"]: i for i, w in enumerate(words)}
    spans = []
    for phrase in keep:
        first, last = index[phrase[0]["id"]], index[phrase[-1]["id"]]
        before = words[first - 1]["end"] if first else 0.0
        after = words[last + 1]["start"] if last + 1 < len(words) else duration
        a = round(max(before + 0.03, phrase[0]["start"] - min(pad, phrase[0]["start"] - before - 0.03)), 3)
        frames = math.ceil((phrase[-1]["end"] + min(pad, after - phrase[-1]["end"] - margin) - a) * fps)
        spans.append((a, round(a + frames / fps, 4)))
    return spans


def signal_events(scan, *, flash_luma=180.0, loud_dbfs=-26.0, merge=1.0):
    """Candidate peaks from a ``media-signal-scan``: white frames and loud windows, merged by time."""
    flashes = [r["time"] for r in scan["video"]["frames"] if r["mean_luma"] >= flash_luma]
    windows = scan["audio"]["windows"]
    loud, run = [], []
    for w in windows + [None]:
        if w is not None and w["rms_dbfs"] is not None and w["rms_dbfs"] >= loud_dbfs:
            run.append(w)
        elif run:
            top = max(run, key=lambda x: x["rms_dbfs"])
            loud.append(round((top["start"] + top["end"]) / 2, 3))
            run = []
    times = sorted(set(round(t, 3) for t in flashes) | set(loud))
    clusters = []
    for t in times:
        if clusters and t - clusters[-1][-1] <= merge:
            clusters[-1].append(t)
        else:
            clusters.append([t])
    return [{"first": c[0], "last": c[-1], "candidates": c} for c in clusters]


# ---------------------------------------------------------------- plans written by the procedures


def _envelope(bridge, spec, trace_id, profile, procedure, nodes, assumptions):
    return {
        "schema": "plan-graph/1",
        "trace_id": trace_id,
        "task_spec_sha256": bridge.rt.fingerprint(spec),
        "template": "procedure/" + procedure,
        "delivery_mode": spec["delivery_mode"],
        "acceptance_profile": profile["id"],
        "frozen_targets": {"clip_ids": [], "caption_ids": [], "audio_ids": [], "tracks": []},
        "frozen_notes": [],
        "budget": spec.get("budget"),
        "confirmations": [],
        "assumptions": assumptions,
        "downgrades": [],
        "base": None,
        "nodes": nodes,
    }


def _new_work(b, folder, document, content, values, thresholds, *, evidence=(), intent=None):
    """snapshot → (evidence) → init a new Work → render → read back → A2, A3, A5, A4."""
    store = folder.parent / "work" / "work.sqlite"
    store.parent.mkdir(parents=True, exist_ok=True)
    writes = {
        "clip_ids": sorted(c["id"] for c in document["plan"]["clips"]),
        "caption_ids": sorted(document["captions"]),
        "audio_ids": sorted(document["audio_tracks"]),
        "tracks": [],
    }
    b.add(
        "init",
        "work-version",
        "commit",
        writes=writes,
        after=list(evidence) or None,
        intent=intent,
        params={
            "action": "init",
            "store": str(store),
            "work_id": "procedure",
            "document": document,
            "message": "agent edit",
            "author": "agent",
        },
        outputs={"state": _out("result", "work-state"), "version": _out("result.version", "work-version")},
    )
    b.add(
        "render_head",
        "work-render",
        "mechanical",
        role="deliverable",
        params={"store": str(store)},
        intent=intent,
        inputs={"expected_version": _in("init.version", "work-version")},
        outputs={"video": _out("result.video", "media-ref"), "render": _out("result", "json")},
    )
    b.add(
        "readback",
        "work-version",
        "mechanical",
        params={"action": "read", "store": str(store)},
        after=["init"],
        outputs={"state": _out("result", "work-state"), "document": _out("result.document", "work-document")},
    )
    b.gate(
        "gate_tech",
        "A2",
        [{"kind": "work-render"}],
        inputs={"video": _in("render_head.video", "media-ref"), "document": _in("readback.document", "work-document")},
        covers=["render_head"],
        thresholds=thresholds,
    )
    b.gate(
        "gate_constraints",
        "A3",
        [{"kind": "sources-unchanged"}],
        inputs={"snapshot": _in("snapshot.snapshot", "json")},
        covers=["init", "render_head"],
        after=["render_head"],
    )
    b.gate(
        "gate_content",
        "A5",
        content,
        values=values,
        thresholds=thresholds,
        covers=["init", "render_head"],
        inputs={"document": _in("readback.document", "work-document"), "video": _in("render_head.video", "media-ref")},
    )
    b.gate(
        "gate_readback",
        "A4",
        [{"kind": "commit-readback"}, {"kind": "render-readback"}],
        values={"candidate_document": document},
        inputs={
            "state": _in("readback.state", "work-state"),
            "committed_version": _in("init.version", "work-version"),
            "render": _in("render_head.render", "json"),
            "video": _in("render_head.video", "media-ref"),
        },
        covers=["init", "render_head"],
    )
    return store


def _intent_id(spec):
    return next((i["id"] for i in spec["intents"] if i.get("kind") == "scenario"), spec["intents"][0]["id"])


def plan_talk_cleanup(task, spec, *, fixture, agent, folder, trace_id, profile, **_):
    bridge = runtime_bridge.load()
    talk = _talk(fixture)
    transcript = copy.deepcopy(talk["transcript_data"])
    words = transcript["words"]
    keep = cleanup_selection(words)
    # what the rule says stays, one item per phrase, fixed before any choice is made
    must_keep = [{"id": f"rule-{n + 1}", "word_ids": [w["id"] for w in p]} for n, p in enumerate(keep)]
    fault = (task.get("answers") or {}).get("fault") or {}
    chosen = [p for n, p in enumerate(keep) if n != fault.get("drop_phrase")]
    agent.calls.append({"op": "read-transcript", "node": "planning"})
    duration = talk["script_data"]["duration"]
    spans = _segments(words, chosen, duration)
    ref = fixture["media"]["transcript.json"]
    segments = [
        {
            "id": f"k{n + 1}",
            "word_ids": [w["id"] for w in p],
            "start": a,
            "end": b_,
            "gain_db": 0,
            "boundary_evidence": {"method": "alignment-review", "artifact": ref},
        }
        for n, (p, (a, b_)) in enumerate(zip(chosen, spans, strict=True))
    ]
    w, h = SIZE
    output = {"fps": str(FPS), "width": w, "height": h, "fit": "contain"}
    document = {
        "schema": "work-document/1",
        "plan": {
            "schema": "execution-plan/1",
            **output,
            "sources": {"speech": transcript["source"]},
            "clips": [
                {"id": s["id"], "source_id": "speech", "start": s["start"], "end": s["end"], "gain_db": 0}
                for s in segments
            ],
        },
        "captions": {},
        "caption_style": None,
        "audio_tracks": {},
        "style_bindings": {},
        "notes": {},
    }
    b = Builder(bridge)
    intent = _intent_id(spec)
    b.add(
        "snapshot",
        "source-snapshot",
        "mechanical",
        params={"sources": [transcript["source"], ref]},
        outputs={"snapshot": _out("result", "json")},
    )
    b.add(
        "transcript",
        "transcript-import",
        "mechanical",
        params={"transcript": transcript},
        outputs={"revision": _out("result.revision", "text")},
    )
    b.add(
        "compile",
        "speech-plan-compile",
        "mechanical",
        intent=intent,
        params={
            "transcript": transcript,
            "output": output,
            "segments": segments,
            "protected_word_ids": [w_ for s in segments for w_ in s["word_ids"]],
            "allow_reorder": False,
        },
        inputs={"expected_revision": _in("transcript.revision", "text")},
        outputs={
            "plan": _out("artifact-json:execution-plan.json", "execution-plan"),
            "decisions": _out("artifact-json:speech-decisions.json", "json"),
        },
    )
    kept_text = "".join(w_["text"] for p in keep for w_ in p)
    content = [
        {"kind": "speech-cuts", "must_keep": must_keep, "expected_text": kept_text},
        {"kind": "picture-defects"},
        {"kind": "sound-defects"},
    ]
    _new_work(
        b,
        folder,
        document,
        content,
        {"transcripts": {"speech": transcript}},
        profile["thresholds"],
        evidence=["compile"],
        intent=intent,
    )
    assumptions = [
        {"field": "phrases", "value": PHRASE_GAP, "why": "停顿不短于这个秒数就当作两句之间"},
        {"field": "fillers", "value": list(FILLERS), "why": "按常见语气词表删除"},
        {
            "field": "takes",
            "value": "开头相同的相邻句视为同一句的多次说法，保留最后一次",
            "why": "原话：同一句说了几遍的只留最后一次完整的",
        },
    ]
    return _envelope(bridge, spec, trace_id, profile, "talk-cleanup", b.nodes, assumptions)


def plan_highlights(task, spec, *, fixture, agent, folder, trace_id, profile, tools, **_):
    bridge = runtime_bridge.load()
    rt = bridge.rt
    source = fixture["media"]["match.mkv"]
    scan = rt.run(
        {
            "operation": "media-signal-scan",
            "source": source,
            "start": 0,
            "end": MATCH_SECONDS,
            "max_rows": 100000,
            "video": {"width": 32, "height": 18, "delta_threshold": 40},
            "audio": {"sample_rate": 16000, "window_samples": 1600, "rms_threshold_db": -26},
        },
        folder / "scan",
        tools,
    )
    if scan["status"] != "SUCCEEDED":
        raise RuntimeError("HIGHLIGHT_SCAN_FAILED: " + str(scan.get("error")))
    agent.calls.append({"op": "read-signals", "node": "planning"})
    events = signal_events(scan["result"])
    target = float(task["params"]["target_seconds"])
    each = target / max(1, len(events))
    fault = (task.get("answers") or {}).get("fault") or {}
    spans = []
    for n, event in enumerate(events):
        a = event["first"] - 1.0 + (fault.get("shift_seconds", 0) if n == fault.get("event") else 0)
        a = min(max(0.0, round(a * FPS) / FPS), MATCH_SECONDS - each)
        spans.append((round(a, 4), round(a + round(each * FPS) / FPS, 4)))
    w, h = SIZE
    document = {
        "schema": "work-document/1",
        "plan": {
            "schema": "execution-plan/1",
            "fps": str(FPS),
            "width": w,
            "height": h,
            "fit": "contain",
            "sources": {"match": source},
            "clips": [
                {"id": f"h{n + 1}", "source_id": "match", "start": a, "end": b_, "gain_db": 0}
                for n, (a, b_) in enumerate(spans)
            ],
        },
        "captions": {},
        "caption_style": None,
        "audio_tracks": {},
        "style_bindings": {},
        "notes": {},
    }
    b = Builder(bridge)
    intent = _intent_id(spec)
    b.add(
        "snapshot",
        "source-snapshot",
        "mechanical",
        params={"sources": [source]},
        outputs={"snapshot": _out("result", "json")},
    )
    peaks = [t for e in events for t in e["candidates"]]
    content = [
        {"kind": "highlight-coverage", "target_seconds": target},
        {"kind": "picture-defects"},
        {"kind": "sound-defects"},
    ]
    _new_work(
        b,
        folder,
        document,
        content,
        {"segments": [list(s) for s in spans], "peaks": peaks},
        profile["thresholds"],
        intent=intent,
    )
    assumptions = [
        {
            "field": "peaks",
            "value": {"white_luma": 180, "loud_dbfs": -26},
            "why": "高光按测得的闪白与响度峰值选，不判断精彩程度",
        },
        {"field": "window", "value": "峰前 1 秒起，每段等长，总长按原话", "why": "原话只给了总时长"},
    ]
    return _envelope(bridge, spec, trace_id, profile, "highlights", b.nodes, assumptions)


def caption_cues(words, *, max_chars=16, max_cps=9.0):
    """One cue per phrase; a phrase too long to read is split at a word boundary."""
    cues = []
    for phrase in phrases(words):
        parts, current = [], []
        for word in phrase:
            text = "".join(w["text"] for w in current + [word])
            span = word["end"] - (current[0]["start"] if current else word["start"])
            if current and (len(text) > max_chars or len(text) / max(span, 1e-3) > max_cps):
                parts.append(current)
                current = []
            current.append(word)
        parts.append(current)
        cues.extend(parts)
    return cues


def plan_captions(task, spec, *, fixture, agent, folder, trace_id, profile, **_):
    bridge = runtime_bridge.load()
    talk = _talk(fixture)
    words = talk["transcript_data"]["words"]
    duration = talk["script_data"]["duration"]
    agent.calls.append({"op": "read-transcript", "node": "planning"})
    fault = (task.get("answers") or {}).get("fault") or {}
    groups = caption_cues(words)
    captions = {}
    for n, group in enumerate(groups):
        start, end = group[0]["start"], group[-1]["end"]
        nxt = groups[n + 1][0]["start"] if n + 1 < len(groups) else duration
        captions[f"cue-{n + 1:02d}"] = {
            "clip_id": "all",
            "start": round(start, 3),
            "end": round(min(end + 0.25, nxt - 0.04), 3),
            "text": "".join(w["text"] for w in group),
        }
    w, h = SIZE
    frames = math.floor(duration * FPS)
    document = {
        "schema": "work-document/1",
        "plan": {
            "schema": "execution-plan/1",
            "fps": str(FPS),
            "width": w,
            "height": h,
            "fit": "contain",
            "sources": {"talk": talk["media"]["talk.mkv"]},
            "clips": [{"id": "all", "source_id": "talk", "start": 0, "end": round(frames / FPS, 4), "gain_db": 0}],
        },
        "captions": captions,
        "caption_style": {
            "font": talk["font"],
            "font_family": FONT_FAMILY,
            "font_size": 18,
            "margin_v": fault.get("margin_v", 16),
            "color_rgb": "FFFFFF",
        },
        "audio_tracks": {},
        "style_bindings": {},
        "notes": {},
    }
    b = Builder(bridge)
    intent = _intent_id(spec)
    b.add(
        "snapshot",
        "source-snapshot",
        "mechanical",
        params={"sources": [talk["media"]["talk.mkv"], talk["font"]]},
        outputs={"snapshot": _out("result", "json")},
    )
    content = [
        {"kind": "caption-layout", "protected_regions": [{"id": "title", "rect": TITLE}]},
        {"kind": "picture-defects"},
    ]
    _new_work(b, folder, document, content, {}, profile["thresholds"], intent=intent)
    assumptions = [
        {
            "field": "cues",
            "value": {"phrase_gap": PHRASE_GAP, "max_chars": 16, "max_cps": 9},
            "why": "一屏一句：按停顿分句，过长再按词拆",
        },
        {"field": "title", "value": TITLE, "why": "原话：别压住画面上方的标题"},
    ]
    return _envelope(bridge, spec, trace_id, profile, "captions", b.nodes, assumptions)


PLANNERS = {"talk-cleanup": plan_talk_cleanup, "highlights": plan_highlights, "captions": plan_captions}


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
        planners=PLANNERS,
        answers=answers,
        trace_prefix="at",
        executor=executor,
        evidence="synthetic material; scripted agent and scripted procedures; program gates "
        "A0–A6 with A5 content checks; no TTS, ASR, viewing or listening",
    )
