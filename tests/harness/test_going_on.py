"""What goes on from a change or a plan without saying it again: "第三段也一样", "可以", "没问题", "导出吧"."""

import pytest

from harness.intent import agreement, session
from test_short_answers import MUSIC_OVER_ALL, VOICE_IN_C, told

KEPT = session.KEPT_QUESTION
PLANNED = "PLAN_NOTHING_TO_RENDER"


def talk(turns, tracks=None):
    """What each turn does, where every change is carried out before the next turn is said."""
    state, out = session.Session(work_exists=True), []
    for words in turns:
        done, code = told(state, words, tracks or {})
        if done:
            state.delivered()
        out.append(done or code)
    return out, state


def question(state):
    return state.turns[-1]["spec"]["ask"]["question"]


@pytest.mark.parametrize(
    ("words", "clips"),
    [
        *dict.fromkeys(["第三段也一样", "第三段也降", "第三段也这样改", "还有第三段", "第三段同样处理"], "c").items(),
        *dict.fromkeys(["那第三段也要", "最后一段也一样", "第二段和第三段也一样", "clip 3 too"], "c").items(),
        *dict.fromkeys(["第一段和第三段也是", "其他段也一样", "剩下的也这样处理", "所有片段都这样"], "ac").items(),
        *dict.fromkeys(["好的，第三段也一样", "第三段也一样，谢谢", "第三段也要，其他别动"], "c").items(),
        ("除了第一段，其他段也一样", "c"),
        ("do the same to the others", "ac"),
    ],
)
def test_the_change_just_made_is_made_in_another_place(words, clips):
    assert talk(["第二段降3dB", words])[0][1] == dict.fromkeys(clips, -3.0)


@pytest.mark.parametrize(
    ("turns", "last"),
    [
        (["第二段改成1.5倍速", "第三段也加速"], {"c": "3/2"}),
        (["第二段降3dB，第二段改成1.5倍速", "第三段也加速"], {"c": "3/2"}),
        (["第二段降3dB", "再小声一点", "第三段也一样"], {"c": -6.0}),
        (["第二段降3dB", "好的", "第三段也一样"], {"c": -3.0}),
        (["第二段音量设为-6dB", "第三段也一样"], {"c": -6.0}),
        (["除了第二段，其他都降3dB", "第二段也一样"], {"b": -3.0}),
        (["第二段到第三段降3dB", "其他段也一样"], {"a": -3.0}),
    ],
)
def test_the_value_and_the_kind_of_change_are_those_of_the_last_one(turns, last):
    assert talk(turns)[0][-1] == last


def test_a_clip_that_had_the_change_is_not_changed_twice():
    assert talk(["第二段降3dB", "第三段也一样", "其他段也一样"])[0][-1] == {"a": -3.0}
    assert talk(["第一段降3dB", "第二段降3dB", "其他段也一样"])[0][-1] == {"c": -3.0}
    for turns in (["第二段降3dB", "第二段也一样"], ["每段降3dB", "第三段也一样"], ["每段降3dB", "其他段也一样"]):
        out, state = talk(turns)
        assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "已经这样改过了" in question(state)


def test_another_sound_gets_the_same_change_only_when_it_is_another():
    both = {**VOICE_IN_C, **MUSIC_OVER_ALL}
    assert talk(["背景音乐降3dB", "旁白也一样"], both)[0][-1] == {"voice": -5.0}
    assert talk(["背景音乐降3dB", "第三段也一样"], MUSIC_OVER_ALL)[0][-1] == {"c": -3.0}
    out, state = talk(["第二段降3dB", "旁白也一样"])  # it may be heard in the clip that was just turned down
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "旁白降3dB" in question(state)


@pytest.mark.parametrize(
    ("turns", "says"),
    [
        (["第一段降3dB，第二段降6dB", "第三段也一样"], "不止一处"),
        (["第二段降3dB", "第三段也加速"], "没有可以照着用的数值"),
        (["第二段降3dB", "选中的片段也一样"], "哪几段"),
        (["第二段降3dB", "第三段后半段也一样"], "哪几段"),
        (["第二段降3dB", "第三段和旁白也一样"], "不止一处"),
    ],
)
def test_what_cannot_be_repeated_plainly_is_asked(turns, says):
    out, state = talk(turns)
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and says in question(state)


@pytest.mark.parametrize(
    "words",
    ["第三段也太吵了", "第三段也别动", "第三段也加字幕", "第三段也可以动了", "第三段的字幕也一样", "第三段也一样吗"],
)
def test_words_about_something_else_repeat_nothing(words):
    assert not isinstance(talk(["第二段降3dB", words])[0][-1], dict)


GO = [
    "可以",
    "好的",
    "没问题",
    "就这么改",
    "按这个方案做",
    "执行吧",
    "直接做吧",
    "可以，渲染吧",
    "方案可以",
    "go ahead",
]


@pytest.mark.parametrize("words", GO)
def test_agreeing_to_a_plan_carries_it_out(words):
    out, state = talk(["第二段降3dB，先只给方案", words])
    assert out == [PLANNED, {"b": -3.0}]
    assert state.turns[-1]["spec"]["delivery_mode"] == "REVISION"


@pytest.mark.parametrize(
    ("turns", "last"),
    [
        (["第二段降3dB，先只给方案", "再小声一点", "可以"], {"b": -6.0}),
        (["第二段降3dB，先只给方案", "不对，降5dB", "可以"], {"b": -5.0}),
        (["第二段降3dB，先只给方案", "不对，是第三段", "可以"], {"c": -3.0}),
        (["第二段降3dB，先只给方案", "降5dB吧", "可以"], {"b": -5.0}),
        (["第二段降3dB，先只给方案", "第三段也一样", "可以"], {"b": -3.0, "c": -3.0}),
        (["第二段降3dB，先只给方案", "第三段别动", "可以"], {"b": -3.0}),
        (["每段降3dB，但第二段别动，先给方案", "可以"], {"a": -3.0, "c": -3.0}),
        (["先别动手，第二段降3dB怎么样", "可以"], {"b": -3.0}),
    ],
)
def test_a_plan_stays_a_plan_until_it_is_agreed_to(turns, last):
    out = talk(turns)[0]
    assert out[:-1] == [PLANNED] * (len(turns) - 1) and out[-1] == last


def test_a_plan_with_more_than_one_step_keeps_its_scenario():
    _, state = talk(["做一个旅行vlog，先出方案", "没问题"])
    first, last = (turn["spec"] for turn in state.turns)
    assert (first["scenario"], last["scenario"]) == ("raven-vlog-journey", "raven-vlog-journey")
    assert (first["delivery_mode"], last["delivery_mode"]) == ("PLAN", "REVISION")


@pytest.mark.parametrize("words", ["好的", "没问题", "行，就用这一版", "很好，谢谢", "就这样，导出吧", "looks good"])
def test_agreeing_to_what_was_made_changes_nothing(words):
    out, state = talk(["第二段降3dB", words])
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and question(state) == KEPT
    assert told(state, "再小声一点", {}) == ({"b": -3.0}, None)  # and the talk goes on from the last change


@pytest.mark.parametrize(
    ("first", "words", "mode"),
    [
        ("只分析一下这条视频的节奏，不要改", "好的", None),
        ("只分析一下这条视频的节奏，不要改", "可以，就这么改", "REVISION"),
        ("把这条做成竖版，先给方案", "好的", "REVISION"),
        ("把这条做成竖版，给我剪映草稿", "好的", "EDITABLE"),
        ("第二段降3dB，给我剪映草稿", "没问题", "EDITABLE"),
    ],
)
def test_agreeing_changes_how_it_is_delivered_only_after_a_plan(first, words, mode):
    state = session.Session(work_exists=True)
    before = state.compile(first)
    spec = state.compile(words)
    if mode is None:
        assert before["delivery_mode"] == "ANALYZE" and spec["intents"] == [] and question(state) == KEPT
    else:
        assert (spec["delivery_mode"], spec["scenario"]) == (mode, before["scenario"])


@pytest.mark.parametrize("words", ["不好", "不行", "不太满意"])
def test_a_bare_no_to_what_was_made_asks_what_is_wrong(words):
    out, state = talk(["第二段降3dB", words])
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and question(state) == session.CORRECTION_QUESTION


@pytest.mark.parametrize(
    "words",
    ["可以吗", "不可以", "好了吗", "好不好", "可以动了", "这个", "对，第三段", "好的，再加个字幕", "不错，但是太吵"],
)
def test_words_that_ask_or_say_more_do_not_agree(words):
    assert not agreement.agrees(words)


def test_a_question_is_asked_again_when_a_few_words_do_not_answer_it():
    state = session.Session(work_exists=True)
    first = state.compile("第二段降3dB，画面调亮一点")["ask"]
    for words in ("后一个", "嗯？"):
        again = state.compile(words)["ask"]
        assert again["options"] == first["options"]
        assert again["question"] == f"“{words}”我没听明白。{first['question']}"
    assert state.compile("第二个")["scenario"] == "raven-local-revision"
    state = session.Session(work_exists=True)
    state.compile("把那段删了")
    assert state.compile("随便")["ask"]["question"].endswith("你说的是哪一段？可以说“第几段”，或者给出时间点。")
