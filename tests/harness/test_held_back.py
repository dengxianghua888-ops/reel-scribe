"""A wish to go on beside words that hold it back, "太吵了，先别改", and beside "不对", which it does not take back."""

import time

import pytest

from harness.intent import from_now, further, held_back, kept_only, session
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


def test_a_clip_of_a_plan_goes_on_from_the_plan():
    for words in ("第二段呢，再小一点", "第二段，再小一点", "再小一点，第二段"):
        assert talk(["每段降3dB", words], EACH_SOUND)[0][-1] == {"b": -3.0}, words
        planned, _ = talk(["每段降3dB，先给方案", words, "可以"], EACH_SOUND)
        assert planned[-1] == {"a": -3.0, "b": -6.0, "c": -3.0}, words  # the rest of the plan stays


def test_what_a_step_is_for_is_no_place():
    assert talk(["第二段降3dB", "再降一点，让旁白突出"], EACH_SOUND)[0][-1] == {"b": -3.0}


def test_a_clip_that_is_fine_is_not_changed_with_the_others():
    for words in ("太吵了，不过第三段可以", "再降一点，不过第三段可以", "再降一点，第三段可以"):
        assert talk(["每段降3dB", words], EACH_SOUND)[0][-1] == ASKS, words


FEELS = ("变化不大", "太吵了", "有点大", "不明显")


@pytest.mark.parametrize("feels", FEELS)
@pytest.mark.parametrize("where", ["第二段和第三段", "第三段和第二段", "前两段", "后两段", "第一到二段", "每段"])
def test_a_feeling_about_places_that_were_not_all_changed_is_no_wish_for_more(where, feels):
    for words in (f"{where}，{feels}", f"{feels}，{where}", f"{where}{feels}", f"{where}，{feels}，谢谢"):
        done, _ = talk(["第二段降3dB", words], EACH_SOUND)
        assert not isinstance(done[-1], dict), words


@pytest.mark.parametrize("words", ["前两段，变化不大", "前两段，太吵了", "变化不大，前两段"])
def test_a_range_is_not_taken_for_the_clips_that_were_changed(words):
    done, _ = talk(["第一段降3dB，第三段降2dB", words], EACH_SOUND)
    assert not isinstance(done[-1], dict)  # the 2nd was not changed, and the 3rd is not of them


@pytest.mark.parametrize("feels", ["变化不大", "不明显", "还不够"])
def test_a_feeling_about_places_that_were_all_changed_goes_on_there(feels):
    for before, where, now in (
        ("每段降3dB", "第二段和第三段", {"b": -3.0, "c": -3.0}),
        ("前两段降3dB", "前两段", {"a": -3.0, "b": -3.0}),
        ("第一段降3dB，第三段降2dB", "第三段", {"c": -3.0}),
    ):
        for words in (f"{where}，{feels}", f"{feels}，{where}"):
            done = talk([before, words], EACH_SOUND)[0][-1]
            assert {clip: by for clip, by in done.items() if by} == now, words


@pytest.mark.parametrize(
    "where, clips",
    [("前两段", "ab"), ("后两段", "bc"), ("第一到二段", "ab"), ("第一、二段", "ab"), ("第一段和第三段", "ac")],
)
@pytest.mark.parametrize("before", ["第二段降3dB", "第一段降3dB，第三段降2dB", "音乐降3dB"])
def test_a_wish_is_for_all_of_the_places_beside_it(before, where, clips):
    now = dict.fromkeys(clips, -3.0)
    for words in (f"{where}，再小一点", f"再小一点，{where}", f"太吵了，{where}再小一点", f"{where}，再小一点，谢谢"):
        assert talk([before, words], EACH_SOUND)[0][-1] == now, words


def test_two_places_each_with_a_wish_of_its_own():
    for words in ("第二段，再小一点，第三段，再大一点", "再小一点，第二段，再大一点，第三段"):
        assert talk(["每段降3dB", words], EACH_SOUND)[0][-1] == {"b": -3.0, "c": 3.0}, words


@pytest.mark.parametrize(
    "words, now",
    [
        ("第二段，再降1dB", {"a": -3.0, "b": -4.0, "c": -3.0}),
        ("前两段，再小一点", {"a": -6.0, "b": -6.0, "c": -3.0}),
        ("第二段太吵了，再小一点", {"a": -3.0, "b": -6.0, "c": -3.0}),
        ("太吵了，第二段，再小一点", {"a": -3.0, "b": -6.0, "c": -3.0}),
        ("第二段太吵了，再降1dB", {"a": -3.0, "b": -4.0, "c": -3.0}),
        ("第二段太吵了，还是太大", {"a": -3.0, "b": -6.0, "c": -3.0}),
        ("第三段有点小，降多了", {"a": -3.0, "b": -3.0, "c": -1.5}),
        ("降多了1dB，第三段有点小", {"a": -3.0, "b": -3.0, "c": -2.0}),
    ],
)
def test_a_wish_for_a_part_of_a_plan_keeps_the_rest_of_it(words, now):
    assert talk(["每段降3dB，先给方案", words, "可以"], EACH_SOUND)[0][-1] == now


@pytest.mark.parametrize("words", ["第三段，再小一点", "第三段太吵了，再小一点", "第三段呢，再小一点"])
def test_a_wish_for_another_clip_is_added_to_a_plan(words):
    assert talk(["第二段降3dB，先给方案", words, "可以"], EACH_SOUND)[0][-1] == {"b": -3.0, "c": -3.0}


@pytest.mark.parametrize("words", ["前两段，降多了1dB", "第三段降多了1dB", "前两段降多了", "第二段和第三段，降多了1dB"])
def test_too_much_of_a_change_that_was_not_made_there_is_asked_about(words):
    for turns in (["第二段降3dB", words], ["第二段降3dB，先给方案", words, "可以"]):
        assert not isinstance(talk(turns, EACH_SOUND)[0][-1], dict), turns


@pytest.mark.parametrize("says", [*FEELS, "太小了", "现在太小了", "还是太大声", "再小一点", "再降1dB", "降多了"])
@pytest.mark.parametrize("before, where", [("第二段降3dB", "第二段"), ("每段降3dB", "前两段"), ("音乐降3dB", "音乐")])
def test_a_comma_after_the_place_makes_no_difference(before, where, says):
    apart, together = (talk([before, where + mark + says], EACH_SOUND)[0][-1] for mark in ("，", ""))
    assert apart == together


@pytest.mark.parametrize("where", ["音乐和旁白", "旁白和音乐", "整体", "全部", "其他段", "第二段的音乐和旁白"])
def test_a_wish_for_a_place_that_is_more_than_was_changed_is_asked_about(where):
    for words in (f"{where}，再小一点", f"再小一点，{where}"):
        done, session = talk(["第二段降3dB", words], EACH_SOUND)
        assert done[-1] == ASKS, words
        assert "位置没看懂" in session.turns[-1]["spec"]["ask"]["question"]


def test_the_whole_is_what_was_changed_when_that_was_everything():
    for before in ("整体降3dB", "每段降3dB"):
        done, _ = talk([before, "整体，再小一点"], EACH_SOUND)
        assert done[0] == done[1], before


@pytest.mark.parametrize("but", ["", "不过", "但是"])
@pytest.mark.parametrize("before", ["每段降3dB", "第二段降3dB", "音乐降3dB"])
def test_what_is_taken_out_is_not_changed(before, but):
    for wish in ("再小一点", "降多了", "再降2dB", "太吵了", "变化不大"):
        for words in (f"{wish}，{but}除了第二段", f"{but}除了第二段，{wish}"):
            done = talk([before, words], EACH_SOUND)[0][-1]
            assert not (isinstance(done, dict) and done.get("b")), words


def test_not_enough_is_no_reason_for_a_change_elsewhere():
    assert talk(["第二段降3dB", "还不够，音乐降1dB"], EACH_SOUND)[0][-1] == {"b": -3.0, "music": -3.0}
    assert talk(["第二段降3dB", "还不够，第三段升2dB"], EACH_SOUND)[0][-1] == {"b": -3.0, "c": 2.0}
    assert not isinstance(talk(["第二段降3dB", "还不够，第三段再小一点"], EACH_SOUND)[0][-1], dict)  # one or both


@pytest.mark.parametrize(
    "words", ["音乐太吵了，再降一点", "再降一点，音乐太吵了", "音乐太吵了，再小一点", "音乐再降一点"]
)
def test_a_wish_for_a_sound_is_added_to_a_plan(words):
    first = "第二段降3dB，先给方案"
    assert talk([first, words, "可以"], EACH_SOUND)[0][-1] == {"b": -3.0, "music": -5.0}


OPENINGS = [
    "不过",
    "但是",
    "可是",
    "其实",
    "那",
    "另外",
    "还有",
    "然后",
    "我觉得",
    "就",
    "先",
    "嗯，",
    "好，不过",
    "行，就是",
]


@pytest.mark.parametrize("opening", OPENINGS)
@pytest.mark.parametrize("where, clips", [("前两段", "ab"), ("最后两段", "bc"), ("第三段", "c")])
def test_what_a_sentence_begins_with_makes_no_difference_to_its_place(where, clips, opening):
    for wish, by in (("再小一点", -3.0), ("再降1dB", -1.0), ("太吵了，再小一点", -3.0)):
        words, plan = f"{opening}{where}{wish}", dict.fromkeys("abc", -3.0)
        done = talk(["每段降3dB，先给方案", words, "可以"], EACH_SOUND)[0][-1]
        assert done == {clip: level + by * (clip in clips) for clip, level in plan.items()}, words
        done = talk(["第二段降3dB", words], EACH_SOUND)[0][-1]
        assert done == dict.fromkeys(clips, by), words


@pytest.mark.parametrize("words", ["那两段再小一点", "那片段都降1dB", "不过好的片段再降1dB", "还有两段再降1dB"])
def test_not_all_that_follows_an_opening_is_a_place(words):
    assert not isinstance(talk(["第二段降3dB", words], EACH_SOUND)[0][-1], dict)


UNREAD = ["最吵的那段", "说话的那段", "中间那段", "选中的两段", "有人说话的片段", "说话的地方"]


@pytest.mark.parametrize("where", UNREAD)
def test_a_place_that_is_not_understood_is_not_the_whole_plan(where):
    plan = "每段降3dB，先给方案"
    for words in (f"{where}太吵了，再小一点", f"{where}再降1dB", f"不过{where}再小一点", f"{where}，再小一点"):
        assert not isinstance(talk([plan, words, "可以"], EACH_SOUND)[0][-1], dict), words
    done, state = talk([plan, f"{where}再降1dB"], EACH_SOUND)
    assert done[-1] == ASKS and "方案先不变" in question(state)


@pytest.mark.parametrize(
    "then, now",
    [
        (["第二段再小一点", "可以"], {"a": -3.0, "b": -6.0, "c": -3.0}),
        (["第二段", "可以"], {"a": -3.0, "b": -6.0, "c": -3.0}),
        (["第二段，直接改"], {"a": -3.0, "b": -6.0, "c": -3.0}),
        (["前两段再降1dB，直接改"], {"a": -4.0, "b": -4.0, "c": -3.0}),
        (["第三段不改了", "可以"], {"a": -3.0, "b": -3.0}),
        (["按方案做"], dict.fromkeys("abc", -3.0)),
        (["可以"], ASKS),
        (["可以", "好的"], ASKS),
        (["可以，直接改"], ASKS),
        (["算了", "可以"], ASKS),
    ],
)
def test_the_plan_stays_open_beside_the_question_where_to(then, now):
    assert talk(["每段降3dB，先给方案", "说话的那段太吵了，再小一点", *then], EACH_SOUND)[0][-1] == now


NO_PLACE = ["再降2dB", "再小一点", "太吵了", "降2dB", "2dB", "改成5dB", "多降2dB", "少降一点", "可以，再降2dB"]
NO_PLACE += ["这段再降2dB", "就这段再小一点", "它再降2dB", "这一处再降2dB", "音量再降2dB"]
NO_PLACE += ["再降2dB试试", "应该是5dB", "一共降5dB", "再次降2dB", "然后再小一点", "先再降2dB"]


@pytest.mark.parametrize("asked", ["说话的那段再小一点", "说话的那段太吵了，再小一点", "第二段可以，再降1dB"])
@pytest.mark.parametrize("words", NO_PLACE)
def test_a_wish_without_a_place_is_no_answer_to_the_question_where(words, asked):
    each = dict.fromkeys("abc", -3.0)
    for plan in ("每段降3dB，先给方案", "第二段降3dB，先给方案")[: 1 if "第二段" in asked else 2]:
        out, state = talk([plan, asked, f"{words}，直接改"], EACH_SOUND)
        assert out[-1] == ASKS and "要改的是哪一处？方案先不变" in question(state)
        assert talk([plan, asked, words, "可以"], EACH_SOUND)[0][-1] == ASKS
    assert talk(["每段降3dB，先给方案", asked, words, "按方案做"], EACH_SOUND)[0][-1] == each
    if asked != "说话的那段再小一点":  # which is left to the agent once the change is done
        assert not isinstance(talk(["每段降3dB", asked, words], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize(
    "then, now",
    [
        (["第二段", "可以"], {"a": -3.0, "b": -5.0, "c": -3.0}),
        (["第二段，直接改"], {"a": -3.0, "b": -5.0, "c": -3.0}),
        (["第三段再降1dB", "可以"], {"a": -3.0, "b": -3.0, "c": -4.0}),
        (["再降1dB", "第三段", "可以"], {"a": -3.0, "b": -3.0, "c": -4.0}),
        (["每段再降1dB", "可以"], dict.fromkeys("abc", -4.0)),
        (["都再降1dB", "可以"], dict.fromkeys("abc", -4.0)),
        (["第三段不改了", "可以"], {"a": -3.0, "b": -3.0}),
        (["按方案做"], dict.fromkeys("abc", -3.0)),
        (["算了", "可以"], ASKS),
    ],
)
def test_the_plan_stays_open_when_it_is_asked_once_more(then, now):
    assert talk(["每段降3dB，先给方案", "说话的那段再小一点", "再降2dB", *then], EACH_SOUND)[0][-1] == now


UNKNOWN = ["那个地方再小一点", "那边不行", "有一段太吵了", "风声太大了", "前面太吵了", "哪里太吵了", "个别段太吵了"]


@pytest.mark.parametrize("asked", UNKNOWN)
@pytest.mark.parametrize("words", ["太吵了", "再降2dB", "不够", "再降2dB，直接改"])
def test_a_wish_after_words_about_a_place_nobody_can_tell_says_which_one_it_is_for(asked, words):
    for change in ("每段降3dB", "第二段降3dB"):
        out, state = talk([change, asked, words], EACH_SOUND)
        assert out[1:] == [ASKS, ASKS] and "要改的是哪一处" in question(state)


@pytest.mark.parametrize(
    "said",
    [
        *["没变化", "好像没变化", "几乎没变", "忽大忽小", "可不可以再小一点", "没降下来", "怎么还是这么大", "确实小了"],
        *[
            "为啥没变小",
            "降过头了",
            "吵死了",
            "比上次小了",
            "听起来没变",
            "改动不大",
            "幅度太小",
            "大得离谱",
        ],
    ],
)
def test_how_it_sounds_is_about_the_change_just_made(said):
    assert talk(["第二段降3dB", said, "再降1dB"], EACH_SOUND)[0][-1] == {"b": -1.0}


@pytest.mark.parametrize("said", ["噪音太大", "键盘声太吵", "空调声太大", "调小风扇声"])
def test_a_thing_that_is_heard_is_another_matter_than_the_change(said):
    out, state = talk(["第二段降3dB", said, "再降1dB"], EACH_SOUND)
    assert out[-1] == ASKS and "要改的是哪一处" in question(state)


@pytest.mark.parametrize("begins", ["接着", "然后", "另外", "还有", "先", "就"])
@pytest.mark.parametrize("words", ["还是太大声", "不够", "再小声一点"])
def test_what_a_wish_without_a_place_begins_with_does_not_tell_where(begins, words):
    out, state = talk(["第二段降3dB", "第三段可以", begins + words], EACH_SOUND)
    assert out[-1] == ASKS and "要改的是哪一处" in question(state)


@pytest.mark.parametrize("asked", ["第三段可以", "哪里还能再优化？", "那个地方再小一点", "有一段太吵了"])
@pytest.mark.parametrize(
    ("place", "clips"),
    [
        *dict.fromkeys(["第二段", "第二段吧", "第二段原声"], "b").items(),
        *dict.fromkeys(["最后一段", "是第三段", "第三段那里", "对，第三段", "第三段，谢谢", "clip 3"], "c").items(),
        *dict.fromkeys(["全部", "都要", "全部都要", "每段", "所有片段"], "abc").items(),
        *{"前两段": "ab", "第二段和第三段": "bc", "除了第二段": "ac"}.items(),
    ],
)
def test_a_place_alone_says_where_the_wish_goes_after_a_change_that_is_done(asked, place, clips):
    out, _ = talk(["第二段降3dB", asked, "再降1dB", place], EACH_SOUND)
    assert out[2:] == [ASKS, dict.fromkeys(clips, -1.0)]


def test_a_sound_or_the_whole_says_where_the_wish_goes_too():
    before = ["第二段降3dB", "第三段可以", "再降1dB"]
    assert talk([*before, "音乐"], EACH_SOUND)[0][-1] == {"music": -3.0}
    assert talk([*before, "整体"], EACH_SOUND)[0][-1] == talk([*before, "整体再降1dB"], EACH_SOUND)[0][-1]
    assert talk(["第二段降3dB", "再降1dB，不是第二段", "第三段"], EACH_SOUND)[0][1:] == [ASKS, {"c": -1.0}]


@pytest.mark.parametrize("said", ["中间那段", "随便", "不知道", "可以", "嗯", "声音", "字幕", "当然是第三段"])
def test_what_is_no_answer_to_the_question_where_is_asked_about_once_more(said):
    out, state = talk(["第二段降3dB", "第三段可以", "再降1dB", said], EACH_SOUND)
    assert out[-1] == ASKS and "“再降1dB”要改的是哪一处" in question(state)
    assert talk(["第二段降3dB", "第三段可以", "再降1dB", said, said, "第三段"], EACH_SOUND)[0][-1] == {"c": -1.0}
    plan = ["每段降3dB，先给方案", "说话的那段再小一点", "再降1dB", said]
    out, state = talk([*plan, "第三段", "可以"], EACH_SOUND)
    assert out[3] == ASKS and out[-1] == {"a": -3.0, "b": -3.0, "c": -4.0}
    assert talk([*plan, "按方案做"], EACH_SOUND)[0][-1] == dict.fromkeys("abc", -3.0)


@pytest.mark.parametrize("said", ["全部", "都要"])
def test_all_of_it_is_what_was_changed_before(said):
    out, state = talk(["音乐降3dB", "第三段可以", "再降1dB", said], EACH_SOUND)
    assert out[-1] == ASKS and "要改的是哪一处" in question(state)  # every clip, or every sound?
    whole = ["整体降3dB", "第三段可以", "再降1dB"]
    assert talk([*whole, said], EACH_SOUND)[0][-1] == talk([*whole, "整体再降1dB"], EACH_SOUND)[0][-1]
    plan = ["每段降3dB，先给方案", "说话的那段再小一点", "再降1dB", said, "可以"]
    assert talk(plan, EACH_SOUND)[0][-1] == dict.fromkeys("abc", -4.0)


def test_another_request_leaves_the_question_where():
    before = ["第二段降3dB", "第三段可以", "再降1dB"]
    assert talk([*before, "算了"], EACH_SOUND)[1].turns[-1]["spec"]["ask"]["question"] == session.KEPT_QUESTION
    spec = talk([*before, "加个字幕"], EACH_SOUND)[1].turns[-1]["spec"]
    assert [i["target"] for i in spec["intents"]] == ["raven-speech-edit"]
    assert talk([*before, "第一段降2dB"], EACH_SOUND)[0][-1] == {"a": -2.0}


@pytest.mark.parametrize("asked", ["是不是太吵了", "感觉还是有点吵吗", "这样会不会太小", "听着怎么样"])
def test_a_wish_after_a_question_about_the_change_goes_on_from_it(asked):
    assert talk(["第二段降3dB", asked, "再降2dB"], EACH_SOUND)[0][-1] == {"b": -2.0}


@pytest.mark.parametrize("asked", ["是不是太吵了", "第三段截个图", "时长多少"])
@pytest.mark.parametrize("words", ["再降2dB，直接改", "降多了，直接改", "太吵了，直接改"])
def test_nothing_goes_on_from_a_plan_that_nobody_carried_out(asked, words):
    assert not isinstance(talk(["每段降3dB，先给方案", asked, words], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize("said", ["第三段可以", "谢谢，第三段挺好", "第三段够了", "第三段截个图"])
def test_a_wish_after_words_about_another_place_says_which_one_it_is_for(said):
    for before in ("每段降3dB", "第二段降3dB", "音乐降3dB"):
        for wish in ("再降2dB", "再小一点"):
            out, state = talk([before, said, wish], EACH_SOUND)
            assert out[-1] == ASKS and f"“{wish}”要改的是哪一处" in question(state), before
    assert talk(["第三段降3dB", said, "再降2dB"], EACH_SOUND)[0][-1] == {"c": -2.0}


@pytest.mark.parametrize(
    "before, said, done",
    [
        ("第二段降3dB", "第二段可以", {"b": -2.0}),
        ("第二段原声降3dB", "第二段可以", {"b": -2.0}),
        ("第二段和第三段降3dB", "第二段和第三段可以", {"b": -2.0, "c": -2.0}),
        ("第一段降3dB，第二段降2dB", "第一段和第二段可以", {"a": -2.0, "b": -2.0}),
        ("每段降3dB", "每段可以", dict.fromkeys("abc", -2.0)),
        ("每段降3dB", "整体好多了", dict.fromkeys("abc", -2.0)),
        ("第二段降3dB", "整体好多了", {"b": -2.0}),
        ("第二段降3dB", "好多了", {"b": -2.0}),
        ("第二段降3dB", "第三段别动", {"b": -2.0}),
        ("音乐降3dB", "音乐可以", {"music": -4.0}),
        ("最后一段降3dB", "最后一段可以", {"c": -2.0}),
    ],
)
def test_a_wish_after_words_about_the_same_place_goes_on_from_the_change(before, said, done):
    assert talk([before, said, "再降2dB"], EACH_SOUND)[0][-1] == done


def test_a_wish_after_a_correction_that_was_asked_about_names_its_place():
    for before in ("第一段降3dB，第二段降2dB", "第一段降3dB，第二段降2dB，先给方案"):
        assert talk([before, "说错了，是第三段", "再降2dB"], EACH_SOUND)[0][-1] == ASKS
        assert talk([before, "说错了", "再降2dB，直接改"], EACH_SOUND)[0][-1] in (
            {"a": -2.0, "b": -2.0},
            {"a": -5.0, "b": -4.0},
        )


def test_a_clip_told_by_what_is_in_it_is_asked_about():
    for where in ("最吵的那段", "说话的那段"):
        done, state = talk(["每段降3dB", f"{where}太吵了，再小一点"], EACH_SOUND)
        assert done[-1] == ASKS and "位置没看懂" in question(state)
    assert talk(["第二段降3dB", "那段太吵了，再小一点"], EACH_SOUND)[0] == [{"b": -3.0}] * 2  # the one just changed


@pytest.mark.parametrize("others", ["", "，其他别动", "，其他段别动", "，其余别动"])
@pytest.mark.parametrize("before", ["每段降3dB", "第二段降3dB", "整体降5dB"])
def test_a_clip_that_may_change_again_is_where_the_wish_goes(before, others):
    for wish, by in (("再大一点", 3.0), ("再升1dB", 1.0)):
        assert talk([before, f"第一段可以动了，{wish}{others}"], EACH_SOUND)[0][-1] == {"a": by}, wish


@pytest.mark.parametrize("place", ["最吵的那段", "说话的那段", "选中的两段", "不过说话的那段"])
@pytest.mark.parametrize("rest", ["", "，其他别动"])
def test_a_clip_told_by_what_is_in_it_and_the_wish_in_one_clause(place, rest):
    said = ["每段降3dB，先给方案", f"{place}再小一点{rest}"]
    assert talk([*said, "可以"], EACH_SOUND)[0][1:] == ["PLAN_BLOCKED_BY_QUESTION"] * 2
    assert talk([*said, "第二段", "可以"], EACH_SOUND)[0][-1] == {"a": -3.0, "b": -6.0, "c": -3.0}
    assert talk([*said, "按方案做"], EACH_SOUND)[0][-1] == dict.fromkeys("abc", -3.0)


@pytest.mark.parametrize("opening", ["就是", "只是", "其实", "我觉得", "那就是", "行，就是", "挺好，就是", "不过"])
@pytest.mark.parametrize(
    "wish, done",
    [
        ("音乐再升2dB", {"music": 0.0}),
        ("背景音乐再小一点", {"music": -5.0}),
        ("音乐太吵了，再小一点", {"music": -5.0}),
        ("旁白再降1dB", dict.fromkeys(["voice-a", "voice-b", "voice-c"], -3.0)),
        ("原声再降1dB", dict.fromkeys("abc", -1.0)),
        ("第三段再升2dB", {"c": 2.0}),
    ],
)
def test_a_sound_is_named_whatever_a_sentence_begins_with(opening, wish, done):
    assert talk(["第二段降3dB", opening + wish], EACH_SOUND)[0][-1] == done


@pytest.mark.parametrize("opening", ["就是", "只是", "其实", "我觉得", "那就是", "不过", "还有"])
def test_all_of_the_sound_and_the_sound_just_changed_behind_an_opening_word(opening):
    every = dict.fromkeys("abc", -1.0) | dict.fromkeys(EACH_SOUND, -3.0)
    assert talk(["第二段降3dB", f"{opening}整体再降1dB"], EACH_SOUND)[0][-1] == every
    if opening != "还有":  # which may as well be about all that is heard
        assert talk(["第二段降3dB", f"{opening}声音再降1dB"], EACH_SOUND)[0][-1] == {"b": -1.0}


@pytest.mark.parametrize("opening", ["可是", "不过", "但是", "其实", "我觉得", "就是", "只是", "还有", "先", "对了，"])
@pytest.mark.parametrize("wish", ["有点大", "太吵了", "还是太大声", "再小一点", "再小声一点", "再降3dB"])
def test_a_wish_without_a_place_goes_on_whatever_it_begins_with(opening, wish):
    assert talk(["第二段降3dB", opening + wish], EACH_SOUND)[0] == [{"b": -3.0}] * 2
    plan = "第二段降3dB，先给方案"
    assert talk([plan, opening + wish, "可以"], EACH_SOUND)[0] == talk([plan, wish, "可以"], EACH_SOUND)[0]


@pytest.mark.parametrize("rest", ["先别改", "算了", "不过没关系", "第三段也是"])
@pytest.mark.parametrize("opening", ["可是", "其实", "我觉得", "就是"])
def test_an_opening_word_does_not_do_what_is_held_back(opening, rest):
    assert not isinstance(talk(["第二段降3dB", f"{opening}有点大，{rest}"], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize(
    "wish", ["再降2dB", "不过再降2dB", "不过有点大", "但是太吵了", "再小一点", "不过再降2dB，导出"]
)
@pytest.mark.parametrize("fine", ["第二段和第三段可以", "第二段、第三段可以"])
def test_a_wish_beside_clips_that_are_fine_is_not_done_to_some_of_them(fine, wish):
    said = f"{fine}，{wish}"
    for first in ("第二段降3dB", "前两段降3dB", "第二段和音乐都降3dB"):
        assert talk([first, said], EACH_SOUND)[0][-1] == ASKS
    plan = "第二段降3dB，先给方案"
    assert talk([plan, said, "可以"], EACH_SOUND)[0][1:] == [ASKS, ASKS]
    assert talk([plan, said, "按方案做"], EACH_SOUND)[0][-1] == {"b": -3.0}


@pytest.mark.parametrize("wish", ["再升1dB", "不过再升1dB", "不过再小一点", "再小一点", "但是有点大"])
@pytest.mark.parametrize("fine", ["音乐和旁白可以", "旁白和音乐好多了", "音乐、旁白都挺好"])
def test_a_wish_beside_sounds_that_are_fine_is_not_done_to_one_of_them(fine, wish):
    assert talk(["音乐降3dB", f"{fine}，{wish}"], EACH_SOUND)[0][-1] == ASKS
    assert talk(["音乐降3dB，先给方案", f"{fine}，{wish}", "按方案做"], EACH_SOUND)[0][-1] == {"music": -5.0}


@pytest.mark.parametrize("fine", ["音乐和旁白好多了", "音乐好多了", "第三段和音乐好多了", "音乐和旁白可以"])
def test_what_is_fine_does_not_lend_its_wish_to_a_clip_that_nobody_named(fine):
    for wish in ("不过再小一点", "不过还不够", "但是太吵了"):
        assert not isinstance(talk(["第二段降3dB", f"{fine}，{wish}"], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize("wish", ["再降2dB", "再小一点", "不过再降2dB"])
@pytest.mark.parametrize("fine", ["第二段和音乐可以", "音乐和第二段都挺好"])
@pytest.mark.parametrize("first, kept", [("第二段降3dB", {"b": -3.0}), ("音乐降3dB", {"music": -5.0})])
def test_a_wish_beside_a_clip_and_a_sound_that_are_fine_is_not_done_to_one_of_them(first, kept, fine, wish):
    assert not isinstance(talk([first, f"{fine}，{wish}"], EACH_SOUND)[0][-1], dict)
    said = f"{fine}，{wish}"
    assert not isinstance(talk([f"{first}，先给方案", said, "可以"], EACH_SOUND)[0][-1], dict)
    assert talk([f"{first}，先给方案", said, "按方案做"], EACH_SOUND)[0][-1] == kept


@pytest.mark.parametrize("wish", ["再降2dB", "再小一点"])
def test_a_wish_beside_a_part_of_a_plan_that_is_fine_does_not_lose_the_rest_of_it(wish):
    plan, said = "每段降3dB，先给方案", f"第二段可以，{wish}"
    all_of_it = {"a": -3.0, "b": -3.0, "c": -3.0}
    assert talk([plan, said, "可以"], EACH_SOUND)[0][-1] == ASKS
    assert talk([plan, said, "按方案做"], EACH_SOUND)[0][-1] == all_of_it


@pytest.mark.parametrize("fine", ["每段可以", "各段都挺好", "所有段都可以", "整体可以", "整体好多了", "声音可以"])
@pytest.mark.parametrize("plan, mine", [("每段降3dB", "abc"), ("第二段降3dB", "b")])
def test_every_clip_that_is_fine_is_no_place_for_a_wish_of_a_plan(plan, mine, fine):
    for wish, now in (("再降1dB", -4.0), ("再升2dB", -1.0)):
        does, state = talk([f"{plan}，先给方案", f"{fine}，{wish}", "可以"], EACH_SOUND)
        assert does[-1] == dict.fromkeys(mine, now), state.turns[1]["spec"]["query"]
    does = talk(["每段降3dB，先给方案", "三段都可以，再降1dB", "可以"], EACH_SOUND)[0]
    assert does[-1] == {"a": -4.0, "b": -4.0, "c": -4.0}


def test_the_others_that_are_fine_do_not_lose_the_plan():
    for wish in ("再降1dB", "再小一点"):
        does = talk(["第二段降3dB，先给方案", f"其他段可以，{wish}", "按方案做"], EACH_SOUND)[0]
        assert does[1:] == [ASKS, {"b": -3.0}]


@pytest.mark.parametrize("wish", ["再降1dB", "再小一点", "还是太大", "降多了1dB"])
def test_the_own_sound_of_a_clip_that_is_fine_does_not_lend_its_wish_to_the_music_of_a_plan(wish):
    plan, said = "第二段和音乐都降3dB，先给方案", f"原声可以，{wish}"
    assert talk([plan, said, "可以"], EACH_SOUND)[0][-1] == ASKS
    assert talk([plan, said, "按方案做"], EACH_SOUND)[0][-1] == {"b": -3.0, "music": -5.0}


def test_a_plan_for_nothing_but_what_is_fine_goes_on():
    assert talk(["第二段降3dB，先给方案", "原声可以，再降1dB", "可以"], EACH_SOUND)[0][-1] == {"b": -4.0}
    assert talk(["原声降3dB，先给方案", "原声可以，再降1dB", "可以"])[0][-1] == {"a": -4.0, "b": -4.0, "c": -4.0}
    both = ["第二段和音乐都降3dB，先给方案", "音乐和第二段可以，再降1dB", "可以"]
    assert talk(both, EACH_SOUND)[0][-1] == {"b": -4.0, "music": -6.0}


def test_clips_that_were_all_changed_and_are_fine_go_on_together():
    for first in ("每段降3dB", "整体降3dB", "第二段和第三段降3dB"):
        assert talk([first, "第二段和第三段可以，不过再降2dB"], EACH_SOUND)[0][-1] == {"b": -2.0, "c": -2.0}


EMPTY_WORDS = ["就是", "只是", "其实", "我觉得", "那就", "那就是", "不过", "可是", "但是", "对了，", "可是，"]


@pytest.mark.parametrize("opening", EMPTY_WORDS)
@pytest.mark.parametrize(
    "talked",
    [
        ("整体降3dB，先给方案", "第二段的音乐别动，第三段降1dB", "可以"),
        ("第二段和音乐都降3dB，先给方案", "音乐别动，第三段降1dB", "可以"),
        ("第二段降3dB，先给方案", "除了第二段，其他降多了", "可以"),
        ("音乐降3dB，先给方案", "整体再小声一点，第三段降1dB", "可以"),
        ("每段降3dB", "前两段可以，再小一点"),
        ("第二段和音乐都降3dB", "音乐不够，再小一点"),
        ("每段降3dB", "旁白恢复原来的音量，再小一点"),
    ],
)
def test_empty_words_at_the_beginning_change_nothing(talked, opening):
    first, said, *yes = talked
    assert talk([first, opening + said, *yes], EACH_SOUND)[0] == talk([first, said, *yes], EACH_SOUND)[0]


@pytest.mark.parametrize("opening", ["还有", "另外", "然后", "接着", "此外"])
def test_what_is_fine_or_stays_is_not_changed_behind_one_more_word(opening):
    for first, said in (("每段降3dB", "前两段可以，再小一点"), ("第二段降3dB", "音乐别动，第三段降1dB")):
        assert talk([first, opening + said], EACH_SOUND)[0] == talk([first, said], EACH_SOUND)[0]


@pytest.mark.parametrize(
    "said",
    [  # what is left would say something else, or what comes first says something itself
        *(
            "就是这样",
            "那就这样吧",
            "那就算了",
            "那就不改了",
            "其实不用了",
            "我觉得可以",
            "但是",
            "嗯",
            "那就3段都降1dB",
        ),
        *("就第二段再降1dB", "先第二段再降1dB", "还有第三段", "还有声音再小一点", "另外第二段再小一点"),
    ],
)
def test_words_that_say_something_are_left(said):
    assert further.without_empty_words(said, kept_only.praises) == said


def test_what_the_user_said_is_kept_as_it_was_said():
    _, session = talk(["第二段降3dB", "我觉得第三段再降1dB"], EACH_SOUND)
    assert session.turns[-1]["utterance"] == session.turns[-1]["spec"]["query"] == "我觉得第三段再降1dB"


def test_a_sound_behind_an_opening_word_joins_the_plan():
    plan = ["第二段降3dB，先给方案", "就是音乐再升2dB"]
    assert talk([*plan, "可以"], EACH_SOUND)[0] == ["PLAN_NOTHING_TO_RENDER"] * 2 + [{"b": -3.0, "music": 0.0}]


@pytest.mark.parametrize(
    "before, words, done",
    [
        ("第二段和音乐都降3dB", "第二段再小声一点，第一段和第三段别动", {"b": -3.0}),
        ("第二段和音乐都降3dB", "第二段再小一点，音乐别动", {"b": -3.0}),
        ("第二段和旁白都降3dB", "第二段再小一点，旁白别动", {"b": -3.0}),
        ("第二段降3dB，第三段降2dB", "第二段再小一点，第三段别动", {"b": -3.0}),
        ("音乐和旁白都降3dB", "音乐再小一点，旁白别动", {"music": -5.0}),
        ("第二段和音乐都降3dB", "第二段再小一点，第二段别动", "PLAN_CONTRADICTS_FREEZE"),
    ],
)
def test_what_is_done_already_does_not_stand_against_what_is_to_stay(before, words, done):
    out, state = talk([before, words], EACH_SOUND)
    assert out[-1] == done
    assert not any("不动" in row["why"] for row in state.turns[-1]["spec"]["assumptions"])


def test_why_a_clip_may_change_again_is_no_second_step():
    for words in ("第三段可以动了，太吵了，再小一点", "第三段可以动了，再小一点，太吵了", "第三段可以动了，太吵了"):
        assert talk(["每段降3dB", words], EACH_SOUND)[0][-1] == {"c": -3.0}, words


def test_why_a_plan_is_to_change_adds_nothing_to_it():
    for words in ("太吵了，再降2dB", "还是太大声，再降2dB", "再降2dB，太吵了"):
        assert talk(["第二段降3dB，先给方案", words, "可以"], EACH_SOUND)[0][-1] == {"b": -5.0}, words


@pytest.mark.parametrize("name", ["音乐", "第二段", "太吵了", "第二段再小一点", "每段可以"])
@pytest.mark.parametrize("opening", ["不过", "只是", "其实", "就是", "可是", "我觉得", "还有"])
def test_an_opening_word_that_belongs_to_the_name_of_a_file_stays(opening, name):
    _, state = talk(["第二段降3dB", "背景音乐换个更好听的", f"{opening}{name}.mp3"], EACH_SOUND)
    assert state.turns[-1]["spec"]["query"] == f"背景音乐换成{opening}{name}.mp3"
    _, state = talk(["第二段换个好看的画面", f"{opening}{name}.mp4，谢谢"], EACH_SOUND)
    assert state.turns[-1]["spec"]["query"] == f"{opening}{name}.mp4，谢谢"
