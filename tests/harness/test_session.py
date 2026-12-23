"""Session intent stack (roadmap batch 1.3): answers, corrections, relative changes, references."""

import pytest

from harness import entry
from harness.evals.materials import archetype
from harness.intent import route, session, task_spec


@pytest.fixture(scope="module")
def retriever():
    return route.default_retriever()


@pytest.fixture
def stack(retriever):
    return session.Session(work_exists=True, retriever=retriever)


def say(stack, utterance, deliver=False, material=None):
    spec = stack.compile(utterance, brief=archetype(material) if material else None)
    if deliver:
        stack.delivered()
    return spec


@pytest.mark.parametrize(
    "text, corrected, rest, mention",
    [
        ("不对,是第3段", True, "第3段", None),
        ("不是第2段,是第4段", True, "第4段", "第2段"),
        ("不对,不是访谈,是单人口播", True, "单人口播", "访谈"),
        ("我要的是加英文字幕", True, "加英文字幕", None),
        ("第2段调大3dB", False, "第2段调大3dB", None),
        ("不要配乐", False, "不要配乐", None),
    ],
)
def test_split_correction(text, corrected, rest, mention):
    assert session.split_correction(text) == (corrected, rest, mention)


def test_choose_option_by_ordinal_and_label():
    options = [{"label": "单人口播精剪", "go_to": "a"}, {"label": "课程或会议精华", "go_to": "b"}]
    assert session.choose_option("第2个", options)["go_to"] == "b"
    assert session.choose_option("就第1个吧", options)["go_to"] == "a"
    assert session.choose_option("课程或会议精华", options)["go_to"] == "b"
    assert session.choose_option("单人口播", options)["go_to"] == "a"
    assert session.choose_option("第3个", options) is None
    assert session.choose_option("再短一点", options) is None


def test_relative_change_is_absolute_against_the_same_base(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    spec = say(stack, "再大声一点", deliver=True)
    assert spec["intents"][0]["params"]["gain_db"] == 6.0 and spec["session"]["base_turn"] is None
    assert spec["routing"]["resolved_by"] == "session" and spec["complexity"] == "fast"
    assert any(a["field"] == "intents.gain_db" and a["value"] == 6.0 for a in spec["assumptions"])
    spec = say(stack, "再大声一点")
    assert spec["intents"][0]["params"]["gain_db"] == 9.0  # 3 + 3 + 3 on the original, never compounding


def test_duration_steps_and_floor(stack):
    say(stack, "这版太拖了，压缩到一分钟", deliver=True)
    assert say(stack, "再短一点", deliver=True)["intents"][0]["params"]["target_duration_s"] == 48.0
    assert say(stack, "还是太长")["intents"][0]["params"]["target_duration_s"] == 38.0
    assert session.Session._step("target_duration_s", 1.0, -1) == 1.0
    assert session.Session._step("speed", 0.25, -1) == 0.25


def test_stated_value_beats_relative_words(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    spec = say(stack, "第二段再大声一点，调大6dB")
    assert spec["intents"][0]["params"]["gain_db"] == 6.0 and spec["session"]["relative"] == []
    assert spec["routing"]["decision"] == "fast_path"


def test_segment_correction_keeps_the_operation_and_base(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    spec = say(stack, "不对，是第三段")
    row = spec["intents"][0]
    assert row["params"]["segment"]["index"] == 3 and row["params"]["gain_db"] == 3.0
    assert spec["session"]["correction"]["kind"] == "segment" and spec["session"]["base_turn"] is None
    assert stack.turns[0]["rejected"] and stack.corrections[0]["replaced_by"]["intents"] == ["timeline-patch"]


def test_scenario_correction_never_returns_the_rejected_scenario(stack):
    say(stack, "帮我把这段访谈剪一下", deliver=True, material="multicam")
    spec = say(stack, "不是访谈，是单人口播")
    assert spec["scenario"] == "raven-speech-edit"
    assert all(c["id"] != "raven-interview-multicam" for c in spec["routing"]["candidates"])
    assert spec["session"]["correction"]["rejected"]["scenario"] == "raven-interview-multicam"


def test_mode_correction_keeps_scenario(retriever):
    stack = session.Session(retriever=retriever)
    say(stack, "分析一下这段口播哪里可以删", material="talking")
    spec = say(stack, "不对，我要的是直接剪好", material="talking")
    assert spec["delivery_mode"] == "PRODUCE" and spec["scenario"] == "raven-speech-edit"
    assert spec["session"]["correction"] == {"kind": "mode", "rejected": {"delivery_mode": "ANALYZE"}}


def test_bare_correction_asks_then_takes_the_answer(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    spec = say(stack, "不对")
    assert spec["ask"]["reason"] == "correction" and spec["ask"]["blocking"]
    spec = say(stack, "是第三段")
    assert spec["ask"] is None and spec["intents"][0]["params"]["segment"]["index"] == 3


def test_answer_picks_the_option_and_clears_the_question(stack):
    first = say(stack, "照着这条视频的色调和字幕样式来")
    options = first["ask"]["options"]
    spec = say(stack, "第二个")
    assert spec["scenario"] == options[1]["go_to"] and spec["routing"]["resolved_by"] == "user"
    assert spec["ask"] is None and spec["session"]["answered"] == options[1]["label"]


@pytest.mark.parametrize("answer, mode", [("第一个", "ANALYZE"), ("第二个", "PRODUCE"), ("直接出成片", "PRODUCE")])
def test_answering_the_delivery_question_settles_it_and_moves_on(retriever, answer, mode):
    stack = session.Session(retriever=retriever)
    words = "只要分析这段口播，直接出成片"
    asked = say(stack, words, material="talking")
    assert asked["ask"]["reason"] == "delivery-conflict"
    spec = say(stack, answer)  # the materials are not supplied again
    assert (spec["delivery_mode"], spec["query"]) == (mode, words)
    assert "delivery-conflict" not in spec["missing"] and "materials" not in spec["missing"]
    assert spec["provenance"]["delivery_mode"] == "session"
    assert spec["ask"] is None and spec["scenario"] and entry.next_step(spec) == "read"


@pytest.mark.parametrize("answer", ["第一个", "第二个", "最新一版", "指定版本"])
def test_answering_which_version_asks_for_that_version(retriever, answer):
    stack = session.Session(retriever=retriever)
    asked = say(stack, "再短一点", material="generic-video")
    assert asked["ask"]["reason"] == "previous-version" and len(asked["ask"]["options"]) == 2
    spec = say(stack, answer)
    assert spec["ask"]["reason"] == "previous-version" and spec["ask"]["blocking"]
    assert "作品" in spec["ask"]["question"] and not spec["ask"]["options"]
    assert spec["query"] == "再短一点" and spec["session"]["answered"] in ("最新一版", "指定版本")


def test_what_the_conflict_hid_is_still_asked_for(retriever):
    stack = session.Session(retriever=retriever)
    assert say(stack, "只要分析这段口播，直接出成片")["ask"]["reason"] == "delivery-conflict"
    assert say(stack, "第二个")["ask"]["reason"] == "materials"
    stack = session.Session(retriever=retriever)
    words = "只要分析这段口播，直接出成片"
    assert say(stack, words, material="generic-video")["ask"]["reason"] == "delivery-conflict"
    spec = say(stack, "第二个")
    assert spec["ask"]["reason"] == "disambiguation" and entry.next_step(spec) == "ask"
    done = say(stack, "第一个")
    assert done["ask"] is None and done["scenario"] and done["query"] == words
    assert entry.next_step(done) == "read" and done["production_route"] == "EDIT"


def test_follow_up_without_scenario_inherits(retriever):
    stack = session.Session(retriever=retriever)
    say(stack, "旅行素材剪个vlog", deliver=True, material="generic-video")
    spec = say(stack, "再来一版")
    assert spec["scenario"] == "raven-vlog-journey" and "scenario" in spec["session"]["inherited"]
    assert spec["delivery_mode"] == "REVISION"


def test_constraints_stay_in_force(stack):
    say(stack, "背景音乐别动，压缩到一分钟")
    spec = say(stack, "再加个英文字幕")
    assert "music" in spec["frozen"] and spec["provenance"]["frozen"] == "session"


def test_version_references(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    say(stack, "第三段倍速改成1.5倍", deliver=True)
    assert say(stack, "刚才那版第一段降3分贝")["session"]["base_turn"] == 1
    spec = say(stack, "在第1版基础上把第一段降3分贝")
    assert spec["session"]["base_turn"] == 0 and spec["intents"][0]["params"]["segment"] == {
        "index": 1,
        "noun": "段",
        "track": None,
    }


def test_relative_without_history_still_asks(stack):
    spec = say(stack, "再短一点")
    assert spec["ask"]["reason"] == "scenario" and spec["session"]["relative"] == []


def test_every_session_spec_validates(stack):
    for utterance in ("第二段音量调大3dB", "再大声一点", "不对", "是第三段", "再来一版"):
        task_spec.validate(say(stack, utterance, deliver=True))
