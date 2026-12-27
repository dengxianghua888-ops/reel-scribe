"""Part of a request that nobody has done yet is taken back, and the rest of it is done."""

import pytest
from test_going_on import question, talk

THREE = "第一段改成1.5倍速，第二段也加速，第三段降3dB"  # clip 2 runs at 2x: "仍然要改成 1.5 倍速吗？"
FAST = {"b": {"speed": "2"}}
A, B, C = {"a": "3/2"}, {"b": "3/2"}, {"c": -3.0}


def after(*turns, first=THREE, **clips):
    out, state = talk([first, *turns], **(clips or FAST))
    assert out[0] == "PLAN_OTHER_WAY"
    return out[-1], state


@pytest.mark.parametrize(
    "words",
    [
        *["不要", "不用了", "no", "第二段不改了", "第二段就不加速了", "第二段不用了", "先不改第二段", "第二段跳过"],
        *["别加速第二段了", "取消第二段的改动", "那第二段就算了", "第二段别动", "那第二段别改了", "第二段保持不变"],
        *["不对，第二段不改了", "第二段不改了，其他照旧", "第二段先不动，其他照做", "第一段和第三段就行"],
        *["算了，只改第一段和第三段", "第二段不改速度了"],
    ],
)
def test_the_clip_that_was_asked_about_is_left_out_and_the_rest_is_done(words):
    assert after(words)[0] == A | C


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("只改第一段", A),
        ("算了，只改第三段", C),
        ("第二段和第三段不改了", A),
        ("不要，第三段降6dB", A | {"c": -6.0}),
        ("不用，谢谢", A | C),
        ("第二段不改了，第三段降6dB", A | {"c": -6.0}),
        ("第二段不改了，第三段升3dB", A | {"c": 3.0}),
    ],
)
def test_what_else_is_said_holds_as_well(words, done):
    assert after(words)[0] == done


def test_the_question_stays_when_another_clip_is_taken_back():
    assert after("第三段不改了")[0] == "PLAN_OTHER_WAY"
    assert after("第三段不改了", "可以")[0] == A | B
    assert after("第三段不改了", "不要")[0] == A


def test_one_of_several_clips_is_taken_back():
    both, first = {"b": {"speed": "2"}, "c": {"speed": "2"}}, "第一段改成1.5倍速，第二段和第三段也加速"
    out, state = after("第三段不改了", first=first, **both)
    assert out == "PLAN_OTHER_WAY" and "第3段" not in state.turns[-1]["question"]["text"]
    assert after("第三段不改了", "可以", first=first, **both)[0] == A | B


def test_a_clip_left_alone_goes_on_being_so_and_one_not_changed_now_does_not():
    assert after("第二段别动", "整体降3dB")[0] == "PLAN_CONTRADICTS_FREEZE"
    assert after("第二段不改了", "整体降3dB")[0] == dict.fromkeys("abc", -3.0)


@pytest.mark.parametrize("words", ["不要", "第二段不改了", "第二段不用了"])
def test_nothing_is_done_when_all_of_it_is_taken_back(words):
    out, state = talk(["第一段改成1.5倍速", "第二段也加速", words], **FAST)
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "作品保持现在这一版" in question(state)
    assert talk(["第一段改成1.5倍速", "第二段也加速", words, "第三段降3dB"], **FAST)[0][-1] == C


@pytest.mark.parametrize(
    ("words", "says", "done"),
    [
        ("第三段不用了", "把第3段删掉", "PLAN_OTHER_WAY"),
        ("第二段不要了", "把第2段删掉", A | C),
        ("不要第二段了", "把第2段删掉", A | C),
        ("只要第一段", "把其他段删掉", A),
    ],
)
def test_words_that_may_mean_the_clip_itself_are_asked_about(words, says, done):
    out, state = after(words)
    assert out == "PLAN_BLOCKED_BY_QUESTION" and says in question(state)
    reply = question(state).split("请说“")[1].rstrip("”。")
    assert after(words, reply)[0] == done


@pytest.mark.parametrize(
    "words", ["第四段不改了", "第二段原声不改了", "第二段别降太多", "删掉第二段", "最后一段不改了"]
)
def test_words_that_fit_no_change_take_nothing_back(words):
    assert after(words)[0] not in (A, C, A | C, A | B)


def test_a_plan_is_cut_down_the_same_way():
    plan = "第一段降3dB，第二段降6dB，先给方案"
    for words, done in (("第二段不改了", {"a": -3.0}), ("只改第二段", {"b": -6.0}), ("第二段别动", {"a": -3.0})):
        assert talk([plan, words, "可以"])[0] == ["PLAN_NOTHING_TO_RENDER"] * 2 + [done]
    assert after("第二段不改了，先给方案", "可以")[0] == A | C


def test_one_sound_or_one_kind_of_change_is_taken_back():
    said, music = "第二段原声降3dB，第二段音乐降6dB，第二段改成1.5倍速，先给方案", {"music-b": ("b", 0, 1)}
    rest = {"第二段音乐不改了": {"b": -3.0}, "第二段原声不降了": {"music-b": -8.0}}
    for words, levels in rest.items():
        out = talk([said, words, "第二段不变速了", "可以"], music)[0]
        assert out[-1] == levels, words


def test_it_is_told_when_a_question_is_left_open_for_something_else():
    out, state = after("第二段降3dB")
    (note,) = state.turns[-1]["spec"]["assumptions"]
    assert out == {"b": -3.0} and note["value"] == "没有做" and THREE in note["why"]
    assert not after("可以")[1].turns[-1]["spec"]["assumptions"]


REACHES = {"music": ("a", 0, 3)}


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("不，原声降3dB", {"b": -3.0}),
        ("不要，改原声", {"b": -3.0}),
        ("不用，整条音乐降1dB", {"music": -3.0}),
        ("不要，降1dB", "PLAN_MUSIC_REACHES_FURTHER"),
    ],
)
def test_what_is_wanted_instead_is_about_the_same_place(words, done):
    assert talk(["第二段音乐降3dB", words], REACHES)[0] == ["PLAN_MUSIC_REACHES_FURTHER", done]


def test_a_no_and_a_yes_at_once_is_asked_about_again():
    assert after("不，可以")[0] == "PLAN_BLOCKED_BY_QUESTION"
    assert after("不，可以", "可以")[0] == A | B | C


def test_another_change_of_the_same_clip_is_made_as_well():
    _, state = after("不，第一段降1dB")
    rows = [i["params"] for i in state.turns[-1]["spec"]["intents"]]
    assert [(r["segment"]["index"], r.get("speed"), r.get("gain_db")) for r in rows] == [
        (1, 1.5, None),
        (3, None, -3.0),
        (1, None, -1.0),
    ]
