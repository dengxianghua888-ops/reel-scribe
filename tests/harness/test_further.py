"""Wishes that only the change before them makes plain: "再降一点", "降太多了", "不够", and "直接改" beside a change."""

import pytest
from test_going_on import BEDS, MUSIC_OVER_ALL, NARRATIONS, talk

from harness.intent import further, session

DONE = "第三段降3dB"
WAITS = "PLAN_NOTHING_TO_RENDER"


def last(turns, **more):
    out, state = talk(turns, **more)
    return out[-1], state.turns[-1]["spec"]


def why(spec):
    return [row["why"] for row in spec["assumptions"]]


@pytest.mark.parametrize(
    "words",
    "再降一点 多降一点 降多一点 再多降一点 再低一点 再压低一点 稍微再降一点 再往下降一点 还是太大声 还是有点大 不够 还不够 "
    "降得还不够 降少了 第三段再降一点 第三段还是太大声 再降一点吧 再降一点，谢谢".split(),
)
def test_it_goes_on_the_way_it_went(words):
    done, spec = last([DONE, words])
    assert done == {"c": -3.0}
    assert spec["query"] == words
    assert "上一轮增益（dB）是 -3，按默认步长调到 -6（相对同一基线）" in why(spec)


@pytest.mark.parametrize("words", ["再升一点", "再高一点", "再提高一点", "还是太小声"])
def test_it_goes_the_other_way_when_that_is_said(words):
    assert last([DONE, words])[0] == {"c": 3.0}


@pytest.mark.parametrize("words", "少降一点 降少一点 降太多了 降多了 降得有点多 有点过了 太过了 第三段少降一点".split())
def test_less_of_a_small_change_is_half_of_it(words):
    done, spec = last([DONE, words])
    assert done == {"c": 1.5}
    said = words.replace("第三段", "第3段")
    assert f"“{said}”没说少多少，先按“第3段再升1.5dB”算；要多少可以直接说数字" in why(spec)


def test_less_of_a_big_change_is_a_step():
    assert last(["第三段降9dB", "降太多了"])[0] == {"c": 3.0}
    assert last([DONE, "再降一点", "少降一点"])[0] == {"c": 3.0}
    assert last(["第三段升2dB", "太过了"])[0] == {"c": -1.0}


def test_each_clip_gets_less_of_what_it_had():
    assert last(["第二段降3dB，第三段降6dB", "少降一点"])[0] == {"b": 1.5, "c": 3.0}
    assert last(["第二段和第三段降4dB", "第二段少降一点"])[0] == {"b": 2.0}
    assert last(["最后一段降3dB", "降太多了"])[0] == {"c": 1.5}


@pytest.mark.parametrize(
    ("before", "words", "tracks", "done"),
    [
        ("音乐降3dB", "音乐降太多了", MUSIC_OVER_ALL, {"music": -0.5}),
        ("音乐降3dB", "降太多了", MUSIC_OVER_ALL, {"music": -0.5}),
        ("音轨 bed 降3dB", "少降一点", BEDS, {"bed": -0.5}),
        ("第三段旁白降3dB", "少降一点", NARRATIONS, {"voice-c": -0.5}),
        ("整体降3dB", "少降一点", MUSIC_OVER_ALL, {"a": 1.5, "b": 1.5, "c": 1.5, "music": -0.5}),
    ],
)
def test_so_does_a_sound_of_its_own(before, words, tracks, done):  # the tracks are at -2 dB at first
    assert last([before, words], tracks=tracks)[0] == done


@pytest.mark.parametrize("words", ["原声变化不大", "原声降多了", "原声少降了1dB", "原声降多了1dB", "原声还不够"])
@pytest.mark.parametrize(
    "before", ["每段旁白降3dB", "每段音乐降3dB", "每段旁白和音乐降3dB", "每段音乐降3dB，第一段降2dB"]
)
def test_what_is_said_of_a_sound_that_did_not_change_changes_nothing(before, words):
    done, state = talk([before, words], {**MUSIC_OVER_ALL, **NARRATIONS})
    assert not isinstance(done[-1], dict)
    planned, state = talk([f"{before}，先给方案", words, "可以"], {**MUSIC_OVER_ALL, **NARRATIONS})
    assert not isinstance(planned[-1], dict) or not {"a", "b", "c"} & planned[-1].keys() - done[0].keys()


@pytest.mark.parametrize("before", ["每段降3dB", "每段原声降3dB", "原声降3dB", "整体降3dB"])
def test_the_own_sound_of_every_clip_may_have_changed(before):
    done = talk([before, "原声降多了"], {**MUSIC_OVER_ALL, **NARRATIONS})[0]
    assert done[-1] == {"a": 1.5, "b": 1.5, "c": 1.5}


@pytest.mark.parametrize("sound", ["声音", "音量", "不过声音"])
@pytest.mark.parametrize(
    ("before", "done"),
    [
        ("第二段降3dB", {"b": -2.0}),
        ("前两段降3dB", {"a": -2.0, "b": -2.0}),
        ("音乐降3dB", {"music": -4.0}),
        ("原声降3dB", {"a": -2.0, "b": -2.0, "c": -2.0}),
    ],
)
def test_how_much_too_much_is_said_of_what_the_plan_changes(before, done, sound):
    turns = [f"{before}，先给方案", f"{sound}降多了1dB", "可以"]
    assert talk(turns, {**MUSIC_OVER_ALL, **NARRATIONS})[0][-1] == done
    turns[1] = f"{sound}少降了1dB"
    assert talk(turns, {**MUSIC_OVER_ALL, **NARRATIONS})[0][-1] == {what: level - 2 for what, level in done.items()}


@pytest.mark.parametrize("words", ["整条音乐再降3dB", "整首音乐再降3dB", "音乐再降3dB"])
def test_a_whole_sound_may_go_on(words):
    assert last(["音乐降1dB", words], tracks=MUSIC_OVER_ALL)[0] == {"music": -5.0}


def test_a_track_by_its_name_may_go_on():
    assert last(["音轨 bed 降1dB", "音轨 bed 再降3dB"], tracks=BEDS)[0] == {"bed": -5.0}


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("再降一点", {"c": -6.0}),
        ("还是太大声", {"c": -6.0}),
        ("少降一点", {"c": -1.5}),
        ("再降一点，第二段降1dB", {"b": -1.0, "c": -6.0}),
        ("第二段再升一点", {"b": 3.0, "c": -3.0}),
    ],
)
def test_a_plan_takes_it_in(words, done):
    out = talk([DONE + "，先给方案", words, "可以"])[0]
    assert out[1:] == [WAITS, done]


def test_a_plan_with_several_clips_takes_it_in():
    assert last(["第二段降3dB，第三段降6dB，先给方案", "少降一点", "可以"])[0] == {"b": -1.5, "c": -3.0}


@pytest.mark.parametrize(
    ("before", "words", "speed"),
    [
        ("第三段加速到1.5倍", "还是太快", "5/4"),
        ("第三段加速到1.5倍", "还是太慢", "7/4"),
        ("第三段加速到1.5倍", "不够", "7/4"),
        ("第三段加速到1.5倍", "太过了", "5/4"),
        ("第三段加速到1.2倍", "太过了", "11/10"),
        ("第三段放慢到0.8倍", "太过了", "9/10"),
        ("第三段放慢到0.8倍", "不够", "11/20"),
        ("第三段加速到1.5倍", "速度再降一点", "5/4"),
    ],
)
def test_a_speed_goes_on_too(before, words, speed):
    assert last([before, words])[0] == {"c": speed}


@pytest.mark.parametrize(
    ("before", "words"),
    [
        (DONE, "亮度再降一点"),  # another matter
        (DONE, "还是太快"),
        (DONE, "第二段少降一点"),  # that one did not change
        ("第三段升2dB", "降太多了"),  # nor did this one go down
        ("第二段降3dB，第三段升2dB", "太过了"),  # which way?
        ("第三段降3dB，第二段加速到1.5倍", "再降一点"),
        ("第三段加速到1.5倍", "还是太大声"),
    ],
)
def test_nothing_is_done_where_it_fits_no_change(before, words):
    assert not isinstance(last([before, words])[0], dict)


@pytest.mark.parametrize("words", ["不要再降一点", "别再降了", "把字幕改成“再降一点”"])
def test_words_that_ask_for_no_such_thing_stay(words):
    assert further.in_words(words, [{"gain_db": -3.0, "segment": {"index": 3}}]) == (words, [])


def test_nothing_goes_on_from_what_was_taken_back():
    state = session.Session(work_exists=True)
    state.compile("再降一点")
    assert state.turns[-1]["spec"]["query"] == "再降一点"
    assert not isinstance(talk([DONE, "撤销", "再降一点"])[0][-1], dict)


NOW = "直接改 马上改 立刻改 现在就改 就这么改 不用问我 不用问我了 不用给方案 不用给我方案 不用方案，直接改 不用确认 直接改吧 开始吧".split()


@pytest.mark.parametrize("words", NOW)
def test_a_change_may_say_that_it_is_to_be_done_at_once(words):
    done, spec = last([f"第三段降1dB，{words}"])
    assert (done, spec["delivery_mode"], spec["query"]) == ({"c": -1.0}, "REVISION", f"第三段降1dB，{words}")
    assert last(["第二段降3dB，先给方案", f"第三段降1dB，{words}"])[0] == {"b": -3.0, "c": -1.0}
    done, spec = last([DONE, f"再小声一点，{words}"])
    assert done == {"c": -3.0}
    assert "没看出这句要改什么，没有处理；要改的话请单独说" not in why(spec)


@pytest.mark.parametrize("words", ["不用问我", "马上改", "现在就改", "不用方案，直接改"])
def test_so_may_a_yes(words):
    assert last(["第二段降3dB，先给方案", words])[0] == {"b": -3.0}


@pytest.mark.parametrize("words", ["不用给方案", "不要方案了", "别给方案"])
def test_no_plan_alone_may_call_it_off(words):
    assert not isinstance(last(["第二段降3dB，先给方案", words])[0], dict)


@pytest.mark.parametrize("words", ["第三段降1dB，别直接改", "第三段降1dB，不要马上改", "第三段降1dB，先别改"])
def test_a_change_that_is_not_to_be_done_at_once_is_not(words):
    assert not isinstance(last([words])[0], dict)


@pytest.mark.parametrize(
    ("turns", "speed"),
    [
        (["第三段放慢到1.5倍速", "不够"], "5/4"),  # it ran at more than that
        (["第三段放慢到1.5倍速", "太过了"], "7/4"),
        (["slow down clip 3 to 1.5x", "不够"], "5/4"),
        (["第三段2倍速", "第三段1.5倍速", "不够"], "5/4"),
        (["第三段2倍速", "第三段1.5倍速", "太过了"], "7/4"),
        (["第三段加速到1.5倍", "再快一点", "太过了"], "13/8"),  # half of the last step
        (["第三段加速到1.5倍", "还是太快", "不够"], "1"),
        (["第三段放慢到0.8倍，先给方案", "可以", "太过了"], "9/10"),
        (["第三段1.5倍速", "不够快"], "7/4"),
    ],
)
def test_which_way_a_speed_went_is_told_by_the_words_and_the_speed_before(turns, speed):
    assert last(turns)[0] == {"c": speed}


@pytest.mark.parametrize(
    "turns",
    [
        ["第三段1.5倍速", "不够"],  # faster than 1, or slower than 2?
        ["第三段1.5倍速", "太过了"],
        ["第三段放慢到0.8倍，先给方案", "不对，改成1.2倍速", "可以", "不够"],
        ["每段1.2倍速", "第三段1.1倍速", "不够"],
        ["第二段加速到1.5倍，第三段放慢到0.8倍", "太过了"],
    ],
)
def test_which_way_a_speed_went_is_not_guessed(turns):
    assert not isinstance(last(turns)[0], dict)
