"""Task-spec compiler, mixed-request split and the stdlib schema subset (roadmap batch 1.1–1.2)."""

import copy

import pytest

from harness import schema_lite
from harness.evals.materials import archetype
from harness.intent import cards, route, rules, split, task_spec
from harness.intent import normalize as nz


@pytest.fixture(scope="module")
def retriever():
    return route.default_retriever()


def compile_(utterance, retriever, material="generic-video", work_exists=False):
    return task_spec.compile_spec(
        utterance, work={"exists": work_exists}, brief=archetype(material), retriever=retriever
    )


# --- schema_lite -----------------------------------------------------------------------------

SCHEMA = {
    "type": "object",
    "required": ["a", "b"],
    "additionalProperties": False,
    "properties": {
        "a": {"type": "integer", "minimum": 0},
        "b": {"$ref": "#/$defs/b"},
        "c": {"type": ["string", "null"], "enum": ["x", None]},
    },
    "$defs": {"b": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
}


def test_schema_lite_accepts_valid_and_returns_value():
    value = {"a": 1, "b": ["x"], "c": None}
    assert schema_lite.validate(value, SCHEMA) is value


@pytest.mark.parametrize(
    "value, where",
    [
        ({"a": 1}, "b"),
        ({"a": -1, "b": ["x"]}, "a"),
        ({"a": True, "b": ["x"]}, "a"),
        ({"a": 1, "b": []}, "b"),
        ({"a": 1, "b": [3]}, "b"),
        ({"a": 1, "b": ["x"], "z": 0}, "z"),
        ({"a": 1, "b": ["x"], "c": "y"}, "c"),
    ],
)
def test_schema_lite_rejects_with_path(value, where):
    with pytest.raises(schema_lite.SchemaError, match=where):
        schema_lite.validate(value, SCHEMA)


# --- spec shape --------------------------------------------------------------------------------


def test_fast_path_spec_is_locked_staged_and_asks_nothing(retriever):
    spec = compile_("把第二段音量调大 3dB，倍速改成 1.5 倍", retriever)
    assert spec["routing"]["decision"] == "fast_path" and spec["routing"]["resolved_by"] == "rules"
    assert spec["complexity"] == "fast" and spec["ask"] is None
    assert "intents" in spec["locked_fields"]
    stages = [i["stage"] for i in spec["intents"]]
    assert stages == sorted(stages, key=split.STAGES.index)
    assert all(i["kind"] == "atomic" and i["complete"] for i in spec["intents"])


def test_spec_rejects_unknown_field_and_bad_stage(retriever):
    spec = compile_("把第二段音量调大 3dB", retriever)
    extra = dict(copy.deepcopy(spec), surprise=True)
    with pytest.raises(schema_lite.SchemaError):
        task_spec.validate(extra)
    bad = copy.deepcopy(spec)
    bad["intents"][0]["stage"] = "render"
    with pytest.raises(schema_lite.SchemaError):
        task_spec.validate(bad)


def test_default_delivery_mode_is_an_assumption_with_provenance(retriever):
    spec = compile_("把这段口播里的口误和重复删掉", retriever, material="talking")
    assert spec["delivery_mode"] == "PRODUCE" and spec["provenance"]["delivery_mode"] == "default"
    assert any(a["field"] == "delivery_mode" for a in spec["assumptions"])
    assert spec["degrade_policy"][0] == "PRODUCE" and spec["degrade_policy"][-1] == "PLAN"


# --- mixed-request split --------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance, targets, stages",
    [
        (
            "口播精剪一下，然后做抖音和B站两个版本",
            ["raven-speech-edit", "raven-multiplatform-batch"],
            ["structure", "export"],
        ),
        (
            "这段访谈剪成对话版，再出一个竖屏版本",
            ["raven-interview-multicam", "raven-multiplatform-batch"],
            ["structure", "export"],
        ),
    ],
)
def test_two_jobs_become_two_ordered_scenarios(utterance, targets, stages, retriever):
    spec = compile_(utterance, retriever)
    assert spec["routing"]["resolved_by"] == "split" and spec["routing"]["needs_model"] is False
    assert [i["target"] for i in spec["intents"]] == targets
    assert [i["stage"] for i in spec["intents"]] == stages
    first, second = spec["intents"]
    assert first["depends_on"] == [] and second["depends_on"] == [first["id"]]
    assert spec["complexity"] == "deep" and spec["scenario"] == targets[0]


def test_single_writer_chain_and_read_verify_dependencies():
    r1 = {
        "explicit_ops": [
            {"atomic": "media-qc", "params": {}, "rule": "op.qc", "complete": True, "missing": []},
            {"atomic": "timeline-patch", "params": {"gain_db": 3}, "rule": "op.gain", "complete": True, "missing": []},
            {"atomic": "frame-extract", "params": {}, "rule": "op.frame", "complete": True, "missing": []},
        ]
    }
    rows = split.build_intents(r1, {"kind": "route", "capability": "raven-speech-edit"})
    by_stage = {r["stage"]: r for r in rows}
    assert [r["stage"] for r in rows] == ["read", "structure", "mix", "verify"]
    assert by_stage["read"]["depends_on"] == []
    assert by_stage["structure"]["depends_on"] == []
    assert by_stage["mix"]["depends_on"] == [by_stage["structure"]["id"]]
    assert by_stage["verify"]["depends_on"] == [by_stage["mix"]["id"]]


def test_one_job_with_two_clauses_is_not_split(retriever):
    spec = compile_("这版看着太拖了，压缩到一分钟", retriever, work_exists=True)
    assert spec["routing"]["resolved_by"] != "split"
    assert [i["kind"] for i in spec["intents"]].count("scenario") == 1


# --- decision policy ------------------------------------------------------------------------------


def test_read_only_deliverable_proceeds_on_top_candidate_as_assumption(retriever):
    spec = compile_("照着这条视频的色调和字幕样式来，先给我一个方案", retriever)
    assert spec["delivery_mode"] == "PLAN" and spec["production_route"] == "PLAN"
    assert spec["routing"]["decision"] == "disambiguate"
    assert spec["routing"]["resolved_by"] == "safe-side" and spec["scenario"]
    assumption = next(a for a in spec["assumptions"] if a["field"] == "scenario")
    # the lexical lean may be wrong (字幕 pulls localization); the right one must stay one sentence away
    assert "raven-reference-style" in [assumption["value"], *assumption["alternatives"]]
    assert spec["ask"] is None


def test_write_ambiguity_asks_one_non_blocking_question_with_options(retriever):
    spec = compile_("照着这条视频的色调和字幕样式来", retriever)
    assert spec["routing"]["decision"] == "disambiguate"
    assert spec["ask"]["reason"] == "disambiguation" and spec["ask"]["blocking"] is False
    assert len(spec["ask"]["options"]) >= 2 and all(o["go_to"] for o in spec["ask"]["options"])


def test_missing_materials_outranks_scenario_question(retriever):
    spec = task_spec.compile_spec("帮我剪一下", retriever=retriever)
    assert spec["ask"]["reason"] == "materials" and spec["ask"]["blocking"] is True


def test_generation_without_materials_routes_to_generate(retriever):
    spec = task_spec.compile_spec("写一个五集的短剧剧本", retriever=retriever)
    assert spec["production_route"] == "PLAN" and spec["scenario"] == "raven-drama-production"


def test_unavailable_capability_is_reported_as_gap(retriever):
    spec = task_spec.compile_spec(
        "把这段口播里的口误和重复删掉",
        brief=archetype("talking"),
        unavailable=("raven-speech-edit",),
        retriever=retriever,
    )
    assert spec["scenario"] == "raven-speech-edit"
    assert any(
        g["id"] == "raven-speech-edit" and g["reason"] == "capability-unavailable" for g in spec["capability_gaps"]
    )


def test_change_request_on_duration_does_not_inspect(retriever):
    spec = compile_("时长压到一分钟以内", retriever, work_exists=True)
    assert all(i["target"] != "media-inspect" for i in spec["intents"])
    spec = compile_("看一下这个视频的时长和分辨率", retriever)
    assert any(i["target"] == "media-inspect" for i in spec["intents"])


# --- holdout-v2 defect classes, each guarded by its own dev phrasing ----------------------------


@pytest.mark.parametrize(
    "utterance, expect_target",
    [
        ("把那段删掉", True),
        ("这里剪短一点", True),
        ("这段口播剪紧凑点", False),
        ("为这个品牌写一段宣传文案", False),
        ("把这个 .cube 加上", False),
    ],
)
def test_pronoun_asks_for_target_only_when_standalone(utterance, expect_target, retriever):
    spec = compile_(utterance, retriever, work_exists=True)
    assert ("target" in spec["missing"]) is expect_target


def test_symptom_clause_does_not_block_fast_path(retriever):
    spec = compile_("第一段人声有点小，调大2dB", retriever, work_exists=True)
    assert spec["routing"]["decision"] == "fast_path"
    # a symptom of another kind is still a judgment the operation does not cover
    assert compile_("画面有点暗，第一段调大2dB", retriever, work_exists=True)["routing"]["decision"] != "fast_path"


def test_writing_request_needs_no_materials(retriever):
    spec = task_spec.compile_spec("写个一分钟的产品介绍文案", retriever=retriever)
    assert spec["delivery_mode"] == "PLAN" and "materials" not in spec["missing"] and spec["ask"] is None


def test_done_then_clause_splits_two_jobs(retriever):
    spec = compile_("口播剪完以后做成抖音和B站两个版本", retriever, material="talking")
    assert [i["target"] for i in spec["intents"]] == ["raven-speech-edit", "raven-multiplatform-batch"]


def test_clear_atomic_request_becomes_an_atomic_intent(retriever):
    spec = compile_("相机拍的 log 灰片还原一下", retriever)
    (row,) = spec["intents"]
    assert row["kind"] == "atomic" and row["target"] == "color-log-transform" and not row["complete"]
    assert spec["routing"]["needs_model"] and spec["ask"] is None and "params" in spec["missing"]


def test_ambiguous_atomic_request_still_asks(retriever):
    spec = compile_("左上角加个频道角标", retriever)
    assert spec["intents"] == [] and spec["ask"]["reason"] == "scenario"


# --- one plain operation (docs/architecture-v3/09 §十二) --------------------------------------------


@pytest.mark.parametrize(
    ("utterance", "target"),
    [
        ("给片子打上台标", "visual-layer-render"),
        ("把字幕压进画面里", "caption-burn"),
        ("做一份语音转写", "speech-transcribe-local"),
        ("测一下两路录音差了多少毫秒", "sync-offset-measure"),
    ],
)
@pytest.mark.parametrize("material", ["generic-video", "talking", "multicam"])
def test_a_plain_step_is_not_turned_into_a_workflow(retriever, utterance, target, material):
    spec = compile_(utterance, retriever, material=material)
    (row,) = spec["intents"]
    assert (row["kind"], row["target"], row["missing"]) == ("atomic", target, ["params"])
    assert spec["scenario"] is None and spec["ask"] is None and spec["routing"]["needs_model"]
    assert spec["routing"]["decision"] == "ask"  # its parameters are still open, so no template takes it


@pytest.mark.parametrize(
    "utterance",
    [
        "录音转成文字以后，挑重点剪成一分钟",  # a cut beside the step
        "横版改成竖版，再配上英文字幕",  # another job beside it
        "加个水印，整条节奏再紧凑一点",
        "按逐字稿加字幕",  # a whole job of the talk scenario, not only the import
    ],
)
def test_a_step_beside_another_job_does_not_swallow_it(retriever, utterance):
    spec = compile_(utterance, retriever, material="talking")
    assert [i["kind"] for i in spec["intents"]] and all(i["kind"] == "scenario" for i in spec["intents"])


def test_two_steps_in_one_sentence_are_both_kept(retriever):
    spec = compile_("给片子打上台标，再把字幕压进画面里", retriever)
    assert {i["target"] for i in spec["intents"]} == {"visual-layer-render", "caption-burn"}


def test_what_a_step_may_be_depends_on_the_mode_and_the_work(retriever):
    allowed = task_spec._steps_allowed
    assert "caption-burn" in allowed("PRODUCE", False) and "caption-burn" not in allowed("ANALYZE", True)
    assert "media-qc" in allowed("ANALYZE", False)
    assert "work-version" in allowed("REVISION", True) and "work-version" not in allowed("PRODUCE", False)
    assert "audio-mix" in allowed("PRODUCE", False) and "audio-mix" not in allowed("REVISION", True)
    assert "audio-extract" in allowed("REVISION", True)


def test_the_single_steps_are_registered_operations():
    steps = rules.default_rules()["single_steps"]
    listed = [i for key in steps if key != "why" for i in steps[key]]
    atomic = {row["id"] for row in cards.load_index()["entries"] if row["layer"] == "atomic"}
    assert len(listed) == len(set(listed)) and set(listed) <= atomic


@pytest.mark.parametrize(
    ("utterance", "version"),
    [
        *[
            (said, "previous")
            for said in ("恢复到上一版", "退回上个版本吧", "还是用回之前那版", "把作品恢复成上一个版本")
        ],
        *[(said, "previous") for said in ("撤回刚才的修改", "把上一步撤销", "刚才那一处改动撤掉吧")],
        ("撤销到第二版的状态", 2),
        ("恢复到第1版", 1),
        *[(said, 1) for said in ("恢复到最初的版本", "恢复到最开始的样子", "还原成原始版本", "回到最初")],
    ],
)
def test_going_back_a_version_needs_no_number(retriever, utterance, version):
    spec = compile_(utterance, retriever, work_exists=True)
    assert [(i["target"], i["params"], i["complete"]) for i in spec["intents"]] == [
        ("work-version", {"version": version}, True)
    ]
    assert spec["routing"]["decision"] == "fast_path" and not spec["missing"] and spec["ask"] is None


@pytest.mark.parametrize(
    "utterance",
    [
        "第一段恢复到第2版的音量",
        "恢复到上一版的音量",
        "上一版的开头删了",
        "用回原来的音乐",
        "恢复成原来的版本",
        "恢复最初的字幕",
    ],
)
def test_going_back_for_one_part_leaves_the_rest_of_the_work(retriever, utterance):
    spec = compile_(utterance, retriever, work_exists=True)
    assert "work-version" not in [i["target"] for i in spec["intents"]]


@pytest.mark.parametrize(
    "utterance", ["第三段也再小声一点", "第二段画面亮一点", "在第3版基础上再小声一点", "背景音乐小声点，别的都别动"]
)
def test_a_change_to_the_work_is_no_step(retriever, utterance):
    spec = compile_(utterance, retriever, work_exists=True)
    assert spec["routing"]["decision"] == "fast_path" or all(i["kind"] == "scenario" for i in spec["intents"])


def test_nothing_goes_back_without_a_work(retriever):
    spec = compile_("恢复到上一版", retriever)
    assert "work-version" not in [i["target"] for i in spec["intents"]]


def test_adding_captions_from_a_transcript_is_said_to_be_the_talk_scenarios_job():
    rows = {row["id"]: row for row in cards.load_index()["entries"]}
    talk = rows["raven-speech-edit"]
    # the card is what a model chooses by, the entry what an agent reads; the registry entry itself is frozen
    entry = (cards.ROOT / talk["entry"]).read_text(encoding="utf-8")
    assert "逐字稿加" in talk["summary"] and "按逐字稿给视频加" in entry.split("---")[1]
    for other in ("raven-localization", "raven-local-revision"):
        assert any(r["go_to"] == talk["id"] and "逐字稿" in r["pattern"] for r in rows[other]["not_when"])


@pytest.mark.parametrize("utterance", ["第三段声音小了一点", "第二段画面暗了点", "第三句字幕错了", "第五段颜色太黄"])
def test_a_complaint_about_one_part_keeps_the_local_revision_in_the_choice(retriever, utterance):
    spec = compile_(utterance, retriever, work_exists=True)
    assert any("raven-local-revision" in (i["target"], *i["candidates"]) for i in spec["intents"])


def _with_file(said, name, retriever):
    brief = archetype("generic-video")
    brief["assets"][0]["name"] = name
    return task_spec.compile_spec(said, work={"exists": False}, brief=brief, retriever=retriever)


@pytest.mark.parametrize("name", ["旅行vlog.mp4", "访谈第3集.mp4", "my film 2.mp4", "调色后.mp4", "加速2倍 降3dB.mp4"])
@pytest.mark.parametrize(
    ("said", "target", "params"),
    [
        ("把{}的第5秒截图", "frame-extract", {"times": [5.0]}),
        ("查看{}的时长", "media-inspect", {}),
        (
            "提取{} 5秒到10秒的音频，16k，单声道",
            "audio-extract",
            {"start": 5.0, "end": 10.0, "sample_rate": 16000, "channels": 1},
        ),
    ],
)
def test_the_words_in_the_name_of_a_file_ask_for_nothing(said, target, params, name, retriever):
    spec = _with_file(said.format(name), name, retriever)
    assert spec["routing"]["decision"] == "fast_path"
    assert [(i["target"], i["params"]) for i in spec["intents"]] == [(target, params)]
    assert spec["query"] == said.format(name), "the words themselves are kept: the name is looked up in them"


@pytest.mark.parametrize("name", ["口播去停顿.mp4", "a.mp4"])
def test_a_scenario_is_not_steered_by_the_name_of_a_file(name, retriever):
    spec = _with_file(f"把{name} 做成影视解说", name, retriever)
    assert spec["routing"]["decision"] == "route"
    assert [i["target"] for i in spec["intents"]] == ["raven-film-recap"]


def test_a_name_that_only_says_what_a_file_is_for_still_counts():
    assert nz.spoken("把背景音乐.mp3加进去", ["背景音乐.mp3"]) == "把背景音乐.mp3加进去"
    assert nz.spoken("用 voice_02.wav 配音", ["voice_02.wav"]) == "用 voice___.wav 配音"
    assert nz.spoken("把旅行vlog.mp4截图", ["旅行vlog.mp4"]) == "把____.mp4截图"
    assert nz.spoken("把旅行vlog.mp4截图", ["vlog.mp4x"]) == "把旅行vlog.mp4截图"
    assert nz.to_quote("给____.mp4加字幕") == "给….mp4加字幕"
