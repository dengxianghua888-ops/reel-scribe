"""A change that is said while a plan waits for a yes joins the plan, and nothing is done before the yes."""

import pytest
from test_going_on import question, talk
from test_vertical_slice import sounding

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


def test_nothing_is_done_when_the_changes_cancel_out():
    out, state = talk(["第三段降2dB，先给方案", "第三段再升2dB", "可以"])
    assert not any(isinstance(row, dict) for row in out)
    assert "作品保持现在这一版" in state.turns[1]["spec"]["ask"]["question"]


def test_a_clip_that_is_not_to_change_stays_as_it_is_beside_another_change():
    assert after(TWO, "第三段再降1dB，第一段别动")[0] == {"b": -3.0, "c": -3.0}
    assert after(TWO, "第一段降1dB，第三段别动")[0] == {"a": -1.0, "b": -3.0}


@pytest.mark.parametrize(
    "plan", ["除了第二段，其他段都降3dB，先给方案", "最后一段降3dB，先给方案", "所有片段降3dB，先给方案"]
)
@pytest.mark.parametrize("words", ["第三段再降3dB", "第三段降3dB", "第三段降5dB"])
def test_it_is_asked_when_which_clips_the_plan_means_takes_the_work_to_tell(plan, words):
    assert talk([plan, words, "可以"])[0] == [WAITS, WAITS, "PLAN_TWO_VALUES"]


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
    assert talk([*turns, "第二段降2dB", "第三段降1dB", "可以"])[0][-1] == "PLAN_TWO_VALUES"  # and "最后一段降1dB"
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


def test_what_a_clip_had_before_is_told_beside_its_level():
    _, state = talk([*THE_LAST_TWO, "再降1dB", "可以"])
    plan = plan_compile.compile_plan(state.turns[-1]["spec"], trace_id="t", work=sounding())
    told = [row["why"] for row in plan["assumptions"] if row["field"] == "gain_db"]
    assert len(told) == 2 and "已经写入" not in told[0] and "共 -4 dB，其中 -3 dB 前面已经写入" in told[1]


def test_what_goes_on_from_there_is_the_same_for_all_that_were_changed():
    turns = [*THE_SAME_VOICE, "再降1dB", "可以", "可以"]
    assert talk([*turns, "再小声一点"])[0][-1] == {"a": -3.0, "b": -3.0, "c": -3.0}
    assert talk([*THE_SAME_VOICE, "可以", "可以", "再小声一点"])[0][-1] == {"a": -3.0, "c": -3.0}


def test_a_clip_goes_back_by_what_it_got():
    turns = [*THE_SAME_VOICE, "再降1dB", "可以", "可以"]
    assert "一共降4dB，最近一次降1dB" in question(talk([*turns, "第二段改回去"])[1])
    assert "一共降7dB，最近一次降3dB" in question(talk([*turns, "再小声一点", "第二段改回去"])[1])
    assert talk([*turns, "第一段改回去"])[0][-1] == {"a": 4.0}
    assert talk([*THE_SAME_VOICE, "可以", "可以", "第二段改回去"])[0][-1] == {"b": 3.0}
    out, state = talk([*THE_LAST_TWO, "可以", "第三段改回去"])  # is it the last one, which got nothing?
    assert out[-1] is None and state.turns[-1]["spec"]["query"] == "第3段恢复原样"
