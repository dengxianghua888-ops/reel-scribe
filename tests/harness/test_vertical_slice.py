"""Batch-3 vertical slice: material brief from files, plan compiler, and whole attempts.

The end-to-end cases use the deterministic synthetic fixture and the scripted agent. They prove the
program around a model: planning, execution, gates, report honesty and trace linking. They do not
say anything about how a real edit looks or sounds.
"""

import copy
import importlib.util
import json
import os
import shutil
from pathlib import Path

import pytest

from harness import runtime_bridge
from harness.evals import vertical, vertical_fixtures
from harness.intent import material_files, session, task_spec
from harness.plan import compile as plan_compile

bridge = runtime_bridge.load()
FFMPEG = os.environ.get("EDITING_FFMPEG") or shutil.which("ffmpeg")
needs_media = pytest.mark.skipif(not FFMPEG, reason="FFmpeg not installed")
# Local revision runs the A5 content checks (batch 5), which read pictures and sound with numpy and
# caption masks with Pillow; without them the A5 node refuses and the attempt fails closed.
needs_analysis = pytest.mark.skipif(
    any(importlib.util.find_spec(m) is None for m in ("numpy", "PIL")),
    reason="local revision runs A5 content checks: needs numpy and Pillow",
)


def document():
    src = {name: {"path": f"/fixture/{name}.mkv", "sha256": "0" * 64} for name in "abc"}
    return {
        "schema": "work-document/1",
        "plan": {
            "schema": "execution-plan/1",
            "fps": "25",
            "width": 160,
            "height": 90,
            "fit": "contain",
            "sources": src,
            "clips": [{"id": c, "source_id": c, "start": 0, "end": 2, "gain_db": 0} for c in "abc"],
        },
        "captions": {f"cap-{c}": {"clip_id": c, "start": 0.3, "end": 1.0, "text": "x"} for c in "abc"},
        "caption_style": None,
        "audio_tracks": {
            "music": {
                "source": {"path": "/fixture/music.wav", "sha256": "1" * 64},
                "start": 0,
                "end": 5,
                "anchor_clip_id": "a",
                "offset": 0,
                "gain_db": 0,
            }
        },
        "style_bindings": {},
        "notes": {},
    }


def work():
    doc = document()
    return {
        "store": "/fixture/work.sqlite",
        "state": {"version": "f" * 64, "document_sha256": bridge.rt.fingerprint(doc), "document": doc},
    }


def spec_for(utterance, *, with_work=True, brief=None):
    return task_spec.compile_spec(utterance, work={"exists": True} if with_work else None, brief=brief)


def material(name, kind="video"):
    streams = (
        [
            {
                "codec_type": "video",
                "width": 160,
                "height": 90,
                "color_primaries": "bt709",
                "color_transfer": "bt709",
                "color_space": "bt709",
                "color_range": "tv",
                "pix_fmt": "yuv420p",
                "avg_frame_rate": "25/1",
                "r_frame_rate": "25/1",
            },
            {"codec_type": "audio"},
        ]
        if kind == "video"
        else []
    )
    return {
        "name": name,
        "ref": {"path": f"/fixture/{name}", "sha256": "2" * 64},
        "probe": {"duration": 2.0, "streams": streams} if kind == "video" else None,
        "receipts": [],
        **({"attachment": True} if kind == "lut" else {}),
    }


VIDEO_BRIEF = {
    "assets": [{"name": "clip.mkv", "kind": "video"}],
    "relations": {"multicam_groups": []},
    "attachments": [],
}


# ---------------------------------------------------------------- compiler (no media)


def test_fast_path_gain_compiles_to_the_work_spine_and_passes_static_checks():
    plan = plan_compile.compile_plan(spec_for("第二段降3dB"), trace_id="t-1", work=work())
    assert plan["template"] == "fast-path/timeline-patch" and bridge.plan_check.check(plan) == []
    ids = [n["id"] for n in plan["nodes"]]
    assert ids == [
        "snapshot",
        "read_work",
        "render_base",
        "patch",
        "propose",
        "revise",
        "preview",
        "gate_constraints",
        "commit",
        "readback",
        "render_head",
        "gate_tech",
        "gate_readback",
    ]
    patch = plan["nodes"][3]
    assert patch["params"]["changes"] == [{"clip_id": "b", "set": {"gain_db": -3.0}}]
    assert patch["params"]["expected_revision"] == bridge.rt.fingerprint(document()["plan"])
    commit = next(n for n in plan["nodes"] if n["id"] == "commit")
    assert commit["after"] == ["gate_constraints"] and commit["writes"]["clip_ids"] == ["b"]
    assert plan["base"]["version"] == "f" * 64 and plan["downgrades"] == []


def test_gain_is_relative_to_the_current_gain_and_speed_is_exact():
    current = work()
    current["state"]["document"]["plan"]["clips"][1]["gain_db"] = -2
    plan = plan_compile.compile_plan(spec_for("第二段降3dB"), trace_id="t", work=current)
    assert plan["nodes"][3]["params"]["changes"][0]["set"] == {"gain_db": -5.0}
    plan = plan_compile.compile_plan(spec_for("第一段改成1.5倍速"), trace_id="t", work=work())
    assert plan["nodes"][3]["params"]["changes"][0]["set"] == {"speed": "3/2"}


def test_speed_without_the_pinned_helper_selects_atempo_explicitly_and_records_a_downgrade():
    backend, downgrades = plan_compile.time_stretch_backend(bridge)
    plan = plan_compile.compile_plan(spec_for("第一段改成1.5倍速"), trace_id="t", work=work())
    renders = {n["id"]: n["params"] for n in plan["nodes"] if n["op"] == "work-render"}
    if backend is None:
        assert plan["downgrades"] == [] and all("audio_backend" not in p for p in renders.values())
    else:
        assert backend == {"kind": "ffmpeg-atempo"} and plan["downgrades"] == downgrades
        assert renders["preview"]["audio_backend"] == renders["render_head"]["audio_backend"] == backend
        assert "audio_backend" not in renders["render_base"]


def test_a_work_that_already_holds_a_retimed_clip_uses_one_backend_for_every_render():
    backend, downgrades = plan_compile.time_stretch_backend(bridge)
    current = work()
    current["state"]["document"]["plan"]["clips"][0]["speed"] = "3/2"
    for said, materials in (("第二段降3dB", ()), ("第二段换个镜头，其他别动", [material("D.mkv")])):
        plan = plan_compile.compile_plan(spec_for(said), trace_id="t", work=current, materials=materials)
        renders = {n["id"]: n["params"].get("audio_backend") for n in plan["nodes"] if n["op"] == "work-render"}
        assert set(renders) == {"render_base", "preview", "render_head"}
        assert set(map(str, renders.values())) == {str(backend)} and plan["downgrades"] == downgrades
    # back to 1x: only the version that still holds the retimed clip needs it
    plan = plan_compile.compile_plan(spec_for("第一段改成1倍速"), trace_id="t", work=current)
    renders = {n["id"]: n["params"].get("audio_backend") for n in plan["nodes"] if n["op"] == "work-render"}
    assert renders == {"render_base": backend, "preview": None, "render_head": None}


def sounding(**tracks):
    """The Work with other audio tracks: ``{id: (anchor clip, offset, seconds)}``; every clip is two seconds."""
    w = work()
    ref = {"source": {"path": "/fixture/x.wav", "sha256": "1" * 64}, "start": 0, "gain_db": -2}
    w["state"]["document"]["audio_tracks"] = {
        k.replace("_", "-"): {**ref, "end": seconds, "anchor_clip_id": anchor, "offset": offset}
        for k, (anchor, offset, seconds) in tracks.items()
    }
    w["state"]["document_sha256"] = bridge.rt.fingerprint(w["state"]["document"])
    return w


def test_music_named_in_a_segment_is_changed_on_its_own_track():
    for said in ("第二段音乐降低3dB，原声别动", "第二段音乐降低3dB", "音乐太大了，第二段降3dB"):
        w = sounding(music_a=("a", 0, 1.5), music_b=("b", 0.5, 1.5), voice=("b", 0, 2))
        plan = plan_compile.compile_plan(spec_for(said), trace_id="t", work=w)
        assert bridge.plan_check.check(plan) == []
        propose = next(n for n in plan["nodes"] if n["id"] == "propose")
        assert propose["params"]["edits"] == [{"audio_id": "music-b", "set": {"gain_db": -5.0}}]
        assert propose["writes"] == {"clip_ids": [], "caption_ids": [], "audio_ids": ["music-b"], "tracks": []}
        assert "patch" not in {n["id"] for n in plan["nodes"]}


@pytest.mark.parametrize(
    "said, tracks, code",
    [
        ("第二段音乐降低3dB，原声别动", {"music": ("a", 0, 5)}, "PLAN_MUSIC_REACHES_FURTHER"),
        ("第二段音乐降低3dB", {}, "PLAN_MUSIC_NOT_SEPARATE"),
        ("第二段音乐降低3dB", {"music": ("c", 0, 2)}, "PLAN_MUSIC_NOT_SEPARATE"),
        ("第二段音乐降低3dB", {"bed": ("b", 0, 2)}, "PLAN_MUSIC_NOT_SEPARATE"),
        ("第二段音乐降低3dB", {"music_a": ("b", 0, 1), "music_b": ("b", 1, 1)}, "PLAN_MUSIC_AMBIGUOUS"),
        ("第二条音乐降低3dB", {"music_a": ("b", 0, 1), "music_b": ("c", 0, 1)}, "PLAN_MUSIC_AMBIGUOUS"),
        ("第二段音乐加速到1.5倍", {"music": ("b", 0, 2)}, "PLAN_TARGET_NOT_A_CLIP"),
        ("第二段字幕加速到1.5倍", {}, "PLAN_TARGET_NOT_A_CLIP"),
        ("只把第一段人声改成1.5倍速", {}, "PLAN_SOUND_SPEED_NOT_SEPARATE"),
        ("第一段声音的速度调到1.5倍速", {}, "PLAN_SOUND_SPEED_NOT_SEPARATE"),
        ("第二段人声加速到1.5倍", {"narration": ("b", 0, 2)}, "PLAN_SOUND_SPEED_NOT_SEPARATE"),
        ("第一段人声加快一点", {}, "PLAN_SOUND_SPEED_NOT_SEPARATE"),
        ("speed up the voice of clip 1 to 1.5x", {}, "PLAN_SOUND_SPEED_NOT_SEPARATE"),
        ("只把第一段画面改成1.5倍速", {}, "PLAN_PICTURE_SPEED_NOT_SEPARATE"),
        ("第一段画面单独1.5倍速", {}, "PLAN_PICTURE_SPEED_NOT_SEPARATE"),
        ("只加速第一段的画面到1.5倍", {}, "PLAN_PICTURE_SPEED_NOT_SEPARATE"),
        ("speed up only the picture of clip 1 to 1.5x", {}, "PLAN_PICTURE_SPEED_NOT_SEPARATE"),
        ("第一段画面改成1.5倍速，声音不变", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第一段降低3dB并淡入淡出", {}, "PLAN_EFFECT_UNSUPPORTED"),
        ("第一段降低3dB，淡入淡出", {}, "PLAN_EFFECT_UNSUPPORTED"),
        ("第二段人声降低3dB", {"narration": ("b", 0, 2)}, "PLAN_VOICE_AMBIGUOUS"),
        ("第二段降低3dB，原声别动", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第二段改成1.5倍速，画面别动", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第一段改成2倍速，除了画面以外都别动", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第一段降低3dB，除了画面以外都别动", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第一段改成2倍速，除了人声以外都保持不变", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第二段音乐降低3dB，除了画面以外都别动", {"music": ("b", 0, 2)}, "PLAN_CONTRADICTS_FREEZE"),
        ("倒数第九段降低3dB", {}, "PLAN_SEGMENT_NOT_FOUND"),
        ("第一段降低3dB，除了结尾以外都别动", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第一段降低3dB，开头别动", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("最后一段降低3dB，结尾别动", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第二段降低3dB，前半段别动", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第二段降低3dB，第二段别动", {}, "PLAN_CONTRADICTS_FREEZE"),
        ("第二段降低3dB，除了第一段都别动", {}, "PLAN_CONTRADICTS_FREEZE"),
    ],
)
def test_a_sound_that_cannot_be_changed_alone_is_asked_about(said, tracks, code):
    with pytest.raises(plan_compile.CompileError) as info:
        plan_compile.compile_plan(spec_for(said), trace_id="t", work=sounding(**tracks))
    assert info.value.code == code and info.value.question


@pytest.mark.parametrize(
    "said",
    [
        "第一段画面和声音都改成1.5倍速",
        "第一段整段改成1.5倍速",
        "第一段人声太慢了改成1.5倍速",
        "第一段改成1.5倍速",
        "只把第一段改成1.5倍速",
        "只把第一段声音和画面改成1.5倍速",
        "第一段那只猫的画面改成1.5倍速",
        "第一段灯光画面改成1.5倍速",
        "只把画面太慢的第一段改成1.5倍速",
    ],
)
def test_a_segment_may_get_another_speed_as_a_whole(said):
    plan = plan_compile.compile_plan(spec_for(said), trace_id="t", work=sounding())
    patch = next(n for n in plan["nodes"] if n["id"] == "patch")
    assert patch["params"]["changes"] == [{"clip_id": "a", "set": {"speed": "3/2"}}]


def test_the_plan_says_that_the_sound_gets_the_speed_of_the_picture():
    def notes(said, **clip):
        held = sounding()
        held["state"]["document"]["plan"]["clips"][0].update(clip)
        plan = plan_compile.compile_plan(spec_for(said), trace_id="t", work=held)
        return [a["field"] for a in plan["assumptions"]]

    assert "sound_speed" in notes("第一段画面改成1.5倍速")
    assert "sound_speed" not in notes("第一段画面和声音都改成1.5倍速")
    for silent in ({"mute": True}, {"gain_db": -120}):  # nothing to hear: the picture alone is what changes
        assert "sound_speed" not in notes("只把第一段画面改成1.5倍速", **silent)


@pytest.mark.parametrize(
    ("said", "asked"),
    [
        ("只把说价格那句的画面加快一点", "SPEED"),
        ("说价格那句改成1.5倍速，只变画面", "SPEED"),
        ("说价格那句的画面改成1.5倍速，声音保持原速", "SPEED"),
        ("说价格那句的画面改成1.5倍速，别影响声音", "SPEED"),
        ("只把说价格那句的画面改成1.5倍速，声音跟着变", False),
        ("说价格那句加速到1.5倍，把灯光画面放在开头", False),
        ("只把说价格那句的画面换成b.mp4", "SOURCE"),
        ("只换快进那段的画面", "SOURCE"),
        ("说价格那句换成b.mp4，只换画面", "SOURCE"),
        ("说价格那句换成b.mp4，声音还用原来的", "SOURCE"),
        ("只把说价格那句的画面往后挪1秒", "SOURCE"),
        ("replace only the picture of the price line with b.mp4", "SOURCE"),
        ("只把说价格那句换成画面.mp4", False),
        ("说价格那句的画面换成b.mp4，声音也一起换", False),
        ("只把说价格那句的字幕改成“只换画面”", False),
        ("只把说价格那句的画面换成b.mp4，声音不变", False),  # what the words hold is asked about as a contradiction
    ],
)
def test_a_place_found_by_its_words_keeps_picture_and_sound_together_too(said, asked):
    files = [material(name) for name in ("b.mp4", "画面.mp4") if name in said]
    asks = plan_compile._within_a_revision
    asks(spec_for(said), files, heard=False)
    if not asked:
        return asks(spec_for(said), files)
    with pytest.raises(plan_compile.CompileError) as info:
        asks(spec_for(said), files)
    assert info.value.code == f"PLAN_PICTURE_{asked}_NOT_SEPARATE" and info.value.question


def test_new_footage_brings_its_own_sound_and_the_plan_says_so():
    def compiled(said):
        spec = {**spec_for(said), "scenario": "raven-local-revision"}
        spec["intents"] = [{**spec["intents"][0], "target": "raven-local-revision", "candidates": []}]
        plan = plan_compile.compile_plan(spec, trace_id="t", work=sounding(), materials=[material("b.mp4")])
        return [a["field"] for a in plan["assumptions"]]

    assert "sound_source" in compiled("第一段画面换成b.mp4")
    assert "sound_source" not in compiled("第一段画面换成b.mp4，声音也换")
    with pytest.raises(plan_compile.CompileError) as info:
        compiled("只把第一段画面换成b.mp4，声音不变")
    assert info.value.code == "PLAN_CONTRADICTS_FREEZE" and "声音可以动了" in info.value.question


@pytest.mark.parametrize(
    ("said", "answer"),
    [
        ("只把第一段画面改成1.5倍速，声音不变", "声音可以动了"),
        ("第一段改成1.5倍速，原声不变", "原声可以动了"),
        ("第一段改成1.5倍速，画面别动", "画面可以动了"),
        ("第一段改成1.5倍速，除了画面以外都别动", "声音可以动了"),
        ("第一段换成b.mp4，声音不变", "声音可以动了"),
        ("第一段换成b.mp4，保留原声", "原声可以动了"),
    ],
)
def test_the_answer_a_question_suggests_settles_it(said, answer):
    def compiled(spec):
        if "换成" in said:
            spec = {**spec, "scenario": "raven-local-revision"}
            spec["intents"] = [{**spec["intents"][0], "target": "raven-local-revision", "candidates": []}]
        return plan_compile.compile_plan(spec, trace_id="t", work=sounding(), materials=[material("b.mp4")])

    talk = session.Session(work_exists=True)
    with pytest.raises(plan_compile.CompileError) as info:
        compiled(talk.compile(said))
    assert info.value.code == "PLAN_CONTRADICTS_FREEZE" and f"回我“{answer}”" in info.value.question
    assert compiled(talk.compile(answer))["template"].split("/")[0] in ("fast-path", "local-revision")


def test_a_caption_may_say_what_would_otherwise_be_a_limit():
    for said in ("把第一句字幕改成“字幕别动”", "把第一句字幕改成“音乐别动，画面别动”"):
        spec = {**spec_for(said), "scenario": "raven-local-revision"}
        spec["intents"] = [{**spec["intents"][0], "target": "raven-local-revision", "candidates": []}]
        plan = plan_compile.compile_plan(spec, trace_id="t", work=sounding())
        assert plan["frozen_targets"] == {"clip_ids": [], "caption_ids": [], "audio_ids": [], "tracks": []}
        assert next(n for n in plan["nodes"] if n["id"] == "choose")["params"]["request"] == said


def test_an_effect_that_is_only_mentioned_is_not_asked_for():
    asks = plan_compile._within_a_revision
    asks(spec_for("第二段换成淡入淡出.mp4"), [material("淡入淡出.mp4")])
    for said in (
        "第二段的字幕改成“转场教程”",
        "第二段降低3dB，不要转场",
        "转场后面那段小声一点",
        "加了水印的那段小声一点",
    ):
        asks(spec_for(said), [])
    for said in (
        "第二段换个镜头并加转场",
        "第二段小声一点，再加个字幕",
        "第二段倒放",
        "第二段的字幕改成“你好”并淡入淡出",
    ):
        with pytest.raises(plan_compile.CompileError, match="PLAN_EFFECT_UNSUPPORTED"):
            asks(spec_for(said), [])


def test_a_voice_over_in_a_music_folder_is_not_lowered_as_the_music():
    w = sounding(track1=("b", 0, 2))
    w["state"]["document"]["audio_tracks"]["track1"]["source"]["path"] = "/projects/music-video/voice.wav"
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.compile_plan(spec_for("第二段音乐降低3dB"), trace_id="t", work=w)
    assert asked.value.code == "PLAN_MUSIC_NOT_SEPARATE"
    kept, _ = plan_compile.frozen_targets(spec_for("第二段降低3dB，人声别动"), w["state"]["document"])
    assert kept["audio_ids"] == ["track1"]


def test_a_protected_segment_covers_the_captions_seen_during_it():
    document = work()["state"]["document"]
    document["captions"]["cap-a"] |= {"start": 2.5, "end": 3.0}  # anchored to the first clip, seen over the second
    document["captions"]["cap-b"] |= {"start": 1.2, "end": 2.04}  # one frame into the third
    kept, _ = plan_compile.frozen_targets(spec_for("第一段降低3dB，第二段别动"), document)
    assert kept["clip_ids"] == ["b"] and kept["caption_ids"] == ["cap-a", "cap-b"]
    kept, _ = plan_compile.frozen_targets(spec_for("第一段降低3dB，第三段别动"), document)
    assert kept["caption_ids"] == ["cap-c"]


@pytest.mark.parametrize(
    "said, tracks, writes, change",
    [
        ("最后一段降3dB", {}, {"clip_ids": ["c"]}, {"gain_db": -3.0}),
        ("倒数第二段改成2倍速", {}, {"clip_ids": ["b"]}, {"speed": "2"}),
        ("最后一条音乐降3dB", {"music": ("a", 0, 5)}, {"audio_ids": ["music"]}, {"gain_db": -5.0}),
        ("第一段降3dB，除了人声以外都保持不变", {}, {"clip_ids": ["a"]}, {"gain_db": -3.0}),
    ],
)
def test_a_place_counted_from_the_end_is_found(said, tracks, writes, change):
    plan = plan_compile.compile_plan(spec_for(said), trace_id="t", work=sounding(**tracks))
    assert bridge.plan_check.check(plan) == []
    by_id = {n["id"]: n for n in plan["nodes"]}
    assert {k: v for k, v in by_id["propose"]["writes"].items() if v} == writes
    edit = by_id["patch"]["params"]["changes"][0] if "patch" in by_id else by_id["propose"]["params"]["edits"][0]
    assert edit["set"] == change


@pytest.mark.parametrize(
    "said, clips",
    [
        ("第一段降低3dB，结尾别动", ["c"]),
        ("最后一段降低3dB，除了结尾以外都别动", ["a", "b"]),
        ("第一段降低3dB，除了开头以外都别动", ["b", "c"]),
        ("第三段降低3dB，前面别动", []),  # before the target: A3 compares those clips
        ("第二段降低3dB，第三段别动", ["c"]),
        ("第二段降低3dB，除了第二段都别动", ["a", "c"]),
        ("第二段降低3dB，第一段和第三段都不要动", ["a", "c"]),
        ("第二段降低3dB，第三段的字幕别动", []),
        ("第二段降低3dB，其他别动", []),
    ],
)
def test_a_place_the_words_leave_alone_is_out_of_reach_with_all_that_lies_over_it(said, clips):
    w = sounding(early=("a", 0, 1), late=("c", 0, 1))
    plan = plan_compile.compile_plan(spec_for(said), trace_id="t", work=w)
    assert bridge.plan_check.check(plan) == []
    frozen = plan["frozen_targets"]
    captions = sorted(set(frozen["caption_ids"]) & {"cap-" + c for c in clips})
    assert frozen["clip_ids"] == clips and captions == ["cap-" + c for c in clips]
    assert frozen["audio_ids"] == [t for t, c in (("early", "a"), ("late", "c")) if c in clips]
    places = [n for n in plan["frozen_notes"] if n["object"] == "clips" or n["object"].startswith("range:")]
    if clips:
        assert places == [{"object": "clips", "resolved": True, "ids": clips}]
    else:
        assert not any(n["resolved"] for n in places)


def conversation(turns, gains=None, *, seconds=(), versions=0, same_as_now=()):
    """The plan (or the question) for the last of ``(words, delivered)`` turns on the Work as it is by then.

    ``seconds`` are the lengths of its clips, two each when not given. ``versions`` gives the Work a history of
    that many; those in ``same_as_now`` hold what the last one holds.
    """
    stack = session.Session(work_exists=True)
    for said, delivered in turns:
        spec = stack.compile(said)
        if delivered:
            stack.delivered()
    w = work()
    for clip in w["state"]["document"]["plan"]["clips"]:
        clip["gain_db"] = (gains or {}).get(clip["id"], 0)
    for clip, length in zip(w["state"]["document"]["plan"]["clips"], seconds, strict=False):
        clip["end"] = clip["start"] + length
    now = w["state"]["document_sha256"] = bridge.rt.fingerprint(w["state"]["document"])
    if versions:
        past = [(n, now if n == versions or n in same_as_now else f"{n:064d}") for n in range(1, versions + 1)]
        w["state"].update(sequence=versions, history=[{"sequence": n, "digest": digest} for n, digest in past])
    plan = plan_compile.compile_plan(spec, trace_id="t", work=w)
    assert bridge.plan_check.check(plan) == []
    return next(n for n in plan["nodes"] if n["id"] == "patch")["params"]["changes"]


@pytest.mark.parametrize(
    "turns, gains, change",
    [
        ([("第二段音量调大3dB", True), ("再大声一点", False)], {"b": 3}, ("b", {"gain_db": 6.0})),
        ([("第二段音量调大3dB", False), ("再大声一点", False)], {}, ("b", {"gain_db": 6.0})),
        (
            [("第二段音量调大3dB", True), ("再大声一点", False), ("再大声一点", False)],
            {"b": 3},
            ("b", {"gain_db": 9.0}),
        ),
        ([("第二段音量调大3dB", True), ("再大声一点", True), ("再小声一点", False)], {"b": 6}, ("b", {"gain_db": 3.0})),
        ([("第二段改成1.5倍速", True), ("再快一点", False)], {}, ("b", {"speed": "7/4"})),
        (
            [("第二段音量调大3dB", True), ("第一段降3dB", True), ("再小声一点", False)],
            {"a": -3, "b": 3},
            ("a", {"gain_db": -6.0}),
        ),
        ([("第二段音量调大3dB", False), ("不对，是第三段", False)], {}, ("c", {"gain_db": 3.0})),
        ([("第二段音量设为-4dB", True), ("再小声一点", False)], {"b": -4}, ("b", {"gain_db": -7.0})),
        ([("第二段音量设为-4dB", False), ("再小声一点", False)], {"b": 2}, ("b", {"gain_db": -7.0})),
    ],
)
def test_a_follow_up_reaches_the_work_with_what_is_already_there_taken_off(turns, gains, change):
    assert conversation(turns, gains) == [{"clip_id": change[0], "set": change[1]}]


@pytest.mark.parametrize(
    "turns",
    [
        [("第二段音量调大3dB", True), ("不对，是第三段", False)],
        [("第二段音量调大3dB", True), ("第一段降3dB", True), ("在第1版基础上把第三段降3dB", False)],
    ],
)
def test_an_older_base_is_asked_about_when_the_work_has_moved_on(turns):
    with pytest.raises(plan_compile.CompileError) as asked:
        conversation(turns)
    assert asked.value.code == "PLAN_BASE_NOT_CURRENT" and "恢复" in asked.value.question


FROM_1, QUIETER, HERE = ("在第1版基础上把第一段降3dB", False), ("再小声一点", False), ("直接在现在这一版上改", False)
A_QUIETER = ("第一段降3dB", True)


@pytest.mark.parametrize(
    "turns, versions, code, told",
    [
        ([FROM_1], 0, "PLAN_BASE_UNKNOWN", "第 1 版"),  # nothing says which version the Work is at
        ([("第99版的基础上把第一段降3dB", False)], 3, "PLAN_BASE_UNKNOWN", "一共 3 版，没有第 99 版"),
        ([A_QUIETER, ("在第5版基础上把第一段降3dB", False)], 2, "PLAN_BASE_UNKNOWN", "没有第 5 版"),
        ([("第1版第二段换个镜头", False)], 3, "PLAN_BASE_NOT_CURRENT", "第 1 版是更早的一版"),
        ([FROM_1], 3, "PLAN_BASE_NOT_CURRENT", "现在是第 3 版，第 1 版是更早的一版"),
        ([FROM_1, QUIETER], 3, "PLAN_BASE_NOT_CURRENT", "第 1 版"),  # still the request nobody has done
        ([FROM_1, ("不对，是第三段", False)], 3, "PLAN_BASE_NOT_CURRENT", "第 1 版"),
        ([A_QUIETER, ("第二段降3dB", True), FROM_1], 3, "PLAN_BASE_NOT_CURRENT", "第 1 版"),
    ],
)
def test_a_version_that_is_not_the_current_one_is_asked_about(turns, versions, code, told):
    with pytest.raises(plan_compile.CompileError) as asked:
        conversation(turns, versions=versions)
    assert asked.value.code == code and told in asked.value.question


@pytest.mark.parametrize(
    "turns, work_is, clip, gain",
    [
        ([FROM_1], {"versions": 1}, "a", -3.0),
        ([FROM_1], {"versions": 4, "same_as_now": [1]}, "a", -3.0),  # restored since
        ([FROM_1, HERE], {"versions": 3}, "a", -3.0),
        ([FROM_1, ("就在现在这版上改吧", False)], {}, "a", -3.0),
        ([FROM_1, ("第二个", False)], {"versions": 3}, "a", -3.0),
        ([FROM_1, QUIETER, HERE], {"versions": 3}, "a", -6.0),
        ([FROM_1, ("不对，是第三段", False), HERE], {"versions": 3}, "c", -3.0),
        ([("第二段降3dB", True), ("不对，是第三段", False), HERE], {"gains": {"b": -3}}, "c", -3.0),
        # what the clip holds is counted once, whatever the version is called
        ([A_QUIETER, ("刚才那版再小声一点", False)], {"gains": {"a": -3}}, "a", -6.0),
        ([A_QUIETER, ("在第1版基础上再小声一点", False)], {"gains": {"a": -3}}, "a", -6.0),
        ([A_QUIETER, ("在第3版基础上再小声一点", False)], {"gains": {"a": -3}, "versions": 3}, "a", -6.0),
        (
            [A_QUIETER, ("再小声一点", True), ("在第1版基础上再小声一点", False), HERE],
            {"gains": {"a": -6}},
            "a",
            -9.0,
        ),
    ],
)
def test_a_named_version_that_is_current_and_the_answer_to_change_this_one(turns, work_is, clip, gain):
    assert conversation(turns, **work_is) == [{"clip_id": clip, "set": {"gain_db": gain}}]


FIXED = ("第一段降3dB，第三段别动", True)


@pytest.mark.parametrize(
    "turns, fixed",
    [
        ([FIXED, ("第三段降3dB", False)], "第3段"),
        ([FIXED, ("第二段降3dB", True), ("第三段降3dB", False)], "第3段"),
        ([FIXED, ("第三段再小声一点", False)], "第3段"),
        ([FIXED, ("第三段可以动吗", False), ("第三段降3dB", False)], "第3段"),
        ([FIXED, ("第二段可以动了", False), ("第三段降3dB", False)], "第3段"),
        ([("第一段降3dB，除了第一段都别动", True), ("第二段降3dB", False)], "第2段"),
        ([("第一段降3dB，结尾别动", True), ("第三段降3dB", False)], "第3段"),
        ([("第三段降3dB，前面别动", True), ("第二段降3dB", False)], "第2段"),
        ([("第一段降3dB，原声别动", False), ("第二段降3dB", False)], "原声"),
    ],
)
def test_what_an_earlier_turn_fixed_is_asked_about_with_the_words_that_free_it(turns, fixed):
    with pytest.raises(plan_compile.CompileError) as asked:
        conversation(turns)
    assert asked.value.code == "PLAN_CONTRADICTS_FREEZE" and f"“{fixed}可以动了”" in asked.value.question


@pytest.mark.parametrize(
    "turns, clip",
    [
        ([FIXED, ("第三段降3dB", False), ("第3段可以动了", False)], "c"),  # the held-up request stands again
        ([FIXED, ("第三段降3dB", False), ("可以动了", False)], "c"),
        ([FIXED, ("第三段可以动了", False), ("第三段降3dB", False)], "c"),
        ([FIXED, ("第三段可以动了，降3dB", False)], "c"),
        ([FIXED, ("都可以动了，第三段降3dB", False)], "c"),
        ([("第一段降3dB，结尾别动", True), ("最后一段可以动了，最后一段降3dB", False)], "c"),
        ([("第三段降3dB，前面别动", True), ("第三段降3dB", False)], "c"),
        ([FIXED, ("第二段降3dB", False)], "b"),
    ],
)
def test_a_place_can_change_once_the_words_free_it(turns, clip):
    assert conversation(turns) == [{"clip_id": clip, "set": {"gain_db": -3.0}}]


ONLY_THE_FRONT = ("第二段降3dB，除了前半段以外都别动", True)


@pytest.mark.parametrize(
    "turns, seconds, says",
    [
        ([("第一段降3dB，除了前半段以外都别动", False)], (8, 1, 1), "第1段跨着前后两半"),
        ([("第二段降3dB，除了前半段以外都别动", False)], (8, 1, 1), "也在原话说不动的范围里"),
        ([("第三段降3dB，前半段别动", False)], (1, 1, 8), "第3段跨着前后两半"),
        ([("第一段降3dB，除了第九段以外都别动", False)], (), "也在原话说不动的范围里"),
        # 50, 26 and 25 frames as they are cut: the second starts at 2.00 s, the middle is at 2.02 s
        ([("前半段别动，第二段降低3dB", False)], (2.019, 1.021, 0.981), "第2段跨着前后两半"),
        ([ONLY_THE_FRONT, ("第三段降3dB", False)], (1, 1, 8), "“第3段可以动了”"),
        ([ONLY_THE_FRONT, ("前半段可以动了，第三段降3dB", False)], (1, 1, 8), "“第3段可以动了”"),
    ],
)
def test_a_clip_that_reaches_into_what_the_words_protect_is_asked_about(turns, seconds, says):
    with pytest.raises(plan_compile.CompileError) as asked:
        conversation(turns, seconds=seconds)
    assert asked.value.code == "PLAN_CONTRADICTS_FREEZE" and says in asked.value.question


@pytest.mark.parametrize(
    "turns, seconds, clip",
    [
        ([("第二段降3dB，除了前半段以外都别动", False)], (2, 2, 8), "b"),
        ([("第一段降3dB，除了开头以外都别动", False)], (8, 1, 1), "a"),  # "开头" is the first clip, however long
        ([("第一段降3dB，除了第一段和第九段以外都别动", False)], (), "a"),
        ([("第三段降3dB，前半段别动", True), ("前半段可以动了，第二段降3dB", False)], (), "b"),
        ([("第三段降3dB，前面别动", True), ("前面可以动了，第二段降3dB", False)], (), "b"),
        ([ONLY_THE_FRONT, ("第三段可以动了，降3dB", False)], (1, 1, 8), "c"),
    ],
)
def test_a_clip_wholly_inside_what_may_change_is_changed(turns, seconds, clip):
    assert conversation(turns, seconds=seconds) == [{"clip_id": clip, "set": {"gain_db": -3.0}}]


def test_places_named_before_the_piece_was_made_anew_are_asked_about_again():
    anew = [FIXED, ("口播精剪一下", True), ("第二段降3dB", False)]
    with pytest.raises(plan_compile.CompileError) as asked:
        conversation(anew)
    assert asked.value.code == "PLAN_FIXED_PLACE_MOVED" and "第3段别动" in asked.value.question
    change = [{"clip_id": "b", "set": {"gain_db": -3.0}}]
    assert conversation([*anew, ("第一段别动，第二段降3dB", False)]) == change
    assert conversation([*anew[:2], ("都可以动了，第二段降3dB", False)]) == change


def test_a_muted_segment_has_no_sound_that_a_new_speed_could_change():
    w = sounding()
    w["state"]["document"]["plan"]["clips"][0]["mute"] = True
    w["state"]["document_sha256"] = bridge.rt.fingerprint(w["state"]["document"])
    plan = plan_compile.compile_plan(spec_for("第一段改成2倍速，除了画面以外都别动"), trace_id="t", work=w)
    assert next(n for n in plan["nodes"] if n["id"] == "patch")["writes"]["clip_ids"] == ["a"]


D = dict(material("D.mkv"), signals={})


@pytest.mark.parametrize(
    "said, tracks, kept",
    [
        ("第二段换成D素材的开头，原声别动", {"music": ("a", 0, 5)}, ["sound"]),
        ("第二段换成D素材的开头，声音别动", {}, ["sound"]),
        ("第二段换成D素材的开头，人声别动", {}, ["sound"]),
        ("第二段换成D素材的开头，除了画面以外都别动", {}, ["sound"]),
        ("第二段换成D素材的开头，原声别动", {"narration": ("a", 0, 6)}, ["sound"]),
        ("第二段换成D素材的开头，人声别动", {"narration": ("a", 0, 6)}, []),  # the voice is a track of its own
        ("第二段换成D素材的开头，音乐别动", {"music": ("a", 0, 5)}, []),
    ],
)
def test_new_footage_never_takes_away_a_sound_the_words_keep(said, tracks, kept):
    spec = spec_for(said)
    spec = task_spec.reshape(
        spec,
        intents=[session.Session._scenario_row("raven-local-revision", "test")],
        scenario="raven-local-revision",
        resolved_by="session",
        work_exists=True,
    )
    w = sounding(**tracks)
    if kept:
        with pytest.raises(plan_compile.CompileError) as info:
            plan_compile.compile_plan(spec, trace_id="t", work=w, materials=[D])
        assert info.value.code == "PLAN_CONTRADICTS_FREEZE" and "声音" in info.value.question
    else:
        plan = plan_compile.compile_plan(spec, trace_id="t", work=w, materials=[D])
        assert bridge.plan_check.check(plan) == []
        assert plan["frozen_targets"]["audio_ids"] == sorted(tracks)
    # words the compiler cannot read as a replacement still reach the check on the edit itself
    vague = plan_compile.compile_plan(dict(spec, query="第二段处理一下"), trace_id="t", work=w, materials=[D])
    propose = next(n for n in vague["nodes"] if n["id"] == "propose")
    assert propose["params"].get("keep", []) == kept


def revision(*turns, tracks=(("narration", "a", 2), ("music", "b", 2), ("rain", "c", 2))):
    """The plan (or the question) for the last of ``turns``, each delivered but the ones after a "?"."""
    stack = session.Session(work_exists=True)
    for said in turns:
        spec = stack.compile(said.rstrip("?"))
        if (spec["ask"] or {}).get("reason") == "disambiguation":
            spec = stack.compile(next(o["label"] for o in spec["ask"]["options"] if "只改" in o["label"]))
        if not said.endswith("?"):
            stack.delivered()
    w = sounding(**{name: (clip, 0, seconds) for name, clip, seconds in tracks})
    plan = plan_compile.compile_plan(spec, trace_id="t", work=w, materials=[D])
    assert bridge.plan_check.check(plan) == []
    return plan


@pytest.mark.parametrize(
    "said, captions, audio",
    [
        ("把第一句字幕改成你好，除了字幕以外都别动", False, ["music", "narration", "rain"]),
        ("把第一句字幕改成你好，除了画面和字幕以外都别动", False, ["music", "narration", "rain"]),
        ("音乐小声一点，除了音乐，其他都别动", True, ["narration", "rain"]),
        ("旁白小声一点，除了人声都别动", True, ["music", "rain"]),
        ("音乐小声一点，除了声音以外都别动", True, []),
        ("音乐太吵了，除了音乐，其他都别动", True, ["narration", "rain"]),
    ],
)
def test_all_that_an_exception_does_not_name_is_out_of_reach(said, captions, audio):
    plan = revision(said + "?")
    assert plan["template"] == ("fast-path/timeline-patch" if "小声" in said else "local-revision")
    assert plan["frozen_targets"]["caption_ids"] == (["cap-a", "cap-b", "cap-c"] if captions else [])
    assert plan["frozen_targets"]["audio_ids"] == audio
    note = next(n for n in plan["frozen_notes"] if n["object"] == "all-except")
    assert note["resolved"] and set(audio) <= set(note["ids"])


@pytest.mark.parametrize(
    "said",
    [
        "把第一句字幕改成你好，除了画面以外都别动",
        "把第一句字幕改成你好，除了画面，其他都别动",
        "把第一句字幕改成你好，除了画面和声音都别动",
        "把第一句字幕改成你好，画面以外都别动",
        "音乐小声一点，除了字幕以外都别动",
        "音乐小声一点，除了人声以外都别动",
        "第三段降3dB，除了第二段，其他都别动",
        "第三段降3dB，第二段以外都别动",
    ],
)
def test_a_change_outside_the_exception_is_asked_about(said):
    with pytest.raises(plan_compile.CompileError) as asked:
        revision(said + "?")
    assert asked.value.code == "PLAN_CONTRADICTS_FREEZE" and "到底要改哪" in asked.value.question


@pytest.mark.parametrize(
    "first, then, kind",
    [
        ("第二段降3dB，除了声音以外都别动", "把第一句字幕改成你好", "字幕"),
        ("第二段降3dB，字幕别动", "把第一句字幕改成你好", "字幕"),
        ("第一段降3dB，除了声音以外都别动", "第二段改成2倍速", "画面"),
        ("把第一句字幕改成你好，除了字幕以外都别动", "第二段降3dB", "声音"),
        ("把第一句字幕改成你好，除了字幕以外都别动", "第二段音乐降3dB", "音乐"),
        ("第二段音乐降3dB，除了音乐以外都别动", "把第一句字幕改成你好，除了字幕以外都别动", "字幕"),
        ("第二段音乐降3dB，除了音乐以外都别动", "第二段降3dB，除了声音以外都别动", "声音"),
    ],
)
def test_what_an_earlier_exception_leaves_alone_can_be_freed_and_the_request_goes_on(first, then, kind):
    with pytest.raises(plan_compile.CompileError) as asked:
        revision(first, then + "?")
    assert asked.value.code == "PLAN_CONTRADICTS_FREEZE" and f"“{kind}可以动了”" in asked.value.question
    assert revision(first, then + "?", kind + "可以动了?")["template"] in ("local-revision", "fast-path/timeline-patch")


@pytest.mark.parametrize(
    "keep, change, refused",
    [
        ("sound", {"source": "D.mkv", "start": 0, "end": 2}, True),
        ("sound", {"gain_db": -3}, True),
        ("picture", {"source": "D.mkv", "start": 0, "end": 2}, True),
        ("picture", {"gain_db": -3}, False),
        ("recording", {"start": 0.0, "end": 1}, True),
        ("recording", {"gain_db": -3}, False),
    ],
)
def test_an_edit_that_changes_what_is_kept_is_refused(keep, change, refused):
    import plan_executor

    node = {"params": {"freeze": None, "keep": [keep], "materials": {"D.mkv": D["ref"]}}}
    inputs = {"document": document(), "edits": {"edits": [{"clip_id": "b", "set": change}]}}
    writes = {"clip_ids": ["b"], "caption_ids": ["cap-b"], "audio_ids": ["music"]}
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(plan_executor, "_review_scope", lambda *_: {})
        if refused:
            with pytest.raises(plan_executor.NodeFailed, match="EDIT_CHANGES_KEPT"):
                plan_executor._edit_propose(node, inputs, writes, None)
        else:
            assert plan_executor._edit_propose(node, inputs, writes, None)["touched"]["clip_ids"] == ["b"]


def test_a_second_exception_does_not_let_the_first_one_through():
    stack = session.Session(work_exists=True)
    stack.compile("除了音乐以外都别动")
    spec = stack.compile("第二段音乐降低3dB，除了画面以外都别动")
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.compile_plan(spec, trace_id="t", work=sounding(music=("b", 0, 2)))
    assert asked.value.code == "PLAN_CONTRADICTS_FREEZE" and "音乐不动" in asked.value.question


@pytest.mark.parametrize(
    "said, limit",
    [
        ("第一段改成3倍速", "0.5 到 2 倍"),
        ("第一段改成0.1倍速", "0.5 到 2 倍"),
        ("第一段降200dB", "-120 到 24 dB"),
        ("第一段音量设为 -200dB", "-120 到 24 dB"),
        ("第二段音乐提高30dB", "-120 到 24 dB"),
    ],
)
def test_a_value_the_runtime_cannot_render_is_asked_about(said, limit):
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled(said, sounding(music=("b", 0, 2)))
    assert asked.value.code == "PLAN_VALUE_OUT_OF_RANGE" and limit in asked.value.question


def compiled(said, w):
    w["state"]["document_sha256"] = bridge.rt.fingerprint(w["state"]["document"])
    return plan_compile.compile_plan(spec_for(said), trace_id="t", work=w)


def timing(plan):
    return [note["value"] for note in plan["assumptions"] if note["field"] == "timing"]


def test_a_new_speed_says_what_keeps_its_own_time():
    w = sounding(bed=("a", 0, 5), voice_c=("c", 0, 1))
    assert timing(compiled("第一段改成0.8倍速", w)) == ["字幕 cap-a、音轨 bed"]  # what is fixed to c moves with c
    assert timing(compiled("第三段改成0.8倍速", w)) == ["字幕 cap-c、音轨 bed、音轨 voice-c"]
    assert timing(compiled("第一段降3dB", w)) == []
    w = sounding()
    w["state"]["document"]["captions"] = {}
    assert timing(compiled("第一段改成1.5倍速", w)) == []


@pytest.mark.parametrize(
    "said, captions, tracks, trouble",
    [
        ("第一段改成1.5倍速", {}, {"bed": (None, 0, 6)}, "音轨 bed 会超出片尾"),
        ("第三段改成2倍速", {"cap-c": ("c", 0.3, 1.6)}, {}, "字幕 cap-c 会超出片尾"),
        ("第二段改成2倍速", {"cap-b": ("b", 0.3, 1.6), "cap-c": ("c", 0.3, 1)}, {}, "字幕 cap-b 和 cap-c 会叠在一起"),
    ],
)
def test_a_speed_that_leaves_no_room_for_what_lies_over_it_is_asked_about(said, captions, tracks, trouble):
    w = sounding(**tracks)
    w["state"]["document"]["captions"] = {
        k: {"clip_id": clip, "start": a, "end": b, "text": "x"} for k, (clip, a, b) in captions.items()
    }
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled(said, w)
    assert asked.value.code == "PLAN_RUNS_PAST_THE_END" and trouble in asked.value.question
    slower = said.replace("1.5倍速", "0.8倍速").replace("2倍速", "0.8倍速")
    assert compiled(slower, w)["nodes"]  # with room for all of it the change is made


def test_a_speed_under_protected_evidence_is_asked_about():
    w = work()
    w["state"]["document"]["evidence_protection"] = {"schema": "work-evidence-protection/1"}
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled("第一段改成1.5倍速", w)
    assert asked.value.code == "PLAN_EVIDENCE_REVIEW_REQUIRED"
    assert compiled("第一段降3dB", w)["nodes"]


def test_the_recorded_sound_of_a_segment_is_the_clip_itself():
    tracks = {"music": ("a", 0, 5), "narration": ("b", 0, 2)}
    for said in ("第二段原声降低3dB", "第二段降低3dB，音乐别动", "第二段声音降低3dB"):
        plan = plan_compile.compile_plan(spec_for(said), trace_id="t", work=sounding(**tracks))
        assert next(n for n in plan["nodes"] if n["id"] == "patch")["params"]["allowed_clip_ids"] == ["b"]


def test_a_level_to_set_replaces_the_current_gain():
    current = work()
    current["state"]["document"]["plan"]["clips"][0]["gain_db"] = -3
    plan = plan_compile.compile_plan(spec_for("第一段音量设为 -6dB"), trace_id="t", work=current)
    assert plan["nodes"][3]["params"]["changes"][0]["set"] == {"gain_db": -6.0}
    assert "目标值" in plan["assumptions"][0]["why"]


@pytest.mark.parametrize(
    ("said", "others"),
    [
        ("第二段换个镜头，再把0秒到2秒音频提取成16k单声道", "音频"),
        ("第二段换个镜头，再出一个竖版", "竖版"),
    ],
)
def test_a_request_with_a_second_job_is_asked_about_and_never_half_done(said, others):
    spec = spec_for(said)
    assert spec["scenario"] == "raven-local-revision" and len(spec["intents"]) == 2
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.compile_plan(spec, trace_id="t", work=work(), materials=[material("D.mkv")])
    assert asked.value.code == "PLAN_SEVERAL_JOBS" and others in asked.value.question


def test_a_revision_may_also_change_the_sound_of_another_segment():
    spec = spec_for("第二段换个镜头，第三段降3dB")
    spec.update(scenario="raven-local-revision", ask=None)
    spec["intents"][0].update(target="raven-local-revision", candidates=[])
    assert plan_compile.template_for(spec, work()) == "local-revision"


def test_local_revision_binds_writes_to_the_located_target_and_maps_frozen_objects():
    spec = spec_for("第一段换成D素材的0到2秒，音乐别动")
    assert spec["routing"]["decision"] == "route" and spec["scenario"] == "raven-local-revision"
    plan = plan_compile.compile_plan(spec, trace_id="t", work=work(), materials=[material("D.mkv")])
    assert plan["template"] == "local-revision" and bridge.plan_check.check(plan) == []
    assert plan["frozen_targets"]["audio_ids"] == ["music"]
    assert plan["frozen_notes"] == [{"object": "music", "resolved": True, "ids": ["music"]}]
    nodes = {n["id"]: n for n in plan["nodes"]}
    assert nodes["locate"]["kind"] == nodes["choose"]["kind"] == "judgment"
    assert nodes["commit"]["writes"]["clip_ids"] == {"ref": "locate.clip_ids"}
    assert nodes["propose"]["params"]["materials"] == {"D.mkv": material("D.mkv")["ref"]}
    assert nodes["gate_constraints"]["inputs"]["writes"] == {"ref": "locate.writes", "type": "json"}
    assert {n["intent"] for n in plan["nodes"] if "intent" in n} == {spec["intents"][0]["id"]}


def test_frozen_objects_without_an_id_mapping_are_reported_not_guessed():
    spec = dict(spec_for("第二段换个镜头，其他别动"), frozen=["order", "captions"])
    targets, notes = plan_compile.frozen_targets(spec, document())
    assert targets["caption_ids"] == ["cap-a", "cap-b", "cap-c"]
    assert notes[0]["object"] == "order" and notes[0]["resolved"] is False and "A3" in notes[0]["reason"]


def test_media_fast_paths_compile_with_their_gates():
    lut_spec = spec_for("给视频加上look.cube这个LUT", with_work=False, brief=VIDEO_BRIEF)
    plan = plan_compile.compile_plan(
        lut_spec, trace_id="t", materials=[material("clip.mkv"), material("look.cube", "lut")]
    )
    grade = next(n for n in plan["nodes"] if n["id"] == "grade")
    assert grade["role"] == "deliverable" and grade["params"]["input_color"]["basis"] == "verified-metadata"
    assert {a["field"] for a in plan["assumptions"]} == {"interpolation"}
    assert bridge.plan_check.check(plan) == []
    frames = plan_compile.compile_plan(
        spec_for("截取0.5秒和1.5秒的画面", with_work=False, brief=VIDEO_BRIEF),
        trace_id="t",
        materials=[material("clip.mkv")],
    )
    assert [n["gate"] for n in frames["nodes"] if n["kind"] == "gate"] == ["A2", "A3", "A4"]


BT709 = {"color_primaries": "bt709", "color_transfer": "bt709", "color_space": "bt709", "color_range": "tv"}


def lut_plan(tags):
    clip = material("clip.mkv")
    video = clip["probe"]["streams"][0]
    clip["probe"]["streams"][0] = {k: v for k, v in video.items() if not k.startswith("color_")} | tags
    spec = spec_for("给视频加上look.cube这个LUT", with_work=False, brief=VIDEO_BRIEF)
    return plan_compile.compile_plan(spec, trace_id="t", materials=[clip, material("look.cube", "lut")])


@pytest.mark.parametrize(
    "tags, color, missing",
    [
        (BT709, ("bt709-sdr", "limited", "verified-metadata"), None),
        (BT709 | {"color_range": "pc"}, ("bt709-sdr", "full", "verified-metadata"), None),
        (
            BT709 | {"color_transfer": "iec61966-2-1", "color_range": "pc"},
            ("srgb-sdr", "full", "verified-metadata"),
            None,
        ),
        ({}, ("bt709-sdr", "limited", "caller-declared"), "传递特性、亮度范围、色域、色彩矩阵"),
        ({"color_range": "pc"}, ("bt709-sdr", "full", "caller-declared"), "传递特性、色域、色彩矩阵"),
        ({"color_transfer": "iec61966-2-1"}, ("srgb-sdr", "limited", "caller-declared"), "亮度范围、色域、色彩矩阵"),
        (BT709 | {"color_primaries": "unknown"}, ("bt709-sdr", "limited", "caller-declared"), "色域"),
        ({"pix_fmt": "yuvj420p"}, ("bt709-sdr", "full", "caller-declared"), "传递特性、色域、色彩矩阵"),
    ],
)
def test_a_lut_is_told_what_the_source_says_of_its_colors(tags, color, missing):
    plan = lut_plan(tags)
    told = next(n for n in plan["nodes"] if n["id"] == "grade")["params"]["input_color"]
    assert (told["space"], told["range"], told["basis"]) == color
    said = [a["why"] for a in plan["assumptions"] if a["field"] == "input_color"]
    assert [why.split("，")[0] for why in said] == ([f"素材没有标明{missing}"] if missing else [])


@pytest.mark.parametrize(
    "tags, said",
    [
        ({"color_transfer": "smpte2084", "color_primaries": "bt2020", "color_space": "bt2020nc"}, "smpte2084"),
        ({"color_space": "smpte170m"}, "smpte170m"),
        (BT709 | {"pix_fmt": "yuvj420p"}, "亮度范围 tv"),
    ],
)
def test_colors_that_no_lut_step_takes_are_asked_about(tags, said):
    with pytest.raises(plan_compile.CompileError) as info:
        lut_plan(tags)
    assert info.value.code == "PLAN_COLOR_UNSUPPORTED" and said in info.value.question


@pytest.mark.parametrize(
    "turns, code",
    [
        (["第二段降3dB，先不要渲染"], "PLAN_NOTHING_TO_RENDER"),
        (["第二段降3dB，只给方案"], "PLAN_NOTHING_TO_RENDER"),
        (["第二段降3dB", "先不要渲染"], "PLAN_NOTHING_TO_RENDER"),
        (["第一句字幕太赶了", "只改某一处，只给方案，不要渲染"], "PLAN_NOTHING_TO_RENDER"),
        (["把第一句字幕改成“你好”", "只给方案，不要渲染"], "PLAN_NOTHING_TO_RENDER"),
        (["第二段降3dB，给我剪映草稿"], "PLAN_TEMPLATE_UNAVAILABLE"),
        (["第二段降3dB", "先不要渲染", "可以，出片吧"], None),
    ],
)
def test_a_request_not_to_be_rendered_gets_no_plan_that_does(turns, code):
    talk = session.Session(work_exists=True)
    for words in turns:
        spec = talk.compile(words)
    if code is None:
        plan = plan_compile.compile_plan(spec, trace_id="t", work=work())
        assert plan["delivery_mode"] == "REVISION" and bridge.plan_check.check(plan) == []
        return
    with pytest.raises(plan_compile.CompileError) as info:
        plan_compile.compile_plan(spec, trace_id="t", work=work())
    assert (info.value.code, info.value.question) == (code, None)


def test_looking_at_a_video_is_no_change_and_still_has_a_plan():
    spec = spec_for("看一下这个视频的时长和分辨率", with_work=False, brief=VIDEO_BRIEF)
    assert plan_compile.compile_plan(spec, trace_id="t", materials=[material("clip.mkv")])["nodes"]


@pytest.mark.parametrize(
    "stream, said",
    [
        ({"side_data_list": [{"rotation": -90}]}, "旋转标记"),
        ({"tags": {"rotate": "90"}}, "旋转标记"),
        ({"avg_frame_rate": "2997/100", "r_frame_rate": "30/1"}, "帧率不固定"),
        ({"avg_frame_rate": "240/1", "r_frame_rate": "240/1"}, "120"),
        ({"avg_frame_rate": "0/0"}, "120"),
        ({"pix_fmt": "yuv422p12le"}, "yuv422p12le"),
        ({"pix_fmt": None}, "像素格式是 未知"),
        ({"width": 161}, "161×90"),
    ],
)
def test_a_picture_the_lut_step_would_refuse_is_asked_about_before_it_runs(stream, said):
    with pytest.raises(plan_compile.CompileError) as info:
        lut_plan(BT709 | stream)
    assert info.value.code == "PLAN_LUT_SOURCE_UNSUPPORTED" and said in info.value.question


@pytest.mark.parametrize(
    "utterance, said",
    [
        ("在1秒处截一帧", None),
        ("在2秒处截一帧", "第 2 秒"),  # the last frame of a two-second clip begins before its end
        ("截取0.5秒和3.5秒的画面", "第 3.5 秒"),
        ("提取0秒到2秒的音频，16k单声道", None),
        ("提取1秒到3秒的音频，16k单声道", "第 3 秒"),
    ],
)
def test_a_time_past_the_end_of_the_material_is_asked_about(utterance, said):
    spec = spec_for(utterance, with_work=False, brief=VIDEO_BRIEF)
    if said is None:
        assert plan_compile.compile_plan(spec, trace_id="t", materials=[material("clip.mkv")])
        return
    with pytest.raises(plan_compile.CompileError) as info:
        plan_compile.compile_plan(spec, trace_id="t", materials=[material("clip.mkv")])
    assert info.value.code == "PLAN_TIME_OUT_OF_RANGE"
    assert said in info.value.question and "clip.mkv 只有 2 秒" in info.value.question


@pytest.mark.parametrize(
    "utterance,kwargs,code",
    [
        ("在1秒处截一帧", {"materials": []}, "PLAN_MATERIAL_REQUIRED"),
        ("在1秒处截一帧", {"materials": [material("x.mkv"), material("y.mkv")]}, "PLAN_MATERIAL_AMBIGUOUS"),
        ("给视频加上look.cube这个LUT", {"materials": [material("clip.mkv")]}, "PLAN_LUT_FILE_REQUIRED"),
    ],
)
def test_missing_or_ambiguous_inputs_become_questions(utterance, kwargs, code):
    spec = spec_for(utterance, with_work=False, brief=VIDEO_BRIEF)
    with pytest.raises(plan_compile.CompileError) as info:
        plan_compile.compile_plan(spec, trace_id="t", **kwargs)
    assert info.value.code == code and info.value.question


def test_segment_outside_the_work_and_blocking_questions_do_not_compile():
    with pytest.raises(plan_compile.CompileError) as info:
        plan_compile.compile_plan(spec_for("第九段降3dB"), trace_id="t", work=work())
    assert info.value.code == "PLAN_SEGMENT_NOT_FOUND" and "3 段" in info.value.question
    blocked = spec_for("帮我处理一下", with_work=False)
    assert blocked["ask"]["blocking"]
    with pytest.raises(plan_compile.CompileError) as info:
        plan_compile.compile_plan(blocked, trace_id="t")
    assert info.value.code == "PLAN_BLOCKED_BY_QUESTION"


def test_the_task_file_has_ten_tasks_or_more_in_each_suite():
    tasks = vertical.load_tasks(Path(__file__).resolve().parents[2] / "evals" / "tasks" / "vertical-slice.json")[
        "tasks"
    ]
    assert [t["suite"] for t in tasks].count("fast-path") == 13
    assert [t["suite"] for t in tasks].count("local-revision") == 10


def test_every_task_on_a_work_still_reaches_its_suite():
    """The batch run needs FFmpeg and minutes; a wording that is read another way now shows here at once."""
    tasks = vertical.load_tasks(Path(__file__).resolve().parents[2] / "evals" / "tasks" / "vertical-slice.json")
    for t in (t for t in tasks["tasks"] if t["work"]):
        spec = spec_for(t["utterance"])
        direct = spec["routing"]["decision"] == "fast_path"
        assert direct == (t["suite"] == "fast-path") == (t["expect"]["judgments"] == 0), (t["id"], t["utterance"])
        offered = [spec["scenario"]] + [c["id"] for c in spec["routing"]["candidates"]]
        assert direct or "raven-local-revision" in offered, (t["id"], t["utterance"])


# ---------------------------------------------------------------- with media


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    if not FFMPEG:
        pytest.skip("FFmpeg not installed")
    try:
        vertical_fixtures.find_font()
    except RuntimeError:
        pytest.skip("Noto Sans CJK not installed")
    return vertical_fixtures.build(tmp_path_factory.mktemp("vertical") / "fixture")


@needs_media
@pytest.mark.parametrize("name", ("vertical-slice", "acceptance-set"))
def test_a_scenario_judgment_is_counted_only_where_the_scenario_is_open(fixture, tmp_path, name):
    """The batches count judgments exactly: which clip, what to put there, and the scenario if the words leave it."""
    briefs = {(): None}
    tasks = Path(__file__).resolve().parents[2] / "evals" / "tasks" / f"{name}.json"
    for t in json.loads(tasks.read_text(encoding="utf-8"))["tasks"]:
        names = tuple(t["materials"])
        if t["suite"] != "local-revision" or not t["expect"]["judgments"] or not set(names) <= set(fixture["media"]):
            continue
        if names not in briefs:
            paths = [fixture["media"][n]["path"] for n in names]
            briefs[names] = material_files.from_files(paths, tmp_path / str(len(briefs)), runtime_bridge.tools())[0]
        spec = spec_for(t["utterance"], brief=briefs[names])
        assert t["expect"]["judgments"] == 2 + (spec["scenario"] is None), (t["id"], t["utterance"])


@needs_media
def test_material_brief_from_files_measures_with_receipts(fixture, tmp_path):
    media = fixture["media"]
    brief, materials = material_files.from_files(
        [media["clip.mkv"]["path"], media["music.wav"]["path"]], tmp_path, attachments=[media["look.cube"]["path"]]
    )
    assert [a["name"] for a in brief["assets"]] == ["clip.mkv", "music.wav"]
    assert len(brief["measurement"]["receipts"]) == 4  # inspect + signal scan per media file
    assert all(
        json.loads(Path(p).read_text(encoding="utf-8"))["status"] == "SUCCEEDED"
        for p in brief["measurement"]["receipts"]
    )
    assert materials[-1] == {
        "name": "look.cube",
        "ref": media["look.cube"],
        "probe": None,
        "receipts": [],
        "attachment": True,
    }
    clip = materials[0]
    assert clip["probe"]["duration"] == pytest.approx(2.0, abs=0.05) and clip["signals"]["audio_rms_db"]


def task(task_id):
    tasks = vertical.load_tasks(Path(__file__).resolve().parents[2] / "evals" / "tasks" / "vertical-slice.json")
    return copy.deepcopy(next(t for t in tasks["tasks"] if t["id"] == task_id))


@needs_media
def test_fast_path_attempt_passes_with_linked_trace_and_untouched_fixture(fixture, tmp_path):
    attempt = vertical.run_attempt(task("F06"), fixture, tmp_path / "a", runtime_bridge.tools(), trace_id="t-f06")
    assert attempt["passed"], attempt
    assert attempt["linkage"]["status"] == "passed" and attempt["linkage"]["receipts"] >= 13
    assert attempt["fixture_unchanged"]["ok"] and attempt["report_problems"] == []
    report = json.loads((tmp_path / "a" / "acceptance-report.json").read_text(encoding="utf-8"))
    assert report["status"] == "PROGRAM_ACCEPTANCE_PASSED" and report["gates"]["A5"]["status"] == "not_run"
    assert report["intents"][0]["completed"] and report["intents"][0]["readback"] == "verified"
    rms = next(r for r in attempt["expectations"] if r["id"] == "rms_delta_db:b")
    assert -3.5 <= rms["found"] <= -2.5


@needs_media
@needs_analysis
def test_local_revision_attempts_replay_identically(fixture, tmp_path):
    tools = runtime_bridge.tools()
    first = vertical.run_attempt(task("L01"), fixture, tmp_path / "1", tools, trace_id="t-l01-1")
    second = vertical.run_attempt(task("L01"), fixture, tmp_path / "2", tools, trace_id="t-l01-2")
    assert first["passed"] and second["passed"], (first, second)
    assert first["replay_digest"] == second["replay_digest"]
    assert first["calls"]["judgments"] == 2 and first["calls"]["model_calls"] == 0
    same = vertical.picture_difference(
        tools, first["pictures"]["render_head.video"], second["pictures"]["render_head.video"]
    )
    assert same["within_tolerance"] and same["max_frame_mean_abs"] <= vertical.PICTURE_FRAME_MEAN_ABS_TOLERANCE
    edited = vertical.picture_difference(
        tools, first["pictures"]["render_base.video"], first["pictures"]["render_head.video"]
    )
    assert not edited["identical"] and not edited["within_tolerance"]  # clip b really changed picture


@needs_media
def test_a_named_version_is_looked_up_in_a_real_history(fixture, tmp_path):
    """Version 2 is a quieter first clip; version 3 is version 1 again."""
    tools, rt, store = runtime_bridge.tools(), bridge.rt, tmp_path / "work.sqlite"
    shutil.copyfile(fixture["work"]["template"], store)

    def call(action, **fields):
        request = {"operation": "work-version", "action": action, "store": str(store), **fields}
        made = rt.run(request, tmp_path / f"{action}-{len(list(tmp_path.iterdir()))}", tools)
        assert made["status"] == "SUCCEEDED", made.get("error")
        return made["result"]

    def asked(number):
        stack = session.Session(work_exists=True)
        spec = stack.compile(f"在第{number}版基础上把第二段降3dB")
        try:
            plan_compile.compile_plan(spec, trace_id="t", work={"store": str(store), "state": call("read")})
        except plan_compile.CompileError as error:
            return error.code
        return None

    first = call("read")
    ids = ("source_ids", "caption_ids", "audio_ids", "style_keys", "note_keys", "output_fields", "freeze_positions")
    candidate = {
        "schema": "work-candidate/1",
        "base_version": first["version"],
        "base_document_sha256": first["document_sha256"],
        "document": json.loads(json.dumps(first["document"])),
        "scope": {**dict.fromkeys(ids, []), "clip_ids": ["a"], "caption_style": False, "freeze_duration": False},
    }
    candidate["document"]["plan"]["clips"][0]["gain_db"] = -3
    bundle = tmp_path / "candidate.json"
    bundle.write_text(json.dumps(candidate), encoding="utf-8")
    ref = {"path": str(bundle), "sha256": rt.sha256(bundle)}
    said = {"message": "m", "author": "agent"}
    second = call("commit", expected_version=first["version"], candidate=ref, **said)
    assert [asked(n) for n in (1, 2, 3)] == ["PLAN_BASE_NOT_CURRENT", None, "PLAN_BASE_UNKNOWN"]
    call("restore", expected_version=second["version"], target_sequence=1, **said)
    assert [asked(n) for n in (1, 2, 3, 4)] == [None, "PLAN_BASE_NOT_CURRENT", None, "PLAN_BASE_UNKNOWN"]


@pytest.fixture(scope="module")
def layered(fixture, tmp_path_factory):
    """The fixture's Work with a badge on clip b, a banner in the time of the whole piece and a grade on b."""
    folder, tools, rt = tmp_path_factory.mktemp("layered"), runtime_bridge.tools(), bridge.rt
    read = {"operation": "work-version", "action": "read", "store": fixture["work"]["template"]}
    doc = rt.run(read, folder / "read", tools)["result"]["document"]
    layer = {
        "source": fixture["media"]["clip.mkv"],
        "source_start_frame": 0,
        "anchor_clip_id": "b",
        "offset_frames": 5,
        "duration_frames": 20,
        "rect": [0, 0, 32, 18],
        "opacity": 1,
        "z": 1,
        "allow_upscale": False,
        "input_color": "bt709-sdr-limited",
    }
    banner = {"anchor_clip_id": None, "offset_frames": 70, "duration_frames": 40, "rect": [64, 0, 32, 18], "z": 2}
    doc["visual_layers"] = {"badge": layer, "banner": {**layer, **banner}}
    grade = {"interpretation": "bt709-sdr-display", "lut_size": 17, "ops": [{"type": "exposure", "stops": 0.1}]}
    doc["color"] = {
        "schema": "work-color/1",
        "inputs": {"b": {"space": "bt709-sdr", "range": "limited", "basis": "caller-declared"}},
        "grades": {"warm": {**grade, "targets": ["b"]}},
        "order": ["warm"],
    }
    init = {"operation": "work-version", "action": "init", "store": str(folder / "work.sqlite"), "work_id": "layered"}
    made = rt.run({**init, "document": doc, "message": "m", "author": "agent"}, folder / "init", tools)
    assert made["status"] == "SUCCEEDED", made.get("error")
    state = {k: made["result"][k] for k in ("version", "document_sha256")}
    return {**fixture, "work": {"template": init["store"], **state}}


@needs_media
@needs_analysis
@pytest.mark.parametrize("task_id", ["F09", "L01"])
def test_a_work_with_layers_and_a_grade_can_be_revised_under_them(layered, tmp_path, task_id):
    """A new speed and new footage under a badge, a banner and a grade: made, checked and committed."""
    attempt = vertical.run_attempt(task(task_id), layered, tmp_path / "a", runtime_bridge.tools(), trace_id="t-over")
    assert attempt["passed"] and attempt["status"] == "PROGRAM_ACCEPTANCE_PASSED", attempt
    gates = json.loads((tmp_path / "a" / "acceptance-report.json").read_text(encoding="utf-8"))["gates"]
    rows = {c["id"]: c for c in gates["A3"]["checks"]}
    compared = [r for k, r in rows.items() if k.startswith("a3.frozen-signature:")]
    assert len(compared) == 2 and all(r["status"] == "passed" and r["windows"] for r in compared)
    if task_id == "F09":  # the banner and the music keep their time, so they meet other footage
        assert set(rows["a3.frozen-signature:b"]["moved_over"]) == {"banner", "music"}


@needs_media
def test_scripted_agent_naming_a_frozen_target_fails_honestly(fixture, tmp_path):
    bad = task("L03")  # 音乐别动: the agent edits the music anyway
    bad["answers"]["locate"] = {"audio_ids": ["music"]}
    bad["answers"]["choose"] = {"edits": [{"audio_id": "music", "set": {"gain_db": -6}}]}
    bad["expect"] = {"status": "FAILED"}
    attempt = vertical.run_attempt(bad, fixture, tmp_path / "a", runtime_bridge.tools(), trace_id="t-frozen")
    assert attempt["passed"] and attempt["status"] == "FAILED"  # passed = failed exactly as expected
    assert attempt["failed_node"] == "propose" and "PLAN_FROZEN_TARGET_WRITTEN" in attempt["error"]
    report = json.loads((tmp_path / "a" / "acceptance-report.json").read_text(encoding="utf-8"))
    assert not any(i["completed"] for i in report["intents"]) and attempt["report_problems"] == []
    reply = (tmp_path / "a" / "reply.txt").read_text(encoding="utf-8")
    assert "未通过" in reply and "已完成" not in reply and attempt["a6"] == "passed"
    nodes = json.loads((tmp_path / "a" / "run" / "plan-run.json").read_text(encoding="utf-8"))["nodes"]
    assert {n["id"]: n["status"] for n in nodes}["commit"] == "NOT_RUN"
    assert vertical_fixtures.unchanged(fixture)["ok"]


@pytest.mark.parametrize(
    ("said", "others"),
    [("再快一点，第二段换个镜头", "接着上一次的改动再调"), ("第二段再快一点，再出一个竖版", "竖版")],
)
def test_a_follow_up_with_a_second_job_never_becomes_a_plan_for_half_of_it(said, others):
    from harness.intent.session import Session

    stack = Session(work_exists=True)
    stack.compile("第一段改成1.5倍速")
    stack.delivered()
    spec = stack.compile(said)
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.compile_plan(spec, trace_id="t", work=work(), materials=[material("D.mkv")])
    assert asked.value.code == "PLAN_SEVERAL_JOBS" and others in asked.value.question


def test_a_follow_up_with_another_change_of_the_segment_does_both():
    from harness.intent.session import Session

    stack = Session(work_exists=True)
    stack.compile("第一段改成1.5倍速")
    stack.delivered()
    plan = plan_compile.compile_plan(stack.compile("再快一点，第一段音量降低3dB"), trace_id="t", work=work())
    [change] = next(n for n in plan["nodes"] if n["id"] == "patch")["params"]["changes"]
    assert change == {"clip_id": "a", "set": {"speed": "7/4", "gain_db": -3.0}}


def test_a_receipt_cut_short_by_a_kill_is_no_fault_once_the_step_ran_again(tmp_path):
    """The kill came while ``nodes/render_head`` wrote its receipt; the resumed run made ``nodes/render_head~2``."""
    done = tmp_path / "run" / "nodes" / "probe" / "receipt.json"
    left = tmp_path / "run" / "nodes" / "render_head" / "checks" / "receipt.json"
    for path, text in ((done, '{"trace": {"trace_id": "t"}}'), (left, "")):
        path.parent.mkdir(parents=True)
        path.write_text(text, encoding="utf-8")

    def linkage():
        return vertical.check_linkage(tmp_path, {"trace_id": "t"}, None, None, {"trace_id": "t"})

    assert linkage()["problems"] == ["receipt:run/nodes/render_head/checks/receipt.json"]
    again = tmp_path / "run" / "nodes" / "render_head~2" / "receipt.json"
    again.parent.mkdir()
    again.write_text('{"trace": {"trace_id": "t"}}', encoding="utf-8")
    assert linkage()["status"] == "passed"
    again.write_text('{"tra', encoding="utf-8")
    assert linkage()["problems"] == ["receipt:run/nodes/render_head~2/receipt.json"]
    again.write_text('{"trace": {"trace_id": "t"}}', encoding="utf-8")
    left.write_text('{"trace": {"trace_id": "other"}}', encoding="utf-8")
    assert linkage()["status"] == "failed"  # a whole receipt of the killed step still has to be this run's
