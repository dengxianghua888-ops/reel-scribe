"""A wish to go on beside words that hold it back, "太吵了，先别改", and beside "不对", which it does not take back."""

import time

import pytest

from harness.intent import from_now, held_back, session
from test_going_on import talk
from test_planned import EACH_SOUND

ASKS, WAITS = "PLAN_BLOCKED_BY_QUESTION", "PLAN_NOTHING_TO_RENDER"
STOPS = [
    "先别改",
    "别动了",
    "别降了",
    "别升了",
    "不用改了",
    "不要这个改动了",
    "先不动",
    "不做了",
    "算了",
    "等一下",
    "停",
]
STOPS += [
    "恢复到上一版",
    "撤回这次改动",
    "取消",
    "取消刚才的改动",
    "回退",
    "退回上一步",
    "回到刚才那版",
    "这次改动作废",
]
STOPS += ["上一步不算", "保持现状", "恢复原样", "我再想想", "先问问别人", "回头再说", "当我没说", "还是原来好"]


def question(state):
    return state.turns[-1]["spec"]["ask"]["question"]


@pytest.mark.parametrize("stop", STOPS)
def test_nothing_goes_on_beside_words_that_stop_it(stop):
    for before, wish in (("第二段降3dB", "太吵了"), ("第二段降3dB", "变化不大"), ("音乐升3dB", "太小了")):
        for words in (f"{wish}，{stop}", f"{stop}，{wish}"):
            does, state = talk([before, words], EACH_SOUND)
            assert (does[-1], question(state)) == (ASKS, held_back.HELD_QUESTION), words
    assert talk(["第二段降3dB", f"还是太大声，{stop}"], EACH_SOUND)[0][-1] == ASKS


@pytest.mark.parametrize("stop", ["先别改", "撤回这次改动", "算了", "不用改了", "恢复到上一版", "回头再说"])
def test_a_wish_in_so_many_words_is_stopped_too(stop):
    for wish in ("再降一点", "再小一点", "降多了", "降多了2dB", "再降2dB", "第三段再小一点"):
        assert talk(["第二段降3dB", f"{wish}，{stop}"], EACH_SOUND)[0][-1] == ASKS, wish


@pytest.mark.parametrize(
    "fine", ["就这样吧", "先这样", "不过没关系", "没事", "能接受", "不过可以接受", "也还行", "到此为止"]
)
def test_a_complaint_that_may_stay_keeps_the_piece(fine):
    for wish in ("有点大", "还是太大声"):
        does, state = talk(["第二段降3dB", f"{wish}，{fine}，谢谢"], EACH_SOUND)
        assert (does[-1], question(state)) == (ASKS, session.KEPT_QUESTION), wish
    for wish in ("有点大", "降多了"):
        assert talk(["第二段降3dB", f"{fine}，{wish}"], EACH_SOUND)[0][-1] == ASKS, wish
    assert not isinstance(talk(["第二段降3dB", f"第二段有点大，{fine}"], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize("beside", ["改坏了", "收工", "先听听别的", "我再听听", "你觉得呢", "来不及改", "受不了"])
def test_how_it_sounds_is_no_wish_beside_words_that_are_not_understood(beside):
    for wish in ("太吵了", "变化不大"):
        assert not isinstance(talk(["第二段降3dB", f"{wish}，{beside}"], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize(
    "beside",
    [
        "谢谢",
        "直接改",
        "导出吧",
        "麻烦了",
        "可以吗",
        "行吗",
        "老板说的",
        "帮我弄一下",
        "你看着办",
        "处理一下",
    ]
    + ["音乐别动", "其他段别动"],
)
def test_words_that_hold_nothing_back(beside):
    for words in (f"太吵了，{beside}", f"再降一点，{beside}"):
        assert talk(["第二段降3dB", words], EACH_SOUND)[0][-1] == {"b": -3.0}, words


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        ("第二段降3dB", "等等，再小一点", {"b": -3.0}),
        ("第二段降3dB", "再降一点，就这样吧", {"b": -3.0}),
        ("第二段降3dB", "再降一点，我听听", {"b": -3.0}),
        ("第二段降3dB", "别降了，再大声一点", {"b": 3.0}),
        ("音乐升3dB", "别升了，再小一点", {"music": -5.0}),
        ("第二段降3dB", "好多了，不过还是有点大", {"b": -3.0}),
    ],
)
def test_words_that_only_look_like_a_stop(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


def test_how_to_deliver_it_stops_nothing():
    for said in ("不用渲染", "先别渲染", "先别导出"):
        assert talk(["第二段降3dB", f"再降一点，{said}"], EACH_SOUND)[0][-1] == WAITS, said
    assert talk(["第二段降3dB", "再降一点，先别执行"], EACH_SOUND)[0][-1] == ASKS


def test_why_a_place_goes_back_is_no_wish_for_more():
    for why in ("太小了", "降多了", "还是太小", "变化不大"):
        for words in (f"第二段改回去，{why}", f"{why}，第二段改回去"):
            assert talk(["每段降3dB", words], EACH_SOUND)[0][-1] == {"b": 3.0}, words
        assert talk(["整体降3dB", f"音乐改回去，{why}"], EACH_SOUND)[0][-1] == {"music": 1.0}, why
        _, session = talk(["音乐降3dB", f"音乐改回去，{why}"], EACH_SOUND)
        done = session.turns[-1]["spec"]["intents"]
        assert [(row["target"], row["params"]) for row in done] == [("work-version", {"version": "previous"})], why
    assert talk(["每段降3dB", "第二段改回去，第三段降多了"], EACH_SOUND)[0][-1] == {"b": 3.0, "c": 1.5}


def test_a_question_and_what_is_over_are_no_wish():
    for words in ("太吵了？", "变化不大？", "太吵了，现在好多了", "有点大，现在刚好", "太吵了，怎么回事"):
        assert not isinstance(talk(["第二段降3dB", words], EACH_SOUND)[0][-1], dict), words
    assert talk(["第二段降3dB", "再小一点？"], EACH_SOUND)[0][-1] == {"b": -3.0}


def test_what_is_said_next_goes_on_from_the_change():
    for words, does in (("再降一点", {"b": -3.0}), ("可以", ASKS), ("第三段降1dB", {"c": -1.0})):
        assert talk(["第二段降3dB", "太吵了，先别改", words], EACH_SOUND)[0][-1] == does, words
    state = talk(["第二段降3dB", "太吵了，先别改", "可以"], EACH_SOUND)[1]
    assert question(state) == session.KEPT_QUESTION


def test_long_messages_are_read_at_once():
    began = time.perf_counter()
    for words in ("先" * 900, "都先就" * 300, "不要再继续" * 180, "上一个之前的" * 150, "这个那个" * 220 + "改"):
        assert not held_back._STOPS.fullmatch(words) and not held_back._LETS_BE.fullmatch(words)
    assert time.perf_counter() - began < 5


WRONG = ["不对，", "错了，", "改错了，", "不是这样，", "不，"]


@pytest.mark.parametrize("wrong", [*WRONG, "说错了，", "口误，"])
def test_what_was_heard_is_the_work_as_it_is_now(wrong):
    for before, words, does in (
        ("第二段降3dB", "降多了", {"b": 1.5}),
        ("第二段降3dB", "降多了2dB", {"b": 2.0}),
        ("第二段降3dB", "少降了1dB", {"b": -1.0}),
        ("第二段降3dB", "还不够", {"b": -3.0}),
        ("第二段降3dB", "再降一点", {"b": -3.0}),
        ("每段降3dB", "第二段降多了", {"b": 1.5}),
    ):
        assert talk([before, wrong + words], EACH_SOUND)[0][-1] == does, words


@pytest.mark.parametrize("wrong", WRONG)
def test_lower_still_is_no_new_value(wrong):
    for words in ("再降2dB", "第二段再降2dB", "再降2dB，谢谢"):
        assert talk(["第二段降3dB", wrong + words], EACH_SOUND)[0][-1] == {"b": -2.0}, words
    assert talk(["第二段降3dB", f"{wrong}降2dB"], EACH_SOUND)[0][-1] == {"b": 1.0}  # 2 dB and not 3
    # to be sure of "再降1dB" once said, either 2 dB more or 2 dB and not 1
    does, state = talk(["第二段降3dB", "再降1dB", f"{wrong}再降2dB"], EACH_SOUND)
    assert does[-1] == ASKS and "换成这个数" in question(state)


@pytest.mark.parametrize("wrong", ["说错了，", "我说错了，", "口误，"])
def test_what_was_said_wrong_may_be_the_number(wrong):
    for words in ("再降2dB", "第二段再降2dB"):
        does, state = talk(["第二段降3dB", wrong + words], EACH_SOUND)
        assert does[-1] == ASKS and question(state).startswith(f"“{wrong}{words}”是在"), words
        assert talk(["第二段降3dB", wrong + words, "再降2dB"], EACH_SOUND)[0][-1] == {"b": -2.0}


@pytest.mark.parametrize("wrong", ["不对", "改错了", "这版不行"])
def test_the_answer_to_what_is_wrong(wrong):
    for words, does in (("降多了", 1.5), ("降多了2dB", 2.0), ("再降2dB", -2.0), ("再降一点", -3.0), ("降2dB", 1.0)):
        assert talk(["第二段降3dB", wrong, words], EACH_SOUND)[0][-1] == {"b": does}, words
    for words in ("太小了", "太吵了", "变化不大"):  # may be of the wrong clip, or of what there was before
        assert not isinstance(talk(["第二段降3dB", wrong, words], EACH_SOUND)[0][-1], dict), words


@pytest.mark.parametrize("wrong", ["不对，", "说错了，", "不对|", "改错了|"])
def test_the_same_of_a_plan(wrong):
    for words, does in (("降多了", -1.5), ("降多了2dB", -1.0), ("再降一点", -6.0), ("降2dB", -2.0)):
        turns = ["第二段降3dB，先给方案", *f"{wrong}{words}".split("|"), "可以"]
        assert talk(turns, EACH_SOUND)[0][-1] == {"b": does}, words
    assert talk(["第二段降3dB，先给方案", *f"{wrong}第三段降2dB".split("|"), "可以"], EACH_SOUND)[0][-1] == {"c": -2.0}


def test_which_words_are_of_the_work_now():
    change = [{"gain_db": -3.0, "segment": {"index": 2, "noun": "段", "track": None}}]
    assert from_now.read("不对,再降2dB", "再降2dB", [], change, "第2段降3dB") == from_now.GOES_ON
    assert from_now.read("说错了,再降2dB", "再降2dB", [], change, "第2段降3dB") == from_now.OPEN
    assert from_now.read("不对,是第3段再降2dB", "是第3段再降2dB", [], change, "第2段降3dB") is None
    assert from_now.read("不对,第3段再降2dB", "第3段再降2dB", [], change, "第2段降3dB") is None
    assert from_now.read("不对,降2dB", "降2dB", [], change, "第2段降3dB") is None


@pytest.mark.parametrize("before", ["第二段降3dB", "每段降3dB"])
@pytest.mark.parametrize(
    "where", ["是第三段", "不过是第三段", "这次是第三段", "我说的是第三段", "就第三段", "第三段那里", "改第三段"]
)
def test_what_points_at_a_place_is_that_place(before, where):
    assert talk([before, f"再降一点，{where}"], EACH_SOUND)[0][-1] == {"c": -3.0}
    assert talk([before, f"再降2dB，{where}"], EACH_SOUND)[0][-1] == {"c": -2.0}


@pytest.mark.parametrize(
    "where", ["不是第二段", "第三段更吵", "尤其是第三段", "其他段也这样", "跟第一段一样", "最后三秒"]
)
def test_a_place_that_is_not_understood_is_asked_for(where):
    done, session = talk(["第二段降3dB", f"再降一点，{where}"], EACH_SOUND)
    assert done[-1] == ASKS
    assert "位置没看懂" in session.turns[-1]["spec"]["ask"]["question"]


@pytest.mark.parametrize("beside", ["音乐别动", "不过音乐别动", "整体不错"])
def test_a_place_that_stays_out_of_it_holds_nothing_back(beside):
    for words in (f"再降一点，{beside}", f"{beside}，再降一点"):
        assert talk(["第二段降3dB", words], EACH_SOUND)[0][-1] == {"b": -3.0}, words


def test_a_place_that_was_not_changed_may_be_denied():
    assert talk(["第二段降3dB", "再降一点，不是第三段"], EACH_SOUND)[0][-1] == {"b": -3.0}


@pytest.mark.parametrize("said", ["，，", "，", "？", "。。。", "……", "！", "  ", "~"])
@pytest.mark.parametrize("before", [["第二段降3dB"], ["第二段降3dB，先给方案"], ["第二段降3dB", "不对"]])
def test_marks_alone_change_nothing(before, said):
    """They have no clause at all, and nothing may break on them."""
    assert not isinstance(talk([*before, said], EACH_SOUND)[0][-1], dict)


def test_what_about_a_clip_of_a_plan_is_asked():
    assert talk(["每段降3dB", "第二段呢，再小一点"], EACH_SOUND)[0][-1] == {"b": -3.0}
    planned, _ = talk(["每段降3dB，先给方案", "第二段呢，再小一点", "可以"], EACH_SOUND)
    assert planned[-1] == "PLAN_SEGMENT_UNCLEAR"  # the rest of the plan would be gone with it


def test_what_a_step_is_for_is_no_place():
    assert talk(["第二段降3dB", "再降一点，让旁白突出"], EACH_SOUND)[0][-1] == {"b": -3.0}


def test_a_clip_that_is_fine_is_not_changed_with_the_others():
    for words in ("太吵了，不过第三段可以", "再降一点，不过第三段可以", "再降一点，第三段可以"):
        assert talk(["每段降3dB", words], EACH_SOUND)[0][-1] == ASKS, words
