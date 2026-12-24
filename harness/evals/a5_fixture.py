"""Synthetic talk material with exact ground truth for A5 checks (roadmap batch 5, M4.3–M4.5).

``talk.mkv`` holds a speech-like sound track and a moving picture:

- each "word" is one voiced stretch: a harmonic series on a gliding pitch, weighted by two formant
  bumps and shaped by an attack/decay envelope with a slow tremolo; gaps carry a -62 dBFS noise floor;
- the script has sentences, an incomplete take, a filler, a repeated take and a long pause, so
  "keep the last complete take, drop fillers and long pauses" has one programmatic answer;
- the picture is a two-dimensional pattern that drifts and changes brightness and tint without
  repeating within the clip, so frame order and picture lag are measurable.

It is not speech and not camera footage. No recogniser can read it, and nothing measured on it says
how a real voice edit looks or sounds. It gives cut points, word boundaries, loudness and sync an
exact answer, which is what A5 calibration and the end-to-end task set need.

Word times are the generator's own placement. The transcript records that as its origin and uses
``model-aligned`` as the timing class (an automatic method with exact boundaries); it never claims a
human check.

Layout under ``folder``::

    talk.mkv          speech-like sound + moving picture (25 fps, 320x180, PCM 48 kHz mono)
    broll.mkv         4 s of a different moving pattern with its own tone bed
    music.wav         24 s chord bed at about -30 dBFS (the background music of a Work)
    transcript.json   word-transcript/1 for talk.mkv
    script.json       sentences, takes, fillers and pauses with word ids, and the expected keep list
    fixture.json      hashes of every file above
"""

import json
import math
from pathlib import Path

from harness import runtime_bridge
from harness.evals import vertical_fixtures

RATE = 48000
FPS = 25
SIZE = (320, 180)
NOISE_DBFS = -62.0
WORD_DBFS = -19.0
SEED = 20261220

# (kind, id, text) or ("pause", seconds). Words are separated by spaces. The cleanup rule for the task set:
# keep the last complete take of each group, drop fillers and any pause longer than one second.
SCRIPT = (
    ("sentence", "s1", "大家好 今天 聊聊 剪辑"),
    ("pause", 0.55),
    ("take", "s2-a", "这个 工具的"),
    ("pause", 0.22),
    ("filler", "f1", "嗯"),
    ("pause", 0.35),
    ("take", "s2-b", "这个 工具的 用法 很简单"),
    ("pause", 1.6),
    ("sentence", "s3", "先 导入 素材"),
    ("pause", 0.5),
    ("take", "s4-a", "然后 按 节奏 剪"),
    ("pause", 0.45),
    ("take", "s4-b", "然后 按照 节奏 剪开"),
    ("pause", 0.5),
    ("sentence", "s5", "最后 加上 字幕"),
    ("pause", 1.3),
    ("filler", "f2", "那个"),
    ("pause", 0.4),
    ("sentence", "s6", "谢谢 大家"),
    ("pause", 0.6),
)
TAKE_GROUPS = {"s2": ["s2-a", "s2-b"], "s4": ["s4-a", "s4-b"]}
COMPLETE = {"s2-a": False, "s2-b": True, "s4-a": True, "s4-b": True}
LEAD_IN = 0.6

PICTURE = {
    "talk": (
        "120+45*sin(2*PI*(X/W*1.6+Y/H*0.4-0.53*T))+28*sin(2*PI*0.37*T+1.3*sin(2*PI*0.11*T))"
        "+8*sin(2*PI*(Y/H*2.2+0.29*T))",
        "128+22*sin(2*PI*(0.17*T+X/W*0.3))",
        "128+22*cos(2*PI*(0.13*T-Y/H*0.25))",
    ),
    "broll": (
        "110+50*cos(2*PI*(X/W*0.7-Y/H*1.1+0.41*T))+30*sin(2*PI*0.23*T)",
        "150+18*sin(2*PI*(0.31*T-Y/H*0.5))",
        "100+20*cos(2*PI*(0.19*T+X/W*0.6))",
    ),
}


def _np():
    import numpy

    return numpy


def _syllables(rng, text, start):
    """Duration of one word from its characters."""
    return sum(0.15 + rng.uniform(-0.025, 0.035) for _ in text)


def build_script(seed=SEED):
    """Word layout: ids, text, start, end and the group each word belongs to."""
    np = _np()
    rng = np.random.default_rng(seed)
    t, words, units = LEAD_IN, [], []
    for item in SCRIPT:
        if item[0] == "pause":
            t += item[1]
            continue
        kind, unit_id, text = item
        ids = []
        for n, token in enumerate(text.split()):
            if n:
                t += float(rng.uniform(0.07, 0.13))
            length = _syllables(rng, token, t)
            wid = f"w{len(words) + 1:03d}"
            words.append(
                {
                    "id": wid,
                    "text": token,
                    "start": round(t, 4),
                    "end": round(t + length, 4),
                    "unit": unit_id,
                    "f0": float(rng.uniform(135, 175)),
                    "formants": [float(rng.uniform(450, 800)), float(rng.uniform(1100, 2100))],
                }
            )
            ids.append(wid)
            t += length
        units.append(
            {
                "id": unit_id,
                "kind": kind,
                "text": text.replace(" ", ""),
                "word_ids": ids,
                "start": words[-len(ids)]["start"],
                "end": words[-1]["end"],
            }
        )
    duration = round(t + 0.6, 2)
    keep = []
    for unit in units:
        if unit["kind"] == "filler":
            continue
        group = next((g for g, members in TAKE_GROUPS.items() if unit["id"] in members), None)
        if group:
            complete = [m for m in TAKE_GROUPS[group] if COMPLETE[m]]
            if unit["id"] != complete[-1]:
                continue
        keep.append(unit["id"])
    return {
        "schema": "a5-talk-script/1",
        "seed": seed,
        "duration": duration,
        "words": words,
        "units": units,
        "take_groups": TAKE_GROUPS,
        "complete_takes": COMPLETE,
        "expected_keep": keep,
        "rule": "每组保留最后一次完整说法；删除语气词；删除超过 1 秒的停顿",
    }


def _word_signal(np, rng, word):
    n = int(round((word["end"] - word["start"]) * RATE))
    t = np.arange(n) / RATE
    length = max(t[-1], 1e-3)
    glide = word["f0"] * (1 + 0.07 * np.sin(np.pi * t / length + rng.uniform(0, 2)))
    phase = 2 * np.pi * np.cumsum(glide) / RATE
    f1, f2 = word["formants"]
    signal = np.zeros(n)
    for k in range(1, 26):
        freq = k * word["f0"]
        if freq > 6000:
            break
        weight = (np.exp(-(((freq - f1) / 260) ** 2)) + 0.6 * np.exp(-(((freq - f2) / 380) ** 2)) + 0.08) / k**0.6
        signal += weight * np.sin(k * phase + rng.uniform(0, 2 * np.pi))
    attack, release = int(0.025 * RATE), int(0.045 * RATE)
    envelope = np.ones(n)
    envelope[:attack] = 0.5 - 0.5 * np.cos(np.linspace(0, np.pi, attack))
    envelope[-release:] = np.minimum(envelope[-release:], 0.5 + 0.5 * np.cos(np.linspace(0, np.pi, release)))
    envelope *= 1 + 0.18 * np.sin(2 * np.pi * rng.uniform(4, 6) * t)
    signal *= envelope
    rms = math.sqrt(float(np.mean(signal**2))) or 1.0
    return signal * (10 ** (WORD_DBFS / 20) / rms)


def talk_samples(script, seed=SEED):
    np = _np()
    rng = np.random.default_rng(seed + 1)
    total = int(round(script["duration"] * RATE))
    noise = rng.standard_normal(total) * 10 ** (NOISE_DBFS / 20)
    signal = noise.copy()
    for word in script["words"]:
        a = int(round(word["start"] * RATE))
        piece = _word_signal(np, rng, word)
        signal[a : a + len(piece)] += piece
    return np.clip(signal, -1, 1)


def music_samples(seconds=24.0, seed=SEED):
    """A sustained chord with a slow swell: a stand-in for a background music bed."""
    np = _np()
    t = np.arange(int(seconds * RATE)) / RATE
    chord = (261.63, 329.63, 392.0, 523.25)
    signal = sum(np.sin(2 * np.pi * f * t + i) / (1 + i * 0.4) for i, f in enumerate(chord))
    signal *= 0.75 + 0.25 * np.sin(2 * np.pi * t / 4.0)
    rms = math.sqrt(float(np.mean(signal**2)))
    return signal * (10 ** (-30 / 20) / rms)


def write_wav(path, samples, channels=1):
    import wave

    np = _np()
    pcm = np.round(np.clip(samples, -1, 1) * 32767).astype("<i2")
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(pcm.tobytes())


def _mux(tools, path, picture, seconds, wav):
    w, h = SIZE
    lum, cb, cr = PICTURE[picture]
    tools.ff(
        [
            "-f",
            "lavfi",
            "-i",
            f"color=c=gray:s={w}x{h}:r={FPS}:d={seconds},format=yuv444p",
            "-i",
            str(wav),
            "-filter_complex",
            f"[0:v]geq=lum='{lum}':cb='{cb}':cr='{cr}',format=yuv420p[v]",
            "-map",
            "[v]",
            "-map",
            "1:a",
            "-t",
            str(seconds),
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


def transcript(script, talk_ref):
    return {
        "schema": "word-transcript/1",
        "source": talk_ref,
        "language": "zh-CN",
        "timing": "model-aligned",
        "origin": {
            "method": "synthetic construction: word times are the generator's own placement",
            "reference": f"harness/evals/a5_fixture.py seed {script['seed']}",
        },
        "words": [
            {"id": w["id"], "text": w["text"], "start": w["start"], "end": w["end"], "speaker": "S1", "confidence": 1.0}
            for w in script["words"]
        ],
    }


def build(folder, tools=None):
    """Build the material once; returns the ``fixture.json`` record."""
    np = _np()
    bridge = runtime_bridge.load()
    rt = bridge.rt
    tools = tools or runtime_bridge.tools()
    folder = Path(folder).resolve()
    folder.mkdir(parents=True)
    work = folder / "build"
    work.mkdir()
    script = build_script()
    write_wav(work / "talk.wav", talk_samples(script))
    _mux(tools, folder / "talk.mkv", "talk", script["duration"], work / "talk.wav")
    rng = np.random.default_rng(SEED + 2)
    t = np.arange(4 * RATE) / RATE
    bed = np.sin(2 * np.pi * 180 * t) * 0.05 + rng.standard_normal(len(t)) * 0.004
    write_wav(work / "broll.wav", bed)
    _mux(tools, folder / "broll.mkv", "broll", 4, work / "broll.wav")
    write_wav(folder / "music.wav", music_samples())
    for name in ("talk.wav", "broll.wav"):
        (work / name).unlink()
    work.rmdir()
    refs = {
        p.name: {"path": str(p), "sha256": rt.sha256(p)}
        for p in sorted(folder.iterdir())
        if p.suffix in (".mkv", ".wav")
    }
    rt.write_json(folder / "transcript.json", transcript(script, refs["talk.mkv"]))
    rt.write_json(folder / "script.json", script)
    font = vertical_fixtures.find_font()
    record = {
        "schema": "a5-fixture/1",
        "folder": str(folder),
        "media": refs,
        "size": list(SIZE),
        "fps": FPS,
        "font": {"path": str(font), "sha256": rt.sha256(font)},
        "transcript": {"path": str(folder / "transcript.json"), "sha256": rt.sha256(folder / "transcript.json")},
        "script": {"path": str(folder / "script.json"), "sha256": rt.sha256(folder / "script.json")},
        "note": "synthetic speech-like sound and moving pattern; exact ground truth, not speech or footage",
    }
    record["hashes"] = vertical_fixtures.file_hashes(folder)
    (folder / "fixture.json").write_text(
        json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8"
    )
    return record


def load(folder):
    folder = Path(folder)
    record = json.loads((folder / "fixture.json").read_text(encoding="utf-8"))
    record["script_data"] = json.loads((folder / "script.json").read_text(encoding="utf-8"))
    record["transcript_data"] = json.loads((folder / "transcript.json").read_text(encoding="utf-8"))
    return record
