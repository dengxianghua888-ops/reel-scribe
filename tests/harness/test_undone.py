"""A change that is already in the work is taken back: the values are those from before, and nothing else changes."""

import pytest
from test_going_on import NARRATIONS, question, talk
from test_short_answers import MUSIC_OVER_ALL, told

from harness.intent import session, undone

TWO = "第二段降3dB，第三段降2dB"
ASKS, WHOLE = "PLAN_BLOCKED_BY_QUESTION", {"version": "previous"}
WAITS = "PLAN_NOTHING_TO_RENDER"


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
        *["第二段的改动不要了", "恢复第二段原来的音量", "第二段恢复到最初的样子"],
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
        *[(TWO, words) for words in ("全部撤销", "统统改回去", "全都改回去", "全部取消", "所有的改动都不要了")],
        *[(TWO, words) for words in ("把刚才的改动全部撤销", "一切恢复原样", "全部撤回来", "麻烦全部撤销一下")],
        *[(TWO, words) for words in ("undo everything", "undo all the changes", "revert all", "reset everything")],
        ("第二段改成1.5倍速", "第二段改回去"),  # what the speed was only the versions tell, and nothing else changed
        ("第二段改成1.5倍速", "速度改回去"),
        *[("第二段改成1.5倍速", words) for words in ("取消第二段的加速", "第二段加速取消", "取消第二段的变速")],
        *[("第二段改成1.5倍速", words) for words in ("恢复第二段原来的速度", "第二段恢复原速", "第二段改回原速")],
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
        ("最后一段降3dB", "第三段改回去"),
    ],
)
def test_what_only_the_work_tells_is_left_to_the_agent(first, words):
    out, state = talk([first, words])
    assert out[1] is None and last(state) == [("raven-local-revision", {})]
    assert "恢复原样" in state.turns[-1]["spec"]["normalized"]


@pytest.mark.parametrize(
    "words",
    [
        *["都改回去", "全部改回去", "都撤销", "撤销所有改动", "取消全部", "整体改回去", "全部恢复原样"],
        *["声音改回去", "声音都改回去", "原声改回去", "取消音量的改动"],
    ],
)
def test_it_is_asked_how_far_to_go_back_when_all_of_it_is_more_than_the_last_change(words):
    assert last(talk(["第一段降2dB，第三段降1dB", words])[1]) == [("work-version", {"version": "previous"})]
    out, state = talk(["第一段降2dB", "第三段降1dB", words])
    assert out[-1] == ASKS and question(state) == undone.WHICH_VERSION


def test_the_sound_goes_back_when_only_the_speed_was_changed_before():
    assert last(talk(["第一段改成1.5倍速", "第三段降1dB", "声音改回去"])[1]) == [
        ("work-version", {"version": "previous"})
    ]


def test_it_is_asked_how_far_to_go_back_when_a_clip_was_changed_more_than_once():
    out, state = talk(["第二段降3dB", "第二段再降2dB", "第二段改回去"])
    assert out[-1] == ASKS and "“第2段升2dB”" in question(state) and "“第2段升5dB”" in question(state)
    out, state = talk(["整体降2dB", "第二段降3dB", "第二段改回去"])
    assert out[-1] == ASKS and "“第2段升3dB”" in question(state) and "“第2段升5dB”" in question(state)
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


@pytest.mark.parametrize(
    ("words", "done"),
    [
        (["第二段改回去", "第三段也一样"], {"c": 2.0}),  # by its own step, not by that of the 2nd
        (["第二段改回去", "还有第三段"], {"c": 2.0}),
        (["第二段改回去", "其他段也一样"], {"c": 2.0}),
        (["第二段改回去", "其他的也改回去"], {"c": 2.0}),
        (["第二段改回去，第三段也一样"], {"b": 3.0, "c": 2.0}),
        (["第二段改回去，先给方案", "第三段也一样", "可以"], {"b": 3.0, "c": 2.0}),
        (["第二段改回去，先给方案", "可以", "第三段也一样"], {"c": 2.0}),
        (["除了第三段，其他段改回去"], {"b": 3.0}),
        (["除了第三段都改回去"], {"b": 3.0}),
        (["除第三段外其他段都改回去"], {"b": 3.0}),
    ],
)
def test_the_same_again_after_going_back_is_to_go_back_as_well(words, done):
    assert talk([TWO, *words])[0][-1] == done


def test_a_clip_that_was_not_changed_is_not_raised_because_another_went_back():
    out, state = talk([TWO, "第二段改回去", "第一段也一样"])
    assert out[-1] == ASKS and "没有改过第1段" in question(state)
    out, state = talk([TWO, "第二段改回去", "第三段也升"])  # by how much?
    assert out[-1] == ASKS and "“第3段改回去”" in question(state)
    out, state = talk([TWO, "第二段改回去，第一段降1dB", "第三段也一样"])  # as which of the two?
    assert out[-1] == ASKS and "不止一处" in question(state)


def test_how_to_deliver_it_may_be_said_beside():
    assert talk([TWO, "第二段改回去，先给方案"])[0][-1] == WAITS
    assert talk([TWO, "第二段改回去，先给方案", "可以"])[0][-1] == {"b": 3.0}
    assert talk([TWO, "第二段改回去，直接出片"])[0][-1] == {"b": 3.0}
    for words in ("撤销，导出", "撤销，先给方案", "恢复到上一版，导出"):
        assert last(talk([TWO, words])[1]) == [("work-version", WHOLE)], words
    assert question(talk([TWO, "不改了，导出吧"])[1]).startswith("好，作品保持现在这一版")
    out, state = talk(["第二段降3dB", "第二段再降2dB", "第二段改回去，先给方案"])
    assert out[-1] == ASKS and "“先给方案”也请一起再说一遍" in question(state)


def test_what_the_work_has_goes_back_beside_a_plan_for_other_clips():
    done = ["第三段降2dB", "第一段降3dB，先给方案"]
    assert talk([*done, "第三段改回去", "可以"])[0][1:] == [WAITS, WAITS, {"a": -3.0, "c": 2.0}]
    assert talk([*done, "第一段改回去", "可以"])[0][1:] == [WAITS, ASKS, ASKS]  # that one is only planned
    out, state = talk([*done, "第二段改回去", "可以"])
    assert out[-2:] == [ASKS, ASKS] and "没有改过第2段" in question(state)
    assert talk([*done, "第二段改回去", "第二段降1dB", "可以"])[0][-1] == {"a": -3.0, "b": -1.0}


@pytest.mark.parametrize("words", ["取消第三段", "第三段跳过", "取消第三段的改动", "第三段不改了"])
def test_it_is_asked_what_taking_back_a_clip_means_that_the_plan_leaves_alone(words):
    done = ["第三段降2dB", "第一段降3dB，先给方案", words]
    out, state = talk(done)
    assert out[-1] == ASKS and "方案里没有改第3段" in question(state)
    assert talk([*done, "可以"])[0][-1] == ASKS  # the question stays, and so does the plan
    assert talk([*done, "第三段别动", "可以"])[0][-1] == {"a": -3.0}
    assert talk([*done, "第三段改回去", "可以"])[0][-1] == {"a": -3.0, "c": 2.0}


def test_a_clip_that_was_changed_before_the_plan_is_not_changed_back_by_doubtful_words():
    alike = ["第一段降3dB", "第一段到第三段也这样改，先给方案", "取消第一段"]
    assert talk([*alike, "可以"])[0][-1] == ASKS
    assert talk([*alike, "第一段别动", "可以"])[0][-1] == {"b": -3.0, "c": -3.0}


@pytest.mark.parametrize(
    ("fixed", "free"),
    [("第二段别动", "第2段"), ("最后一段别动", "都"), ("声音别动", "声音"), ("第二段和第三段都别动", "第2段、第3段")],
)
def test_it_is_asked_before_going_back_changes_what_was_told_to_stay_since(fixed, free):
    for words in ("撤销", "撤回刚才的修改", "恢复到上一版"):
        out, state = talk([TWO, fixed, words])
        assert out[-1] == ASKS and f"请先说“{free}可以动了”" in question(state), words
        assert not state.turns[-1]["spec"]["intents"]
    assert last(talk([TWO, fixed, "撤销", f"{free}可以动了", "撤销"])[1]) == [("work-version", WHOLE)]


@pytest.mark.parametrize(
    "turns",
    [
        [TWO, "第一段别动"],
        [TWO, "字幕别动"],
        [TWO, "音乐别动"],  # the levels were those of the clips
        ["第二段别动", "第三段降2dB"],  # before the change, which left it alone
        ["第二段降3dB，第三段别动"],
        ["第二段降3dB，其他段别动"],
    ],
)
def test_what_going_back_does_not_reach_is_no_reason_to_ask(turns):
    assert last(talk([*turns, "撤销"])[1]) == [("work-version", WHOLE)]


@pytest.mark.parametrize("first", ["音轨 music 降3dB", "音乐降3dB", "背景音乐小一点"])
def test_a_track_that_is_told_to_stay_by_its_id_is_asked_about_as_well(first):
    turns = [first, "音轨 music 别动"]
    out, state = talk([*turns, "撤销"], MUSIC_OVER_ALL)
    assert out[-1] == ASKS and "请先说“音轨 music 可以动了”" in question(state)
    assert not state.turns[-1]["spec"]["intents"]
    assert last(talk([*turns, "撤销", "音轨 music 可以动了", "撤销"], MUSIC_OVER_ALL)[1]) == [("work-version", WHOLE)]


def test_a_track_that_the_change_did_not_reach_is_no_reason_to_ask():
    for turns in (
        ["第二段降3dB", "音轨 music 别动"],
        ["音轨 music 别动", "音轨 music 可以动了", "音轨 music 降3dB"],
    ):
        assert last(talk([*turns, "撤销"], MUSIC_OVER_ALL)[1]) == [("work-version", WHOLE)], turns
    assert last(talk(["第二段改成1.5倍速", "音轨 music 别动", "撤销"])[1]) == [("work-version", WHOLE)]


def test_going_back_as_the_first_thing_that_is_said():
    for words in ("撤销", "改回去", "还是原来的好"):
        assert question(talk([words])[1]) == undone.WHICH_VERSION, words


@pytest.mark.parametrize(
    "plan",
    [
        ["第二段和第三段改回去，先给方案", "第三段不改了"],
        ["第二段改回去，第三段降1dB，先给方案", "第三段不改了"],
        ["第三段降1dB，先给方案", "第二段改回去", "第三段不改了"],
    ],
)
def test_what_is_left_of_a_plan_that_takes_back_is_still_a_taking_back(plan):
    out, _ = talk(["第一段降1dB，第二段和第三段降3dB", *plan, "可以", "第一段也一样"])
    assert out[-2:] == [{"b": 3.0}, {"a": 1.0}]


@pytest.mark.parametrize(
    ("words", "asked_for"),
    [("第二段速度改回去", "第2段的速度恢复原样"), ("取消第二段的加速", "第2段的速度恢复原样")],
)
def test_only_the_kind_of_change_that_is_named_is_handed_on(words, asked_for):
    for first in ("第二段改成1.5倍速，第二段降3dB", "第二段改成1.5倍速，第三段降3dB"):
        out, state = talk([first, words])
        assert out[1] is None and state.turns[-1]["spec"]["normalized"] == asked_for


def test_the_same_again_takes_back_the_kind_that_was_named():
    done = "第二段降1dB，第三段改成1.5倍速，第三段降2dB"
    assert talk([done, "第二段音量改回去", "第三段也一样"])[0][-1] == {"c": 2.0}  # and leaves its speed
    assert talk([done, "第二段音量改回去，先给方案", "可以", "第三段也一样"])[0][-1] == {"c": 2.0}
    assert talk([done, "第二段音量改回去，第三段也一样"])[0][-1] == {"b": 1.0, "c": 2.0}
    out, state = talk([done, "第二段改回去", "第三段也一样"])  # all that was done to it
    assert out[-1] is None and state.turns[-1]["spec"]["normalized"] == "第3段恢复原样"


def restored(turns):
    """``talk`` where the agent brings back the version that is asked for as well."""
    state = session.Session(work_exists=True)
    for words in turns:
        done, _ = told(state, words, {})
        rows = state.turns[-1]["spec"]["intents"]
        if done or (rows and all(row["target"] == "work-version" for row in rows)):
            state.delivered()
    return state


@pytest.mark.parametrize(
    ("back", "again", "asked_for"),
    [
        *[
            (words, "第二段也一样", "第2段的音量恢复原样")
            for words in [
                "音量改回去",
                "声音改回去",
                "整体音量改回去",
                "撤回全部音量",
                "恢复到原来的音量",
                "取消音量的改动",
            ]
        ],
        ("音量改回去", "第一段和第二段也一样", "第1段、第2段的音量恢复原样"),
        ("音量改回去", "第二段的改动也一样", "第2段的音量恢复原样"),
        ("音量改回去", "其他段也一样", "除了第3段以外的各段的音量恢复原样"),
        ("音量改回去", "第二段的速度也一样", "第2段的速度恢复原样"),  # it is named after all
        ("原声改回去", "第二段也一样", "第2段原声的音量恢复原样"),
        ("第三段改回去", "第二段也一样", "第2段恢复原样"),
        ("撤销", "第二段也一样", "第2段恢复原样"),
        ("撤销", "其他段也一样", "除了第3段以外的各段恢复原样"),
    ],
)
def test_the_same_again_takes_back_what_went_back_without_a_clip(back, again, asked_for):
    spec = restored(["第二段改成1.5倍速", "第三段降3dB", back, again]).turns[-1]["spec"]
    assert [row["target"] for row in spec["intents"]] == ["raven-local-revision"]
    assert spec["normalized"] == asked_for


@pytest.mark.parametrize("words", ["速度改回去", "整体速度改回去", "全部速度恢复原来的", "撤回全部变速"])
def test_the_same_again_takes_back_the_speed_that_went_back_without_a_clip(words):
    spec = restored(["第二段降3dB", "第三段改成1.5倍速", words, "第二段也一样"]).turns[-1]["spec"]
    assert spec["normalized"] == "第2段的速度恢复原样"


def test_it_is_told_which_kind_was_not_changed():
    out, state = talk(["第二段改成1.5倍速", "第三段降3dB", "第三段音量改回去", "第二段也一样"])
    assert out[-1] == ASKS and "没有改过第2段的音量" in question(state)


def test_the_same_again_joins_a_plan_that_takes_back_and_is_carried_on():
    done = ["第一段降1dB，第二段和第三段降3dB", "第二段改回去，先给方案", "第三段也一样", "可以"]
    assert talk([*done, "第一段也一样"])[0][-2:] == [{"b": 3.0, "c": 3.0}, {"a": 1.0}]


@pytest.mark.parametrize(
    ("words", "asked_for"),
    [
        ("除了最后一段都改回去", "除了最后1段以外的各段恢复原样"),
        ("除了最后一段，其他段都改回去", "除了最后1段,其他段都改回去"),
        ("除了最后两段都恢复原样", "除了倒数第2段到最后1段以外的各段恢复原样"),
        ("最后两段改回去", "倒数第2段到最后1段恢复原样"),
    ],
)
def test_clips_that_are_counted_from_the_end_are_for_the_work_to_tell(words, asked_for):
    out, state = talk(["第二段降3dB，第三段降2dB", words])
    assert out[1] is None and state.turns[-1]["spec"]["normalized"] == asked_for


@pytest.mark.parametrize(
    ("words", "back"),
    [
        ("前两段恢复原样", {"b": 3.0}),
        ("除了前两段都改回去", {"c": 2.0}),
        ("每段都改回去", {"b": 3.0, "c": 2.0}),
        ("取消每段的改动", {"b": 3.0, "c": 2.0}),
    ],
)
def test_several_clips_that_are_counted_go_back_each_by_its_own_step(words, back):
    assert talk(["第二段降3dB，第三段降2dB", words])[0][-1] == back


def test_every_clip_goes_back_as_far_as_is_said():
    out, state = talk(["第一段降2dB", "第三段降1dB", "每段都改回去"])
    assert out[-1] == ASKS and question(state) == undone.WHICH_VERSION
    assert talk(["第一段降2dB", "选中的片段都改回去"])[0][-1] not in ({"a": 2.0}, {"a": -2.0})


BOTH = "第二段改成1.5倍速，第二段降3dB"


@pytest.mark.parametrize(
    "words",
    ["第二段恢复到原来的音量", "第二段还是用原来的声音", "把第二段改回原来的音量", "第二段变回原来的音量，谢谢"],
)
def test_the_level_that_is_named_last_goes_back_alone(words):
    assert talk([BOTH, words])[0][-1] == {"b": 3.0}


@pytest.mark.parametrize("words", ["第二段恢复到原来的速度", "第二段用回原来的速度", "第二段回到原来的速度，可以吗"])
def test_the_speed_that_is_named_last_goes_back_alone(words):
    out, state = talk([BOTH, words])
    assert out[-1] is None and state.turns[-1]["spec"]["normalized"] == "第2段的速度恢复原样"
    left = ["第二段改成1.5倍速，第二段降3dB，先给方案", words.removesuffix("，可以吗"), "可以"]
    assert talk(left)[0][-1] == {"b": -3.0}


@pytest.mark.parametrize("words", ["恢复到原来的速度", "恢复到原来的大小", "声音恢复到原来的速度"])
def test_what_is_named_without_a_clip_is_no_word_for_all_of_the_last_change(words):
    out, state = talk([BOTH, words])
    assert out[-1] == ASKS and question(state) == undone.WHICH_VERSION


@pytest.mark.parametrize("beside", ["，导出", "，谢谢", "，先给方案", "，可以吗", "，直接出片，谢谢", "，第二段别动"])
@pytest.mark.parametrize("words", ["撤回刚才的修改", "撤销", "还是原来的好", "算了", "都不改了"])
def test_a_plan_is_let_go_of_whatever_is_said_beside_it(words, beside):
    out, state = talk(["第一段降3dB", "第二段降2dB，先给方案", words + beside, "可以"])
    assert out == [{"a": -3.0}, WAITS, ASKS, ASKS]  # and the change before it stays in the work
    assert not any(turn["spec"]["intents"] for turn in state.turns[2:])


def test_what_is_said_beside_words_that_may_mean_the_clip_is_told_to_be_left_out():
    plan, says = "第二段降3dB，第三段降2dB，先给方案", "别的改动还没有做"
    assert says in question(talk([plan, "第二段不要了，第一段降1dB"])[1])
    assert says not in question(talk([plan, "第二段不要了，导出，可以吗"])[1])
    out, _ = talk([plan, "第二段不要了，第一段降1dB", "第二段不改了", "第一段降1dB", "可以"])
    assert out[-1] == {"a": -1.0, "c": -2.0}


@pytest.mark.parametrize(
    ("levels", "speeds"),
    [
        ("整体音量改回去", "整体速度改回去"),
        ("全部声音恢复原样", "全部速度恢复原来的"),
        ("撤回全部音量", "撤回全部变速"),
    ],
)
def test_all_of_one_kind_is_not_all_of_the_last_change(levels, speeds):
    out, state = talk(["第二段改成1.5倍速，第三段降3dB", speeds])
    assert out[-1] == ASKS and question(state) == undone.WHICH_VERSION
    assert not state.turns[-1]["spec"]["intents"]
    assert talk(["第二段改成1.5倍速，第三段降3dB", levels])[0][-1] == {"c": 3.0}  # a step can be told the other way
    assert last(talk([TWO, levels])[1]) == [("work-version", WHOLE)]
    assert last(talk(["第二段改成1.5倍速", speeds])[1]) == [("work-version", WHOLE)]


MUSIC_ON_EACH = {"music_b": ("b", 0, 1), "music_c": ("c", 0, 1)}


def test_a_change_of_another_sound_beside_a_taking_back_is_a_wish_of_its_own():
    state, done = session.Session(work_exists=True), []
    for words in ("第二段降3dB，第三段降2dB", "第二段改回去，先给方案", "第二段音乐升3dB", "可以", "第三段音乐也一样"):
        done.append(told(state, words, MUSIC_ON_EACH)[0])
        if done[-1]:
            state.delivered()
    assert done[-2:] == [{"b": 3.0, "music-b": 1.0}, {"music-c": 1.0}]


def test_a_sound_under_two_names_is_one_sound_when_it_goes_back():
    out, state = talk(["第二段降3dB", "第二段音量降1dB", "第二段改回去"])
    assert out[-1] == ASKS and "一共降4dB，最近一次降1dB" in question(state)


@pytest.mark.parametrize(
    ("fixed", "free"),
    [
        ("最后一段别动", "最后一段可以动了"),
        ("最后一段别动", "最后两段可以动了"),
        ("最后两段别动", "最后两段可以动了"),
        ("第二段到最后一段别动", "第二段到最后一段可以动了"),
        ("第一段别动，最后一段别动", "最后一段可以动了"),
        ("最后一段别动", "都可以动了"),
    ],
)
def test_the_last_clip_can_be_set_free_by_its_place(fixed, free):
    two = "第二段降3dB，第三段降2dB"
    out, state = talk([two, fixed, "撤销"])
    assert out[-1] == ASKS and "你后来说过" in question(state)
    assert last(talk([two, fixed, free, "撤销"])[1]) == [("work-version", WHOLE)]


@pytest.mark.parametrize(
    ("fixed", "free"),
    [
        ("最后两段别动", "最后一段可以动了"),
        ("最后一段别动", "第一段可以动了"),
        ("第二段别动，最后一段别动", "最后一段可以动了"),
        ("第二段到最后一段别动", "最后一段可以动了"),
        ("选中的片段别动", "最后一段可以动了"),
    ],
)
def test_what_is_still_to_stay_is_asked_about_before_all_goes_back(fixed, free):
    assert talk(["第二段降3dB，第三段降2dB", fixed, free, "撤销"])[0][-1] == ASKS


@pytest.mark.parametrize(
    ("first", "words"),
    [
        ("音轨 music 降3dB", "原声改回去"),
        ("音轨 music 降3dB", "人声改回去"),
        ("除了音乐整体降3dB", "音乐改回去"),
        ("音乐音量设为-6dB，第二段降3dB", "音乐改回去"),
    ],
)
def test_one_sound_going_back_does_not_take_the_others_with_it(first, words):
    out, state = talk([first, words], MUSIC_OVER_ALL)
    assert out[-1] == ASKS and "要退回到哪一步" in question(state)


@pytest.mark.parametrize(
    ("first", "words", "done"),
    [
        ("整体降3dB", "原声改回去", {"a": 3.0, "b": 3.0, "c": 3.0}),
        ("整体降3dB", "音乐改回去", {"music": 1.0}),
        ("音乐降3dB，第二段降1dB", "音乐改回去", {"music": 1.0}),
        ("音乐降3dB，第二段降1dB", "原声恢复到原来的音量", {"b": 1.0}),
        ("第二段降3dB，第二段改成1.5倍速", "用回原来的音量", {"b": 3.0}),
    ],
)
def test_the_levels_of_one_sound_go_back_by_as_much_as_they_were_changed(first, words, done):
    assert talk([first, words], MUSIC_OVER_ALL if "倍速" not in first else None)[0][-1] == done


@pytest.mark.parametrize(
    ("words", "back"),
    [
        ("第二段音量不改了", "第2段的音量改回去"),
        ("第二段速度不改了", "第2段的速度改回去"),
        ("音量不改了", "音量改回去"),
    ],
)
def test_the_way_back_that_is_offered_is_of_the_kind_that_was_named(words, back):
    both = "第二段改成1.5倍速，第二段降3dB"
    out, state = talk([both, words])
    assert out[-1] == ASKS and f"请说“{back}”" in question(state)
    assert last(talk([both, words, back])[1]) != [("work-version", WHOLE)]


def test_a_kind_that_was_not_changed_is_not_offered_to_go_back():
    level, speed = "第二段降3dB", "第二段改成1.5倍速"
    turns = [[speed, "第二段音量不改了"], [speed, "音量不改了"], [speed, "音量不降了"]]
    turns += [[level, words] for words in ("速度不改了", "速度不降了", "速度不加速了")]
    for told in turns:
        out, state = talk(told)
        assert out[-1] == ASKS and "作品保持现在这一版" in question(state), told


@pytest.mark.parametrize(
    ("first", "words", "back"),
    [
        ("第二段改成0.5倍速", "速度不降了", "撤回刚才的修改"),
        ("第二段改成0.5倍速", "第二段速度不降了", "第2段的速度改回去"),
        ("第二段改成1.5倍速，第三段降3dB", "速度不升了", "速度改回去"),
        ("第二段降3dB", "音量不降了", "撤回刚才的修改"),
        ("第二段降3dB", "声音不加速了", "撤回刚才的修改"),  # of the level, or of a speed there is none of?
        ("第二段改成1.5倍速", "音量不加速了", "撤回刚才的修改"),
    ],
)
def test_what_goes_up_or_down_is_of_the_kind_that_is_named(first, words, back):
    out, state = talk([first, words])
    assert out[-1] == ASKS and f"请说“{back}”" in question(state)


@pytest.mark.parametrize(
    ("first", "fixed", "asks"),
    [
        ("第二段降3dB", "字幕以外都别动", True),
        ("第二段降3dB", "画面以外都别动", True),
        ("第二段降3dB", "旁白以外都别动", True),
        ("第二段降3dB", "声音以外都别动", False),
        ("第二段降3dB", "原声以外都别动", False),
        ("第二段改成1.5倍速", "声音以外都别动", True),
        ("背景音乐降3dB", "音乐以外都别动", False),
        ("背景音乐降3dB", "原声以外都别动", True),
        ("整体降3dB", "音乐以外都别动", True),
    ],
)
def test_nothing_goes_back_where_all_but_something_else_is_to_stay_since(first, fixed, asks):
    tracks = None if "倍速" in first else MUSIC_OVER_ALL  # music over all of it would be longer than the work
    out, state = talk([first, fixed, "撤销"], tracks)
    assert (out[-1] == ASKS and "你后来说过“除了" in question(state)) is asks
    assert (last(state) == [("work-version", WHOLE)]) is not asks
    free = talk([first, fixed, "都可以动了", "撤销"], tracks)[1]
    assert last(free) == [("work-version", WHOLE)]


def test_what_was_let_change_before_the_last_change_does_not_stop_it():
    assert last(talk(["声音以外都别动", "第二段降3dB", "撤销"])[1]) == [("work-version", WHOLE)]


def asked_or_back(turns):
    """The question after the last of the turns, where a version that is asked for outright is gone back to."""
    state = session.Session(work_exists=True)
    for words in turns:
        spec = state.compile(words)
        done = spec["delivery_mode"] != "PLAN" and not spec["ask"] and spec["intents"]
        if done:
            state.delivered()
    return spec["ask"] and spec["ask"]["question"], last(state)


@pytest.mark.parametrize("undo", ["撤销，先给方案", "恢复到上一版，先给方案"])
def test_a_plan_to_go_back_is_not_carried_out_against_what_was_told_to_stay_since(undo):
    for fixed, free in (("第二段别动", "第二段可以动了"), ("字幕以外都别动", "都可以动了")):
        for yes in ("可以", "就这么改", "导出"):
            question, _ = asked_or_back(["第二段降3dB", undo, fixed, yes])
            assert "你后来说过" in question, (fixed, yes)
        done = asked_or_back(["第二段降3dB", undo, fixed, "可以", free, "撤销"])  # what the question asks for
        assert done == (None, [("work-version", WHOLE)])
    for turns in ([], ["第三段别动"], ["声音以外都别动"]):
        assert asked_or_back(["第二段降3dB", undo, *turns, "可以"]) == (None, [("work-version", WHOLE)])


@pytest.mark.parametrize(
    ("first", "then", "since"),
    [
        ("原声别动", "第二段旁白降3dB", "旁白"),
        ("原声别动", "第二段旁白降3dB", "人声"),
        ("旁白别动", "第二段原声降3dB", "原声"),
        ("字幕别动", "第二段旁白降3dB", "旁白"),
    ],
)
def test_a_voice_that_is_to_stay_since_is_told_from_the_one_that_was_before(first, then, since):
    out, state = talk([first, then, f"{since}别动", "撤销"], NARRATIONS)
    assert out[-1] == ASKS and f"你后来说过“{since}别动”" in question(state)
    assert f"请先说“{since}可以动了”" in question(state)
    freed = talk([first, then, f"{since}别动", f"{since}可以动了", "撤销"], NARRATIONS)[1]
    assert last(freed) == [("work-version", WHOLE)]


def test_the_same_voice_told_to_stay_once_more_is_nothing_new():
    turns = ["原声别动", "第二段旁白降3dB", "原声别动", "撤销"]
    assert last(talk(turns, NARRATIONS)[1]) == [("work-version", WHOLE)]


@pytest.mark.parametrize("words", ["第三段也一样", "第三段也改回去", "第三段也一样，第一段降1dB"])
def test_a_clip_that_had_no_change_does_not_join_a_plan_to_go_back(words):
    plan = ["第二段降3dB", "第二段改回去，先给方案", words]
    out, state = talk([*plan, "可以"])
    assert out[-2:] == [ASKS, ASKS] and "没有改过第3段" in question(state)
    assert talk([*plan, "第三段升1dB", "可以"])[0][-1] == {"b": 3.0, "c": 1.0}  # what the question asks for


def test_a_clip_that_had_a_change_of_its_own_joins_a_plan_to_go_back():
    turns = ["第二段降3dB，第三段降1dB", "第二段改回去，先给方案", "第三段也一样", "可以"]
    assert talk(turns)[0][-1] == {"b": 3.0, "c": 1.0}


def test_up_as_well_as_a_plan_to_go_back_may_mean_two_things():
    out, state = talk(["第二段降3dB", "第二段改回去，先给方案", "第三段也升", "可以"])
    assert out[-2:] == [ASKS, ASKS] and "刚才那次是把改动撤回来" in question(state)


def test_a_clip_that_is_to_stay_once_more_is_since_the_change():
    """The same words before the change that they are said after again do not count for it."""
    again = ["第二段别动", "第二段可以动了", TWO, "第二段别动", "撤销"]
    out, state = talk(again)
    assert out[-1] == ASKS and "请先说“第2段可以动了”" in question(state)
    assert last(talk([*again, "第二段可以动了", "撤销"])[1]) == [("work-version", WHOLE)]
    assert last(talk(["第二段别动", "第二段可以动了", TWO, "撤销"])[1]) == [("work-version", WHOLE)]
    assert last(talk(["第一段别动", TWO, "第一段别动", "撤销"])[1]) == [("work-version", WHOLE)]


@pytest.mark.parametrize("words", ["全部撤销", "统统改回去", "所有改动都撤销", "全部取消", "undo everything"])
def test_all_of_several_turns_is_no_one_version(words):
    out, state = talk([TWO, "第一段降1dB", words])
    assert out[-1] == ASKS and question(state) == undone.WHICH_VERSION
    out, state = talk([TWO + "，先给方案", words])  # nobody has done it yet
    assert out[-1] == ASKS and "作品保持现在这一版" in question(state)


@pytest.mark.parametrize("words", ["都别改了", "全都不改了", "别改了"])
def test_leaving_all_of_it_may_mean_the_end_or_the_way_back(words):
    out, state = talk([TWO, words])
    assert out[-1] == ASKS and "还是把刚才的改动撤回来" in question(state)


@pytest.mark.parametrize("words", ["取消所有字幕", "把转场全部撤销", "所有字幕都不要了", "第二段的字幕不要了"])
def test_what_is_to_be_gone_is_no_change_taken_back(words):
    assert last(talk([TWO, words])[1]) != [("work-version", WHOLE)]


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["整体降3dB", "第二段改回去"], {"b": 3.0}),
        (["整体降3dB", "第二段改回去", "第三段也一样"], {"c": 3.0}),
        (["整体降3dB", "第二段改回去，第三段降1dB"], {"b": 3.0, "c": -1.0}),
        (["除了音乐整体降3dB", "第二段改回去"], {"b": 3.0}),
        (["音乐降3dB，第二段降1dB", "音乐改回去，第三段降1dB"], {"c": -1.0, "music": 1.0}),
        (["音乐降3dB，第二段降1dB", "音乐改回去，第二段也改回去"], {"b": 1.0, "music": 1.0}),
        (["音乐降3dB，第二段降1dB", "第二段改回去，音乐改回去"], {"b": 1.0, "music": 1.0}),
    ],
)
def test_a_part_of_a_change_for_all_of_it_goes_back(turns, done):
    assert talk(turns, MUSIC_OVER_ALL)[0][-1] == done


def test_it_is_told_that_the_music_does_not_go_back_with_one_clip():
    def left(*turns):
        rows = talk(turns, MUSIC_OVER_ALL)[1].turns[-1]["spec"]["assumptions"]
        return [row["why"] for row in rows if row["field"] == "audio_tracks"]

    assert ["没有跟着改回去" in why for why in left("整体降3dB", "第二段改回去")] == [True]
    assert left("整体降3dB", "第二段原声改回去") == left("第二段降3dB", "第二段改回去") == []
    assert left("整体降3dB", "音乐改回去") == left("整体降3dB", "撤销") == []


def test_a_kind_goes_back_beside_a_plan_for_another():
    turns = ["第二段降3dB", "第一段改成1.2倍速，先给方案", "音量改回去", "可以"]
    assert talk(turns)[0][-1] == {"a": "6/5", "b": 3.0}


def test_what_is_to_stay_of_a_clip_is_named_as_far_as_it_still_is():
    rows = [{"said": "第2段别动", "frozen": [], "frozen_all_except": [], "only": ["own", "over"]}]
    steps = [{"params": {"gain_db": -3.0, "segment": {"index": 2}}}]
    for free, named in (
        ("第2段旁白可以动了", "第2段的原声"),
        ("旁白可以动了", "第2段的原声"),
        ("第3段可以动了", "第2段的声音"),
    ):
        asked = undone.held_since([*rows, {"said": free, "frozen": [], "frozen_all_except": []}], {}, [], steps)
        assert asked and f"{named}可以动了" in asked, free
    for free in ("第2段可以动了", "第2段声音可以动了", "声音可以动了", "都可以动了"):
        assert (
            undone.held_since([*rows, {"said": free, "frozen": [], "frozen_all_except": []}], {}, [], steps) is None
        ), free


@pytest.mark.parametrize("first", [["音乐降3dB，第二段降2dB"], ["音乐降3dB", "第二段降2dB"]])
@pytest.mark.parametrize(
    "words",
    [
        *["音乐和第二段都改回去", "第二段和音乐都改回去", "第二段跟音乐恢复原样", "取消音乐和第二段的改动"],
        *["音乐改回去，第二段改回去", "音乐和第二段的原声都改回去"],
    ],
)
def test_the_music_and_a_clip_go_back_in_one_breath(first, words):
    assert talk([*first, words], MUSIC_OVER_ALL)[0][-1] == {"b": 2.0, "music": 1.0}


def test_two_sounds_and_a_list_go_back_in_one_breath():
    sounds = {**MUSIC_OVER_ALL, **NARRATIONS}
    back = {"voice-a": 1.0, "voice-b": 1.0, "voice-c": 1.0, "music": 0.0}
    assert talk(["旁白降3dB", "音乐降2dB", "旁白和音乐都改回去"], sounds)[0][-1] == back
    turns = ["音乐降3dB，第二段降2dB，第三段降1dB", "音乐、第二段和第三段都改回去"]
    assert talk(turns, MUSIC_OVER_ALL)[0][-1] == {"music": 1.0, "b": 2.0, "c": 1.0}


@pytest.mark.parametrize(
    ("words", "left"),
    [
        *[(f"{both}{gone}", {"c": -1.0}) for both in ("音乐和第二段", "第二段和音乐") for gone in ("都不改了", "取消")],
        ("第二段取消，音乐取消", {"c": -1.0}),
        ("音乐取消", {"b": -2.0, "c": -1.0}),
        ("音乐和第三段不改了", {"b": -2.0}),
        ("音乐、第二段和第三段都不改了", None),
    ],
)
def test_the_music_and_a_clip_leave_the_plan_in_one_breath(words, left):
    turns = ["音乐降3dB，第二段降2dB，第三段降1dB，先给方案", words]
    out, state = talk([*turns, "可以"], MUSIC_OVER_ALL)
    assert out[1:] == ([WAITS, left] if left else [ASKS, ASKS])
    assert left or question(state) == undone.agreement.KEPT_QUESTION


@pytest.mark.parametrize("no", ["不加", "不提", "不变", "别加", "就不加", "不加速", "不提速", "不改"])
def test_a_speed_is_let_go_of_however_it_is_said(no):
    """ "速度不加了" is neither a new pace of the whole work nor left for the agent to guess."""
    words = f"{'' if no.endswith('速') else '速度'}{no}了"
    turns = ["第二段加速到1.5倍，第三段降2dB，先给方案", words, "可以"]
    assert talk(turns)[0][1:] == [WAITS, {"c": -2.0}]
    assert talk([turns[0], f"第二段{words}", "可以"])[0][1:] == [WAITS, {"c": -2.0}]
    out, state = talk(["第二段加速到1.5倍", words])
    assert out[-1] == ASKS and question(state) == undone.END_OR_BACK.format(words, undone.LAST_VERSION)


def test_what_is_added_is_no_speed():
    """ "字幕不加了" and "不加了" tell nothing about a speed."""
    for words in ("字幕不加了", "不加了"):
        assert undone.a_kind(words) is None and not undone.each_kind(words)[1:]
    assert undone.each_kind("@小明和音乐都不改了") == ["@小明和音乐都不改了"]
    assert undone.each_kind("第二段的原声和音乐都不改了") == ["第二段的原声和音乐都不改了"]  # both of the clip?
