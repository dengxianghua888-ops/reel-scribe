"""A change that is said while a plan waits for a yes joins the plan, and nothing is done before the yes."""

import pytest
from test_going_on import MUSIC_OVER_ALL, NARRATIONS, question, talk
from test_short_answers import told
from test_vertical_slice import sounding

from harness.intent import session
from harness.plan import compile as plan_compile

TWO = "第二段降3dB，第三段降2dB，先给方案"
FAST = "第三段加速到1.5倍，第一段降1dB，先给方案"
WAITS = "PLAN_NOTHING_TO_RENDER"


def after(plan, *turns, yes="可以", **clips):
    """What a yes does after a plan that grew by ``turns``; every turn before the yes only plans."""
    out, state = talk([plan, *turns, yes], **clips)
    assert out[:-1] == [WAITS] * (1 + len(turns)), out
    return out[-1], state


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("第一段降1dB", {"a": -1.0, "b": -3.0, "c": -2.0}),  # another place joins
        ("第三段降5dB", {"b": -3.0, "c": -5.0}),  # another value takes the place of the first
        ("第三段再降3dB", {"b": -3.0, "c": -5.0}),  # goes on from the value of the plan
        ("第三段多降3dB", {"b": -3.0, "c": -5.0}),
        ("第三段又降3dB", {"b": -3.0, "c": -5.0}),
        ("第三段少降1dB", {"b": -3.0, "c": -1.0}),
        ("第三段再升1dB", {"b": -3.0, "c": -1.0}),
        ("第三段再升2dB", {"b": -3.0}),  # nothing is left of that one
        ("第一段再降3dB", {"a": -3.0, "b": -3.0, "c": -2.0}),
        ("再降3dB", {"b": -6.0, "c": -5.0}),  # both of the plan
        ("前两段再降1dB", {"a": -1.0, "b": -4.0, "c": -2.0}),
        ("第二段降1dB，第一段升2dB", {"a": 2.0, "b": -1.0, "c": -2.0}),
        ("第一段降1dB，第三段不改了", {"a": -1.0, "b": -3.0}),
    ],
)
def test_another_change_joins_the_plan(words, done):
    assert after(TWO, words)[0] == done


@pytest.mark.parametrize("words", ["第二段不改了", "第二段改回去", "取消第二段的改动"])
def test_one_change_goes_and_another_goes_further_in_one_sentence(words):
    for turn in (f"{words}，第三段再降3dB", f"第三段再降3dB，{words}"):
        assert after(TWO, turn)[0] == {"c": -5.0}
    assert after(TWO, f"{words}，第三段少降1dB")[0] == {"c": -1.0}
    assert after(TWO, f"{words}，第一段降1dB")[0] == {"a": -1.0, "c": -2.0}


@pytest.mark.parametrize("words", ["第三段别动，第一段降1dB", "第一段降1dB，第三段别动"])
def test_a_clip_of_the_plan_that_is_to_stay_goes_on_staying(words):
    out = talk([TWO, words, "可以", "整体降1dB"])[0]
    assert out[2:] == [{"a": -1.0, "b": -3.0}, "PLAN_CONTRADICTS_FREEZE"]
    assert after(TWO, "第二段不改了，第一段别动，第三段再降3dB")[0] == {"c": -5.0}


@pytest.mark.parametrize("first", ["第二段只把画面改成1.5倍速", "第二段声音改成1.5倍速", "第二段改成1.5倍速"])
def test_a_clip_has_one_speed_whatever_it_was_said_of(first):
    out = talk([f"{first}，先给方案", "第二段改成1.2倍速", "可以"])[0]
    assert out == ["PLAN_NOTHING_TO_RENDER", "PLAN_NOTHING_TO_RENDER", {"b": "6/5"}]


def test_a_clip_can_get_a_speed_beside_its_level():
    state = after(TWO, "第三段加速到1.5倍")[1]
    given = [{k: v for k, v in i["params"].items() if k != "segment"} for i in state.turns[-1]["spec"]["intents"]]
    assert sorted(map(str, given)) == ["{'gain_db': -2.0}", "{'gain_db': -3.0}", "{'speed': 1.5}"]


def test_the_plan_grows_over_several_turns():
    assert after(TWO, "第一段降1dB", "第一段再降1dB", "第三段不改了")[0] == {"a": -2.0, "b": -3.0}
    assert after("前两段降3dB，先给方案", "第二段再降1dB", "第三段降1dB")[0] == {"a": -3.0, "b": -4.0, "c": -1.0}


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("第三段再降3dB，直接改", {"b": -3.0, "c": -5.0}),
        ("第一段降1dB，直接改吧", {"a": -1.0, "b": -3.0, "c": -2.0}),
        ("第一段降1dB，直接出片", {"a": -1.0, "b": -3.0, "c": -2.0}),
        ("直接改", {"b": -3.0, "c": -2.0}),
    ],
)
def test_words_that_say_to_go_ahead_do_the_plan_with_the_change_in_it(words, done):
    assert talk([TWO, words])[0] == [WAITS, done]


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("第三段再小声一点", {"b": -3.0, "c": -5.0}),
        ("第三段声音小一点", {"b": -3.0, "c": -5.0}),
        ("第三段再小一点", {"b": -3.0, "c": -5.0}),  # beside changes of level alone it is the sound
        ("第三段原声再大声一点", {"b": -3.0, "c": 1.0}),
        ("第一段小声一点", {"a": -3.0, "b": -3.0, "c": -2.0}),
        ("第一段和第三段再小声一点", {"a": -3.0, "b": -3.0, "c": -5.0}),
        ("第一段大声一点，第三段再降1dB", {"a": 3.0, "b": -3.0, "c": -3.0}),
        ("第二段再大声一点", {"c": -2.0}),  # nothing is left of that one
        ("再小声一点", {"b": -6.0, "c": -5.0}),  # both of the plan
        ("声音再大一点", {"c": 1.0}),
    ],
)
def test_a_step_without_a_number_joins_the_plan(words, done):
    last, state = after(TWO, words)
    assert last == done
    (note,) = [row for row in state.turns[1]["spec"]["assumptions"] if row["field"] == "gain_db"]
    assert note["value"] == 3 and "没说多少，先按 3 dB 算" in note["why"]
    assert talk([TWO, f"{words}，直接改"])[0] == [WAITS, done]


def test_a_step_for_a_sound_that_is_no_clip_joins_the_plan_as_well():
    for words in ("音乐小声一点", "音乐再小声一点", "音轨 music 再小声一点"):
        out, _ = talk([TWO, words, "可以"], MUSIC_OVER_ALL)
        assert out == [WAITS, WAITS, {"b": -3.0, "c": -2.0, "music": -5.0}], words
    out = talk([TWO, "小声一点", "可以"], MUSIC_OVER_ALL)[0]  # all of it, on top of what the plan has
    assert out == [WAITS, WAITS, {"a": -3.0, "b": -6.0, "c": -5.0, "music": -5.0}]


def test_a_plan_grows_on_after_a_step_or_a_correction():
    first = "第二段和第三段降3dB，先给方案"
    for turn in ("再小声一点", "不对，降6dB", "改成降6dB"):
        assert after(first, turn, "第二段降5dB")[0] == {"b": -5.0, "c": -6.0}, turn
        assert after(first, turn, "第二段不改了")[0] == {"c": -6.0}, turn
        assert after(first, turn, "再降1dB")[0] == {"b": -7.0, "c": -7.0}, turn


@pytest.mark.parametrize(
    ("words", "one", "two"),
    [
        ("不对，第一段降5dB", {"a": -5.0}, {"a": -5.0, "b": -3.0}),
        ("不对，第一段的声音降5dB", {"a": -5.0}, {"a": -5.0, "b": -3.0}),
        ("不对，第一段原声降5dB", {"a": -5.0}, {"a": -5.0, "b": -3.0}),
        ("不对，第一段改成1.2倍速", {"a": "6/5"}, {"a": "6/5", "b": -3.0}),
        ("不对，第一段和第二段降5dB", {"a": -5.0, "b": -5.0}, {"a": -5.0, "b": -5.0}),
        ("不对，第二段降5dB，第三段降1dB", {"b": -5.0, "c": -1.0}, {"a": -2.0, "b": -5.0, "c": -1.0}),
        ("不对，第三段降5dB", {"c": -5.0}, {"c": -5.0}),  # none of the plan: instead of all of it
        ("不对，整体降1dB", {"a": -1.0, "b": -1.0, "c": -1.0}, {"a": -1.0, "b": -1.0, "c": -1.0}),
        ("不对，每段都降1dB", {"a": -1.0, "b": -1.0, "c": -1.0}, {"a": -1.0, "b": -1.0, "c": -1.0}),
    ],
)
def test_a_plan_that_is_put_right_is_still_a_plan(words, one, two):
    for plan, done in (("第一段降2dB，先给方案", one), ("第一段降2dB，第二段降3dB，先给方案", two)):
        assert after(plan, words)[0] == done
        for now in ("直接改", "直接出片"):
            assert talk([plan, f"{words}，{now}"])[0] == [WAITS, done]


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("第一段降2dB，第三段降3dB", {"a": -2.0, "c": -3.0}),  # all of it, as it was asked for
        ("第二段降5dB", {"a": -2.0, "b": -5.0}),
        ("第二段不改了，第三段降3dB", {"a": -2.0, "c": -3.0}),
    ],
)
def test_what_is_said_again_after_which_one_was_wrong_is_what_there_is_to_be(words, done):
    turns = ["第一段降2dB，第二段降3dB，先给方案", "不对，是第三段"]
    assert talk([*turns, words, "可以"])[0] == [WAITS, "PLAN_BLOCKED_BY_QUESTION", WAITS, done]
    assert talk([*turns, f"{words}，直接改"])[0][-1] == done


@pytest.mark.parametrize("words", ["再降一点", "多降一点", "还是太大声", "再快一点"])
def test_what_only_the_agent_can_read_is_still_about_the_plan(words):
    spec = talk([TWO, words])[1].turns[-1]["spec"]
    assert (spec["delivery_mode"], spec["scenario"]) == ("PLAN", "raven-local-revision")


@pytest.mark.parametrize("asked", [["第三段要不要降1dB"], ["截第5秒的图"]])
def test_a_change_that_does_not_join_the_plan_waits_as_well(asked):
    out, state = talk([TWO, *asked, "第一段降1dB", "可以"])
    assert out[1:-2] == ["PLAN_BLOCKED_BY_QUESTION"] * len(asked)
    assert out[-2:] == [WAITS, {"a": -1.0}]
    (note,) = [row for row in state.turns[-2]["spec"]["assumptions"] if row["field"] == "earlier_request"]
    assert TWO in note["why"] and "只给了方案" in note["why"]


def test_a_change_that_cannot_join_the_plan_leaves_it_as_it_is():
    turns = [TWO, "第一段降1dB，再小声一点"]
    assert talk([*turns, "可以"])[0][1:] == [ASKS, ASKS]
    assert talk([*turns, "按方案做"])[0][-1] == talk([TWO, "按方案做"])[0][-1]


@pytest.mark.parametrize("words", ["截第5秒的图", "查一下时长", "提取第二段的音频"])
def test_a_look_at_the_work_does_not_let_go_of_the_plan(words):
    state = session.Session(work_exists=True)
    assert told(state, TWO, {}) == (None, WAITS)
    told(state, words, {})
    state.delivered()
    assert told(state, "第一段降1dB", {}) == (None, WAITS)
    assert "earlier_request" in [row["field"] for row in state.turns[-1]["spec"]["assumptions"]]


@pytest.mark.parametrize("words", ["算了", "第二段不改了，第三段不改了"])
def test_there_is_nothing_to_wait_for_once_the_plan_is_let_go_of(words):
    assert talk([TWO, words, "第一段降1dB"])[0] == [WAITS, "PLAN_BLOCKED_BY_QUESTION", {"a": -1.0}]


def test_nothing_is_done_when_the_changes_cancel_out():
    out, state = talk(["第三段降2dB，先给方案", "第三段再升2dB", "可以"])
    assert not any(isinstance(row, dict) for row in out)
    assert "作品保持现在这一版" in state.turns[1]["spec"]["ask"]["question"]


def test_a_clip_that_is_not_to_change_stays_as_it_is_beside_another_change():
    assert after(TWO, "第三段再降1dB，第一段别动")[0] == {"b": -3.0, "c": -3.0}
    assert after(TWO, "第一段降1dB，第三段别动")[0] == {"a": -1.0, "b": -3.0}


@pytest.mark.parametrize(("words", "third"), [("第三段再降3dB", -6.0), ("第三段降3dB", -3.0), ("第三段降5dB", -5.0)])
def test_the_later_change_counts_when_only_the_work_tells_whether_it_is_the_same_clip(words, third):
    assert talk(["最后一段降3dB，先给方案", words, "可以"])[0] == [WAITS, WAITS, {"c": third}]
    others = talk(["除了最后一段都降3dB，先给方案", words.replace("三", "二"), "可以"])[0][-1]
    assert others == {"a": -3.0, "b": third}


@pytest.mark.parametrize("last", ["第三段", "最后一段"])
@pytest.mark.parametrize(
    ("words", "third"), [("再降3dB", -6.0), ("降3dB", -3.0), ("降5dB", -5.0), ("再升1dB", -2.0), ("再升3dB", None)]
)
def test_a_clip_gets_a_value_of_its_own_in_a_plan_for_all_or_all_but_some(last, words, third):
    own = {"c": third} if third else {}
    for plan in ("所有片段降3dB，先给方案", "每段降3dB，先给方案", "第一段到最后一段降3dB，先给方案"):
        assert after(plan, last + words)[0] == {"a": -3.0, "b": -3.0, **own}
    for plan in ("除了第一段都降3dB，先给方案", "第二段到最后一段降3dB，先给方案"):
        assert after(plan, last + words)[0] == {"b": -3.0, **own}


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["第二段和第三段降3dB，先给方案", "最后一段再升2dB", "除了第一段都再降2dB"], {"b": -5.0, "c": -3.0}),
        (["第二段和第三段降3dB，先给方案", "最后一段降5dB", "第三段再升3dB"], {"b": -3.0, "c": -2.0}),
        (["每段降3dB，先给方案", "最后一段降5dB", "第三段再升3dB"], {"a": -3.0, "b": -3.0, "c": -2.0}),
        (["最后一段降3dB", "每段都这样，先给方案", "除了第三段都再降1dB"], {"a": -4.0, "b": -4.0}),
        (
            ["第二段到最后一段降3dB，先给方案", "最后一段降1dB", "第二段再降1dB", "除了第二段都降1dB"],
            {"a": -1.0, "b": -4.0, "c": -1.0},
        ),
    ],
)
def test_changes_that_may_be_of_the_last_clip_are_counted_in_their_order(turns, done):
    assert talk([*turns, "可以"])[0][-1] == done


def test_the_clips_of_a_plan_for_all_can_each_go_their_own_way():
    each = "每段降3dB，先给方案"
    assert after(each, "第二段再降1dB", "第三段降5dB", "第二段再降1dB")[0] == {"a": -3.0, "b": -5.0, "c": -5.0}
    assert after(each, "第二段再降1dB", "每段再降1dB")[0] == {"a": -4.0, "b": -5.0, "c": -4.0}
    assert after(each, "第二段降1dB", "每段降2dB")[0] == {"a": -2.0, "b": -2.0, "c": -2.0}
    assert after(each, "第二段不改了")[0] == {"a": -3.0, "c": -3.0}
    assert after(each, "第二段不改了", "第三段再降1dB")[0] == {"a": -3.0, "c": -4.0}
    assert after("第二段降3dB，先给方案", "每段再降1dB")[0] == {"a": -1.0, "b": -4.0, "c": -1.0}
    assert after("每段降3dB，第三段1.5倍速，先给方案", "不对，第二段降5dB")[0] == {"a": -3.0, "b": -5.0, "c": "3/2"}
    again = ["第二段降3dB", "每段都这样，先给方案", "第三段再降1dB", "第二段再降1dB", "可以"]
    assert talk(again)[0][-1] == {"a": -3.0, "b": -1.0, "c": -4.0}  # the 2nd one had its 3 dB before


@pytest.mark.parametrize(
    "words", ["除了第一段都再降1dB", "除了第一段，都再降1dB", "都再降1dB，除了第一段", "每段再降1dB，除了第一段"]
)
def test_a_clip_can_be_left_out_of_a_further_change_of_the_plan(words):
    assert after("每段降3dB，先给方案", words)[0] == {"a": -3.0, "b": -4.0, "c": -4.0}
    assert after("第二段降3dB，第三段降1dB，先给方案", words)[0] == {"b": -4.0, "c": -2.0}  # no other clip is left


def test_a_clip_that_is_left_out_is_not_changed_where_the_words_are_not_plain():
    out, _ = talk(["每段降3dB，先给方案", "除了第一段再降1dB", "可以", "后两段再降1dB", "可以"])
    assert out[1:3] == ["PLAN_BLOCKED_BY_QUESTION"] * 2 and out[-1] == {"a": -3.0, "b": -4.0, "c": -4.0}


def test_a_clip_gets_a_speed_of_its_own_in_a_plan_for_all():
    each = "每段1.2倍速，先给方案"
    assert after(each, "第二段1.5倍速")[0] == {"a": "6/5", "b": "3/2", "c": "6/5"}
    for clip, name in (("b", "第二段"), ("c", "最后一段")):
        out, state = talk([each, f"{name}再加速1.2倍", "1.44倍速", "可以"])
        assert out[1] == "PLAN_BLOCKED_BY_QUESTION" and out[-1] == {**dict.fromkeys("abc", "6/5"), clip: "36/25"}
    for plan, words in (
        (each, "除了第二段都再加速1.2倍"),
        ("除了第二段都1.2倍速，先给方案", "除了第一段都再加速1.2倍"),
    ):
        assert not isinstance(talk([plan, words, "可以"])[0][-1], dict)  # nothing is done with a part of the plan


def test_which_speed_is_meant_is_asked_when_the_plan_has_one():
    out, state = talk([FAST, "第三段再加速1.2倍", "可以"])
    assert out[1:] == ["PLAN_BLOCKED_BY_QUESTION"] * 2
    assert "1.2 倍速" in question(state) and "1.8 倍速" in question(state)
    for answer, speed in (("1.8倍速", "9/5"), ("一共1.2倍速", "6/5"), ("第三段1.8倍速", "9/5")):
        out = talk([FAST, "第三段再加速1.2倍", answer, "可以"])[0]
        assert out[1:] == ["PLAN_BLOCKED_BY_QUESTION", WAITS, {"a": -1.0, "c": speed}], answer
    out, state = talk([FAST, "第三段再加速1.2倍", "第一段再降1dB"])
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "还没有算进去" in question(state)
    assert after(FAST, "第三段再加速到2倍")[0] == {"a": -1.0, "c": "2"}
    assert after(FAST, "第二段再加速1.2倍")[0] == {"a": -1.0, "b": "6/5", "c": "3/2"}


def test_a_wish_that_no_program_can_do_is_not_lost_from_the_plan():
    out, state = talk([TWO, "再快一点", "可以"])
    assert out[-1] is None  # goes to the agent, with all of the plan
    assert any(intent["params"].get("relative") == "faster" for intent in state.turns[-1]["spec"]["intents"])
    assert len(state.turns[-1]["spec"]["intents"]) == 3


@pytest.mark.parametrize("words", ["加上字幕", "第二段再快一点"])
def test_it_is_told_when_something_else_is_asked_for_and_the_plan_was_not_done(words):
    spec = talk(["第三段降2dB，先给方案", words])[1].turns[-1]["spec"]
    (note,) = [row for row in spec["assumptions"] if row["field"] == "earlier_request"]
    assert "只给了方案" in note["why"] and "第三段降2dB" in note["why"]


def test_after_the_change_is_done_there_is_no_plan_to_join():
    assert talk(["第三段降2dB", "第一段降1dB"])[0] == [{"c": -2.0}, {"a": -1.0}]
    out, state = talk([TWO, "可以", "第一段降1dB"])
    assert out == [WAITS, {"b": -3.0, "c": -2.0}, {"a": -1.0}]
    assert not any(row["field"] == "earlier_request" for row in state.turns[-1]["spec"]["assumptions"])


FIRST_TWO = "第一段降3dB，第二段降3dB，先给方案"


def test_a_clip_out_of_the_plan_is_not_changed_under_another_name():
    """The Work has three clips, so the last but one is the second."""
    taken = [FIRST_TWO, "第二段不改了，倒数第二段降1dB"]
    assert talk([*taken, "可以"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    assert talk([*taken, "第一段再降1dB", "可以"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    last = [FIRST_TWO, "第二段不改了，最后一段降1dB"]
    assert talk([*last, "第一段再降1dB", "可以"])[0][-1] == {"a": -4.0, "c": -1.0}
    assert talk([*last, "第二段降2dB", "可以"])[0][-1] == {"a": -3.0, "b": -2.0, "c": -1.0}  # after all


def test_a_clip_that_had_the_change_does_not_get_it_twice_in_a_plan_that_grows():
    alike = ["第二段降3dB", "第一段和第二段和第三段旁白也一样，先给方案"]
    for words, done in ((["第三段不改了"], {"a": -3.0}), (["第三段再降1dB", "第三段不改了"], {"a": -3.0})):
        assert talk([*alike, *words, "可以", "可以"])[0][-1] == done


BOTH_FAST = "第二段和第三段加速到1.5倍，先给方案"


@pytest.mark.parametrize(
    ("answer", "last"),
    [("1.8倍速", "9/5"), ("一共1.2倍速", "6/5"), ("第三段1.8倍速", "9/5")],
)
def test_the_answer_which_speed_is_for_the_clips_that_were_named(answer, last):
    out, state = talk([BOTH_FAST, "第三段再加速1.2倍"])
    asks = state.turns[-1]["spec"]["ask"]["question"]
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "第3段1.8倍速" in asks and "第2段" not in asks
    assert talk([BOTH_FAST, "第三段再加速1.2倍", answer, "可以"])[0][-1] == {"b": "3/2", "c": last}


def test_clips_that_are_at_two_speeds_are_answered_one_by_one():
    turns = ["第二段加速到1.5倍，先给方案", "第二段和第三段再加速1.2倍"]
    out, state = talk(turns)
    asks = state.turns[-1]["spec"]["ask"]["question"]
    assert "“第2段、第3段1.2倍速”" in asks and "“第2段1.8倍速，第3段1.2倍速”" in asks
    assert talk([*turns, "1.2倍速", "可以"])[0][-1] == {"b": "6/5", "c": "6/5"}
    assert talk([*turns, "第2段1.8倍速，第3段1.2倍速", "可以"])[0][-1] == {"b": "9/5", "c": "6/5"}
    assert talk([*turns, "1.8倍速"])[0][-1] == "PLAN_BLOCKED_BY_QUESTION"  # of which of them?


def test_a_clip_that_is_taken_out_stays_so_when_another_is_named_again():
    turns = ["第一段和第二段和第三段降3dB，先给方案", "第二段和第三段不改了，最后一段降1dB"]
    assert talk([*turns, "可以"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    assert talk([*turns, "第二段降2dB", "可以"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    named_again = talk([*turns, "第二段降2dB", "第三段降1dB", "可以"])[0][-1]
    assert named_again == {"a": -3.0, "b": -2.0, "c": -1.0}
    named = ["第一段和第二段和第三段降3dB，先给方案", "第二段和第三段不改了", "第二段降2dB", "可以"]
    assert talk(named)[0][-1] == {"a": -3.0, "b": -2.0}


def test_a_clip_that_the_plan_names_twice_is_told_once():
    turns = ["第二段和第三段加速到1.5倍，第三段加速到1.5倍，先给方案", "第二段和第三段再加速1.2倍"]
    out, state = talk(turns)
    asks = state.turns[-1]["spec"]["ask"]["question"]
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "方案里第2段、第3段已经是 1.5 倍速" in asks
    assert talk([*turns, "1.8倍速", "可以"])[0][-1] == {"b": "9/5", "c": "9/5"}


ON_TOP = ["第二段改成1.5倍速，先给方案", "第二段再加速1.2倍，第三段降3dB"]


def test_what_was_said_beside_the_doubtful_speed_is_told_to_be_left_out():
    told = "别的改动还没有做"
    for words in ("第二段再加速1.2倍，第三段降3dB", "第三段小一点，第二段再加速1.2倍"):
        assert told in talk([ON_TOP[0], words])[1].turns[-1]["spec"]["ask"]["question"]
    for words in ("第二段再加速1.2倍", "第二段再加速1.2倍，导出", "第二段再加速1.2倍，第三段别动，谢谢"):
        assert told not in talk([ON_TOP[0], words])[1].turns[-1]["spec"]["ask"]["question"]


@pytest.mark.parametrize("words", ["1.8倍速，第三段降3dB", "第三段降3dB，1.8倍速", "第二段1.8倍速，第三段降3dB"])
def test_it_may_be_said_once_more_with_the_answer(words):
    assert talk([*ON_TOP, words, "可以"])[0][-1] == {"b": "9/5", "c": -3.0}


@pytest.mark.parametrize("words", ["第三段不降了", "第一段降1dB", "可以"])
def test_the_question_stays_when_something_else_is_said(words):
    out, state = talk([*ON_TOP, words])
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "一共 1.2 倍速" in state.turns[-1]["spec"]["ask"]["question"]
    assert talk([*ON_TOP, words, "1.8倍速", "可以"])[0][-1] == {"b": "9/5"}


def test_the_question_goes_with_the_plan():
    out, state = talk([*ON_TOP, "算了", "可以"])
    assert out[2:] == ["PLAN_BLOCKED_BY_QUESTION"] * 2
    assert "一共" not in state.turns[-2]["spec"]["ask"]["question"] and not state.turns[-1]["spec"]["intents"]


@pytest.mark.parametrize("words", ["第二段降3dB", "第二段音乐降3dB", "第二段音量升1dB"])
def test_another_change_of_the_same_clip_tells_no_speed(words):
    out, state = talk([ON_TOP[0], "第二段再加速1.2倍", words])
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "一共 1.2 倍速" in state.turns[-1]["spec"]["ask"]["question"]
    assert talk([ON_TOP[0], "第二段再加速1.2倍", words, "1.8倍速", "可以"])[0][-1] == {"b": "9/5"}


@pytest.mark.parametrize("words", ["第二段加速到2倍", "第二段一共2倍速", "第二段降3dB，2倍速"])
def test_a_speed_that_is_told_for_the_clip_clears_it_up(words):
    out, state = talk([ON_TOP[0], "第二段再加速1.2倍", words, "可以"])
    assert out[-1] == {"b": "2"}
    assert state.turns[-1]["spec"]["intents"][0]["params"]["speed"] == 2.0


def test_an_answer_for_one_of_two_clips_leaves_the_question_open():
    turns = ["第二段和第三段加速到1.5倍，先给方案", "第二段和第三段再加速1.2倍", "第二段1.8倍速"]
    out, state = talk(turns)
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "第2段、第3段" in state.turns[-1]["spec"]["ask"]["question"]
    assert talk([*turns, "第二段1.8倍速，第三段1.2倍速", "可以"])[0][-1] == {"b": "9/5", "c": "6/5"}


def test_a_speed_tells_not_what_becomes_of_the_level():
    out, state = talk([TWO, "第二段不要了", "第二段1.5倍速"])
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "把第2段删掉" in state.turns[-1]["spec"]["ask"]["question"]
    assert talk([TWO, "第二段不要了", "第二段降1dB", "可以"])[0][-1] == {"b": -1.0, "c": -2.0}


@pytest.mark.parametrize("first", ["第二段", "第二段音量", "第二段声音", "第二段原声"])
@pytest.mark.parametrize("then", ["第二段", "第二段音量", "第二段的声音", "第二段原声"])
def test_the_sound_of_a_clip_is_one_whatever_it_is_called(first, then):
    assert talk([f"{first}设为-6dB，先给方案", f"{then}再降3dB", "可以"])[0][-1] == {"b": -9.0}
    assert talk([f"{first}降2dB，先给方案", f"{then}降5dB", "可以"])[0][-1] == {"b": -5.0}


@pytest.mark.parametrize("beside", [[], ["第二段再加速1.2倍"]])
def test_it_is_told_that_the_plan_was_not_done_when_another_request_is_asked_about(beside):
    _, state = talk(["第二段改成1.5倍速，先给方案", *beside, "第二段加个字幕", "第一个"])
    for turn in state.turns[-2:]:
        assert sum("没有照着改" in row["why"] for row in turn["spec"]["assumptions"]) == 1


ALSO_THE_SECOND = ["第一段和第二段降3dB，先给方案", "第二段不改了，倒数第二段降1dB"]


@pytest.mark.parametrize("words", ["第二段加速到1.5倍", "第二段音乐降1dB"])
def test_a_clip_is_free_only_for_the_change_that_is_asked_for_after_all(words):
    out, state = talk([*ALSO_THE_SECOND, words, "可以"], {"music_b": ("b", 0, 1)})
    assert out[-1] == "PLAN_CONTRADICTS_FREEZE"
    row = state.turns[-1]["spec"]["session"]["fixed_places"][0]
    assert (row["said"], row["but_for"]) == ("第2段别动", ["speed" if "加速" in words else "music"])


def patched(turns):
    """Everything the last turn sets in the clips: ``{clip: {"gain_db", "speed"}}``."""
    _, state = talk(turns)
    plan = plan_compile.compile_plan(state.turns[-1]["spec"], trace_id="t", work=sounding())
    rows = next(n["params"]["changes"] for n in plan["nodes"] if n["id"] == "patch")
    return {row["clip_id"]: row["set"] for row in rows}


@pytest.mark.parametrize("words", ["可以", "第二段可以动了"])
def test_both_changes_are_made_once_the_clip_may_change(words):
    turns = [*ALSO_THE_SECOND, "第二段加速到1.5倍", words, "可以"]
    assert patched(turns) == {"a": {"gain_db": -3.0}, "b": {"gain_db": -1.0, "speed": "3/2"}}


def test_a_change_that_reaches_another_clip_is_not_held():
    turns = [ALSO_THE_SECOND[0], "第二段不改了，倒数第三段1.5倍速", "第二段加速到1.5倍", "可以"]
    assert patched(turns) == {"a": {"gain_db": -3.0, "speed": "3/2"}, "b": {"speed": "3/2"}}


FASTER = "第二段和第三段再加速1.2倍"  # clip 3 is in no plan yet


@pytest.mark.parametrize(
    ("answers", "done"),
    [
        (["第二段1.8倍速"], {"b": "9/5", "c": "6/5"}),  # clip 3 gets what was asked for
        (["第二段1.8倍速，第三段1.5倍速"], {"b": "9/5", "c": "3/2"}),
        (["第二段1.8倍速，第三段不改了"], {"b": "9/5"}),
        (["第三段不改了，第二段1.8倍速"], {"b": "9/5"}),
        (["第二段1.8倍速，第三段别动"], {"b": "9/5"}),
        (["只改第二段，1.8倍速"], {"b": "9/5"}),
        (["第三段不改了", "1.8倍速"], {"b": "9/5"}),
        (["第三段不改了", "第二段1.8倍速"], {"b": "9/5"}),
        (["第三段不改了，1.2倍速"], {"b": "6/5"}),
        (["第二段不改了"], {"c": "6/5"}),
        (["第二段别动"], {"c": "6/5"}),
        (["第三段1.2倍速", "第二段1.8倍速"], {"b": "9/5", "c": "6/5"}),
        (["第二段1.8倍速，第一段降1dB"], {"a": -1.0, "b": "9/5", "c": "6/5"}),
    ],
)
def test_an_answer_for_one_clip_drops_no_other(answers, done):
    turns = ["第二段改成1.5倍速，先给方案", FASTER, *answers]
    assert talk(turns)[0][-1] == "PLAN_NOTHING_TO_RENDER"
    assert talk([*turns, "可以"])[0][-1] == done


def test_a_clip_that_is_let_go_of_leaves_the_question_about_the_other():
    out, state = talk(["第二段改成1.5倍速，先给方案", FASTER, "第三段不改了"])
    asks = state.turns[-1]["spec"]["ask"]["question"]
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and asks.startswith("好，第3段不改。") and "“第2段1.8倍速”" in asks
    out, state = talk(["第二段改成1.5倍速，先给方案", FASTER, "1.8倍速"])
    asks = state.turns[-1]["spec"]["ask"]["question"]
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "再乘的话，请说“第2段1.8倍速，第3段1.2倍速”" in asks


@pytest.mark.parametrize("first", ["第二段降3dB，第三段降2dB，先给方案", "第一段降1dB，第二段降3dB，先给方案"])
def test_words_about_two_clips_are_cleared_up_for_both(first):
    """ "不要了" may mean the clip itself; "第二段不改了" tells nothing about the 3rd one."""
    turns = [first, "第二段和第三段不要了"]
    for answer in ("第二段不改了", "第三段不改了", "第二段降1dB"):
        out, state = talk([*turns, answer, "可以"])
        assert out[-2:] == ["PLAN_BLOCKED_BY_QUESTION"] * 2 and "删掉" in state.turns[-1]["spec"]["ask"]["question"]
    left = talk([*turns, "第二段和第三段不改了", "可以"])[0][-1]
    assert left == ({"a": -1.0} if "第一段" in first else "PLAN_BLOCKED_BY_QUESTION")


def test_thanks_beside_an_answer_are_no_yes():
    turns = ["第一段降1dB，第二段降3dB，先给方案", "第二段不要了"]
    assert talk([*turns, "第二段不改了，谢谢", "可以"])[0][-1] == {"a": -1.0}
    assert talk([*turns, "谢谢"])[0][-1] == "PLAN_BLOCKED_BY_QUESTION"


def test_a_clip_that_the_plan_changes_otherwise_is_not_told_to_be_left_alone():
    turns = ["第二段改成1.5倍速，第三段降1dB，先给方案", FASTER]
    out, state = talk([*turns, "第三段不改了"])
    asks = state.turns[-1]["spec"]["ask"]["question"]
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "还没有算进去" in asks and "“第2段、第3段1.2倍速”" in asks
    assert patched([*turns, "第二段1.8倍速", "可以"]) == {
        "b": {"speed": "9/5"},
        "c": {"gain_db": -1.0, "speed": "6/5"},
    }
    assert patched([*turns, "第三段不改了，第二段1.8倍速", "可以"]) == {"b": {"speed": "9/5"}}


@pytest.mark.parametrize("both", ["第二段到第三段", "第二段至第三段", "第二段和第三段", "第2到3段"])
def test_the_word_between_two_clips_is_no_speed_there_is_to_be(both):
    turns = ["第二段和第三段改成1.5倍速，先给方案", f"{both}再加速1.2倍"]
    out, state = talk([*turns, "可以"])
    assert out[1:] == ["PLAN_BLOCKED_BY_QUESTION"] * 2 and "1.8 倍速" in question(state)
    assert talk([*turns, "1.8倍速", "可以"])[0][-1] == {"b": "9/5", "c": "9/5"}
    assert talk([turns[0], f"{both}再加速到1.2倍", "可以"])[0][1:] == [WAITS, {"b": "6/5", "c": "6/5"}]


@pytest.mark.parametrize(
    ("words", "left"),
    [
        *dict.fromkeys(
            ["音量不改了", "整体音量改回去", "声音还是原来的", "不降了", "音量不改了，谢谢"], {"b": "3/2"}
        ).items(),
        *dict.fromkeys(["速度不改了", "整体速度改回去", "不加速了", "把速度改回去"], {"c": -3.0}).items(),
    ],
)
def test_the_kind_that_is_let_go_of_leaves_the_other_in_the_plan(words, left):
    assert talk(["第二段改成1.5倍速，第三段降3dB，先给方案", words, "可以"])[0][1:] == [WAITS, left]


def test_a_kind_that_the_plan_does_not_have_leaves_all_of_it():
    assert after(TWO, "速度不改了")[0] == {"b": -3.0, "c": -2.0}
    assert talk([TWO, "音量不改了", "可以"])[0][1:] == ["PLAN_BLOCKED_BY_QUESTION"] * 2


THE_SAME_VOICE = ["第二段降3dB", "第一段和第二段和第三段旁白也一样，先给方案"]  # there is none: the clips' own sound
THE_LAST_TWO = ["最后一段降3dB", "第二段和第三段也一样，先给方案"]  # only the work tells that the 3rd is the last


@pytest.mark.parametrize(
    ("words", "level", "missing"),
    [
        ("再降1dB", -4.0, -1.0),
        ("降5dB", -5.0, -2.0),
        ("少降1dB", -2.0, 1.0),
        ("第一段和第二段和第三段旁白再降1dB", -4.0, -1.0),
    ],
)
def test_a_clip_that_had_some_of_it_gets_what_is_missing(words, level, missing):
    out, _ = talk([*THE_SAME_VOICE, words, "可以", "可以"])
    assert out[2:4] == [WAITS, "PLAN_VOICE_AMBIGUOUS"]
    assert out[-1] == {"a": level, "b": missing, "c": level}


def test_a_clip_that_only_the_work_tells_to_have_had_it_gets_what_is_missing():
    assert talk([*THE_LAST_TWO, "再降1dB", "可以"])[0][-1] == {"b": -4.0, "c": -1.0}
    assert talk([*THE_LAST_TWO, "再降1dB", "少降1dB", "可以"])[0][-1] == {"b": -3.0}
    assert talk([*THE_LAST_TWO, "再降1dB", "再降1dB", "可以"])[0][-1] == {"b": -5.0, "c": -2.0}
    assert talk([*THE_LAST_TWO, "降到-9dB", "可以"])[0][-1] == {"b": -9.0, "c": -9.0}


THE_SECOND_TOO = ["第三段降3dB", THE_LAST_TWO[1]]  # the numbers tell, so that the plan is of the 2nd alone


@pytest.mark.parametrize("plan", [THE_LAST_TWO, THE_SECOND_TOO])
@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("第二段和第三段降5dB", {"b": -5.0, "c": -2.0}),
        ("不对，第二段和第三段降5dB", {"b": -5.0, "c": -2.0}),
        ("第二段和第三段的音量降5dB", {"b": -5.0, "c": -2.0}),
        ("第二段和第三段再降1dB", {"b": -4.0, "c": -1.0}),
        ("第二段和第三段降3dB", {"b": -3.0}),
        ("第三段降5dB", {"b": -3.0, "c": -2.0}),
        ("第三段原声降5dB", {"b": -3.0, "c": -2.0}),
        ("最后一段降5dB", {"b": -3.0, "c": -2.0}),
        ("第三段升2dB", {"b": -3.0, "c": 5.0}),
        ("第三段再降1dB", {"b": -3.0, "c": -1.0}),
        ("第三段音量设为-9dB", {"b": -3.0, "c": -9.0}),
        ("第一段和第三段降5dB", {"a": -5.0, "b": -3.0, "c": -2.0}),
        ("第二段降5dB", {"b": -5.0}),
        ("第二段降5dB，第三段降4dB", {"b": -5.0, "c": -1.0}),
    ],
)
def test_a_level_told_anew_for_a_clip_is_all_that_it_is_to_have(plan, words, done):
    assert talk([*plan, words, "可以"])[0][-2:] == [WAITS, done]
    assert talk([*plan, words.removeprefix("不对，") + "，直接改"])[0][-1] == done


@pytest.mark.parametrize("plan", [THE_LAST_TWO, THE_SECOND_TOO])
@pytest.mark.parametrize(
    ("words", "done"),
    [
        (["整体降5dB"], {"a": -5.0, "b": -5.0, "c": -2.0, "music": -7.0}),
        (["声音都降5dB"], {"a": -5.0, "b": -5.0, "c": -2.0, "music": -7.0}),
        (["不对，整体降5dB"], {"a": -5.0, "b": -5.0, "c": -2.0, "music": -7.0}),
        (["整体降1dB"], {"a": -1.0, "b": -1.0, "c": 2.0, "music": -3.0}),
        (["整体降3dB"], {"a": -3.0, "b": -3.0, "music": -5.0}),
        (["音乐降1dB", "整体降5dB"], {"a": -5.0, "b": -5.0, "c": -2.0, "music": -7.0}),
        (["整体降5dB", "整体再降1dB"], {"a": -6.0, "b": -6.0, "c": -3.0, "music": -8.0}),
        (["整体降5dB", "第三段再降1dB"], {"a": -5.0, "b": -5.0, "c": -3.0, "music": -7.0}),
        (["不对，整体降5dB", "第三段再降1dB"], {"a": -5.0, "b": -5.0, "c": -3.0, "music": -7.0}),
    ],
)
def test_all_of_the_sound_told_anew_gives_a_clip_what_is_missing(plan, words, done):
    assert talk([*plan, *words, "可以"], MUSIC_OVER_ALL)[0][-2:] == [WAITS, done]
    *before, last = words
    assert talk([*plan, *before, f"{last}，直接改"], MUSIC_OVER_ALL)[0][-1] == done
    without = {name: level for name, level in done.items() if name != "c"}
    assert talk([*plan, *words, "第三段不改了", "可以"], MUSIC_OVER_ALL)[0][-1] == without


@pytest.mark.parametrize("words", ["整体降5dB", "不对，整体降5dB"])
def test_all_of_the_sound_told_anew_gives_a_narration_what_is_missing(words):
    told = ["最后一段旁白降3dB", "第二段和第三段旁白也一样，先给方案", words, "可以"]
    done = levels(-5.0, -7.0, -7.0, **{"voice-c": -4.0})  # its 3 dB are in the piece, which has it at -2 dB here
    assert talk(told, EACH_SOUND)[0][-1] == done


def test_a_level_may_be_told_anew_more_than_once():
    assert talk([*THE_LAST_TWO, "第三段降5dB", "第三段降7dB", "可以"])[0][-1] == {"b": -3.0, "c": -4.0}
    assert talk([*THE_LAST_TWO, "第二段和第三段降5dB", "再降1dB", "可以"])[0][-1] == {"b": -6.0, "c": -3.0}
    assert talk([*THE_LAST_TWO, "第三段降5dB", "第二段和第三段降4dB", "可以"])[0][-1] == {"b": -4.0, "c": -1.0}
    assert talk(["第二段降3dB", "每段都这样，先给方案", "第二段降5dB", "可以"])[0][-1] == {
        "a": -3.0,
        "b": -2.0,
        "c": -3.0,
    }


@pytest.mark.parametrize("words", ["可以", "直接改"])
@pytest.mark.parametrize("plan", [THE_LAST_TWO, THE_SECOND_TOO])
@pytest.mark.parametrize(
    ("more", "done"),
    [
        ("第二段和第三段再升3dB，第一段降1dB", {"a": -1.0, "c": 3.0}),
        ("第二段和第三段再升3dB", {"c": 3.0}),
        ("第三段再升3dB", {"b": -3.0, "c": 3.0}),
        ("第三段降0dB", {"b": -3.0, "c": 3.0}),
        ("不对，第二段和第三段降0dB", {"c": 3.0}),
    ],
)
def test_a_clip_that_had_the_change_gets_it_back_when_the_plan_comes_to_nothing(plan, more, done, words):
    assert talk([*plan, more, words])[0][-2:] == [WAITS, done]
    assert talk([*plan, more + "，直接改"])[0][-1] == done


@pytest.mark.parametrize("words", ["再升3dB", "再大声一点"])
def test_so_it_does_when_no_clip_is_named(words):
    assert talk([*THE_LAST_TWO, words, "可以"])[0][-2:] == [WAITS, {"c": 3.0}]


def test_it_is_told_that_a_clip_goes_back_to_what_it_was():
    state = talk([*THE_LAST_TWO, "第二段和第三段再升3dB"])[1]
    (note,) = [row for row in state.turns[-1]["spec"]["assumptions"] if row["field"] == "gain_db"]
    assert note["why"] == "第2段、第3段一共不升不降；其中前面已经改过的，会调回改之前的音量"


@pytest.mark.parametrize(
    ("more", "done"),
    [
        ("第二段和第三段旁白降5dB", {"voice-b": -7.0, "voice-c": -4.0}),
        ("第二段和第三段旁白再升3dB", {"voice-c": 1.0}),
        ("第三段旁白再升1dB", {"voice-b": -5.0, "voice-c": -1.0}),
    ],
)
def test_so_it_is_with_a_narration_of_its_own_for_each_clip(more, done):  # each of them is at -2 dB at first
    plan = ["最后一段旁白降3dB", "第二段和第三段旁白也一样，先给方案", more, "可以"]
    assert talk(plan, NARRATIONS)[0][-1] == done


def test_what_comes_to_nothing_may_be_changed_again():
    assert talk([*THE_LAST_TWO, "第二段和第三段再升3dB", "第三段再降1dB", "可以"])[0][-1] == {"c": 2.0}
    assert talk([*THE_LAST_TWO, "第二段和第三段再升3dB", "第二段降2dB", "可以"])[0][-1] == {"b": -2.0, "c": 3.0}
    assert talk([*THE_LAST_TWO, "第二段和第三段再升3dB", "第三段不改了，第一段降1dB", "可以"])[0][-1] == {"a": -1.0}


def test_nothing_is_done_where_no_clip_had_the_change():
    out, state = talk(["最后一段降3dB", "第一段和第二段也一样，先给方案", "第一段和第二段再升3dB", "可以"])
    assert out[-2:] == [WAITS, "PLAN_ALREADY_CHANGED"]
    assert state.turns[-1]["question"]["text"].startswith("第1段、第2段现在就是这个音量，没有要改的")
    assert talk(["最后一段降3dB", "第一段和第二段也一样，先给方案", "第一段和第二段再升3dB，第三段降1dB", "可以"])[0][
        -1
    ] == {"c": -1.0}
    out = talk(["第三段降3dB", "第一段降3dB，先给方案", "第一段再升3dB，第二段降1dB", "可以"])[0]
    assert out[-1] == {"b": -1.0}


def test_the_own_sound_goes_back_where_a_clip_has_no_narration():
    plan = ["第三段降3dB", "第二段和第三段旁白也一样，先给方案", "第二段和第三段旁白再升3dB", "可以", "可以"]
    assert talk(plan)[0][-2:] == ["PLAN_VOICE_AMBIGUOUS", {"c": 3.0}]


@pytest.mark.parametrize("words", ["第三段降0dB", "第一段和第二段升0dB"])
def test_a_step_of_nothing_is_no_change(words):
    out, state = talk([words])
    assert out == ["PLAN_ALREADY_CHANGED"]
    assert "现在就是这个音量，没有要改的" in state.turns[-1]["question"]["text"]


def test_a_clip_that_the_plan_was_not_asked_for_goes_on_from_where_it_is():
    assert talk(["第三段降3dB", "第二段也一样，先给方案", "第三段降5dB", "可以"])[0][-1] == {"b": -3.0, "c": -5.0}
    assert talk(["第三段降3dB", "其他段也一样，第一段别动，先给方案", "第三段降5dB", "可以"])[0][-1] == {
        "b": -3.0,
        "c": -5.0,
    }


@pytest.mark.parametrize("words", ["降5dB", "不对，降5dB", "改成降5dB", "5dB", "再降2dB"])
def test_a_level_without_a_clip_is_for_those_the_plan_names(words):  # "再小声一点" is for the same
    assert talk([*THE_LAST_TWO, words, "可以"])[0][-1] == {"b": -5.0, "c": -2.0}
    assert talk([*THE_LAST_TWO, "再小声一点", "可以"])[0][-1] == {"b": -6.0, "c": -3.0}


def test_the_last_level_of_a_clip_may_be_the_one_that_it_has():
    turns = ["第三段升2dB", "每段都这样，第一段别动，先给方案", "第三段降6dB", "最后一段升2dB", "可以"]
    assert talk(turns)[0] == [{"c": 2.0}, WAITS, WAITS, WAITS, {"b": 2.0}]
    assert talk([*turns[:3], "可以"])[0][-1] == {"b": 2.0, "c": -8.0}


def test_two_levels_for_one_clip_are_asked_about_whichever_comes_first():
    for name in ("最后一段", "第三段"):
        plan = [f"{name}降3dB", "第二段和第三段也一样，先给方案"]
        for one, two in ((3, 6), (6, 3)):
            for words in (f"最后一段降{one}dB，第三段降{two}dB", f"第三段降{one}dB，最后一段降{two}dB"):
                assert talk([*plan, words, "可以"])[0][-1] == "PLAN_TWO_VALUES", words
        assert talk([*plan, "最后一段降3dB，第三段降3dB", "可以"])[0][-1] == {"b": -3.0}
        assert talk([*plan, "最后一段再降1dB", "可以"])[0][-1] == {"b": -3.0, "c": -1.0}


def test_a_place_that_is_put_right_is_not_changed_twice():
    for last in ("最后一段", "第三段"):
        plan = [f"{last}降3dB", "第二段和第三段也一样，先给方案"]
        assert talk([*plan, "不对，是第三段", "可以"])[0][-1] == "PLAN_ALREADY_CHANGED"
        assert talk([*plan, "不对，是第一段", "可以"])[0][-1] == {"a": -3.0}


def test_what_a_clip_had_before_is_told_beside_its_level():
    _, state = talk([*THE_LAST_TWO, "再降1dB", "可以"])
    plan = plan_compile.compile_plan(state.turns[-1]["spec"], trace_id="t", work=sounding())
    told = [row["why"] for row in plan["assumptions"] if row["field"] == "gain_db"]
    assert len(told) == 2 and "已经写入" not in told[0] and "共 -4 dB，其中 -3 dB 前面已经写入" in told[1]


def test_what_goes_on_from_there_is_the_same_for_all_that_were_named():
    for turns in ([*THE_SAME_VOICE, "再降1dB"], THE_SAME_VOICE):
        out, _ = talk([*turns, "可以", "可以", "再小声一点"])
        assert out[-1] == {"a": -3.0, "b": -3.0, "c": -3.0}
    out, _ = talk([*THE_LAST_TWO, "再降1dB", "可以", "再小声一点，第一段降2dB"])
    assert out[-1] == {"a": -2.0, "b": -3.0, "c": -3.0}


def test_a_clip_goes_back_by_what_it_got():
    turns = [*THE_SAME_VOICE, "再降1dB", "可以", "可以"]
    assert "一共降4dB，最近一次降1dB" in question(talk([*turns, "第二段改回去"])[1])
    assert "一共降7dB，最近一次降3dB" in question(talk([*turns, "再小声一点", "第二段改回去"])[1])
    assert talk([*turns, "第一段改回去"])[0][-1] == {"a": 4.0}
    assert talk([*THE_SAME_VOICE, "可以", "可以", "第二段改回去"])[0][-1] == {"b": 3.0}
    out, state = talk([*THE_LAST_TWO, "可以", "第三段改回去"])  # is it the last one, which got nothing?
    assert out[-1] is None and state.turns[-1]["spec"]["query"] == "第3段恢复原样"


ASKS = "PLAN_BLOCKED_BY_QUESTION"
EACH_FASTER = "每段再加速1.2倍"


@pytest.mark.parametrize(
    ("plan", "words", "has", "each"),
    [
        (BOTH_FAST, EACH_FASTER, "第2段、第3段", "第2段、第3段1.8倍速，除了第2段、第3段以外的各段1.2倍速"),
        (ON_TOP[0], "第二段到最后一段再加速1.2倍", "第2段", "第2段1.8倍速，除了第1段、第2段以外的各段1.2倍速"),
        (
            "除了第一段都1.5倍速，先给方案",
            EACH_FASTER,
            "除了第1段以外的各段",
            "除了第1段以外的各段1.8倍速，第1段1.2倍速",
        ),
        ("最后一段1.5倍速，先给方案", EACH_FASTER, "最后一段", "最后一段1.8倍速，除了最后一段以外的各段1.2倍速"),
    ],
)
def test_which_speed_is_meant_is_asked_where_only_some_of_the_clips_have_one(plan, words, has, each):
    out, state = talk([plan, words, "可以"])
    assert out == [WAITS, ASKS, ASKS]
    assert f"方案里{has}已经是 1.5 倍速" in question(state) and f"请说“{each}”" in question(state)
    done = talk([plan, words, each, "可以"])[0][-1]
    assert {clip: speed for clip, speed in done.items() if speed == "9/5"} and "3/2" not in done.values()


def test_a_speed_for_some_of_them_leaves_the_question_open():
    for answer in ("第二段1.8倍速", "1.8倍速", "第二段不改了", "第三段降1dB", "第二段1.8倍速，第一段不改了"):
        assert talk([BOTH_FAST, EACH_FASTER, answer, "可以"])[0][1:] == [ASKS] * 3, answer
    assert talk([BOTH_FAST, EACH_FASTER, "每段1.2倍速", "可以"])[0][-1] == {"a": "6/5", "b": "6/5", "c": "6/5"}
    assert talk([ON_TOP[0], "除了第二段都再加速1.2倍", "可以"])[0][-1] == {"a": "6/5", "b": "3/2", "c": "6/5"}


def on_all(level, music):
    return {"a": level, "b": level, "c": level, **({"music": music} if music else {})}


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["整体降3dB", "除了音乐整体再降1dB"], on_all(-4.0, -5.0)),
        (["整体降3dB", "除了音乐整体再降1dB", "除了音乐整体再降1dB"], on_all(-5.0, -5.0)),
        (["整体降3dB", "除了音乐整体再降1dB", "整体再降1dB", "音乐再降1dB"], on_all(-5.0, -7.0)),
        (["整体降3dB", "除了音乐整体降5dB"], on_all(-5.0, -5.0)),
        (["整体降3dB", "除了音乐整体再降1dB", "整体降5dB"], on_all(-5.0, -7.0)),
        (["整体降3dB", "除了原声整体再降1dB"], on_all(-3.0, -6.0)),
        (["除了音乐整体降3dB", "除了音乐整体再降1dB"], on_all(-4.0, None)),
        (["除了音乐整体降3dB", "整体再降1dB"], on_all(-4.0, -3.0)),
    ],
)
def test_a_sound_that_is_left_out_of_a_further_change_keeps_what_the_plan_gives_it(turns, done):
    first, *more = turns
    out, _ = talk([f"{first}，先给方案", *more, "可以"], MUSIC_OVER_ALL)  # the music is at -2 dB at first
    assert out == [WAITS] * len(turns) + [done]


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["整体降3dB", "第二段再降1dB"], {**on_all(-3.0, -5.0), "b": -4.0}),
        (["整体降3dB", "第二段降5dB"], {**on_all(-3.0, -5.0), "b": -5.0}),
        (["整体降3dB", "第二段再升3dB"], {"a": -3.0, "c": -3.0, "music": -5.0}),
        (["整体降3dB", "第二段再降1dB", "第二段再降1dB"], {**on_all(-3.0, -5.0), "b": -5.0}),
        (["整体降3dB", "第二段再降1dB", "整体再降1dB"], {**on_all(-4.0, -6.0), "b": -5.0}),
        (["整体降3dB", "第二段再降1dB", "再降1dB"], {**on_all(-4.0, -6.0), "b": -5.0}),
        (["整体降3dB", "第二段再降1dB", "整体降5dB"], on_all(-5.0, -7.0)),
        (["整体降3dB", "除了第二段都降1dB"], {**on_all(-1.0, -5.0), "b": -3.0}),
        (["第二段降3dB", "整体再降1dB"], {**on_all(-1.0, -3.0), "b": -4.0}),
        (["第二段降3dB", "整体降1dB"], on_all(-1.0, -3.0)),
        (["整体降3dB", "音乐再降1dB"], on_all(-3.0, -6.0)),
        (["整体降3dB", "音乐降5dB"], on_all(-3.0, -7.0)),
        (["整体降3dB", "原声再降1dB", "第二段再降1dB"], {**on_all(-4.0, -5.0), "b": -5.0}),
        (["原声降3dB", "第二段再降1dB"], {**on_all(-3.0, None), "b": -4.0}),
        (["第二段降3dB", "原声再降1dB"], {**on_all(-1.0, None), "b": -4.0}),
        (["整体降3dB", "音乐再降1dB", "第二段再降1dB"], {**on_all(-3.0, -6.0), "b": -4.0}),
        (["整体降3dB", "第二段再降1dB", "音乐再降1dB"], {**on_all(-3.0, -6.0), "b": -4.0}),
        (["整体降3dB", "音乐再降1dB", "第二段再降1dB", "整体再降1dB"], {**on_all(-4.0, -7.0), "b": -5.0}),
        (["整体降3dB", "音乐再降1dB", "原声再降2dB"], on_all(-5.0, -6.0)),
        (["整体降3dB", "音乐再降1dB", "第二段降5dB"], {**on_all(-3.0, -6.0), "b": -5.0}),
    ],
)
def test_a_clip_or_a_sound_goes_further_than_the_plan_for_all_of_it(turns, done):
    first, *more = turns
    assert talk([f"{first}，先给方案", *more, "可以"], MUSIC_OVER_ALL)[0][-1] == done  # the music is at -2 dB at first
    alone = {clip: level for clip, level in done.items() if clip != "music"}
    if not any("音乐" in turn for turn in turns):  # and where there is no sound but that of the clips
        assert talk([f"{first}，先给方案", *more, "可以"])[0][-1] == alone


@pytest.mark.parametrize(
    ("plan", "words", "done"),
    [
        ("整体降3dB", "第二段不改了", {"a": -3.0, "c": -3.0, "music": -5.0}),
        ("整体降3dB", "第二段音量不改了", {"a": -3.0, "c": -3.0, "music": -5.0}),
        ("整体降3dB", "第二段不改了，第三段再降1dB", {"a": -3.0, "c": -4.0, "music": -5.0}),
        ("整体降3dB", "音乐改回去", {"a": -3.0, "b": -3.0, "c": -3.0}),
        ("原声降3dB", "第二段不改了", {"a": -3.0, "c": -3.0}),
        ("音乐降3dB，第二段降1dB", "第二段不改了", {"music": -5.0}),
    ],
)
def test_a_clip_or_a_sound_is_taken_out_of_a_plan_for_all_of_it(plan, words, done):
    assert talk([f"{plan}，先给方案", words, "可以"], MUSIC_OVER_ALL)[0] == [WAITS, WAITS, done]


def test_it_is_told_that_there_is_no_other_sound():
    state = session.Session(work_exists=True)
    for words in ("整体降3dB，先给方案", "第二段再降1dB", "可以"):
        spec = state.compile(words)
    plan = plan_compile.compile_plan(spec, trace_id="t", work=sounding())
    told_of = [row for row in plan["assumptions"] if row["value"] == "没有再改"]
    assert len(told_of) == 1 and "画面自带的原声" in told_of[0]["why"]


EACH_SOUND = {**MUSIC_OVER_ALL, **NARRATIONS}


def levels(own, over, music, **clips):
    """What each clip, its narration and the music end at; the tracks start at -2 dB."""
    told = {**{c: own for c in "abc"}, **{f"voice-{c}": over for c in "abc"}, "music": music, **clips}
    return {name: level for name, level in told.items() if level is not None}


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["整体降3dB", "音乐再降1dB", "第二段再降1dB"], levels(-3.0, -5.0, -6.0, b=-4.0)),
        (["整体降3dB", "旁白再降1dB", "音乐再降2dB"], levels(-3.0, -6.0, -7.0)),
        (["整体降3dB", "旁白再降1dB", "音乐再降2dB", "第三段原声降5dB"], levels(-3.0, -6.0, -7.0, c=-5.0)),
        (["除了旁白整体降3dB", "音乐降1dB", "整体再降2dB"], levels(-5.0, -4.0, -5.0)),
        (["旁白降2dB", "除了音乐和原声以外的整体声音再降5dB"], levels(None, -9.0, None)),
        (["除了旁白和音乐整体降3dB", "除了原声和旁白整体升1dB"], levels(-3.0, None, -1.0)),
        (["第三段原声降2dB", "除了旁白整体再降3dB", "除了音乐整体再降5dB"], levels(-8.0, -7.0, -5.0, c=-10.0)),
        (["整体降4dB", "除了音乐整体降3dB", "除了原声整体降1dB"], levels(-3.0, -3.0, -3.0)),
        (["除了旁白整体降4dB", "除了音乐整体降2dB", "除了原声和音乐整体再降1dB"], levels(-2.0, -5.0, -6.0)),
        (["整体降3dB", "除了音乐整体再升3dB", "除了旁白整体再升3dB"], levels(3.0, None, None)),
    ],
)
def test_each_of_three_sounds_goes_its_own_way_in_one_plan(turns, done):
    first, *more = turns
    assert talk([f"{first}，先给方案", *more, "可以"], EACH_SOUND)[0][-1] == done


@pytest.mark.parametrize("tracks", [None, MUSIC_OVER_ALL])
@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["第二段别动"], {"a": -3.0, "c": -3.0}),
        (["最后一段别动"], {"a": -3.0, "b": -3.0}),
        (["第三段再降1dB", "第二段别动"], {"a": -3.0, "c": -4.0}),
        (["第二段别动", "第三段再降1dB"], {"a": -3.0, "c": -4.0}),
        (["第三段再降1dB，第二段别动"], {"a": -3.0, "c": -4.0}),
        (["第二段别动，第三段降1dB"], {"a": -3.0, "c": -1.0}),
        (["第二段别动", "再降1dB"], {"a": -4.0, "c": -4.0}),
        (["第二段别动", "第三段不改了"], {"a": -3.0}),
        (["第三段再降1dB", "第二段别动", "第一段降5dB"], {"a": -5.0, "c": -4.0}),
    ],
)
def test_a_clip_that_is_fixed_stays_in_a_plan_for_all_of_it(turns, done, tracks):
    assert talk(["整体降3dB，先给方案", *turns, "可以"], tracks)[0][-1] == done


@pytest.mark.parametrize(
    "turns",
    [
        ["整体降3dB，第二段别动"],
        ["整体降3dB，先给方案", "第二段别动", "可以"],
        ["整体降3dB，先给方案", "第三段再降1dB", "第二段别动", "可以"],
        ["整体降3dB，先给方案", "第三段再降1dB，第二段别动", "可以"],
    ],
)
def test_it_is_told_that_the_music_under_a_fixed_clip_is_left(turns):
    state = session.Session(work_exists=True)
    for words in turns:
        spec = state.compile(words)
    plan = plan_compile.compile_plan(spec, trace_id="t", work=sounding(**MUSIC_OVER_ALL))
    assert [row["value"] for row in plan["assumptions"] if "单独的音轨没有一起改" in row["why"]] == ["music"]


def test_a_step_for_all_of_it_leaves_the_fixed_clip_as_well():
    turns = ["最后一段降1dB，先给方案", "整体再降3dB，第一段别动", "可以"]
    assert talk(turns, MUSIC_OVER_ALL)[0][-1] == {"b": -3.0, "c": -4.0}


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("音量不改了，第一段别动", {"b": "3/2"}),
        ("速度不改了，第一段别动", {"c": -3.0}),
        ("速度不升了", {"c": -3.0}),
        ("速度不加速了", {"c": -3.0}),
    ],
)
def test_one_kind_is_let_go_of_and_the_rest_of_the_plan_stays(words, done):
    turns = ["第二段1.5倍速，第三段降3dB，先给方案", words, "可以"]
    assert talk(turns)[0] == [WAITS, WAITS, done]


def test_a_kind_that_is_not_in_the_plan_leaves_it_as_it_is():
    for words in ("速度不降了", "速度不改了", "速度不改了，第一段别动"):
        assert talk(["第二段降3dB，先给方案", words, "可以"])[0] == [WAITS, WAITS, {"b": -3.0}], words


@pytest.mark.parametrize(
    "turns",
    [
        ["第一段再升2dB", "音乐别动"],
        ["音乐别动", "第一段再升2dB"],
        ["第一段再升2dB，音乐别动"],
    ],
)
@pytest.mark.parametrize("first", ["整体降3dB", "除了音乐整体降3dB"])
def test_the_music_that_is_fixed_is_left_and_the_rest_of_the_plan_is_done(first, turns):
    """As "整体降3dB，音乐别动", which goes on around the music and tells so once."""
    state = session.Session(work_exists=True)
    for words in [f"{first}，先给方案", *turns, "可以"]:
        spec = state.compile(words)
    plan = plan_compile.compile_plan(spec, trace_id="t", work=sounding(**MUSIC_OVER_ALL))
    done = next(node for node in plan["nodes"] if node["id"] == "patch")["params"]["changes"]
    assert {row["clip_id"]: row["set"]["gain_db"] for row in done} == {"a": -1.0, "b": -3.0, "c": -3.0}
    assert [row["why"] for row in plan["assumptions"] if "没有" in row["why"]] == ["按原话没有动：音乐 music"]


def test_a_plan_that_is_for_the_fixed_music_alone_asks():
    out = talk(["除了原声以外的整体声音降3dB，先给方案", "音乐别动", "可以"], MUSIC_OVER_ALL)[0]
    assert out[-1] == "PLAN_CONTRADICTS_FREEZE"


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["旁白降3dB", "第二段旁白再降1dB"], levels(None, -5.0, None, **{"voice-b": -6.0})),
        (["旁白降3dB", "第二段旁白降1dB"], levels(None, -5.0, None, **{"voice-b": -3.0})),
        (["旁白降3dB", "最后一段旁白再降1dB"], levels(None, -5.0, None, **{"voice-c": -6.0})),
        (["旁白降3dB", "第二段旁白再降1dB", "旁白再降1dB"], levels(None, -6.0, None, **{"voice-b": -7.0})),
        (["旁白降3dB", "第二段旁白再降1dB", "旁白降5dB"], levels(None, -7.0, None)),
        (["第二段旁白降3dB", "旁白降5dB"], levels(None, -7.0, None)),
        (["每段旁白降3dB", "旁白再降1dB"], levels(None, -6.0, None)),
        (["整体降3dB", "第二段旁白再降1dB"], levels(-3.0, -5.0, -5.0, **{"voice-b": -6.0})),
        (["除了音乐整体降3dB", "第二段旁白再降1dB"], levels(-3.0, -5.0, None, **{"voice-b": -6.0})),
        (
            ["整体降3dB", "第二段旁白再降1dB", "第三段再降1dB", "音乐降1dB"],
            levels(-3.0, -5.0, -3.0, c=-4.0, **{"voice-b": -6.0}),
        ),
    ],
)
def test_the_narration_of_one_clip_goes_its_own_way_in_a_plan_for_all_of_it(turns, done):
    first, *more = turns
    assert talk([f"{first}，先给方案", *more, "可以"], EACH_SOUND)[0][-2:] == [WAITS, done]
    assert talk([f"{first}，先给方案", *more[:-1], f"{more[-1]}，直接改"], EACH_SOUND)[0][-1] == done


@pytest.mark.parametrize("words", ["第二段旁白不改了", "第二段旁白别动"])
def test_the_narration_of_one_clip_is_taken_out_of_a_plan_for_all_of_it(words):
    left = {"voice-b": None}
    assert talk(["旁白降3dB，先给方案", words, "可以"], EACH_SOUND)[0][-1] == levels(None, -5.0, None, **left)
    assert talk(["整体降3dB，先给方案", words, "可以"], EACH_SOUND)[0][-1] == levels(-3.0, -5.0, -5.0, **left)


def test_a_narration_that_goes_on_over_other_clips_is_asked_about():
    turns = ["旁白降3dB，先给方案", "第二段旁白再降1dB", "可以"]
    assert talk(turns, {"narration": ("a", 0, 6)})[0][-1] == "PLAN_VOICE_REACHES_FURTHER"


@pytest.mark.parametrize("plan", ["整体降3dB", "每段降3dB", "第二段降3dB，第三段降1dB"])
@pytest.mark.parametrize("stays", ["第二段原声别动", "第二段声音别动", "第二段音量别动"])
def test_the_sound_of_a_clip_that_is_to_stay_in_a_plan_stays_from_then_on(plan, stays):
    waiting = [f"{plan}，先给方案", stays]
    for more in ("每段降5dB", "原声降5dB", "整体降5dB"):
        out, conversation = talk([*waiting, more, "可以"], MUSIC_OVER_ALL)
        assert out[1:] == [WAITS, WAITS, "PLAN_CONTRADICTS_FREEZE"]
        assert "第2段的原声别动" in conversation.turns[-1]["question"]["text"]
        assert "b" in talk([*waiting, more, "第二段可以动了", "可以"], MUSIC_OVER_ALL)[0][-1]
        assert talk([*waiting, "可以", more], MUSIC_OVER_ALL)[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    assert talk([*waiting, "可以", "第三段降5dB"], MUSIC_OVER_ALL)[0][-1] == {"c": -5.0}
    assert talk([*waiting, "可以", "音乐降5dB"], MUSIC_OVER_ALL)[0][-1] == {"music": -7.0}


def test_the_narration_of_a_clip_that_is_to_stay_in_a_plan_stays_from_then_on():
    turns = ["整体降3dB，先给方案", "第二段旁白别动"]
    assert talk([*turns, "可以"], EACH_SOUND)[0][-1] == levels(-3.0, -5.0, -5.0, **{"voice-b": None})
    assert talk([*turns, "旁白降5dB", "可以"], EACH_SOUND)[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    assert talk([*turns, "原声降5dB", "可以"], EACH_SOUND)[0][-1] == levels(-5.0, -5.0, -5.0, **{"voice-b": None})
    # "声音" is what is heard over the clip as well
    assert talk([turns[0], "第二段声音别动", "可以"], EACH_SOUND)[0][-1] == "PLAN_CONTRADICTS_FREEZE"


def test_the_sound_of_a_clip_is_only_not_changed_by_the_plan():
    """ "不改了" is for this plan; what is said of every clip after that is for that one too."""
    assert talk(["每段降3dB，先给方案", "第二段音量不改了", "每段降5dB", "可以"])[0][-1] == {
        "a": -5.0,
        "b": -5.0,
        "c": -5.0,
    }


def test_going_back_asks_about_the_sound_of_a_clip_that_is_to_stay_since():
    turns = ["每段降3dB", "每段再降1dB，先给方案", "第二段原声别动", "撤销", "撤销"]
    asked = talk(turns)[1].turns[-1]["spec"]["ask"]["question"]
    assert "第2段的原声别动" in asked
    assert talk([*turns, "第二段的原声可以动了", "撤销"])[0][-1] == "PLAN_TEMPLATE_UNAVAILABLE"


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["每段旁白降5dB", "每段降2dB"], levels(-2.0, -7.0, None)),
        (["音乐降1dB", "每段旁白降2dB", "每段降2dB"], levels(-2.0, -4.0, -3.0)),
        (["整体降5dB", "每段再降3dB", "第三段旁白不改了"], levels(-8.0, -7.0, -7.0, **{"voice-c": None})),
        (["整体降5dB", "旁白降1dB", "第一段原声不改了"], levels(-5.0, -3.0, -7.0, a=None)),
        (["整体降1dB", "每段降5dB", "第三段旁白别动"], levels(-5.0, -3.0, -3.0, **{"voice-c": None})),
    ],
)
def test_one_sound_after_another_leaves_the_others_in_the_plan(turns, done):
    first, *more = turns
    assert talk([f"{first}，先给方案", *more, "可以"], EACH_SOUND)[0] == [WAITS] * len(turns) + [done]


@pytest.mark.parametrize("stays", ["第二段原声别动", "第二段声音别动", "第二段旁白别动"])
def test_another_speed_reaches_the_sound_that_is_to_stay(stays):
    """What is heard of a clip goes faster with it."""
    waiting = ["整体降3dB，先给方案", stays]
    tracks = EACH_SOUND if "旁白" in stays else MUSIC_OVER_ALL
    out, conversation = talk([*waiting, "可以", "第二段改成0.9倍速"], tracks)
    assert out[-1] == "PLAN_CONTRADICTS_FREEZE"
    name = "旁白" if "旁白" in stays else "原声" if "原声" in stays else "声音"
    assert f"第2段的{name}别动" in conversation.turns[-1]["question"]["text"]
    assert talk([*waiting, "第二段改成1.5倍速", "可以"], MUSIC_OVER_ALL)[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    assert talk([*waiting, "第一段改成1.5倍速", "可以"])[0][-1] != "PLAN_CONTRADICTS_FREEZE"


@pytest.mark.parametrize(
    "answer", ["第二段1.8倍速，只改第二段", "只改第二段，第二段1.8倍速", "第二段1.8倍速，第一段和第三段不改了"]
)
@pytest.mark.parametrize("more", ["每段再加速1.2倍", "第二段和第三段再加速1.2倍"])
def test_a_speed_for_every_clip_is_cleared_up_by_letting_go_of_the_others(more, answer):
    turns = ["第二段改成1.5倍速，先给方案", more, answer]
    assert talk([*turns, "可以"])[0] == [WAITS, ASKS, WAITS, {"b": "9/5"}]


@pytest.mark.parametrize(
    ("answers", "done"),
    [
        (["第二段1.8倍速"], {"a": "6/5", "b": "9/5", "c": "6/5"}),  # the others get what was asked for
        (["第二段1.8倍速，第三段1.5倍速"], {"a": "6/5", "b": "9/5", "c": "3/2"}),
        (["第二段1.8倍速，第三段不改了"], {"a": "6/5", "b": "9/5"}),
        (["第三段别动，第二段1.8倍速"], {"a": "6/5", "b": "9/5"}),
        (["只改第二段，1.8倍速"], {"b": "9/5"}),
        (["第三段不改了", "第二段1.8倍速"], {"a": "6/5", "b": "9/5"}),
        (["第一段不改了，第三段不改了", "第二段1.8倍速"], {"b": "9/5"}),
        (["第二段不改了"], {"a": "6/5", "c": "6/5"}),
        (["第二段1.8倍速，第一段降1dB"], {"a": {"speed": "6/5", "gain_db": -1.0}, "b": "9/5", "c": "6/5"}),
        (["第二段1.8倍速，第二段音量不改了"], {"a": "6/5", "b": "9/5", "c": "6/5"}),  # its level is in no plan
    ],
)
def test_an_answer_about_one_clip_of_them_all_drops_no_other(answers, done):
    turns = ["第二段改成1.5倍速，先给方案", "每段再加速1.2倍", *answers]
    assert talk(turns)[0][-1] == WAITS
    assert patched([*turns, "可以"]) == {
        clip: change if isinstance(change, dict) else {"speed": change} for clip, change in done.items()
    }


@pytest.mark.parametrize("more", ["每段再加速1.2倍", "第二段和第三段再加速1.2倍"])
def test_an_answer_that_takes_back_nothing_of_the_plan_leaves_the_question_open(more):
    """ "第一段别动" of a level in the plan: the plan and the question both stay."""
    first = "第二段改成1.5倍速，第一段降3dB，先给方案"
    for answer in ("第一段别动，第三段不改了", "第三段降1dB，第一段不改了"):
        assert talk([first, more, answer, "可以"])[0][1:] == [ASKS] * 3, answer


@pytest.mark.parametrize("more", ["每段再加速1.2倍", "第二段和第三段再加速1.2倍"])
def test_a_clip_that_is_to_stay_in_an_answer_stays_from_then_on(more):
    turns = ["第二段改成1.5倍速，先给方案", more, "第二段1.8倍速，第三段别动"]
    assert talk([*turns, "第三段降3dB", "可以"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    assert talk([*turns, "可以", "第三段降3dB"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["整体降3dB", "第二段再降1dB", "除了音乐整体再降1dB"], {**on_all(-4.0, -5.0), "b": -5.0}),
        (["除了音乐整体降3dB", "第二段再降1dB"], {**on_all(-3.0, None), "b": -4.0}),
        (["除了音乐整体降2dB", "原声降3dB", "整体再降3dB"], on_all(-6.0, -5.0)),
        (["第三段降2dB", "原声再降5dB", "除了音乐整体再降1dB", "整体再降2dB"], {**on_all(-8.0, -4.0), "c": -10.0}),
        (["原声降4dB", "整体降5dB", "第二段再升3dB", "除了音乐整体再降2dB"], {**on_all(-7.0, -7.0), "b": -4.0}),
    ],
)
def test_several_sounds_and_clips_each_go_their_own_way_in_one_plan(turns, done):
    first, *more = turns
    assert talk([f"{first}，先给方案", *more, "可以"], MUSIC_OVER_ALL)[0][-1] == done


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("音乐不改了，其他照旧", on_all(-3.0, None)),
        ("音乐不改了，第三段不改了", {"a": -3.0, "b": -3.0}),
        ("第三段不改了，音乐不改了", {"a": -3.0, "b": -3.0}),
        ("音乐不改了，第三段别动", {"a": -3.0, "b": -3.0}),
        ("音乐不改了，第二段再降1dB", {**on_all(-3.0, None), "b": -4.0}),
        ("音乐改回去，第二段再降1dB", {**on_all(-3.0, None), "b": -4.0}),
        ("音乐别动，第三段别动", {"a": -3.0, "b": -3.0}),
        ("音乐和第三段别动", {"a": -3.0, "b": -3.0}),
        ("第三段和音乐都别动", {"a": -3.0, "b": -3.0}),
    ],
)
def test_several_things_are_let_go_of_at_once(words, done):
    assert talk(["整体降3dB，先给方案", words, "可以"], MUSIC_OVER_ALL)[0] == [WAITS, WAITS, done]


def test_both_sounds_that_are_let_go_of_leave_the_third():
    for words in ("音乐不改了，原声不改了", "音乐和原声不改了", "原声和音乐都不改了"):
        done = talk(["整体降3dB，先给方案", words, "可以"], EACH_SOUND)[0][-1]
        assert done == levels(None, -5.0, None), words


@pytest.mark.parametrize("words", ["音量不改了，速度不改了", "音量不改了，第二段不改了"])
def test_all_kinds_let_go_of_call_off_the_plan(words):
    out, state = talk(["第二段1.5倍速，第三段降3dB，先给方案", words])
    assert out[-1] == ASKS and "作品保持现在这一版" in question(state)


@pytest.mark.parametrize("words", ["第三段不改了，直接改", "音量不改了，直接改", "音量改回去，直接出片"])
def test_what_is_left_is_done_at_once_when_the_words_say_so(words):
    assert talk(["第二段1.5倍速，第三段降3dB，先给方案", words])[0] == [WAITS, {"b": "3/2"}]


@pytest.mark.parametrize(
    "words",
    [
        "除了音乐整体降3dB，第二段别动",
        "第二段别动，除了音乐整体降3dB",
        "除了音乐，其他声音降3dB，第二段别动",
        "整体降3dB，音乐别动，第二段别动",
        "整体降3dB，第二段和音乐都别动",
        "整体降3dB，字幕和第二段别动",
    ],
)
def test_a_fixed_clip_and_a_fixed_sound_beside_a_change_of_all(words):
    assert talk([words], MUSIC_OVER_ALL)[0] == [{"a": -3.0, "c": -3.0}]
    assert talk([f"{words}，先给方案", "可以"], MUSIC_OVER_ALL)[0] == [WAITS, {"a": -3.0, "c": -3.0}]


@pytest.mark.parametrize("plan", ["每段降3dB，先给方案", "整体降3dB，先给方案"])
@pytest.mark.parametrize("words", ["前两段别动", "第一段到第二段别动", "第一段和第二段别动"])
def test_a_few_clips_of_a_plan_are_to_stay(plan, words):
    assert talk([plan, words, "可以"], MUSIC_OVER_ALL)[0] == [WAITS, WAITS, {"c": -3.0}]
    assert talk([plan, f"{words}，直接改"], MUSIC_OVER_ALL)[0] == [WAITS, {"c": -3.0}]


def test_a_few_clips_are_taken_out_of_a_plan():
    assert talk(["每段降3dB，先给方案", "前两段不改了", "可以"])[0] == [WAITS, WAITS, {"c": -3.0}]
    assert talk(["每段降3dB，先给方案", "前两段不改了，第三段再降1dB", "可以"])[0][-1] == {"c": -4.0}


@pytest.mark.parametrize(
    ("plan", "words", "done"),
    [
        ("第二段降3dB", "最后一段别动，直接改", {"b": -3.0}),
        ("第二段降3dB", "第三段别动，直接改", {"b": -3.0}),
        ("每段降3dB", "最后一段别动，直接改", {"a": -3.0, "b": -3.0}),
        ("整体降3dB", "最后一段别动，直接改", {"a": -3.0, "b": -3.0}),
        ("整体降3dB", "音乐别动，直接改", {"a": -3.0, "b": -3.0, "c": -3.0}),
        ("原声降3dB", "倒数第二段别动，直接改", {"a": -3.0, "c": -3.0}),
    ],
)
def test_what_is_to_stay_is_said_along_with_the_yes(plan, words, done):
    assert talk([f"{plan}，先给方案", words], MUSIC_OVER_ALL)[0] == [WAITS, done]
    assert talk([f"{plan}，先给方案", words.split("，")[0], "可以"], MUSIC_OVER_ALL)[0] == [WAITS, WAITS, done]


def test_a_plan_for_the_very_clip_that_is_to_stay_asks():
    assert talk(["第二段降3dB，先给方案", "倒数第二段别动，直接改"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"


@pytest.mark.parametrize(
    ("kept", "free", "change", "done"),
    [
        ("第二段原声别动", "第二段旁白可以动了", "第二段原声降1dB", "PLAN_CONTRADICTS_FREEZE"),
        ("第二段原声别动", "旁白可以动了", "第二段原声降1dB", "PLAN_CONTRADICTS_FREEZE"),
        ("第二段原声别动", "第二段画面可以动了", "第二段原声降1dB", "PLAN_CONTRADICTS_FREEZE"),
        ("第二段原声别动", "第三段可以动了", "第二段原声降1dB", "PLAN_CONTRADICTS_FREEZE"),
        ("第二段原声别动", "第九段原声可以动了", "第二段原声降1dB", "PLAN_CONTRADICTS_FREEZE"),
        ("第二段原声别动", "第二段原声可以动了", "第二段原声降1dB", {"b": -1.0}),
        ("第二段原声别动", "原声可以动了", "第二段原声降1dB", {"b": -1.0}),
        ("第二段原声别动", "人声可以动了", "第二段原声降1dB", {"b": -1.0}),
        ("第二段原声别动", "第二段声音可以动了", "第二段原声降1dB", {"b": -1.0}),
        ("第二段原声别动", "第二段可以动了", "第二段原声降1dB", {"b": -1.0}),
        ("第二段声音别动", "第二段旁白可以动了", "第二段原声降1dB", "PLAN_CONTRADICTS_FREEZE"),
        ("第二段声音别动", "第二段旁白可以动了", "第二段旁白降1dB", {"voice-b": -3.0}),
    ],
)
def test_a_permission_frees_only_the_sound_that_it_names(kept, free, change, done):
    turns = ["第三段降3dB，先给方案", kept, "可以", free, change]
    assert talk(turns, EACH_SOUND)[0][-1] == done


@pytest.mark.parametrize(
    ("said", "done"),
    [
        ("第二段原声别动", {"c": -3.0}),
        ("第二段音乐别动", {"c": -3.0}),
        ("第三段旁白别动", {"c": -3.0}),
        ("第二段原声别动，第三段再降1dB", {"c": -4.0}),
        ("第三段再降1dB，第二段原声别动", {"c": -4.0}),
        ("第二段原声别动，第一段降1dB", {"a": -1.0, "c": -3.0}),
        ("第二段旁白别动，第三段旁白降1dB", {"c": -3.0, "voice-c": -3.0}),
        ("第二段原声别动，第二段降1dB", "PLAN_CONTRADICTS_FREEZE"),
    ],
)
def test_a_sound_that_the_plan_does_not_change_is_kept_beside_it(said, done):
    """Nothing is asked about it, and the plan is not lost either."""
    assert talk(["第三段降3dB，先给方案", said, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, done]


def test_a_sound_kept_beside_a_plan_stays_from_then_on():
    turns = ["第三段降3dB，先给方案", "第二段原声别动", "可以"]
    for change in ("每段降1dB", "第二段降1dB", "第二段原声降1dB"):
        assert talk([*turns, change], EACH_SOUND)[0][-1] == "PLAN_CONTRADICTS_FREEZE", change
    assert talk([*turns, "第二段旁白降1dB"], EACH_SOUND)[0][-1] == {"voice-b": -3.0}


@pytest.mark.parametrize("rest", ["，其他别动", "，其他段不动", "，但是其他的不变", "，其他别动，谢谢"])
@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("第二段再降1dB", {"a": -3.0, "b": -4.0, "c": -3.0}),
        ("前两段再小一点", {"a": -6.0, "b": -6.0, "c": -3.0}),
        ("不过前两段太吵了，再小一点", {"a": -6.0, "b": -6.0, "c": -3.0}),
        ("最后一段降1dB", {"a": -3.0, "b": -3.0, "c": -1.0}),
        ("第二段少降1dB", {"a": -3.0, "b": -2.0, "c": -3.0}),
        ("前两段可以动了，再降1dB", {"a": -4.0, "b": -4.0, "c": -3.0}),
        ("前两段可以动了，太吵了，再小一点", {"a": -6.0, "b": -6.0, "c": -3.0}),
    ],
)
def test_a_plan_keeps_what_it_has_for_others_that_are_not_to_be_touched(words, rest, done):
    said, state = after("每段降3dB，先给方案", words + rest)
    assert said == done
    notes = [row["why"] for row in state.turns[1]["spec"]["assumptions"] if row["value"] == "as planned"]
    assert len(notes) == 1 and "原来的改动照旧" in notes[0]


@pytest.mark.parametrize("now", ["，直接改", "，就这么改", "，导出成片"])
def test_what_a_plan_has_for_others_is_shown_before_it_is_done(now):
    words = "前两段再降1dB，其他别动" + now
    assert after("每段降3dB，先给方案", words)[0] == {"a": -4.0, "b": -4.0, "c": -3.0}
    out, state = talk(["第二段降3dB，先给方案", words])  # the plan has nothing for others
    assert out[-1] == {"a": -1.0, "b": -4.0}
    assert not [row for row in state.turns[-1]["spec"]["assumptions"] if row["value"] == "as planned"]


@pytest.mark.parametrize(
    ("plan", "words", "done"),
    [
        ("每段降3dB", "前两段再降1dB", {"a": -4.0, "b": -4.0}),
        ("每段降3dB", "第一段和第三段再降1dB", {"a": -4.0, "c": -4.0}),
        ("每段降3dB", "第一段降1dB，第三段再降2dB", {"a": -1.0, "c": -5.0}),
        ("每段降3dB", "最后一段再降1dB", {"c": -4.0}),
        ("音乐降3dB", "第二段再降1dB", {"b": -1.0}),
        ("整体降3dB", "音乐再降1dB", {"music": -6.0}),
    ],
)
def test_the_note_about_the_others_tells_how_to_leave_them_out(plan, words, done):
    first = [f"{plan}，先给方案", f"{words}，其他别动"]
    note = talk(first, EACH_SOUND)[1].turns[-1]["spec"]["assumptions"][-1]["why"]
    assert talk([*first, note.split("请说“")[1].rstrip("”"), "可以"], EACH_SOUND)[0][-1] == done, note


def test_what_was_not_to_change_joins_the_plan_and_the_others_stay_in_it():
    turns = ["音乐别动", "每段降3dB，先给方案", "音乐可以动了，降1dB，其他别动", "可以"]
    assert talk(turns, EACH_SOUND)[0][-1] == {**dict.fromkeys("abc", -3.0), "music": -3.0}


def test_a_clip_goes_out_of_the_plan_and_the_others_stay_in_it():
    assert after("每段降3dB，先给方案", "第二段再降1dB其他别动")[0] == {"a": -3.0, "b": -4.0, "c": -3.0}
    assert after("每段降3dB，先给方案", "第二段不改了，其他别动")[0] == {"a": -3.0, "c": -3.0}


@pytest.mark.parametrize(
    "words, done",
    [
        (["说错了，再降1dB", "再降1dB"], dict.fromkeys("abc", -4.0)),
        (["说错了，第三段再降1dB", "第三段再降1dB"], {"a": -3.0, "b": -3.0, "c": -4.0}),
        (["说错了，第三段再降1dB", "再降1dB", "第三段"], {"a": -3.0, "b": -3.0, "c": -4.0}),
        (["说错了，再降1dB", "第二段再降1dB"], {"a": -3.0, "b": -4.0, "c": -3.0}),
    ],
)
def test_a_plan_stays_open_while_it_is_asked_what_a_correction_means(words, done):
    plan = "每段降3dB，先给方案"
    assert talk([plan, *words, "可以"], EACH_SOUND)[0][-1] == done
    assert talk([plan, words[0], "按方案做"], EACH_SOUND)[0][-1] == dict.fromkeys("abc", -3.0)
    assert talk([plan, words[0], "可以"], EACH_SOUND)[0][-1] == "PLAN_BLOCKED_BY_QUESTION"
