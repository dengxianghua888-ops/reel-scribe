"""R0 normalisation and R1 hard rules on hand-written examples (not the generated eval set)."""

import pytest

from harness.intent import normalize as nz
from harness.intent import rules, task_spec


def test_normalize_units_numerals_and_english():
    a = nz.analyze("第二段音乐音量调低三个分贝")
    assert a["gains_db"][0][0] == -3 and a["ordinals"][0]["index"] == 2
    assert nz.analyze("降1.5db")["gains_db"][0][0] == -1.5
    assert nz.analyze("lower the music on clip 2 by 3 dB")["gains_db"][0][0] == -3
    assert nz.analyze("make clip 3 play at 1.5x")["speeds"][0][0] == 1.5
    assert [d for d, _ in nz.analyze("1分20秒、02:30")["durations"]] == [80, 150]
    assert "1点" not in nz.normalize("再短一点")


def test_fast_path_single_and_multi_clause():
    r = rules.apply("第二段BGM降三分贝", work_exists=True)
    assert r["delivery_mode"] == "REVISION"
    assert r["fast_path"] == [
        {
            "atomic": "timeline-patch",
            "rule": "op.gain",
            "params": {"gain_db": -3.0, "segment": {"index": 2, "noun": "段", "track": "music"}},
        }
    ]
    multi = rules.apply("第二段BGM降3dB，再改成1.5倍速", work_exists=True)["fast_path"]
    assert [op["params"]["segment"]["index"] for op in multi] == [2, 2]
    audio = rules.apply("提取1:05到2分10秒的音频，16k，单声道", materials=1)["fast_path"][0]["params"]
    assert audio == {"start": 65, "end": 130, "sample_rate": 16000, "channels": 1}


@pytest.mark.parametrize(
    "text", ["口播里说错的地方剪掉，另外第二段BGM降3dB", "第二段节奏太拖了，降3dB", "把精彩的部分截图"]
)
def test_no_fast_path_when_judgment_or_incomplete(text):
    r = rules.apply(text, work_exists=True, materials=1)
    assert r["fast_path"] is None


@pytest.mark.parametrize(
    "text, track",
    [
        ("第一段音乐降低3dB，原声别动", "music"),
        ("第一段降3dB，音乐别动", None),  # what to leave alone is not what to change
        ("第一段降3dB，原声别动", None),
        ("第一段里面那个特别吵特别吵的音乐降3dB", "music"),
        ("音乐太大了，第一段降3dB", "music"),
        ("第二段字幕加速到1.5倍", "captions"),
        ("第二段降3dB", None),
    ],
)
def test_the_sound_a_segment_change_is_about(text, track):
    op = rules.apply(text, work_exists=True)["fast_path"][0]
    assert op["params"]["segment"]["track"] == track


def test_freeze_negation_confirmation_and_modes():
    r = rules.apply("刚才那版把结尾的拥抱换掉，音乐和前面都别动", work_exists=True)
    assert r["delivery_mode"] == "REVISION" and set(r["frozen"]) == {"music", "range:before-target"}
    assert rules.apply("除了字幕以外都保持不变，第二段改成2倍速", work_exists=True)["frozen_all_except"] == ["captions"]
    assert [n["object"] for n in rules.apply("旅行短片，不要配乐", materials=1)["negations"]] == ["配乐"]
    assert rules.apply("用AI生成三个空镜补进去", work_exists=True)["requires_confirmation"] == ["cf.paid-generation"]
    assert rules.apply("只分析一下，顺便导出成片", materials=1)["missing"] == ["delivery-conflict"]
    assert rules.apply("不要导出成片，只要方案", materials=1)["delivery_mode"] == "PLAN"
    assert rules.apply("写一个五集的短剧剧本")["delivery_mode"] == "PLAN"
    assert rules.apply("按这个分镜脚本出片", materials=1)["delivery_mode"] == "PRODUCE"
    assert "materials" in rules.apply("剪一个旅行vlog")["missing"]


@pytest.mark.parametrize(
    ("said", "action"),
    [
        ("第一段不要降3dB", "timeline-patch"),
        ("不要把第二段降3dB", "timeline-patch"),
        ("第二段别调成1.5倍速", "timeline-patch"),
        ("第一段音乐不要调低3dB", "timeline-patch"),
        ("第一段不降3dB", "timeline-patch"),
        ("第一段降3dB就不用了", "timeline-patch"),
        ("don't lower clip 1 by 3 dB", "timeline-patch"),
        ("不要截第3秒的图", "frame-extract"),
    ],
)
def test_an_operation_the_words_forbid_is_a_constraint_and_never_a_step(said, action):
    r = rules.apply(said, work_exists=True, materials=1)
    assert r["explicit_ops"] == [] and r["fast_path"] is None
    assert [n["action"] for n in r["negations"]] == [action]
    assert r["ask"] and "change" in r["missing"]


@pytest.mark.parametrize(
    ("said", "params"),
    [
        ("第一段不要降3dB，降2dB", {"gain_db": -2.0}),
        ("第二段不用加速到1.5倍，降3dB", {"gain_db": -3.0}),
        ("画面别动 第一段降3dB", {"gain_db": -3.0}),
        ("第一段降3dB其他别动", {"gain_db": -3.0}),
        ("第一段不要太响降3dB", {"gain_db": -3.0}),
        ("能不能把第一段降3dB", {"gain_db": -3.0}),
        ("要不第一段降3dB吧", {"gain_db": -3.0}),
    ],
)
def test_a_negation_about_something_else_does_not_stop_the_operation(said, params):
    fast = rules.apply(said, work_exists=True, materials=1)["fast_path"]
    assert [{k: v for k, v in op["params"].items() if k != "segment"} for op in fast] == [params]


@pytest.mark.parametrize(
    "said",
    [
        "提取第0秒到第2秒的音频，不要16k，48k单声道",
        "截第3秒的图不要第5秒",
        "第一段和第二段降3dB",
        "第一段降3dB第二段降2dB",
    ],
)
def test_a_ruled_out_value_or_a_second_segment_is_not_run_by_rule(said):
    r = rules.apply(said, work_exists=True, materials=1)
    assert r["explicit_ops"] and not r["explicit_ops"][0]["complete"] and r["fast_path"] is None


@pytest.mark.parametrize(
    ("said", "params"),
    [
        ("第一段音量设为 -6dB", {"gain_to_db": -6.0}),
        ("第一段音量改成-6dB", {"gain_to_db": -6.0}),
        ("第一段恢复到0dB", {"gain_to_db": 0.0}),
        ("lower clip 1 to -6 dB", {"gain_to_db": -6.0}),
        ("第一段降低6dB", {"gain_db": -6.0}),
        ("lower clip 1 by 6 dB", {"gain_db": -6.0}),
        ("第一段降到6dB", {}),  # -6 or +6? not for a rule to say
    ],
)
def test_a_level_to_set_is_not_a_change(said, params):
    (op,) = rules.apply(said, work_exists=True, materials=1)["explicit_ops"]
    assert {k: v for k, v in op["params"].items() if k != "segment"} == params
    assert op["complete"] is bool(params)


@pytest.mark.parametrize(
    "said, index",
    [
        ("最后一段降3dB", -1),
        ("结尾那段降3dB", -1),
        ("最后把音乐降3dB", None),
        ("最后降3dB", None),
        ("第一，降3dB", None),
    ],
)
def test_finally_is_no_place_without_a_noun(said, index):
    spec = task_spec.compile_spec(said, work={"exists": True})
    params = next(i["params"] for i in spec["intents"] if "gain_db" in i["params"])
    assert (params.get("segment") or {}).get("index") == index
