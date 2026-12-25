"""A compiled plan runs on the inputs it was compiled for: the Work version, the transcript's own video, the
replacement file that was named, and the files given to ``route_request``."""

import importlib.util
import json
import os
import random
import shutil
import subprocess
from fractions import Fraction
from pathlib import Path

import pytest

from harness import entry, runtime_bridge
from harness.evals import vertical_fixtures
from harness.intent import material_brief, material_files, task_spec
from harness.plan import candidates, named_files
from harness.plan import compile as plan_compile

bridge = runtime_bridge.load()
import content_checks  # noqa: E402 - runtime/ is on sys.path once the bridge has loaded
import contract_core  # noqa: E402
import media_ops  # noqa: E402
import media_tools  # noqa: E402
import plan_material  # noqa: E402
import timeline_render  # noqa: E402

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
    read = plan_material.json_read({"params": {"file": file, "about": moved}}, {})["data"]
    assert read == {"source": moved, "words": []}  # the same media, where it is now
    assert contract_core.sha256(transcript) == file["sha256"]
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


def test_phrases_a_short_pause_apart_share_it_and_never_use_a_moment_twice():
    words = words_of((0.5, 1.0), (1.22, 1.5), (3.0, 3.4))
    first, second, third = cut(words, [["w0"], ["w1"], ["w2"]], 4.0)
    assert 1.0 < first["end"] == second["start"] < 1.22  # 0.22 s between them holds no 0.12 s on both sides
    assert second["end"] < third["start"]
    rng = random.Random(7)
    for _ in range(3000):
        fps, at, groups, spans = rng.choice(["24", "25", "30", "60", "30000/1001"]), rng.random(), [], []
        for _ in range(rng.randint(2, 5)):
            groups.append([])
            for _ in range(rng.randint(1, 3)):
                groups[-1].append(f"w{len(spans)}")
                spans.append((round(at, 3), round(at + rng.uniform(0.06, 0.4), 3)))
                at = spans[-1][1] + rng.uniform(0, 0.1)
            at = spans[-1][1] + rng.choice([rng.uniform(0.18, 0.3), 1.0])
        words = {w["id"]: w for w in words_of(*spans)}
        chosen = [g for g in groups if rng.random() < 0.8] or groups
        duration = round(spans[-1][1] + rng.choice([0, 0.01, 0.5]), 3)
        segments = cut(list(words.values()), chosen, duration, fps)
        assert all(a["end"] <= b["start"] for a, b in zip(segments, segments[1:], strict=False)), (spans, segments)
        for segment, group in zip(segments, chosen, strict=True):
            a, b = segment["start"], segment["end"]
            assert a <= words[group[0]]["start"] and b >= words[group[-1]]["end"]
            assert not any(w["start"] < b and a < w["end"] for i, w in words.items() if i not in group)
            frames = (b - a) * float(Fraction(fps))
            assert abs(frames - round(frames)) < 0.02, (fps, spans, segment)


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


@needs_media
@pytest.mark.parametrize("left_behind", [None, b"another file"], ids=["gone", "replaced"])
def test_a_transcript_moved_with_its_video_is_read_with_the_video_where_it_is_now(tmp_path, left_behind):
    old, new = tmp_path / "old" / "talk.mkv", tmp_path / "new" / "talk.mkv"
    old.parent.mkdir()
    new.parent.mkdir()
    filters = ["-f", "lavfi", "-i", "testsrc2=s=64x36:r=25:d=1", "-f", "lavfi", "-i", "sine=d=1:r=48000"]
    subprocess.run([FFMPEG, "-v", "error", *filters, "-c:v", "ffv1", "-c:a", "pcm_s16le", str(old)], check=True)
    transcript = {
        "schema": "word-transcript/1",
        "source": {"path": str(old), "sha256": bridge.rt.sha256(old)},
        "language": "zh",
        "timing": "human-checked",
        "origin": {"method": "synthetic", "reference": "test"},
        "words": words_of((0.1, 0.5)),
    }
    file = new.parent / "transcript.json"
    file.write_text(json.dumps(transcript, ensure_ascii=False), encoding="utf-8")
    old.rename(new)
    if left_behind:
        old.write_bytes(left_behind)
    refs = {key: {"path": str(p), "sha256": bridge.rt.sha256(p)} for key, p in (("file", file), ("about", new))}
    read = plan_material.json_read({"params": refs}, {})["data"]
    request = {"operation": "transcript-import", "transcript": read}
    done = bridge.rt.run(request, tmp_path / "import", runtime_bridge.tools())
    assert done["status"] == "SUCCEEDED", done.get("error")
    assert done["result"]["source"]["path"] == str(new.resolve())
    assert json.loads(file.read_text(encoding="utf-8")) == transcript  # the user's file still says what it said


# ---------------------------------------------------------------- highlight windows


def moments(firsts):
    return {"chosen": [{"first": t, "candidates": [t]} for t in firsts], "peaks": list(firsts)}


def windows(firsts, target, duration=30.0, fps="25"):
    params = {"target_seconds": target, "lead_seconds": 1.0, "duration": duration, "output": {"fps": fps}}
    params |= {"source": {}, "source_id": "s"}
    return plan_material.highlight_cut({"params": params}, moments(firsts))["segments"]


def test_a_short_window_still_holds_the_moment_it_was_cut_for():
    assert windows([3, 12], 8) == [[2.0, 6.0], [11.0, 15.0]]  # long enough: one second of run-up, as before
    rng = random.Random(7)
    for _ in range(2000):
        fps, count = rng.choice(["24", "25", "60", "30000/1001"]), rng.randint(1, 8)
        duration = rng.choice([30.0, 30.01, 10.066667])
        firsts = sorted(round(rng.uniform(0, duration - 0.05), 3) for _ in range(count))
        target = rng.choice([0.5, 1, 2, 3, 9, 10])
        cut = windows(firsts, target, duration, fps)
        assert all(any(a <= t <= b for a, b in cut) for t in firsts), (firsts, target, duration, fps, cut)
        assert all(b < c for (_, b), (c, _) in zip(cut, cut[1:], strict=False)), (firsts, target, duration, fps, cut)
        assert 0 <= cut[0][0] and cut[-1][1] <= duration, (firsts, target, duration, fps, cut)
        assert abs(sum(b - a for a, b in cut) - target) <= 0.05, (firsts, target, duration, fps, cut)
    assert [a < t < b for t, (a, b) in zip([3, 6, 9, 12], windows([3, 6, 9, 12], 2), strict=True)] == [True] * 4
    with pytest.raises(plan_material.MaterialError, match="HIGHLIGHT_WINDOWS_TOO_SHORT"):
        windows(range(1, 29), 0.4)


def test_moments_closer_together_than_a_window_share_one_segment():
    assert windows([2, 4, 6], 9) == [[0.0, 9.0]]
    assert windows([2, 4, 20], 9) == [[0.48, 6.48], [19.0, 22.0]]
    assert windows([1, 5, 9.9], 2, 10.0) == [[0.68, 1.32], [4.64, 5.32], [9.32, 10.0]]  # up to the end, not past it
    assert windows([9.5], 10, 10.066667, "30")[0][1] <= 10.066667
    with pytest.raises(plan_material.MaterialError, match="HIGHLIGHT_TARGET_LONGER_THAN_SOURCE"):
        windows([2, 4, 6], 12, 10.0)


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


def test_a_moment_the_request_turns_down_is_not_offered_and_never_required():
    frames = [{"time": t, "mean_luma": 230 if t in (2.0, 20.0) else 40} for t in (2.0, 10.0, 20.0)]
    levels = {10.0: -10.0, 15.0: -60.0, 20.4: -10.0}
    loud = [{"start": t - 0.1, "end": t + 0.1, "rms_dbfs": level} for t, level in levels.items()]
    scan = {"video": {"frames": frames}, "audio": {"windows": loud}}
    policy = {"flash_luma": 180, "loud_dbfs": -26, "merge_seconds": 1.0}
    asked = {"wanted": ["loud"], "unwanted": ["flash"], "every": ["loud"]}  # "欢呼的地方都要，闪光的不要"
    found = plan_material.highlight_options({"params": policy | asked}, {"scan": scan})
    assert [o["id"] for o in found["options"]] == ["e2", "e3"]  # the flash with a cheer is still a cheer
    assert found["peaks"] == found["required"] == [10.0, 20.4]
    params = {"target_seconds": 4, "lead_seconds": 1.0, "duration": 30.0, "output": {"fps": "25"}}
    params |= {"source": {}, "source_id": "s"}
    cut = plan_material.highlight_cut({"params": params}, found | {"chosen": found["options"]})
    rows = content_checks.highlight_coverage(cut["segments"], cut["peaks"], 4, content_checks.DEFAULTS)
    assert {r["status"] for r in rows} == {"passed"}
    some = plan_material.highlight_options({"params": policy | {"every": ["loud"]}}, {"scan": scan})
    assert some["peaks"] == [2.0, 10.0, 20.0, 20.4] and some["required"] == [10.0, 20.4]  # "欢呼的都要，闪光挑一两个"
    with pytest.raises(plan_material.MaterialError, match="HIGHLIGHT_ONLY_UNWANTED_MOMENTS"):
        quiet = {"video": scan["video"], "audio": {"windows": []}}
        plan_material.highlight_options({"params": policy | asked}, {"scan": quiet})


def test_the_cut_has_to_hold_the_moments_that_were_chosen_and_all_of_them_only_when_asked():
    params = {"target_seconds": 4, "lead_seconds": 1.0, "duration": 30.0, "output": {"fps": "25"}}
    params |= {"source": {}, "source_id": "s"}
    options = [{"id": f"e{n}", "first": t[0], "candidates": t} for n, t in enumerate(([2.0], [10.0], [18.0]), 1)]
    peaks, limits = [2.0, 10.0, 18.0], content_checks.DEFAULTS

    def covered(chosen, peaks=peaks, required=()):
        inputs = {"chosen": chosen, "peaks": peaks, "required": required}
        cut = plan_material.highlight_cut({"params": params}, inputs)
        row = content_checks.highlight_coverage(cut["segments"], cut["peaks"], 4, limits)[1]
        return cut["segments"], cut["peaks"], row["status"]

    assert covered(options[1:2]) == ([[9.0, 13.0]], [10.0], "passed")
    assert covered(options[1:2], required=peaks)[1:] == (peaks, "failed")
    assert covered(options[1:2], required=peaks[1:2])[1:] == ([10.0], "passed")
    # A flash comes first, the words name the cheer after it: the window is about the cheer.
    both = {"id": "e1", "first": 10.0, "candidates": [10.0, 14.2]}
    assert covered([both], peaks=[14.2]) == ([[13.2, 17.2]], [14.2], "passed")
    # A cheer that goes on for longer than its window is held as far as the window reaches.
    long = {"id": "e1", "first": 10.0, "candidates": [10.0, 10.9, 11.8, 12.7, 13.6, 14.5]}
    assert covered([long], peaks=long["candidates"]) == ([[9.0, 13.0]], [10.0, 10.9, 11.8, 12.7], "passed")
    rng = random.Random(11)
    for _ in range(2000):
        params["duration"] = rng.choice([10.0, 30.01, 10.066667])
        times = sorted({round(rng.uniform(0, params["duration"] - 0.05), 3) for _ in range(rng.randint(1, 20))})
        found = []
        for t in times:
            if found and t - found[-1]["candidates"][-1] <= 1.0:
                found[-1]["candidates"].append(t)
            else:
                found.append({"first": t, "candidates": [t]})
        chosen = [o for o in found if rng.random() < 0.6] or found[:1]
        segments, held, status = covered(chosen, peaks=[t for t in times if rng.random() < 0.7])
        assert held and status == "passed", (chosen, params["duration"], segments, held)


def flashes_cut(at, target, every=("flash",), left_out=(), fps=25, duration=10.0):
    """The cut of a recording that is white at the frames nearest to ``at``: its options, the cut and the A5 rows."""
    white = {round(t * fps) for t in at}
    frames = [{"time": round(n / fps, 3), "mean_luma": 230 if n in white else 40} for n in range(int(duration * fps))]
    policy = {"flash_luma": 180, "loud_dbfs": -26, "merge_seconds": 1.0, "every": list(every)}
    scan = {"video": {"frames": frames}, "audio": {"windows": []}}
    found = plan_material.highlight_options({"params": policy}, {"scan": scan})
    params = {"target_seconds": target, "lead_seconds": 1.0, "duration": duration, "output": {"fps": str(fps)}}
    chosen = [o for o in found["options"] if o["id"] not in left_out]
    cut = plan_material.highlight_cut({"params": params | {"source": {}, "source_id": "s"}}, found | {"chosen": chosen})
    rows = content_checks.highlight_coverage(cut["segments"], cut["peaks"], target, content_checks.DEFAULTS)
    return found, cut, [r["status"] for r in rows]


def test_every_moment_asked_for_is_in_the_cut_even_when_several_are_one_option():
    found, cut, rows = flashes_cut([2.0, 2.8, 3.6], 2)  # "剪2秒高光，闪光的地方都要"
    assert len(found["options"]) == 1 and found["required"] == [2.0, 2.8, 3.6]
    assert cut["segments"] == [[1.8, 3.8]] and cut["peaks"] == [2.0, 2.8, 3.6] and rows == ["passed", "passed"]
    # its window gets longer than the others where it has to
    cut = flashes_cut([2.0, 2.8, 3.6, 8.0], 2.4)[1]
    assert cut["segments"] == [[2.0, 3.64], [7.6, 8.36]] and cut["peaks"] == [2.0, 2.8, 3.6, 8.0]
    with pytest.raises(plan_material.MaterialError, match="REQUIRED_MOMENTS_DO_NOT_FIT: .* at least 1.7 seconds"):
        flashes_cut([2.0, 2.8, 3.6], 1)
    # without "every" a window reaches as far as it did, and a moment that was not chosen is still missed with it
    assert flashes_cut([2.0, 2.8, 3.6], 2, every=())[1]["segments"] == [[1.0, 3.0]]
    assert flashes_cut([2.0, 8.0], 2, left_out=["e2"])[2] == ["passed", "failed"]


def test_white_frames_on_end_are_one_flash():
    found, cut, rows = flashes_cut([2 + n / 25 for n in range(75)], 2)  # three seconds of white
    assert found["required"] == [2.0] and len(found["options"][0]["candidates"]) == 75
    assert cut["segments"] == [[1.0, 3.0]] and rows == ["passed", "passed"]


def test_no_moment_asked_for_is_lost_whatever_the_layout():
    rng, fitted = random.Random(37), 0
    for _ in range(2000):
        rate = rng.choice(["24", "25", "60", "30000/1001"])
        fps, duration = float(Fraction(rate)), rng.choice([10.0, 30.01, 10.066667])
        count = rng.randint(1, 12)
        times = sorted({round(int(rng.uniform(0, duration - 0.05) * fps) / fps, 3) for _ in range(count)})
        found = []
        for t in times:
            if found and t - found[-1]["candidates"][-1] <= 1.0:
                found[-1]["candidates"].append(t)
            else:
                found.append({"first": t, "candidates": [t]})
        required = [t for t in times if rng.random() < 0.6]
        chosen = [o for o in found if set(o["candidates"]) & set(required)] or found[:1]
        target = rng.choice([1, 2, 4.4, 9])
        params = {"target_seconds": target, "lead_seconds": 1.0, "duration": duration, "output": {"fps": rate}}
        node = {"params": params | {"source": {}, "source_id": "s"}}
        try:
            cut = plan_material.highlight_cut(node, {"chosen": chosen, "peaks": required, "required": required})
        except plan_material.MaterialError as error:
            assert "DO_NOT_FIT" in str(error) or "TOO_SHORT" in str(error)
            continue
        fitted += 1
        segments = cut["segments"]
        assert set(required) <= set(cut["peaks"])
        # the whole frame that shows it, not only its first instant
        assert all(any(a <= t and round(t * fps) + 1 <= round(b * fps) for a, b in segments) for t in required)
        assert abs(sum(b - a for a, b in segments) - target) <= 0.05
        assert all(b < c for (_, b), (c, _) in zip(segments, segments[1:], strict=False))
        assert segments[0][0] >= 0 and segments[-1][1] <= duration
    assert fitted > 1000


CHEER, FLASH = ["loud"], ["flash"]


@pytest.mark.parametrize(
    "words, wanted, unwanted, every",
    [
        ("把这场比赛剪成4秒高光", CHEER + FLASH, [], []),
        ("把欢呼的地方剪成4秒高光", CHEER, [], []),
        ("剪一条4秒的高光，不用每个欢呼都要", CHEER, [], []),
        ("剪一条4秒的高光，欢呼的地方都要有", CHEER, [], CHEER),
        ("所有闪光的瞬间都剪进去，4秒", FLASH, [], FLASH),
        ("cut a 4s highlight with every goal", CHEER + FLASH, [], CHEER + FLASH),
        ("从比赛录像剪4秒高光，欢呼声和闪光的地方都要有", CHEER + FLASH, [], CHEER + FLASH),
        ("欢呼，闪光，都要，4秒高光", CHEER + FLASH, [], CHEER + FLASH),
        ("欢呼的地方剪成4秒，一个都不能少", CHEER, [], CHEER),
        # one kind is turned down
        ("从比赛录像剪4秒高光，欢呼的地方都要，闪光的不要", CHEER, FLASH, CHEER),
        ("不要闪光的，剪成4秒高光", CHEER, FLASH, []),
        ("所有闪光的都不要，挑欢呼的剪4秒", CHEER, FLASH, []),
        ("不要任何闪光的画面，欢呼的全都要，4秒", CHEER, FLASH, CHEER),
        ("剪4秒高光，欢呼的要，但闪光的去掉", CHEER, FLASH, []),
        ("欢呼的都要闪光的不要，4秒", CHEER, FLASH, CHEER),
        ("剪欢呼的不要闪光的，4秒", CHEER, FLASH, []),
        ("不要闪光的要欢呼的，4秒", CHEER, FLASH, []),
        ("闪光的，不要，4秒高光", CHEER, FLASH, []),
        ("有欢呼和闪光的比赛录像，剪4秒高光，闪光的不要", CHEER, FLASH, []),
        ("要的不是闪光的，是欢呼的，4秒", CHEER, FLASH, []),
        ("能不能把闪光的去掉，剪4秒高光", CHEER, FLASH, []),
        ("剪4秒高光，除了闪光的都要", CHEER, FLASH, CHEER),
        ("闪光以外的都要，4秒高光", CHEER, FLASH, CHEER),
        ("剪成不超过4秒的高光，闪光的不要有", CHEER, FLASH, []),
        # words that say no and turn nothing down
        ("别漏了闪光的，4秒高光", FLASH, [], []),
        ("闪光的别剪掉，4秒高光", FLASH, [], []),
        ("除了欢呼的，闪光的也要，4秒", CHEER + FLASH, [], []),
        ("欢呼的地方不要太长，4秒高光", CHEER, [], []),
        ("剪一条4秒高光，欢呼声都要，裁判的镜头不要", CHEER, [], CHEER),
        ("加个标题“闪光的不要”，欢呼的都要，4秒高光", CHEER, [], CHEER),
        # all of one kind, some of the other
        ("欢呼的都要，闪光挑一两个，剪4秒", CHEER + FLASH, [], CHEER),
        ("欢呼不用都要，闪光一个都不能少，4秒", CHEER + FLASH, [], FLASH),
        ("欢呼的挑几个，字幕全部去掉，4秒高光", CHEER, [], []),
    ],
)
def test_the_moments_a_highlight_wants_turns_down_and_may_not_miss(words, wanted, unwanted, every):
    read = candidates.read_moments(words)
    assert (read["wanted"], read["unwanted"], read["every"], read["unclear"]) == (wanted, unwanted, every, None)


@pytest.mark.parametrize(
    "words",
    [
        "剪4秒高光，不要闪光和欢呼",
        "欢呼，闪光，都不要，4秒高光",
        "没有闪光的地方都要，4秒高光",
        "闪光的别剪，4秒高光",  # not in, or not away
        "不要只剪闪光的，4秒高光",
        "欢呼的观众不要，4秒高光",
        "欢呼的要，欢呼的不要，4秒高光",
    ],
)
def test_a_no_that_cannot_be_read_is_asked_about(words):
    assert candidates.read_moments(words)["unclear"]


# ---------------------------------------------------------------- caption times


PLAIN = {
    **{"phrase_gap": 0.18, "max_chars": 16, "max_cps": 9, "hold_seconds": 0.25, "gap_seconds": 0.04},
    **{"output": {"fps": "25"}, "source_id": "s", "font": {"path": "f"}, "font_size": 20, "color_rgb": "FFFFFF"},
    "placements": [{"id": "bottom", "margin_v": 10}],
}


def caption_material(*spans, duration=10.0, fps="25", **settings):
    params = {**PLAIN, "output": {"fps": fps}, **settings}
    inputs = {"transcript": {"words": words_of(*spans), "source": {}}, "duration": duration}
    return plan_material.caption_options({"params": params}, inputs)


def cues(*spans, **options):
    return list(caption_material(*spans, **options)["captions"].values())


def test_a_caption_stays_until_the_last_of_its_words_is_over(monkeypatch):
    monkeypatch.setattr(plan_material, "_ref", lambda *_: None)
    monkeypatch.setattr(plan_material, "font_family", lambda _: "Test")
    # two people at once: the word that begins last is over first
    [cue] = cues((0.1, 2.0), (0.5, 1.0))
    assert cue["start"] == 0.1 and cue["end"] >= 2.0
    # nobody has stopped talking at 1.7, so that is no pause, and no caption takes the place of a word still heard
    [cue] = cues((0.1, 2.0), (0.5, 1.0), (1.7, 2.2))
    assert cue["end"] >= 2.2


def test_a_cut_keeps_the_whole_of_a_word_another_speaker_talks_over():
    words = words_of((0.1, 2.0), (0.5, 1.0), (3.0, 3.4))
    [option, _] = plan_material.speech_options(
        {"params": {"fillers": ["嗯"], "phrase_gap": 0.6, "source_id": "s"}},
        {"transcript": {"words": words, "source": {}}},
    )["options"]
    assert option["end"] == 2.0
    [first] = cut(words, [["w0", "w1"]], 4.0)
    [last] = cut(words, [["w2"]], 4.0, pad=1.5)
    assert first["end"] >= 2.0 and last["start"] >= 2.0


@pytest.mark.parametrize("space", ["", " "])
def test_english_captions_keep_the_spaces_between_their_words(monkeypatch, space):
    monkeypatch.setattr(plan_material, "_ref", lambda *_: None)
    monkeypatch.setattr(plan_material, "font_family", lambda _: "Test")
    said = "Today we are going to look at how a video gets edited".split()
    words = words_of(*[(0.1 + n * 0.34, 0.42 + n * 0.34) for n in range(len(said))])
    words = [{**w, "text": space + text} for w, text in zip(words, said, strict=True)]
    transcript = {"words": words, "source": {}, "language": "en"}
    params = {**PLAIN, "fillers": ["um"]}
    found = plan_material.caption_options({"params": params}, {"transcript": transcript, "duration": 10.0})
    assert [c["text"] for c in found["captions"].values()] == [
        "Today we are going to look at",
        "how a video gets edited",
    ]
    offered = plan_material.speech_options({"params": params}, {"transcript": transcript})
    assert offered["expected_text"] == offered["options"][0]["text"] == " ".join(said)


def test_the_outline_of_captions_is_written_only_when_the_plan_gives_one(monkeypatch):
    monkeypatch.setattr(plan_material, "_ref", lambda *_: None)
    monkeypatch.setattr(plan_material, "font_family", lambda _: "Test")
    assert "outline_px" not in caption_material((1.0, 1.5))["caption_style"]
    assert caption_material((1.0, 1.5), outline_px=0)["caption_style"]["outline_px"] == 0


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


def test_captions_end_with_the_picture_when_the_source_ends_inside_a_frame(monkeypatch):
    monkeypatch.setattr(plan_material, "_ref", lambda *_: None)
    monkeypatch.setattr(plan_material, "font_family", lambda _: "Test")
    found = caption_material((0.9, 1.01), duration=1.01)
    assert found["plan"]["clips"][0]["end"] == 1.0 and found["captions"]["cue-01"]["end"] == 1.0
    assert cues((0.2, 0.5), (1.004, 1.01), duration=1.01)[-1] | {"text": ""} == {
        "clip_id": "all",
        "start": 0.96,
        "end": 1.0,
        "text": "",
    }  # a word inside the lost part of a frame is shown on the last frame
    rng = random.Random(5)
    for _ in range(2000):
        fps, duration = rng.choice(["24", "25", "30", "60", "30000/1001"]), round(rng.uniform(0.5, 3), 6)
        start = rng.uniform(0, duration - 0.004)
        spans = [(0.0, start), (start, duration)] if rng.random() < 0.5 else [(start, duration)]
        found = caption_material(*spans, duration=duration, fps=fps, max_chars=1)
        end, rows = found["plan"]["clips"][0]["end"], list(found["captions"].values())
        assert end <= duration and all(r["start"] < r["end"] <= end for r in rows), (fps, duration, end, rows)
        assert all(a["end"] <= b["start"] for a, b in zip(rows, rows[1:], strict=False)), (fps, duration, rows)


@needs_media
def test_cuts_of_a_source_that_ends_inside_a_frame_are_accepted_by_the_runtime(tmp_path):
    tools, path = runtime_bridge.tools(), tmp_path / "odd.mkv"
    picture = "testsrc2=size=64x64:rate=30:duration=10.066667"
    tools.ff(["-f", "lavfi", "-i", picture, "-c:v", "ffv1", str(path)])
    duration = float(tools.probe(str(path))["duration"])
    frame = {"fps": "30", "width": 64, "height": 64, "fit": "contain"}
    params = {"lead_seconds": 1.0, "duration": duration, "output": frame, "source_id": "s"}
    found = contract_core.source({"path": str(path)}, hash_required=False)
    params["source"] = {k: found[k] for k in ("path", "sha256")}
    for firsts, target in (([2, 4, 6], 9), ([1, 5, 9.99], 2), ([5], 10)):
        plan = plan_material.highlight_cut({"params": params | {"target_seconds": target}}, moments(firsts))["plan"]
        assert abs(timeline_render.normalize_plan(plan, tools)["duration"] - target) <= 0.05


# ---------------------------------------------------------------- pictures that cannot be rendered as they are


@pytest.mark.parametrize(
    ("size", "rate", "output"),
    [
        ((1920, 1080), "30000/1001", ("30000/1001", 1920, 1080, "contain")),
        ((853, 480), "25/1", ("25", 852, 480, "cover")),
        ((480, 853), "25/1", ("25", 480, 852, "cover")),
        ((10000, 5000), "25/1", ("25", 8192, 4096, "contain")),
        ((1920, 1080), "240/1", ("120", 1920, 1080, "contain")),
        ((1920, 1080), "240000/1001", ("120000/1001", 1920, 1080, "contain")),
    ],
)
def test_a_new_work_gets_a_canvas_that_can_be_rendered(size, rate, output):
    film = supplied("film.mp4", "video")
    film["probe"]["streams"][0] |= {"width": size[0], "height": size[1], "avg_frame_rate": rate}
    made = plan_compile._output_of(film)
    assert tuple(made.values()) == output
    changed = {n["field"] for n in plan_compile._output_notes(film, made)}
    assert changed == {
        f for f, kept in (("output_size", size == output[1:3]), ("output_fps", "240" not in rate)) if not kept
    }


@pytest.mark.parametrize(("size", "rate"), [((640, 360), "0/0"), ((640, 360), "1/2"), ((640, 1), "25/1")])
def test_a_picture_no_canvas_fits_is_asked_about(size, rate):
    film = supplied("film.mp4", "video")
    film["probe"]["streams"][0] |= {"width": size[0], "height": size[1], "avg_frame_rate": rate, "r_frame_rate": rate}
    with pytest.raises(plan_compile.CompileError) as info:
        plan_compile._output_of(film)
    assert info.value.code == "PLAN_MATERIAL_UNREADABLE" and "film.mp4" in info.value.question


@needs_media
@pytest.mark.parametrize(("size", "rate", "output"), [("171x97", "240", "170x96"), ("97x171", "25", "96x170")])
def test_highlights_of_an_odd_picture_are_rendered(tmp_path, size, rate, output):
    tools, path = runtime_bridge.tools(), tmp_path / "match.mkv"
    lights = "if(between(T,1,1.2)+between(T,3,3.2),250,60+3*mod(X+N,8))"
    cheers = "if(between(t,1,1.4)+between(t,3,3.4),0.5,0.01)*sin(2*PI*440*t)"
    picture = f"color=gray:size={size}:rate={rate}:duration=5,format=yuv444p,geq=lum='{lights}':cb=128:cr=128"
    sound = f"aevalsrc='{cheers}':s=48000:d=5"
    tools.ff(["-f", "lavfi", "-i", picture, "-f", "lavfi", "-i", sound, "-c:v", "ffv1", "-c:a", "pcm_s16le", str(path)])
    brief, materials = material_files.from_files([path], tmp_path / "brief")
    spec = task_spec.compile_spec("把比赛录像剪成2秒高光集锦", brief=brief)
    plan = plan_compile.compile_plan(spec, trace_id="t", materials=materials, store=tmp_path / "work.sqlite")
    assert bridge.plan_check.check(plan) == []
    note = next(a for a in plan["assumptions"] if a["field"] == "output_size")
    assert note["value"] == output and size.replace("x", "×") in note["why"]
    done = bridge.executor.execute(plan, tmp_path / "run", tools, judge=candidates.program_answer)
    assert done["status"] == "SUCCEEDED", [n.get("error") for n in done["nodes"]]
    (film,) = (tmp_path / "run" / "nodes" / "render_head").rglob("preview.mp4")
    video = next(s for s in tools.probe(str(film))["streams"] if s["codec_type"] == "video")
    assert f"{video['width']}x{video['height']}" == output


# ---------------------------------------------------------------- sound files


@needs_media
def test_sound_is_extracted_from_a_sound_file(fixture, tmp_path):
    files = [fixture["media"]["music.wav"]["path"]]
    brief, materials = material_files.from_files(files, tmp_path / "brief")
    spec = task_spec.compile_spec("把0秒到2秒音频提取成16k单声道", brief=brief)
    plan = plan_compile.compile_plan(spec, trace_id="t", materials=materials)
    assert bridge.plan_check.check(plan) == []
    done = bridge.executor.execute(plan, tmp_path / "run", runtime_bridge.tools(), judge=None)
    assert done["status"] == "SUCCEEDED", done["failed_node"]


def supplied(name, *kinds, folder="fixture"):
    ref = {"path": f"/{folder}/{name}", "sha256": contract_core.fingerprint([folder, name])}
    return {"name": name, "ref": ref, "probe": {"streams": [{"codec_type": k} for k in kinds]}, "receipts": []}


def test_phrases_part_where_all_speakers_are_silent_and_look_at_each_word_once():
    rng, reads = random.Random(7), 0

    class Word(dict):
        def __getitem__(self, key):
            nonlocal reads
            reads += 1
            return dict.__getitem__(self, key)

    words, at = [], 0.0
    for n in range(3000):  # some words outlast the ones that begin after them
        words.append(Word(id=str(n), text="a", start=at, end=at + rng.choice([0.1, 0.2, 3.0 if n % 50 == 0 else 0.2])))
        at += rng.choice([0.05, 0.2, 0.3, 0.9 if n % 40 == 0 else 0.2])
    found = plan_material.phrases(words, 0.5)
    assert reads <= 4 * len(words)
    slow, current = [], []
    for word in words:
        if current and word["start"] - max(w["end"] for w in current) >= 0.5:
            slow, current = [*slow, current], []
        current.append(word)
    assert found == [*slow, current] and len(found) > 5


def pick(op, *materials, said=""):
    streams = plan_compile.READS.get(op, ("video",))
    plan_compile._check_named_source({"query": said}, materials, streams)
    return plan_compile._one_material({"query": said}, materials, streams)["name"]


@pytest.mark.parametrize(
    ("said", "op", "found"),
    [
        ("从voice.wav提取0秒到1秒音频", "audio-extract", "voice.wav"),
        ("把VOICE.WAV的0秒到1秒提取出来", "audio-extract", "voice.wav"),
        ("从voice提取0秒到1秒音频", "audio-extract", "voice.wav"),
        ("从录音文件提取0秒到1秒音频", "audio-extract", "voice.wav"),
        ("从采访 01.mp4截第1秒", "frame-extract", "采访 01.mp4"),
        ("从film.mp4提取0秒到1秒音频，存成voice.wav", "audio-extract", "film.mp4"),
        ("export 0s to 1s of film.mp4 as voice.wav", "audio-extract", "film.mp4"),
        ("把film.mp4剪成voice.wav", "audio-extract", "film.mp4"),
        ("从my-film.mp4截第1秒", "frame-extract", "my-film.mp4"),
        ("截第1秒，要.mp4格式", "frame-extract", "PLAN_MATERIAL_AMBIGUOUS"),
        ("从voice.wav截第1秒", "frame-extract", "PLAN_MATERIAL_UNREADABLE"),
        ("从other.wav提取0秒到1秒音频", "audio-extract", "PLAN_MATERIAL_NOT_SUPPLIED"),
        ("从花絮.mp4截第1秒", "frame-extract", "PLAN_MATERIAL_NOT_SUPPLIED"),
        ("从film.mp4和my-film.mp4各截第1秒", "frame-extract", "PLAN_MATERIAL_AMBIGUOUS"),
    ],
)
def test_the_material_the_words_name_is_the_one_used(said, op, found):
    files = [supplied(n, "video", "audio") for n in ("film.mp4", "my-film.mp4", "采访 01.mp4")]
    files.append(supplied("voice.wav", "audio"))
    if not found.startswith("PLAN_"):
        assert pick(op, *files, said=said) == found
        return
    with pytest.raises(plan_compile.CompileError) as info:
        pick(op, *files, said=said)
    assert info.value.code == found and "film.mp4" in info.value.question


@pytest.mark.parametrize(
    ("said", "found", "missing"),
    [
        ("把叫voice.wav的那个文件提取0秒到1秒音频", ["voice.wav"], []),
        ("extract 0s to 1s of audio from the file named voice.wav", ["voice.wav"], []),
        ("把voice.wav提取出来，叫out.wav", ["voice.wav"], []),
        ("extract b.mp4 and save it as a file called voice.wav", ["b.mp4"], []),
        ("转成16k的voice.wav", [], []),
        ("extract a frame at 1s", [], []),
        ("make the final cut 10s long", [], []),
        ("extract 1s from final", ["final.mp4"], []),
        ("从a截第1秒", ["a.mp4"], []),
        ("用“b”截第1秒", ["b.mp4"], []),
        ("用/tmp/x/b.mp4截第1秒", ["b.mp4"], []),
        ("用b.mp4.mov截第1秒", [], ["b.mp4.mov"]),
        ("从“我的录音 1.wav”提取", [], ["我的录音 1.wav"]),
        ("从b.mov截第1秒", [], ["b.mov"]),  # not b.mp4
    ],
)
def test_file_names_are_read_from_the_words(said, found, missing):
    assert named_files.read(said, ["voice.wav", "a.mp4", "b.mp4", "final.mp4"]) == (found, missing)


@pytest.mark.parametrize(
    ("name", "said", "times"),
    [
        ("clip5s.mp4", "在clip5s.mp4的1秒处截图", [1]),
        ("clip5s.mp4", "在clip5s的1秒和2秒各截一张", [1, 2]),
        ("5s.mp4", "在5s.mp4的1秒处截图", [1]),
        ("比赛5秒.mp4", "在比赛5秒.mp4的1秒处截图", [1]),
        ("第二场 1分5秒.mp4", "在第二场 1分5秒.mp4的1秒处截图", [1]),
        ("take-1m30s.mp4", "在take-1m30s.mp4的1秒处截图", [1]),
        ("5.mp4", "在5.mp4的5.5秒处截图", [5.5]),
        ("5秒.mp4", "在5秒处截图", [5]),  # said without its suffix, that is a time
    ],
)
def test_a_time_in_the_name_of_a_file_is_no_time_to_extract(name, said, times):
    film = supplied(name, "video")
    film["probe"].update(duration=6.0)
    film["probe"]["streams"][0].update(width=640, height=360, avg_frame_rate="25/1")
    brief = material_brief.build([{"name": name, "probe": film["probe"]}])
    spec = task_spec.compile_spec(said, brief=brief)
    assert spec["query"] == said and spec["ask"] is None
    plan = plan_compile.compile_plan(spec, trace_id="t", materials=[film])
    assert [n["params"]["times"] for n in plan["nodes"] if "times" in n["params"]] == [times]


def test_files_of_one_name_are_told_apart_by_their_bytes():
    one, two = supplied("voice.wav", "audio", folder="a"), supplied("voice.wav", "audio", folder="b")
    assert pick("audio-extract", one, dict(one), said="从voice.wav提取") == "voice.wav"
    with pytest.raises(plan_compile.CompileError) as info:
        pick("audio-extract", one, two, said="从voice.wav提取")
    assert info.value.code == "PLAN_MATERIAL_AMBIGUOUS" and "改名" in info.value.question


def test_the_plan_says_which_file_it_took_when_the_words_leave_it_open():
    film, voice = supplied("film.mp4", "video", "audio"), supplied("voice.wav", "audio")
    for m in (film, voice):
        m["probe"]["duration"] = 4.0
    brief = material_brief.build([{"name": m["name"], "probe": m["probe"]} for m in (film, voice)])

    def notes(said):
        spec = task_spec.compile_spec(said, brief=brief)
        plan = plan_compile.compile_plan(spec, trace_id="t", materials=[film, voice])
        assert bridge.plan_check.check(plan) == []
        return [a for a in plan["assumptions"] if a["field"] == "source"]

    (note,) = notes("提取0秒到1秒音频，16k，单声道")
    assert note["value"] == "film.mp4" and "voice.wav" in note["why"]
    assert notes("从film.mp4提取0秒到1秒音频，16k，单声道") == []
    both = {"query": "从voice.wav和other.wav提取0秒到1秒音频"}
    (note,) = notes("从voice提取0秒到1秒音频，16k，单声道")
    assert note["value"] == "voice.wav" and "按“voice”认作" in note["why"]
    (note,) = plan_compile._source_notes(both, [film, voice], ("audio",), voice)
    assert note["value"] == "voice.wav" and "没有收到 other.wav" in note["why"]


def test_a_video_made_from_several_files_reads_only_the_video_the_words_name():
    films = [supplied(n, "video", "audio") for n in ("film.mp4", "other.mp4")]
    files = [*films, supplied("music.mp3", "audio")]

    def video(said, given=files):
        return plan_compile._one_material({"query": said}, given)["name"]

    assert video("给other.mp4加字幕，音乐用music.mp3") == "other.mp4"
    assert video("加字幕，音乐用music.mp3", files[1:]) == "other.mp4"
    assert video("加字幕，音乐用missing.mp3", files[1:]) == "other.mp4"
    for said, code in (("加字幕", "PLAN_MATERIAL_AMBIGUOUS"), ("给c.mp4加字幕", "PLAN_MATERIAL_NOT_SUPPLIED")):
        with pytest.raises(plan_compile.CompileError) as info:
            video(said)
        assert info.value.code == code


def test_a_named_lut_is_the_one_that_is_put_on():
    files = [{"name": n, "ref": {"path": "/" + n, "sha256": n[0] * 64}} for n in ("cold.cube", "warm.cube")]

    def lut(said):
        return plan_compile._one_file({"query": said}, files, lambda n: n.endswith(".cube"), "NONE", "?")["name"]

    assert lut("给视频套上warm.cube") == lut("套warm这个LUT") == "warm.cube"
    with pytest.raises(plan_compile.CompileError) as info:
        lut("给视频套个LUT")
    assert info.value.code == "PLAN_MATERIAL_AMBIGUOUS" and "cold.cube、warm.cube" in info.value.question
    with pytest.raises(plan_compile.CompileError) as info:
        lut("给clip.mp4套上film.cube")
    assert info.value.code == "PLAN_MATERIAL_NOT_SUPPLIED" and "film.cube，" in info.value.question
    font = [{"name": "Song.ttf", "ref": {"path": "/Song.ttf", "sha256": "e" * 64}}]
    with pytest.raises(plan_compile.CompileError) as info:
        plan_compile._one_file(
            {"query": "加字幕，字体用Hei.otf"}, font, lambda n: n.endswith((".ttf", ".otf")), "NONE", "?"
        )
    assert info.value.code == "PLAN_MATERIAL_NOT_SUPPLIED" and "Hei.otf" in info.value.question


@pytest.mark.parametrize(
    ("limit", "says"),
    [
        ("画面别动", "回我“画面可以动了”"),
        ("调色别动", "回我“调色可以动了”"),
        ("除了声音以外都别动", "回我“调色可以动了”"),
        ("开头别动", "还不能留着某一处不动"),
        ("第二段别动", "还不能留着某一处不动"),
        ("声音别动", None),
        ("除了调色以外都别动", None),
    ],
)
def test_a_lut_never_changes_a_picture_the_words_hold(limit, says):
    plan, asked = put_on(f"给素材套上a.cube，{limit}")
    assert plan if says is None else asked.code == "PLAN_CONTRADICTS_FREEZE" and says in asked.question


@pytest.mark.parametrize(
    ("said", "part"),
    [
        ("只给前10秒套上a.cube", "10秒"),
        ("给素材的10秒到20秒套上a.cube", "10秒到20秒"),
        ("给素材开头套上a.cube", "开头"),
        ("给这段10秒的视频套上a.cube", None),
        ("给第1个素材套上a.cube", None),
    ],
)
def test_a_lut_wanted_on_a_part_of_the_source_is_asked_about(said, part):
    plan, asked = put_on(said)
    assert plan if part is None else asked.code == "PLAN_BEYOND_TEMPLATE" and f"“{part}”" in asked.question


@pytest.mark.parametrize(
    ("said", "strength", "interpolation"),
    [
        ("给素材套上a.cube", None, "tetrahedral"),
        ("给素材以50%强度套上a.cube", 0.5, "tetrahedral"),
        ("给素材套上a.cube，强度百分之七十五", 0.75, "tetrahedral"),
        ("给素材套上a.cube，强度0.05，用三线性插值", 0.05, "trilinear"),
        ("按七成五给素材套上a.cube", 0.75, "tetrahedral"),
        ("给素材套上a.cube，强度减半", 0.5, "tetrahedral"),
        ("给素材套上a.cube，强度降到30%", 0.3, "tetrahedral"),
        ("给素材套上a.cube，强度100%", None, "tetrahedral"),
        ("apply a.cube to film.mp4 at 40% strength", 0.4, "tetrahedral"),
        ("给1080p的素材套上a.cube，声音别动", None, "tetrahedral"),
        # the whole number, however it is written
        ("给素材套上a.cube，强度1e-1", 0.1, "tetrahedral"),
        ("给素材套上a.cube，强度1e1%", 0.1, "tetrahedral"),
        ("给素材套上a.cube，强度.5", 0.5, "tetrahedral"),
        ("put a.cube on film.mp4 with strength 0.5.", 0.5, "tetrahedral"),
        # of two ways, not the one that is turned down
        ("给素材套上a.cube，不用三线性插值", None, "tetrahedral"),
        ("给素材套上a.cube，别用四面体插值", None, "trilinear"),
        ("给素材套上a.cube，不用三线性，用四面体", None, "tetrahedral"),
        ("给素材套上a.cube，不用四面体用三线性", None, "trilinear"),
        ("给素材套上a.cube，不是四面体，是三线性", None, "trilinear"),
        ("put a.cube on film.mp4 without trilinear interpolation", None, "tetrahedral"),
    ],
)
def test_a_lut_is_as_strong_as_the_words_say(said, strength, interpolation):
    plan, asked = put_on(said)
    assert asked is None, asked.question
    params = next(n for n in plan["nodes"] if n["op"] == "color-lut-apply")["params"]
    assert (params.get("strength"), params["interpolation"]) == (strength, interpolation)


@pytest.mark.parametrize(
    ("said", "quoted"),
    [
        ("给素材淡淡地套上a.cube", "淡淡"),
        ("强度从30%到50%给素材套上a.cube", "30%到50%"),
        ("给素材的50%套上a.cube", "50%"),
        ("给素材以50%透明度套上a.cube", "透明"),
        ("给素材套两遍a.cube", "2遍"),
        ("给素材套上a.cube并导出1080p", "1080p"),
        ("给素材套上a.cube，强度50%，再调到70%", "70%"),
        ("给素材套上a.cube，强度1/2", "强度1/2"),
        ("给素材套上a.cube，强度1.5成", "强度1.5成"),
        ("给素材套上a.cube，强度15成", "强度15成"),
        ("给素材套上a.cube，强度0.5.3", "强度0.5.3"),
        ("给素材套上a.cube，强度1,000%", "000%"),
        ("给素材套上a.cube，强度+50%", "强度+50%"),
        ("给素材套上a.cube，不用三线性插值，不用四面体插值", "三线性"),
        ("给素材套上a.cube，用三线性插值，用四面体插值", "三线性"),
    ],
)
def test_what_a_lut_step_would_leave_out_is_asked_about(said, quoted):
    _, asked = put_on(said)
    assert asked.code == "PLAN_BEYOND_TEMPLATE" and quoted in asked.question


@pytest.mark.parametrize("strength", ["0%", "150%", "50", "-50%", "负50%", "-0.5", "：-50%", "1e2", "1e999"])
def test_a_lut_strength_that_cannot_be_used_is_asked_about(strength):
    _, asked = put_on(f"给素材套上a.cube，强度{strength}")
    assert asked.code == "PLAN_VALUE_OUT_OF_RANGE"
    _, asked = put_on(f"给素材以{strength.strip('：')}强度套上a.cube")
    assert asked is not None


@pytest.mark.parametrize(
    ("said", "quoted"),
    [
        ("提取0秒到1秒的16k单声道mp3音频", "mp3"),
        ("提取0秒到1秒的48k立体声左声道音频", "左声道"),
        ("提取0秒到1秒的人声音轨，48k，立体声", "人声"),
        ("从音乐视频里提取0秒到1秒的音频，48k，立体声", None),
        ("在第2秒截一张jpg图", "jpg"),
        ("在第2秒截一张方形图", "方形"),
        ("在第2秒截一张黑白图", "黑白"),
        ("把第2秒的截图水平翻转", "翻转"),
        ("在第2秒截一张镜像图", "镜像"),
        ("把第2秒的截图旋转一下", "旋转"),
        ("从黑白视频第2秒截图", None),
        ("在第2秒转场的地方截图，不要字幕", None),
    ],
)
def test_what_a_still_or_a_sound_file_would_leave_out_is_asked_about(said, quoted):
    film = supplied("film.mp4", "video", "audio")
    film["probe"]["duration"] = 4.0
    spec = task_spec.compile_spec(said, brief=material_brief.build([{"name": "film.mp4", "probe": film["probe"]}]))
    if quoted is None:
        assert plan_compile.compile_plan(spec, trace_id="t", materials=[film])
        return
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.compile_plan(spec, trace_id="t", materials=[film])
    assert asked.value.code == "PLAN_BEYOND_TEMPLATE" and f"“{quoted}”" in asked.value.question


def put_on(said):
    """``(plan, None)`` or ``(None, what was asked)`` for a LUT put on a film."""
    film, lut = supplied("film.mp4", "video", "audio"), dict(supplied("a.cube"), probe=None, attachment=True)
    film["probe"]["duration"] = 4.0
    film["probe"]["streams"][0].update(
        dict.fromkeys(("color_primaries", "color_transfer", "color_space"), "bt709"),
        **{"width": 320, "height": 180, "avg_frame_rate": "25/1", "r_frame_rate": "25/1"},
        **{"pix_fmt": "yuv420p", "color_range": "tv"},
    )
    brief = material_brief.build([{"name": "film.mp4", "probe": film["probe"]}], attachments=["a.cube"])
    try:
        plan = plan_compile.compile_plan(task_spec.compile_spec(said, brief=brief), trace_id="t", materials=[film, lut])
    except plan_compile.CompileError as asked:
        return None, asked
    assert plan["template"] == "fast-path/color-lut-apply"
    return plan, None


@pytest.mark.parametrize("rate", ["8k", "96k", "22050Hz"])
def test_a_sample_rate_the_operation_refuses_is_asked_about(rate):
    film = supplied("film.mp4", "video", "audio")
    film["probe"]["duration"] = 4.0
    brief = material_brief.build([{"name": "film.mp4", "probe": film["probe"]}])
    said = "提取0秒到1秒的音频，{}，立体声"
    with pytest.raises(plan_compile.CompileError) as info:
        plan_compile.compile_plan(
            task_spec.compile_spec(said.format(rate), brief=brief), trace_id="t", materials=[film]
        )
    assert info.value.code == "PLAN_VALUE_OUT_OF_RANGE" and "44100" in info.value.question
    for allowed in media_ops.EXTRACT_SAMPLE_RATES:
        spec = task_spec.compile_spec(said.format(f"{allowed}Hz"), brief=brief)
        plan = plan_compile.compile_plan(spec, trace_id="t", materials=[film])
        assert next(n for n in plan["nodes"] if n["id"] == "extract")["params"]["sample_rate"] == allowed


@needs_media
def test_a_source_replaced_before_a_late_snapshot_does_not_become_the_baseline(fixture, tmp_path):
    name = next(n for n in sorted(fixture["media"]) if n.endswith(".mkv"))
    path = tmp_path / "take.mkv"
    shutil.copyfile(fixture["media"][name]["path"], path)
    brief, materials = material_files.from_files([path], tmp_path / "brief")
    spec = task_spec.compile_spec("在1秒处截一帧", brief=brief)
    plan = plan_compile.compile_plan(spec, trace_id="t", materials=materials)
    order = sorted(plan["nodes"], key=lambda n: n["id"] == "snapshot")  # the snapshot, but not its gate, comes last
    gate = next(n for n in order if n["id"] == "gate_constraints")
    order = [n for n in order if n is not gate] + [gate]

    class Swapped(type(runtime_bridge.tools())):
        def ff(self, *args, **kwargs):
            done = super().ff(*args, **kwargs)
            path.write_bytes(path.read_bytes() + b"x")  # somebody saves over the file while it is worked on
            return done

    real = runtime_bridge.tools()
    done = bridge.executor.execute(
        {**plan, "nodes": order}, tmp_path / "run", Swapped(real.ffmpeg, real.ffprobe), judge=None
    )
    assert done["status"] == "FAILED" and done["failed_node"] == "snapshot"
    assert "SOURCE_HASH_MISMATCH" in next(n for n in done["nodes"] if n["id"] == "snapshot")["error"]


def test_each_operation_gets_a_material_it_can_read():
    voice, silent = supplied("voice.wav", "audio"), supplied("silent.mp4", "video")
    film, other = supplied("film.mp4", "video", "audio"), supplied("other.wav", "audio")
    assert pick("audio-extract", voice) == pick("audio-extract", silent, voice) == "voice.wav"
    assert pick("audio-extract", film, voice) == pick("media-inspect", voice, film) == "film.mp4"
    assert pick("media-inspect", voice) == "voice.wav"
    for op, materials, code in (
        ("audio-extract", [silent], "PLAN_MATERIAL_REQUIRED"),
        ("audio-extract", [voice, other], "PLAN_MATERIAL_AMBIGUOUS"),
        ("frame-extract", [voice], "PLAN_MATERIAL_REQUIRED"),
    ):
        with pytest.raises(plan_compile.CompileError) as info:
            pick(op, *materials)
        assert info.value.code == code


@needs_media
def test_music_inside_a_segment_changes_and_the_recorded_sound_stays(fixture, tmp_path):
    tools = runtime_bridge.tools()
    document = head(vertical_fixtures.fresh_work(fixture, tmp_path / "work"), tmp_path / "read")["document"]
    document["audio_tracks"]["music"] |= {"end": 1.5, "anchor_clip_id": "b", "offset": 0.2}
    store = tmp_path / "short.sqlite"
    request = {
        "operation": "work-version",
        "action": "init",
        "store": str(store),
        "work_id": "short",
        "document": document,
    }
    made = bridge.rt.run(request | {"author": "human", "message": "short music"}, tmp_path / "init", tools)
    assert made["status"] == "SUCCEEDED", made.get("error")
    work = {"store": str(store), "state": head(store, tmp_path / "before")}
    spec = task_spec.compile_spec("第二段音乐降低3dB，原声别动", work={"exists": True})
    plan = plan_compile.compile_plan(spec, trace_id="t", work=work)
    assert bridge.plan_check.check(plan) == []
    done = bridge.scheduler.execute(plan, tmp_path / "run", tools, judge=None)
    assert done["status"] == "SUCCEEDED", done["failed_node"]
    before, after = work["state"]["document"], head(store, tmp_path / "after")["document"]
    assert after["plan"] == before["plan"]
    assert after["audio_tracks"]["music"]["gain_db"] == before["audio_tracks"]["music"]["gain_db"] - 3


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


@pytest.mark.parametrize(
    ("said", "given", "found"),
    [
        ("第一段换成b.mov", ["b.mp4", "b.mov"], "b.mov"),
        ("第一段换成my-b.mp4", ["b.mp4", "my-b.mp4"], "my-b.mp4"),
        ("第一段换成B素材", ["b.mp4", "c.mp4"], "b.mp4"),
        ("把a.mp4那一段换成b.mp4", ["b.mp4"], "b.mp4"),  # a.mp4 is in the Work: it is what goes
        ("把第一段换成采访一.mp4", ["采访一.mp4", "x.mp4"], "采访一.mp4"),
        ("第一段换成c.mp4", ["b.mp4"], ["c.mp4"]),
        ("第一段换成my-b.mp4，其他别动", ["b.mp4"], ["my-b.mp4"]),
        ("把第一段换成采访.mp4", ["b.mp4"], ["采访.mp4"]),
        ("第一段换成c.mp4", [], ["c.mp4"]),
    ],
)
def test_a_replacement_is_the_file_the_words_name_and_no_other(said, given, found):
    missing = candidates.replacement_not_among(said, given)
    if isinstance(found, list):
        assert missing == found
        assert candidates.read_change(said, {"clip_ids": ["a"]}, given)["kind"] is None
    else:
        assert missing == [] and candidates.read_change(said, {"clip_ids": ["a"]}, given)["source"] == found


def test_a_caption_may_say_the_name_of_a_file():
    assert candidates.replacement_not_among("第一段的字幕换成“下载c.mp4”", ["b.mp4"]) == []


def test_two_different_files_with_one_name_are_asked_about():
    def video(folder, digest):
        streams = [{"codec_type": "video", "width": 64, "height": 36, "avg_frame_rate": "25/1"}]
        ref = {"path": f"/{folder}/take.mkv", "sha256": digest * 64}
        return {"name": "take.mkv", "ref": ref, "probe": {"duration": 4.0, "streams": streams}, "receipts": []}

    spec = task_spec.compile_spec("第二段换个镜头，其他别动", work={"exists": True}, brief=None)
    clips = [{"id": c, "source_id": "s", "start": 0, "end": 2, "gain_db": 0} for c in "ab"]
    plan = {"fps": "25", "sources": {"s": {"path": "/s.mkv", "sha256": "f" * 64}}, "clips": clips}
    state = {"version": "f" * 64, "document_sha256": "0" * 64}
    state["document"] = {"plan": plan, "captions": {}, "audio_tracks": {}}
    work = {"store": "/w.sqlite", "state": state}
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.compile_plan(spec, trace_id="t", work=work, materials=[video("one", "1"), video("two", "2")])
    assert asked.value.code == "PLAN_MATERIAL_AMBIGUOUS" and "take.mkv" in asked.value.question
    plan_compile.compile_plan(spec, trace_id="t", work=work, materials=[video("one", "1"), video("two", "1")])
    spec = task_spec.compile_spec("第二段换成extra.mkv，其他别动", work={"exists": True}, brief=None)
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.compile_plan(spec, trace_id="t", work=work, materials=[video("one", "1")])
    assert asked.value.code == "PLAN_MATERIAL_NOT_SUPPLIED" and "extra.mkv" in asked.value.question


# ---------------------------------------------------------------- route_request


@needs_media
def test_route_request_reads_the_files_it_is_given(fixture, tmp_path):
    media = fixture["media"]
    name = next(n for n in media if n.endswith(".mkv"))
    found = entry.route_request("把这个视频降3dB", materials=[media[name]["path"]], folder=tmp_path)
    assert found["next"] in ("ask", "choose", "operations", "read")
    assert list(tmp_path.iterdir()) == []


@pytest.mark.parametrize(
    "note, size",
    [
        ({}, (1920, 1080)),
        ({"side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}]}, (1080, 1920)),
        ({"side_data_list": [{"rotation": 90.0}], "tags": {"rotate": "270"}}, (1080, 1920)),
        ({"tags": {"rotate": "270"}}, (1080, 1920)),
        ({"side_data_list": [{"rotation": 180}]}, (1920, 1080)),
        ({"side_data_list": [{"side_data_type": "Content light level metadata"}]}, (1920, 1080)),
    ],
)
def test_a_new_work_takes_the_shape_the_footage_is_shown_in(note, size):
    stream = {"codec_type": "video", "width": 1920, "height": 1080, "avg_frame_rate": "30/1", **note}
    assert media_tools.display_size(stream) == material_brief.display_size(stream) == size
    probe = {"streams": [stream], "duration": 3.0}
    output, brief = plan_compile._output_of({"probe": probe}), material_brief.build_asset("phone.mp4", probe)
    assert (output["width"], output["height"]) == (brief["width"], brief["height"]) == size
    assert brief["orientation"] == ("portrait" if size[1] > size[0] else "landscape")
