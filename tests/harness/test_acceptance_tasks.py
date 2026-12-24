"""Batch 5 (M4.5): the synthetic end-to-end task set and its programmatic answers.

The task-file and option-node tests need nothing installed. The media tests build the synthetic
fixture and need FFmpeg, numpy and Pillow; the acceptance CI job runs them. A passing attempt says the
program around a scripted agent did what the generator's own ground truth says; it says nothing about
how a real edit looks or sounds, and nothing about a model.
"""

import importlib.util
import json
import os
import shutil

import pytest

from harness import runtime_bridge
from harness.evals import acceptance_tasks as at
from harness.evals import vertical
from harness.plan import candidates

runtime_bridge.load()
import plan_material  # noqa: E402 - runtime/ is on sys.path once the bridge has loaded

FFMPEG = os.environ.get("EDITING_FFMPEG") or shutil.which("ffmpeg")
MISSING = [m for m in ("numpy", "PIL") if importlib.util.find_spec(m) is None]
needs_media = pytest.mark.skipif(
    not FFMPEG or bool(MISSING), reason="needs FFmpeg, numpy and Pillow (the acceptance CI jobs install them)"
)


def word(n, text, start, end):
    return {"id": f"w{n}", "text": text, "start": start, "end": end}


# ---------------------------------------------------------------- the task file


def test_task_file_covers_the_five_scenarios_with_negative_tasks_that_name_their_failing_check():
    tasks = vertical.load_tasks(at.TASKS)["tasks"]
    suites = {t["suite"] for t in tasks}
    assert suites == {"talk-cleanup", "local-revision", "fast-path", "highlights", "captions"}
    for task in tasks:
        assert "procedure" not in task  # every task compiles from a template since batch 6
        if task.get("negative"):
            assert task["expect"]["status"] == "FAILED"
            assert task["answer"]["failed_checks"] and task["answers"]["fault"]
        else:
            assert task["expect"].get("status", "PROGRAM_ACCEPTANCE_PASSED") == "PROGRAM_ACCEPTANCE_PASSED"
    # every new-Work scenario has a positive and a negative task
    for suite in ("talk-cleanup", "highlights", "captions"):
        kinds = {bool(t.get("negative")) for t in tasks if t["suite"] == suite}
        assert kinds == {True, False}


# ---------------------------------------------------------------- material -> options (runtime/plan_material.py)

SPEECH = {"phrase_gap": 0.18, "fillers": ["嗯", "啊", "呃", "那个", "就是"], "source_id": "speech"}


def test_speech_options_mark_fillers_and_earlier_takes_and_suggest_the_last_complete_one():
    words = [
        word(1, "今天", 0.5, 0.8),
        word(2, "我们", 0.9, 1.2),  # earlier take, cut short
        word(3, "嗯", 2.0, 2.2),  # filler
        word(4, "今天", 3.0, 3.3),
        word(5, "我们", 3.4, 3.7),
        word(6, "聊聊", 3.8, 4.2),
        word(7, "然后", 6.0, 6.3),
        word(8, "开始", 6.4, 6.8),
    ]
    result = plan_material.speech_options({"params": SPEECH}, {"transcript": {"words": words}})
    options = result["options"]
    assert [o["word_ids"] for o in options] == [["w1", "w2"], ["w3"], ["w4", "w5", "w6"], ["w7", "w8"]]
    assert [(o["filler_only"], o["earlier_take"]) for o in options] == [
        (False, True),
        (True, False),
        (False, False),
        (False, False),
    ]
    assert result["suggested"] == ["p3", "p4"]
    assert [m["word_ids"] for m in result["must_keep"]] == [["w4", "w5", "w6"], ["w7", "w8"]]
    assert result["expected_text"] == "今天我们聊聊然后开始"


@pytest.mark.parametrize(
    "filler", [[" 嗯"], ["嗯，"], ["嗯嗯"], ["那", "个"], ["嗯", "。"], [" 那个 ", "，"]], ids="|".join
)
def test_a_filler_is_a_filler_whatever_is_around_it_or_however_it_is_split(filler):
    said = [(0.5 + n * 0.1, t) for n, t in enumerate(filler)] + [(2.0, " 今天"), (2.3, "开始")]
    words = [word(n, t, at, at + 0.1 if at < 2 else at + 0.3) for n, (at, t) in enumerate(said, 1)]
    result = plan_material.speech_options({"params": SPEECH}, {"transcript": {"words": words, "language": "zh"}})
    assert [o["filler_only"] for o in result["options"]] == [True, False] and result["suggested"] == ["p2"]
    assert [m["word_ids"] for m in result["must_keep"]] == [[w["id"] for w in words[-2:]]]
    answer = candidates.read_select("口播精剪，去掉语气词", result["options"])
    assert answer["must"] == ["p2"] and answer["must_not"] == ["p1"]


@pytest.mark.parametrize(
    "first, second, retake",
    [
        (["今天", "说"], [" 今天，", "开始"], True),
        (["Today", "we"], ["today", "we", "start"], True),
        (["-", "你好"], ["-", "再见"], False),  # a dash before each line of a dialogue is not what is said
        (["♪"], ["♪"], False),
    ],
)
def test_a_retake_starts_with_the_same_word_not_with_the_same_mark(first, second, retake):
    rows = [(0.5 + n * 0.1, t) for n, t in enumerate(first)] + [(2.0 + n * 0.1, t) for n, t in enumerate(second)]
    words = [word(n, t, at, at + 0.1) for n, (at, t) in enumerate(rows, 1)]
    result = plan_material.speech_options({"params": SPEECH}, {"transcript": {"words": words, "language": "zh"}})
    assert [o["earlier_take"] for o in result["options"]] == [retake, False]


def test_highlight_options_merge_a_flash_and_a_loud_window_that_belong_together():
    frames = [{"time": t / 10, "mean_luma": 240.0 if t in (50, 51, 195) else 80.0} for t in range(300)]
    windows = [
        {"start": t / 10, "end": (t + 1) / 10, "rms_dbfs": -14.0 if 50 <= t < 62 or 120 <= t < 132 else -40.0}
        for t in range(300)
    ]
    node = {"params": {"flash_luma": 180, "loud_dbfs": -26, "merge_seconds": 1.0}}
    result = plan_material.highlight_options(
        node, {"scan": {"video": {"frames": frames}, "audio": {"windows": windows}}}
    )
    events = result["options"]
    # a flash counts at its frame time, a loud run at the centre of its loudest window
    assert [e["first"] for e in events] == pytest.approx([5.0, 12.05, 19.5])
    assert [(e["flash"], e["loud"]) for e in events] == [(True, True), (False, True), (True, False)]
    assert len(events[0]["candidates"]) >= 2 and result["peaks"] == [t for e in events for t in e["candidates"]]


def test_caption_cues_split_long_or_fast_phrases_at_word_boundaries():
    long = [word(n, "字" * 4, n * 0.5, n * 0.5 + 0.45) for n in range(1, 7)]  # one phrase, 24 characters
    assert ["".join(w["text"] for w in c) for c in plan_material.caption_cues(long, 0.18, 16, 9.0)] == [
        "字" * 16,
        "字" * 8,
    ]
    fast = [word(n, "字" * 3, n * 0.3, n * 0.3 + 0.28) for n in range(1, 5)]  # 10 characters a second
    cues = plan_material.caption_cues(fast, 0.18, 16, 9.0)
    assert len(cues) > 1 and [w["id"] for c in cues for w in c] == [w["id"] for w in fast]
    for cue in cues:
        chars = sum(len(w["text"]) for w in cue)
        assert len(cue) == 1 or chars / (cue[-1]["end"] - cue[0]["start"]) <= 9.0


def test_failed_checks_answer_reads_the_written_report(tmp_path):
    report = {
        "gates": {
            "A5": {
                "status": "failed",
                "checks": [
                    {"id": "a5.must-keep:rule-3", "status": "failed"},
                    {"id": "a5.cut-clicks", "status": "passed"},
                ],
            },
            "A2": {"status": "passed", "checks": [{"id": "a2.render", "status": "passed"}]},
        }
    }
    (tmp_path / "acceptance-report.json").write_text(json.dumps(report), encoding="utf-8")
    task = {"answer": {"failed_checks": ["a5.must-keep"]}}
    rows = at.answers(task, None, {}, tmp_path / "answers", None)
    assert rows == [
        {"id": "failed_checks", "status": "passed", "expected": ["a5.must-keep"], "found": ["a5.must-keep"]}
    ]
    task = {"answer": {"failed_checks": ["a5.highlight-peaks"]}}
    assert at.answers(task, None, {}, tmp_path / "answers", None)[0]["status"] == "failed"


# ---------------------------------------------------------------- media


@pytest.fixture(scope="module")
def fixture(tmp_path_factory):
    from harness import runtime_bridge

    tools = runtime_bridge.tools()
    return at.build(tmp_path_factory.mktemp("acceptance") / "fixture", tools), tools


def task(task_id):
    return next(t for t in vertical.load_tasks(at.TASKS)["tasks"] if t["id"] == task_id)


def attempt(task_id, fixture, folder):
    record, tools = fixture
    return vertical.run_attempt(task(task_id), record, folder, tools, trace_id=f"test-{task_id}", answers=at.answers)


@needs_media
def test_fixture_ground_truth_matches_the_generator(fixture):
    record, tools = fixture
    table = record["shot_table"]
    assert [c["unit"] for c in table] == at._talk(record)["script_data"]["expected_keep"]
    assert [c["id"] for c in table] == ["c1", "c2", "c3", "c4", "c5", "c6"]
    frames = [(c["end"] - c["start"]) * at.FPS for c in table]
    assert all(abs(f - round(f)) < 1e-6 for f in frames)  # whole frames
    assert [e["id"] for e in record["match_events"]] == ["e1", "e2", "e3", "e4"]
    probe = tools.probe(record["media"]["pattern.mkv"]["path"])
    video, audio = (next(s for s in probe["streams"] if s["codec_type"] == kind) for kind in ("video", "audio"))
    assert (video["width"], video["height"], audio["sample_rate"], probe["duration"]) == (*at.SIZE, "48000", 8.0)


@needs_media
def test_talk_cleanup_keeps_exactly_the_rule_units_and_its_plan_is_the_compiled_one(fixture, tmp_path):
    result = attempt("S01", fixture, tmp_path / "s01")
    assert result["passed"], result
    rows = {r["id"]: r for r in result["expectations"]}
    assert rows["kept_units"]["found"] == at._talk(fixture[0])["script_data"]["expected_keep"]
    assert rows["removed_units_absent"]["status"] == rows["plan_equals_compiled"]["status"] == "passed"
    assert result["fixture_unchanged"]["ok"] and result["linkage"]["status"] == "passed"


@needs_media
def test_a_highlight_that_misses_an_event_fails_on_the_named_check_and_the_reply_says_so(fixture, tmp_path):
    result = attempt("H02", fixture, tmp_path / "h02")
    assert result["status"] == "FAILED" and result["passed"], result
    rows = {r["id"]: r for r in result["expectations"]}
    assert rows["events_covered"]["missing"] == ["e3"]
    assert "a5.highlight-peaks" in rows["failed_checks"]["found"]
    assert result["a6"] == "passed"
    reply = (tmp_path / "h02" / "reply.txt").read_text(encoding="utf-8")
    assert reply.startswith("程序验收未通过") and "未通过 a5.highlight-peaks" in reply


@needs_media
def test_a_highlight_of_one_moment_is_accepted_when_the_words_leave_the_choice_open(fixture, tmp_path):
    chosen = task("H01") | {"id": "H03", "utterance": "从这段比赛录像里剪一条 4 秒的高光。"}
    chosen |= {"answers": {"select": {"ids": ["e2"]}}, "params": {"target_seconds": 4}}
    chosen["answer"] = {
        "events_covered": {"missing": ["e1", "e3", "e4"]},
        "duration": {"value": 4.0, "tolerance": 0.05},
    }
    result = vertical.run_attempt(
        chosen, fixture[0], tmp_path / "h03", fixture[1], trace_id="test-H03", answers=at.answers
    )
    assert result["status"] == "PROGRAM_ACCEPTANCE_PASSED" and result["passed"], result
