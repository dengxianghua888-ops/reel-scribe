"""R0 normalisation and R1 hard rules on hand-written examples (not the generated eval set)."""

import pytest

from harness.intent import normalize as nz
from harness.intent import rules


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
