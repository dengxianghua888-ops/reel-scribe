"""A change that is already in the work is taken back: the values are those from before, and nothing else changes."""

import pytest
from test_going_on import question, talk

from harness.intent import undone

TWO = "第二段降3dB，第三段降2dB"
ASKS, WHOLE = "PLAN_BLOCKED_BY_QUESTION", {"version": "previous"}


def last(state):
    return [(i["target"], i["params"]) for i in state.turns[-1]["spec"]["intents"]]


@pytest.mark.parametrize(
    "words",
    [
        *["第二段改回去", "第二段改回来吧", "第二段恢复原样", "第二段还原", "第二段还是原来的吧", "把第二段改回去"],
        *["取消第二段的改动", "撤销第二段的改动", "撤回第二段的修改", "第二段音量恢复原来的", "第二段恢复到原来的音量"],
        *["不对，第二段不改了", "好的，第二段改回去", "第二段改回去，谢谢", "可以把第二段改回去吗", "第二段声音改回去"],
        *["undo clip 2", "revert clip 2", "put clip 2 back", "undo the change to clip 2"],
        *["取消第二段的降音", "取消第二段的音量调整", "第二段的音量调整取消"],
    ],
)
def test_one_clip_goes_back_by_the_step_it_went(words):
    assert talk([TWO, words])[0][1] == {"b": 3.0}


@pytest.mark.parametrize(
    ("turns", "words", "done"),
    [
        ([TWO], "第二段和第三段改回去", {"b": 3.0, "c": 2.0}),
        ([TWO], "第二段改回去，第三段再降1dB", {"b": 3.0, "c": -1.0}),
        (["第二段降3dB", "第三段降2dB"], "第二段改回去", {"b": 3.0}),
        (["前两段降3dB"], "第二段改回去", {"b": 3.0}),
        (["除了第二段，其他段降3dB"], "第三段改回去", {"c": 3.0}),
        (["所有片段降2dB"], "第二段改回去", {"b": 2.0}),
        (["原声降2dB"], "第二段改回去", {"b": 2.0}),
        (["最后一段降3dB"], "最后一段改回去", {"c": 3.0}),
        (["第二段改成1.5倍速，第二段降3dB"], "第二段音量改回去", {"b": 3.0}),
        (["第二段升3dB"], "第二段改回去", {"b": -3.0}),
        ([TWO], "第二段改回去，其他照旧", {"b": 3.0}),
        (
            ["第二段降3dB", "第二段改回去", "第二段降3dB"],
            "第二段改回去",
            {"b": 3.0},
        ),  # one way back, however it is read
    ],
)
def test_only_the_clips_that_are_named_go_back(turns, words, done):
    assert talk([*turns, words])[0][-1] == done


@pytest.mark.parametrize(
    ("first", "words"),
    [
        *[(TWO, words) for words in ("撤销", "撤回", "改回去", "改回来吧", "恢复原样", "还是原来的好", "用回原来的")],
        *[(TWO, words) for words in ("undo", "undo that", "声音改回去", "都改回去吧", "取消所有的改动")],
        ("第二段改成1.5倍速", "第二段改回去"),  # what the speed was only the versions tell, and nothing else changed
        ("第二段改成1.5倍速", "速度改回去"),
        *[("第二段改成1.5倍速", words) for words in ("取消第二段的加速", "第二段加速取消", "取消第二段的变速")],
        ("第二段音量设为-6dB", "第二段恢复原样"),
        ("整体降2dB", "整体改回去"),
        ("原声降2dB", "原声改回去"),
    ],
)
def test_all_of_the_last_change_goes_back_with_its_version(first, words):
    assert last(talk([first, words])[1]) == [("work-version", WHOLE)]


@pytest.mark.parametrize(
    ("first", "words"),
    [
        ("第二段改成1.5倍速，第三段降2dB", "第二段改回去"),
        ("第二段改成1.5倍速，第三段降2dB", "取消第二段的改动"),
        ("第一段改成1.5倍速，第二段降3dB", "undo clip 1"),
        ("整体降2dB", "第二段改回去"),  # with the music under it, or without?
        ("最后一段降3dB", "第三段改回去"),
    ],
)
def test_what_only_the_work_tells_is_left_to_the_agent(first, words):
    out, state = talk([first, words])
    assert out[1] is None and last(state) == [("raven-local-revision", {})]
    assert "恢复原样" in state.turns[-1]["spec"]["normalized"]


def test_it_is_asked_how_far_to_go_back_when_a_clip_was_changed_more_than_once():
    out, state = talk(["第二段降3dB", "第二段再降2dB", "第二段改回去"])
    assert out[-1] == ASKS and "“第2段升2dB”" in question(state) and "“第2段升5dB”" in question(state)
    out, state = talk(["整体降2dB", "第二段降3dB", "第二段改回去"])
    assert out[-1] == ASKS and "“第2段升3dB”" in question(state) and "第几版" in question(state)
    assert question(talk(["第二段降3dB", "第三段降2dB", "恢复原样"])[1]) == undone.WHICH_VERSION
    assert question(talk([TWO, "速度改回去"])[1]) == undone.WHICH_VERSION


def test_what_else_was_asked_for_beside_a_question_is_not_lost_without_a_word():
    out, state = talk([TWO, "第二段不改了，第三段降1dB"])
    assert out[-1] == ASKS and "别的改动还没有做" in question(state)
    assert "别的改动还没有做" not in question(talk([TWO, "第二段和第三段都不改了"])[1])


def test_a_clip_that_was_not_changed_has_nothing_to_go_back_to():
    out, state = talk([TWO, "第一段改回去"])
    assert out[-1] == ASKS and "没有改过第1段" in question(state)
    assert "没有改过第2段音乐" in question(talk([TWO, "第二段音乐改回去"])[1])


@pytest.mark.parametrize(
    ("words", "says"),
    [
        ("不改了", "撤回刚才的修改"),
        ("不改了，谢谢", "撤回刚才的修改"),
        ("取消", "撤回刚才的修改"),
        ("第二段不改了", "第2段改回去"),
    ],
)
def test_words_that_may_mean_enough_or_back_are_asked_about(words, says):
    out, state = talk([TWO, words])
    assert out[-1] == ASKS and f"“{says}”" in question(state) and "就到这里" in question(state)
    assert talk([TWO, words, says])[0][-1] in ({"b": 3.0}, "PLAN_TEMPLATE_UNAVAILABLE")


def test_enough_is_enough():
    assert question(talk([TWO, "不用改了"])[1]).startswith("好，作品保持现在这一版")
    for words in ("第一段不改了", "第二段不用改了"):  # it is not to change any more
        out, state = talk([TWO, words, "整体降1dB"])
        assert out[1:] == [ASKS, "PLAN_CONTRADICTS_FREEZE"], words


@pytest.mark.parametrize("words", ["第二段的字幕改回去", "第2条字幕改回去", "第二段改回去，降1dB"])
def test_other_wishes_are_not_taken_for_it(words):
    out, state = talk([TWO, words])
    assert not isinstance(out[-1], dict) and ("work-version", WHOLE) not in last(state)


PLAN, WAITS = TWO + "，先给方案", "PLAN_NOTHING_TO_RENDER"


@pytest.mark.parametrize(
    "words", ["第二段改回去", "第二段恢复原样", "第二段还是原来的吧", "第二段还原", "第二段不用改了"]
)
def test_of_a_plan_it_lets_go_of_that_change(words):
    assert talk([PLAN, words, "可以"])[0] == [WAITS, WAITS, {"c": -2.0}]


@pytest.mark.parametrize(
    "words",
    ["不改了", "不改了，谢谢", "撤销", "取消", "还是原来的好", "都不改了", "全部取消", "不用改了", "声音改回去"],
)
def test_a_plan_is_let_go_of(words):
    out, state = talk([PLAN, words, "可以"])
    assert out == [WAITS, ASKS, ASKS] and question(state).startswith("好，作品保持现在这一版")


def test_a_question_about_one_change_leaves_the_others_unless_all_are_named():
    first, clips = "第一段改成1.5倍速，第二段也加速，第三段降3dB", {"b": {"speed": "2"}}
    assert talk([first, "第二段还是原来的吧"], **clips)[0][1] == {"a": "3/2", "c": -3.0}
    out, state = talk([first, "都不改了"], **clips)
    assert out[1] == ASKS and question(state).startswith("好，作品保持现在这一版")
    out, state = talk([first, "不改了"], **clips)  # that one, or all three?
    assert out[1] == ASKS and "仍然要改成 1.5 倍速吗" in question(state)


def test_the_kind_of_change_that_is_named_is_the_one_that_goes_back():
    both = "第二段降3dB，第三段改成1.5倍速"
    assert talk([both, "取消第二段的降音"])[0][-1] == {"b": 3.0}
    out, state = talk([both, "取消第二段的加速"])
    assert out[-1] == ASKS and "没有改过第2段的速度" in question(state)
    assert talk([TWO, "第二段取消"])[0][-1] is None  # may be about the clip itself


@pytest.mark.parametrize(
    ("words", "left"),
    [
        ("第二段速度改回去", {"b": -3.0, "c": -6.0}),
        ("第二段加速取消", {"b": -3.0, "c": -6.0}),
        ("第二段音量改回去", {"b": "3/2", "c": -6.0}),
        ("第二段原声改回去", {"b": "3/2", "c": -6.0}),
        ("第二段改回去", {"c": -6.0}),
        ("第二段变速取消，第三段再降3dB", {"b": -3.0, "c": -9.0}),
    ],
)
def test_the_kind_is_kept_while_the_change_is_only_planned(words, left):
    plan = "第二段降3dB，第二段改成1.5倍速，第三段降6dB，先给方案"
    assert talk([plan, words, "可以"])[0][-1] == left


def test_going_back_a_version_asks_for_no_footage():
    for words in ("撤销", "恢复到上一版", "恢复到第1版"):
        assert talk([TWO, words])[0][-1] == "PLAN_TEMPLATE_UNAVAILABLE"
