"""A compiled plan runs on the inputs it was compiled for: the Work version, the transcript's own video, the
replacement file that was named, and the files given to ``route_request``."""

import importlib.util
import os
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from harness import entry, runtime_bridge
from harness.evals import vertical_fixtures
from harness.intent import task_spec
from harness.plan import compile as plan_compile

bridge = runtime_bridge.load()
import content_checks  # noqa: E402 - runtime/ is on sys.path once the bridge has loaded
import contract_core  # noqa: E402
import plan_material  # noqa: E402

FFMPEG = os.environ.get("EDITING_FFMPEG") or shutil.which("ffmpeg")
MISSING = [m for m in ("numpy", "PIL") if importlib.util.find_spec(m) is None]
needs_media = pytest.mark.skipif(not FFMPEG or bool(MISSING), reason="needs FFmpeg, numpy and Pillow")


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    return vertical_fixtures.build(tmp_path_factory.mktemp("inputs") / "f")


def head(store, folder):
    request = {"operation": "work-version", "action": "read", "store": str(store)}
    receipt = bridge.rt.run(request, folder, runtime_bridge.tools())
    assert receipt["status"] == "SUCCEEDED", receipt.get("error")
    return receipt["result"]


# ---------------------------------------------------------------- the Work


@needs_media
@pytest.mark.parametrize("execute", [bridge.executor.execute, bridge.scheduler.execute], ids=["serial", "parallel"])
def test_a_plan_whose_work_moved_on_is_refused_before_anything_is_judged_or_written(fixture, tmp_path, execute):
    store, tools = vertical_fixtures.fresh_work(fixture, tmp_path / "work"), runtime_bridge.tools()
    work = {"store": str(store), "state": head(store, tmp_path / "before")}

    def plan_for(utterance):
        spec = task_spec.compile_spec(utterance, work={"exists": True}, brief=None)
        plan = plan_compile.compile_plan(spec, trace_id="t", work=work)
        assert bridge.plan_check.check(plan) == []
        return plan

    def judge(request):
        raise AssertionError("asked although the Work had changed: " + request["node_id"])

    waiting = [plan_for("第二段换个镜头，其他别动"), plan_for("第二段降3dB")]
    first = execute(plan_for("第一段降3dB"), tmp_path / "first", tools, judge=judge)
    assert first["status"] == "SUCCEEDED", first["failed_node"]
    moved = head(store, tmp_path / "moved")
    assert moved["version"] != work["state"]["version"]
    for n, plan in enumerate(waiting):
        run = execute(plan, tmp_path / f"late-{n}", tools, judge=judge)
        assert (run["status"], run["failed_node"]) == ("FAILED", "read_work")
        record = next(r for r in run["nodes"] if r["id"] == "read_work")
        assert "PLAN_BASE_CHANGED" in record["error"]
        assert all(r["status"] == "NOT_RUN" for r in run["nodes"] if r["kind"] in ("commit", "judgment"))
    assert head(store, tmp_path / "after")["version"] == moved["version"]


@needs_media
def test_a_retimed_work_can_be_edited_again(fixture, tmp_path):
    store, tools = vertical_fixtures.fresh_work(fixture, tmp_path / "work"), runtime_bridge.tools()
    for n, said in enumerate(["第一段改成1.5倍速", "第二段降3dB", "第二段音量设为 -4dB"]):
        work = {"store": str(store), "state": head(store, tmp_path / f"read-{n}")}
        spec = task_spec.compile_spec(said, work={"exists": True}, brief=None)
        plan = plan_compile.compile_plan(spec, trace_id="t", work=work)
        run = bridge.executor.execute(plan, tmp_path / f"run-{n}", tools, judge=None)
        failed = next((r.get("error") for r in run["nodes"] if r["id"] == run["failed_node"]), None)
        assert run["status"] == "SUCCEEDED", (said, run["failed_node"], failed)
    first, second = head(store, tmp_path / "after")["document"]["plan"]["clips"][:2]
    assert (first["speed"], second["gain_db"]) == ("3/2", -4)


# ---------------------------------------------------------------- the transcript


def test_a_transcript_of_another_video_is_refused(tmp_path):
    transcript = tmp_path / "words.json"
    other = {"path": "/material/other.mkv", "sha256": "1" * 64}
    transcript.write_text('{"source": {"path": "/material/other.mkv", "sha256": "' + "1" * 64 + '"}, "words": []}')
    file = {"path": str(transcript), "sha256": contract_core.sha256(transcript)}
    moved = {**other, "path": "/elsewhere/same-bytes.mkv"}
    assert plan_material.json_read({"params": {"file": file, "about": moved}}, {})["data"]["words"] == []
    assert plan_material.json_read({"params": {"file": file}}, {})["data"]["source"] == other
    with pytest.raises(plan_material.MaterialError, match="TRANSCRIPT_OF_ANOTHER_SOURCE: .*other.mkv.*talk.mkv"):
        plan_material.json_read(
            {"params": {"file": file, "about": {"path": "/material/talk.mkv", "sha256": "0" * 64}}}, {}
        )


# ---------------------------------------------------------------- speech cuts


def cut(words, chosen, duration, fps="25", pad=0.12, margin=0.08):
    params = {"fps": fps, "pad": pad, "margin": margin, "evidence": {}}
    inputs = {"transcript": {"words": words}, "duration": duration, "chosen": [{"word_ids": c} for c in chosen]}
    return plan_material.speech_cut({"params": params}, inputs)["segments"]


def words_of(*spans):
    row = {"text": "字", "speaker": "s1", "confidence": 0.9}
    return [{**row, "id": f"w{n}", "start": a, "end": b} for n, (a, b) in enumerate(spans)]


@pytest.mark.parametrize(
    ("spans", "duration", "fps"),
    [
        ([(0, 0.4), (0.4, 2.0)], 2.0, "25"),
        ([(0.01, 0.4), (0.4, 1.99)], 2.0, "30000/1001"),
        ([(0.5, 2.0)], 2.0, "25"),
        ([(0.013, 1.987)], 2.0, "24"),
    ],
)
def test_words_at_the_very_start_and_end_of_the_source_are_kept_whole(spans, duration, fps):
    words = words_of(*spans)
    (segment,) = cut(words, [[w["id"] for w in words]], duration, fps)
    assert 0 <= segment["start"] <= words[0]["start"]
    assert words[-1]["end"] <= segment["end"] <= duration


def test_every_cut_keeps_its_words_and_leaves_its_neighbours_out():
    rng = random.Random(5)
    for _ in range(3000):
        fps, at, spans = rng.choice(["24", "25", "30", "60", "30000/1001"]), rng.choice([0, 0, rng.random()]), []
        for _ in range(rng.randint(1, 6)):
            end = at + rng.uniform(0.06, 0.6)
            spans.append((round(at, 3), round(end, 3)))
            at = end + rng.choice([0.0, 0.01, 0.1, 0.18, 0.5])
        words = words_of(*spans)
        duration = round(words[-1]["end"] + rng.choice([0, 0, 0.01, 0.05, 1.0]), 3)
        i = rng.randrange(len(words))
        j = rng.randrange(i, len(words))
        (segment,) = cut(words, [[w["id"] for w in words[i : j + 1]]], duration, fps)
        a, b = segment["start"], segment["end"]
        assert a <= words[i]["start"] and b >= words[j]["end"], (words, i, j, segment)
        assert (words[i - 1]["end"] if i else 0) <= a and b <= (
            words[j + 1]["start"] if j + 1 < len(words) else duration
        )


@needs_media
def test_a_transcript_that_fills_the_source_compiles(tmp_path):
    video = tmp_path / "talk.mkv"
    filters = ["-f", "lavfi", "-i", "testsrc2=s=64x36:r=25:d=2", "-f", "lavfi", "-i", "sine=d=2:r=48000"]
    codecs = ["-c:v", "ffv1", "-c:a", "pcm_s16le", "-shortest", str(video)]
    subprocess.run([FFMPEG, "-v", "error", *filters, *codecs], check=True)
    ref = {"path": str(video), "sha256": bridge.rt.sha256(video)}
    words = words_of((0, 0.5), (0.6, 2.0))
    transcript = {
        "schema": "word-transcript/1",
        "source": ref,
        "language": "zh",
        "timing": "human-checked",
        "origin": {"method": "synthetic", "reference": "test"},
        "words": words,
    }
    tools = runtime_bridge.tools()
    read = bridge.rt.run({"operation": "transcript-import", "transcript": transcript}, tmp_path / "import", tools)
    assert read["status"] == "SUCCEEDED", read.get("error")
    chosen = [["w0", "w1"]]
    segments = cut(words, chosen, read["result"]["duration"])
    for segment in segments:
        segment["boundary_evidence"]["artifact"] = ref
    request = {
        "operation": "speech-plan-compile",
        "transcript": transcript,
        "expected_revision": read["result"]["revision"],
        "segments": segments,
        "protected_word_ids": ["w0", "w1"],
        "output": {"fps": 25, "width": 64, "height": 36, "fit": "contain"},
        "allow_reorder": False,
    }
    done = bridge.rt.run(request, tmp_path / "compile", tools)
    assert done["status"] == "SUCCEEDED", done.get("error")


# ---------------------------------------------------------------- highlight windows


def windows(firsts, target, duration=30.0, fps="25"):
    params = {"target_seconds": target, "lead_seconds": 1.0, "duration": duration, "output": {"fps": fps}}
    params |= {"source": {}, "source_id": "s"}
    return plan_material.highlight_cut({"params": params}, {"chosen": [{"first": t} for t in firsts]})["segments"]


def test_a_short_window_still_holds_the_moment_it_was_cut_for():
    assert windows([3, 12], 8) == [[2.0, 6.0], [11.0, 15.0]]  # long enough: one second of run-up, as before
    rng = random.Random(7)
    for _ in range(2000):
        fps, count = rng.choice(["24", "25", "60", "30000/1001"]), rng.randint(1, 8)
        firsts = sorted(round(rng.uniform(0, 29.9), 3) for _ in range(count))
        target = rng.choice([0.5, 1, 2, 3, 12, 20])
        for first, (a, b) in zip(firsts, windows(firsts, target, fps=fps), strict=True):
            assert a <= first <= b + 0.1 * (first > 29.8) and 0 <= a < b <= 30.02, (firsts, target, fps, a, b)
    assert [a < t < b for t, (a, b) in zip([3, 6, 9, 12], windows([3, 6, 9, 12], 2), strict=True)] == [True] * 4
    with pytest.raises(plan_material.MaterialError, match="HIGHLIGHT_WINDOWS_TOO_SHORT"):
        windows(range(1, 29), 0.4)


def test_only_the_kind_of_moment_the_request_names_has_to_be_in_the_cut():
    scan = {
        "video": {"frames": [{"time": t, "mean_luma": 230 if t in (3.4, 12.0) else 40} for t in (1.0, 3.4, 12.0)]},
        "audio": {"windows": [{"start": 2.9, "end": 3.1, "rms_dbfs": -10.0}]},
    }
    policy = {"flash_luma": 180, "loud_dbfs": -26, "merge_seconds": 1.0}
    found = lambda **more: plan_material.highlight_options({"params": policy | more}, {"scan": scan})  # noqa: E731
    assert found()["peaks"] == [3.0, 3.4, 12.0]
    assert found(wanted=["loud"])["peaks"] == [3.0] and found(wanted=["flash"])["peaks"] == [3.4, 12.0]
    assert found(wanted=["loud"])["options"] == found()["options"]  # what can be chosen stays the same
    limits = content_checks.DEFAULTS
    rows = content_checks.highlight_coverage([[2.0, 6.0]], found(wanted=["loud"])["peaks"], 4.0, limits)
    assert {r["status"] for r in rows} == {"passed"}


# ---------------------------------------------------------------- caption times


def cues(*spans, max_chars=16, max_cps=9):
    params = {"phrase_gap": 0.18, "max_chars": max_chars, "max_cps": max_cps, "hold_seconds": 0.25}
    params |= {"gap_seconds": 0.04, "output": {"fps": "25"}, "source_id": "s", "font": {"path": "f"}, "font_size": 20}
    params |= {"placements": [{"id": "bottom", "margin_v": 10}], "color_rgb": "FFFFFF"}
    inputs = {"transcript": {"words": words_of(*spans), "source": {}}, "duration": 10.0}
    return list(plan_material.caption_options({"params": params}, inputs)["captions"].values())


def test_every_caption_lasts_until_its_words_end(monkeypatch):
    monkeypatch.setattr(plan_material, "_ref", lambda *_: None)
    monkeypatch.setattr(plan_material, "font_family", lambda _: "Test")
    first, second = cues((1.00, 1.02), (1.02, 1.10))
    assert (first["start"], first["end"], second["start"]) == (1.0, 1.02, 1.02)
    first, second = cues((1.0, 1.5), (3.0, 3.5))
    assert (first["end"], second["end"]) == (1.75, 3.75)  # room to hold
    rng = random.Random(11)
    for _ in range(2000):
        at, spans = rng.random(), []
        for _ in range(rng.randint(1, 12)):
            end = at + rng.choice([0.004, 0.02, 0.1, 0.3])
            spans.append((round(at, 3), round(end, 3)))
            at = rng.choice([at, end, end, end + 0.02, end + 0.1, end + 0.5])  # words may overlap or start together
        rows = cues(*spans, max_chars=rng.choice([1, 2, 16]))
        assert all(r["start"] < r["end"] for r in rows), (spans, rows)
        assert all(a["end"] <= b["start"] for a, b in zip(rows, rows[1:], strict=False)), (spans, rows)


# ---------------------------------------------------------------- replacement files


def propose(document, name, ref):
    node = {"params": {"freeze": None, "materials": {name: ref}}}
    edits = {"edits": [{"clip_id": "b", "set": {"source": name, "start": 0, "end": 1}}]}
    writes = {"clip_ids": ["b"], "caption_ids": [], "audio_ids": [], "tracks": []}
    inputs = {"document": document, "edits": edits}
    return bridge.executor._edit_propose(node, inputs, writes, runtime_bridge.tools())["candidate"]


@needs_media
def test_two_replacement_files_never_share_a_source_id(fixture, tmp_path):
    videos = [r["path"] for n, r in sorted(fixture["media"].items()) if n.endswith(".mkv")]
    refs = {}
    for n, name in enumerate(["补拍.mkv", "花絮.mkv", "take.mkv", "take!.mkv"]):
        path = tmp_path / name
        # a trailing byte makes every file its own content, however few videos the fixture has
        path.write_bytes(Path(videos[n % len(videos)]).read_bytes() + bytes([n]))
        refs[name] = {"path": str(path), "sha256": bridge.rt.sha256(path)}
    document = head(vertical_fixtures.fresh_work(fixture, tmp_path / "work"), tmp_path / "read")["document"]
    ids = []
    for name, ref in refs.items():
        document = propose(document, name, ref)
        used = next(c for c in document["plan"]["clips"] if c["id"] == "b")["source_id"]
        assert document["plan"]["sources"][used] == ref
        ids.append(used)
    assert len(set(ids)) == 4 and ids[2] == "m-take"
    # the same file again is the same source, not a second entry
    again = propose(document, "花絮.mkv", refs["花絮.mkv"])
    assert next(c for c in again["plan"]["clips"] if c["id"] == "b")["source_id"] == ids[1]
    assert again["plan"]["sources"] == document["plan"]["sources"]


def test_two_different_files_with_one_name_are_asked_about():
    def video(folder, digest):
        streams = [{"codec_type": "video", "width": 64, "height": 36, "avg_frame_rate": "25/1"}]
        ref = {"path": f"/{folder}/take.mkv", "sha256": digest * 64}
        return {"name": "take.mkv", "ref": ref, "probe": {"duration": 4.0, "streams": streams}, "receipts": []}

    spec = task_spec.compile_spec("第二段换个镜头，其他别动", work={"exists": True}, brief=None)
    clips = [{"id": c, "source_id": "s", "start": 0, "end": 2, "gain_db": 0} for c in "ab"]
    plan = {"sources": {"s": {"path": "/s.mkv", "sha256": "f" * 64}}, "clips": clips}
    state = {"version": "f" * 64, "document_sha256": "0" * 64}
    state["document"] = {"plan": plan, "captions": {}, "audio_tracks": {}}
    work = {"store": "/w.sqlite", "state": state}
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.compile_plan(spec, trace_id="t", work=work, materials=[video("one", "1"), video("two", "2")])
    assert asked.value.code == "PLAN_MATERIAL_AMBIGUOUS" and "take.mkv" in asked.value.question
    plan_compile.compile_plan(spec, trace_id="t", work=work, materials=[video("one", "1"), video("two", "1")])


# ---------------------------------------------------------------- route_request


@needs_media
def test_route_request_reads_the_files_it_is_given(fixture, tmp_path):
    media = fixture["media"]
    name = next(n for n in media if n.endswith(".mkv"))
    found = entry.route_request("把这个视频降3dB", materials=[media[name]["path"]], folder=tmp_path)
    assert found["next"] in ("ask", "choose", "operations", "read")
    assert list(tmp_path.iterdir()) == []
