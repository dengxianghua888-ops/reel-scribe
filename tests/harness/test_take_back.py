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


PLAN = "第二段降3dB，先给方案"
CLASHES = ["整体降1dB", "每一段都降1dB", "前两段降1dB", "声音小一点", "除了第三段都降1dB"]


@pytest.mark.parametrize("words", [f"第二段不改了，{more}" for more in CLASHES] + ["整体降1dB，第二段不改了"])
def test_a_clip_taken_back_and_changed_among_others_is_asked_about(words):
    for first, clips in ((THREE, FAST), (PLAN, {})):
        out, state = talk([first, words, "可以"], **clips)
        assert out[1:] == ["PLAN_BLOCKED_BY_QUESTION"] * 2, first  # a yes does not say which of the two is meant
        assert "第2段不改了，其他段降3dB" in question(state)
    assert talk([PLAN, words, "第二段不改了，其他段降3dB", "可以"])[0][-1] == {"a": -3.0, "c": -3.0}


def test_only_one_clip_and_more_than_that_clip_is_asked_about():
    for words in ("只改第一段，整体降1dB", "只改第一段，前两段降1dB", "除了第三段都降1dB，只改第一段"):
        out, state = after(words)
        assert out == "PLAN_BLOCKED_BY_QUESTION" and "请说“只改第1段”" in question(state)
        assert after(words, "只改第一段")[0] == A
    assert after("只改第三段，其他段降1dB")[0] == {"a": -1.0, "b": -1.0, "c": -3.0}
    # clips that are named besides are another wish, and nothing of it is about the one that is left
    assert after("只改第三段，第一段到第二段降1dB")[0] == {"a": -1.0, "b": -1.0, "c": -3.0}


def test_clips_counted_from_the_end_are_checked_against_the_work():
    assert talk([PLAN, "第二段不改了，后两段降1dB", "可以"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    assert after("第二段不改了，后两段降1dB", first="第一段改成1.5倍速，第二段也加速")[0] == "PLAN_CONTRADICTS_FREEZE"
    assert talk(["第一段降3dB，先给方案", "第一段不改了，后两段降1dB", "可以"])[0][-1] == {"b": -1.0, "c": -1.0}


TWO = "第一段降3dB，第二段降3dB，先给方案"


@pytest.mark.parametrize("more", ["倒数第二段和最后一段降1dB", "倒数第二段降1dB", "后两段降1dB"])
def test_a_clip_taken_back_is_not_changed_under_another_name(more):
    """The Work has three clips, so the last but one is the second."""
    out, state = talk([TWO, f"第二段不改了，{more}", "可以"])
    assert out[-1] == "PLAN_CONTRADICTS_FREEZE"


def test_a_clip_is_left_alone_after_a_withdrawal_for_that_request_only():
    taken = [TWO, "第二段不改了，最后一段降1dB"]
    out = talk([*taken, "可以", "第二段降2dB"])[0]
    assert out[2:] == [{"a": -3.0, "c": -1.0}, {"b": -2.0}]
    assert talk([*taken, "第二段降2dB", "可以"])[0][-1] == {"a": -3.0, "b": -2.0, "c": -1.0}
    # what they said themselves stays
    assert talk([TWO, "第二段别动，最后一段降1dB", "可以", "第二段降2dB"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"
    assert talk(["第二段别动", *taken, "可以", "第二段降2dB"])[0][-1] == "PLAN_CONTRADICTS_FREEZE"


ALIKE = ["第二段降3dB", "第一段和第二段和第三段旁白也一样"]


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ([], {"a": -3.0, "c": -3.0}),
        (["第三段不改了"], {"a": -3.0}),
        (["只改第一段和第二段"], {"a": -3.0}),
        (["第一段不改了"], {"c": -3.0}),
        (["第三段不改了", "第二段不改了"], {"a": -3.0}),
    ],
)
def test_a_clip_that_had_the_change_does_not_get_it_twice_after_a_withdrawal(words, done):
    out, _ = talk([*ALIKE, *words, "可以"])
    assert (out[0], out[-1]) == ({"b": -3.0}, done)


def test_the_other_clips_are_the_ones_without_the_clip_taken_back():
    assert (
        after("第二段和第三段不改了，其他段降2dB")[1]
        .turns[-1]["spec"]["query"]
        .endswith("除了第2段、第3段,其他段降2dB")
    )
    assert talk([PLAN, "第二段不改了，其他段降2dB", "可以"])[0][-1] == {"a": -2.0, "c": -2.0}
    assert talk([PLAN, "第二段不改了，整条音乐降1dB", "可以"], REACHES)[0][-1] == {"music": -3.0}


def test_a_clip_left_alone_is_kept_out_of_a_change_of_everything():
    for words in ("第二段别动，整体降1dB", "整体降1dB，第二段别动", "第二段别动，声音降1dB"):
        assert talk([PLAN, words, "可以"])[0][1:] == ["PLAN_NOTHING_TO_RENDER", {"a": -1.0, "c": -1.0}], words


@pytest.mark.parametrize("first", ["第一段改成1.5倍速，第二段也加速", "第三段旁白降3dB"])
def test_the_whole_work_is_more_than_the_clip_that_was_asked_about(first):
    everything = dict.fromkeys("abc", -1.0)
    for words, done in (
        ("整体降1dB", everything),
        ("全片降1dB", everything),
        ("第一段别动，整体降1dB", {"b": -1.0, "c": -1.0}),
    ):
        out, state = talk([first, words], **FAST)
        assert out[-1] == done, words
        assert [note["field"] for note in state.turns[-1]["spec"]["assumptions"]] == ["earlier_request"]
    assert talk(["第二段音乐降3dB", "整体降1dB"], REACHES)[0][-1] == {"music": -3.0}  # "要整条音乐一起改吗？"


@pytest.mark.parametrize("words", ["可以，第三段降6dB", "第三段降6dB", "第三段不改了", "好的，就这样", "不要"])
def test_what_is_not_cleared_up_is_not_done_because_of_something_else(words):
    for first, clips in ((THREE, FAST), ("第二段降3dB，第三段降2dB，先给方案", {})):
        out, state = talk([first, "第二段不要了", words, "可以"], **clips)
        assert out[1:] == ["PLAN_BLOCKED_BY_QUESTION"] * 3 and "把第2段删掉" in question(state)
        told = state.turns[2]["spec"]["ask"]["question"]
        assert ("刚才这句还没有算进去" in told) == ("第三段" in words)
    assert after("第二段不要了", words, "第二段不改了")[0] == A | C


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("第三段不改了", {"a": -3.0}),
        ("只改第三段", {"c": -3.0}),
        ("第三段别动", {"a": -3.0}),
        ("第一段和第三段不改了", None),  # which clips are left takes the work to tell: there is none
    ],
)
def test_all_but_one_clip_is_cut_down(words, done):
    out = talk(["除了第二段，其他段都降3dB，先给方案", words, "可以"])[0]
    assert out[-1] == done if done else not isinstance(out[-1], dict)


def test_only_the_clip_that_was_left_out_does_not_mean_the_others():
    plan = "除了第二段，其他段降3dB，第三段改成1.5倍速，先给方案"
    assert not any(isinstance(row, dict) for row in talk([plan, "只改第二段", "可以"])[0])


@pytest.mark.parametrize("words", ["取消第二段的加速", "第二段的变速算了", "第二段不加速了", "跳过第二段的提速"])
def test_the_speed_of_a_clip_is_taken_back_without_its_level(words):
    plan = "第二段降3dB，第二段改成1.5倍速，第三段降6dB，先给方案"
    assert talk([plan, words, "可以"])[0][-1] == {"b": -3.0, "c": -6.0}


@pytest.mark.parametrize("words", ["取消第二段的降音", "取消第二段的音量调整", "第二段不降了"])
def test_the_level_of_a_clip_is_taken_back_without_its_speed(words):
    plan = "第二段降3dB，第二段改成1.5倍速，第三段降6dB，先给方案"
    assert talk([plan, words, "可以"])[0][-1] == {"b": "3/2", "c": -6.0}


ONE_HALF = [
    ("第二段和第三段只把画面改成1.5倍速", "PLAN_PICTURE_SPEED_NOT_SEPARATE"),
    ("第二段和第三段画面单独改成1.5倍速", "PLAN_PICTURE_SPEED_NOT_SEPARATE"),
    ("第二段和第三段声音改成1.5倍速", "PLAN_SOUND_SPEED_NOT_SEPARATE"),
    ("第二段和第三段人声改成1.5倍速", "PLAN_SOUND_SPEED_NOT_SEPARATE"),
    ("第二段和第三段字幕降3dB", "PLAN_TARGET_NOT_A_CLIP"),
]


@pytest.mark.parametrize(("first", "asks"), ONE_HALF)
@pytest.mark.parametrize("words", ["第三段不改了", "只改第二段", "不对，第一段", "不对，{other}", "改成{other}"])
def test_only_the_picture_or_the_sound_stays_only_that_when_a_request_is_said_again(first, asks, words):
    words = words.format(other="2倍速" if "倍" in first else "降5dB").replace("改成降", "降")
    assert talk([first, words])[0] == [asks, asks]
    assert talk([f"{first}，先给方案", words, "可以"])[0][-1] == asks


@pytest.mark.parametrize(
    ("first", "asks"),
    [
        ("只把画面改成1.5倍速", "PLAN_PICTURE_SPEED_NOT_SEPARATE"),
        ("声音单独改成1.5倍速", "PLAN_SOUND_SPEED_NOT_SEPARATE"),
        ("字幕降3dB", "PLAN_TARGET_NOT_A_CLIP"),
    ],
)
def test_it_stays_so_when_the_clip_is_named_afterwards(first, asks):
    assert talk([first, "第二段"])[0][-1] == asks


def test_a_yes_to_both_halves_and_words_for_both_change_the_whole_clip():
    first = "第二段和第三段只把画面改成1.5倍速"
    assert talk([first, "可以"])[0][-1] == {"b": "3/2", "c": "3/2"}
    assert talk([first, "第三段不改了", "可以"])[0][-1] == {"b": "3/2"}
    for both in ("第二段画面和声音都改成1.5倍速", "第二段人声和画面一起改成1.5倍速"):
        assert talk([f"{both}，第三段降3dB，先给方案", "第三段不改了", "可以"])[0][-1] == {"b": "3/2"}
