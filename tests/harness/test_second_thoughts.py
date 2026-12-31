"""Requests that take themselves back or go two ways at once are asked about, a plan that waits is never lost without a word,
and "整体再小声一点" is of the whole piece."""

import pytest
from test_going_on import talk
from test_planned import ASKS, EACH_SOUND

from harness.intent import held_back, second_thoughts, voices
from harness.intent.session import KEPT_QUESTION as KEPT

PLAN = "，先给方案"
CLIPS = ("a", "b", "c")
NARRATION = ("voice-a", "voice-b", "voice-c")


def said(turns, **clips):
    """The edits of the last turn and what is asked by it."""
    out, state = talk(turns, EACH_SOUND, **clips)
    return out[-1], (state.turns[-1]["spec"]["ask"] or {}).get("question", "")


@pytest.mark.parametrize(
    "off", ["算了", "还是算了吧", "撤回", "取消", "等一下", "稍等", "先别改", "不用了", "我再想想", "算了，谢谢"]
)
@pytest.mark.parametrize("before", [[], ["第二段降3dB"]])
@pytest.mark.parametrize("wish", ["第三段降3dB", "音乐降3dB", "第三段1.5倍速"])
def test_a_request_that_takes_itself_back_is_not_done(before, wish, off):
    assert said([*before, f"{wish}，{off}"]) == (ASKS, second_thoughts.CALLED_OFF)


@pytest.mark.parametrize(
    "words",
    ["算了，第三段降3dB", "等一下，第三段降3dB", "第三段降3dB，其他别动", "第三段降3dB，谢谢"],
)
def test_a_request_that_only_begins_so_is_done(words):
    assert said([words])[0] == {"c": -3.0}


@pytest.mark.parametrize("off", ["算了", "撤回", "取消"])
def test_a_plan_waits_when_what_was_added_is_taken_back(off):
    turns = ["第二段降3dB" + PLAN, f"再降一点，{off}"]
    assert said(turns) == (ASKS, second_thoughts.CALLED_OFF_IN_PLAN)
    assert said([*turns, "可以"]) == (ASKS, second_thoughts.CALLED_OFF_IN_PLAN)
    assert said([*turns, "按方案做"])[0] == {"b": -3.0}


@pytest.mark.parametrize("before", [[], ["第二段降3dB"], ["第三段降3dB"]])
@pytest.mark.parametrize(
    "words",
    ["第三段有点小，再降2dB", "第三段太吵了，升2dB", "旁白听不清，降2dB", "旁白太小了，降2dB", "音乐有点小，再降2dB"],
)
def test_a_complaint_and_a_wish_that_go_two_ways_are_asked_about(before, words):
    does, question = said([*before, words])
    assert does == ASKS and "方向是反的" in question and words in question


@pytest.mark.parametrize(
    ("first", "words", "does"),
    [
        ("第二段降3dB", "旁白听不清，音乐再降2dB", {"music": -4.0}),
        ("音乐降3dB", "旁白听不清，再降1dB", {"music": -3.0}),
        ("音乐降3dB", "音乐盖过人声了，小一点", {"music": -5.0}),
        ("第二段降3dB", "变小了，再小一点", {"b": -3.0}),
        ("第二段降3dB", "第三段有点小，再升2dB", {"c": 2.0}),
        ("第二段降3dB", "第三段有点小，第一段降2dB", {"a": -2.0}),
    ],
)
def test_a_complaint_about_something_else_goes_with_the_wish(first, words, does):
    assert said([first, words])[0] == does


@pytest.mark.parametrize("why", ["太小了", "有点小", "降多了", "第二段降多了", "第二段太小了", "降多了1dB"])
@pytest.mark.parametrize("wish", ["再升1dB", "升1dB"])
def test_the_number_beside_a_complaint_is_all_that_is_done(why, wish):
    assert said(["第二段降3dB", f"{why}，{wish}"])[0] == {"b": 1.0}
    assert said(["第二段降3dB", f"{why}，{wish.replace('升', '降')}"])[0] == ASKS


def test_the_number_is_for_the_place_that_the_complaint_names():
    assert said(["前两段降3dB", "第二段降多了，再升1dB"])[0] == {"b": 1.0}
    assert said(["前两段降3dB", "太小了，再升1dB"])[0] == {"a": 1.0, "b": 1.0}
    assert said(["音乐降3dB", "音乐还是太大声，再降1dB"])[0] == {"music": -3.0}


@pytest.mark.parametrize("first", ["第二段降3dB", "音乐降3dB", "第二段和音乐都降3dB"])
@pytest.mark.parametrize("whole", ["整体", "全部", "所有声音", "全片声音", "整个片子", "整体音量"])
def test_the_whole_is_more_than_what_was_changed(first, whole):
    does = said([first, f"{whole}再小声一点"])[0]
    assert does == said([f"{whole}小声一点"])[0] and len(does) == len(CLIPS) + len(EACH_SOUND)
    planned = said([first + PLAN, f"{whole}再小声一点", "可以"])[0]
    more = said([first])[0]
    starts = {name: 0 if name in CLIPS else -2 for name in does}
    assert planned == {name: value + more.get(name, starts[name]) - starts[name] for name, value in does.items()}


@pytest.mark.parametrize("wish", ["整体小声一点", "整体再小声一点", "整体再降1dB"])
def test_not_enough_is_the_reason_for_more_of_the_whole(wish):
    assert said(["第二段降3dB", f"{wish}，还不够"])[0] == said([wish.replace("再小", "小")])[0]


def test_the_sound_that_was_changed_goes_on_alone_without_a_word_for_the_whole():
    assert said(["音乐降3dB", "声音再小一点"])[0] == {"music": -5.0}
    assert said(["音乐降3dB", "再小声一点"])[0] == {"music": -5.0}


@pytest.mark.parametrize("wish", ["整体再降1dB", "都再降1dB", "全部再降1dB", "每段再降1dB"])
def test_praise_for_one_place_and_a_wish_for_all_are_asked_about(wish):
    does, question = said(["每段降3dB", f"第二段可以，{wish}"])
    assert does == ASKS and "第2段可以" in question
    turns = ["每段降3dB" + PLAN, f"第二段可以，{wish}"]
    assert said(turns)[0] == ASKS
    assert said([*turns, "按方案做"])[0] == dict.fromkeys(CLIPS, -3.0)


@pytest.mark.parametrize("fine", ["第二段可以", "第三段可以", "旁白可以"])
@pytest.mark.parametrize("yes", ["可以", "按方案做", "好的，开始吧"])
def test_a_plan_waits_when_one_place_is_said_to_be_fine(fine, yes):
    turns = ["第二段降3dB" + PLAN, fine]
    does, question = said(turns)
    assert does == ASKS and fine in question and "方案还没有做" in question
    assert said([*turns, yes])[0] == {"b": -3.0}
    assert said([*turns, "再降1dB", "可以"])[0] in (ASKS, {"b": -4.0})
    assert said([*turns, "第三段降1dB", "可以"])[0] == {"b": -3.0, "c": -1.0}


@pytest.mark.parametrize(
    ("first", "words"),
    [
        ("每段降3dB", "第二段太吵了，还不够"),
        ("每段降3dB", "第二段和第三段再大一点，旁白别动吧"),
        ("第二段降3dB", "除了第二段，其他别动，第二段再降1dB"),
        ("音乐降3dB", "只是画面别动，第三段降1dB"),
        ("第二段和音乐都降3dB", "先音轨 music 再小一点"),
    ],
)
def test_words_that_do_not_fit_into_a_plan_leave_it_as_it_is(first, words):
    """Before they took its place without a word, and "可以" then did only them."""
    turns = [first + PLAN, words]
    assert said(turns) == (ASKS, held_back.ASIDE_QUESTION)
    assert said([*turns, "可以"]) == (ASKS, held_back.ASIDE_QUESTION)
    assert said([*turns, "按方案做"])[0] == said([first])[0]
    assert said([*turns, "算了"])[0] in (ASKS, None)


def test_a_plan_goes_on_after_words_that_did_not_fit():
    turns = ["每段降3dB" + PLAN, "第二段太吵了，还不够", "第三段再降1dB", "可以"]
    assert said(turns)[0] == {"a": -3.0, "b": -3.0, "c": -4.0}


@pytest.mark.parametrize("opening", ["不过可以了", "不过这样可以", "可以"])
def test_a_yes_behind_but_does_not_put_a_plan_aside(opening):
    assert said(["第二段降3dB" + PLAN, f"{opening}，第三段降1dB", "可以"])[0] == {"b": -3.0, "c": -1.0}


@pytest.mark.parametrize(
    ("first", "denied", "goes_on"),
    [
        ("第二段降3dB", "第一段", True),
        ("第二段降3dB", "音乐", True),
        ("音乐降3dB", "前两段", True),
        ("第二段降3dB", "前两段", False),
        ("第二段降3dB", "第一段和第二段", False),
        ("第二段降3dB", "后两段", False),
        ("每段降3dB", "第一段", False),
    ],
)
def test_a_place_that_is_denied_may_take_in_the_one_that_was_changed(first, denied, goes_on):
    does = said([first, f"再降一点，不是{denied}"])[0]
    assert (does == said([first, "再降一点"])[0]) is goes_on and (does == ASKS) is not goes_on


@pytest.mark.parametrize(
    "off", ["不要这个方案了", "这个方案不要了", "放弃这个方案", "取消方案", "不要方案了", "这个方案算了", "算了"]
)
def test_a_plan_can_be_called_off_by_name(off):
    turns = ["第二段降3dB" + PLAN, off]
    assert said(turns) == (ASKS, "好，作品保持现在这一版。还要改什么，直接说就行。")
    assert said([*turns, "可以"])[0] == ASKS
    assert said([*turns, "第三段降1dB"])[0] == {"c": -1.0}
    if off != "不要方案了":  # beside another change it may be for no more plans
        assert said([turns[0], f"{off}，第三段降1dB", "可以"])[0] == {"c": -1.0}


@pytest.mark.parametrize(
    "words", ["不用给方案，直接改", "不要方案，直接出片", "第二段可以，按方案做", "整体可以，直接出片"]
)
def test_to_want_no_more_plans_or_to_praise_a_place_does_not_call_it_off(words):
    assert said(["第二段降3dB" + PLAN, words])[0] == {"b": -3.0}


@pytest.mark.parametrize(
    ("words", "more"),
    [
        ("太吵了，第三段降1dB", {"c": -4.0}),
        ("第三段太吵了，降1dB", {"c": -4.0}),
        ("第三段太吵了，第三段再降1dB，谢谢", {"c": -4.0}),
        ("第三段太小了，升1dB", {"c": -2.0}),
        ("第三段太小了，改成降1dB", {"c": -1.0}),
        ("第三段太吵了，改成降5dB", {"c": -5.0}),
        ("音乐太吵了，降2dB", {"music": -4.0}),
        ("音乐太吵了，小一点", {"music": -5.0}),
        ("太吵了，音乐再小声一点", {"music": -5.0}),
        ("旁白太小了，升2dB", dict.fromkeys(["voice-a", "voice-b", "voice-c"], 0.0)),
    ],
)
def test_a_complaint_beside_its_wish_joins_a_plan(words, more):
    """Before the wish took the place of the plan."""
    plan = "每段降3dB" + PLAN
    assert said([plan, words, "可以"])[0] == {**dict.fromkeys(CLIPS, -3.0), **more}


@pytest.mark.parametrize("wish", ["整体降1dB", "整体小声一点", "整体再小声一点", "每段降1dB"])
@pytest.mark.parametrize("before", [["音乐降3dB"], ["第二段降3dB" + PLAN]])
def test_praise_behind_a_wish_for_all_is_asked_about_too(before, wish):
    does, question = said([*before, f"{wish}，第二段可以"])
    assert does == ASKS and f"“{wish}”会连第2段一起改" in question


@pytest.mark.parametrize("words", ["整体降1dB，第二段可以", "第二段可以，整体降1dB"])
def test_praise_is_no_place_for_the_very_first_change(words):
    assert said([words])[0] == ASKS
    assert said(["第三段降1dB，第二段可以"])[0] == {"c": -1.0}


def test_a_question_quotes_what_was_typed():
    assert "“整体再小声一点，太小了”" in said(["第二段降3dB", "整体再小声一点，太小了"])[1]


@pytest.mark.parametrize(
    "words",
    ["第三段降2dB，太小了", "第一段降3dB，有点小", "再降1dB，太小了", "再小声一点，太小了", "整体再小声一点，太小了"],
)
def test_the_order_of_complaint_and_wish_makes_no_difference(words):
    assert said(["第二段降3dB", words])[0] == ASKS
    assert isinstance(said(["第二段降3dB", words.replace("太小了", "太吵了").replace("有点小", "太吵了")])[0], dict)
    plan = "每段降3dB" + PLAN
    assert said([plan, words])[0] == said([plan, words, "可以"])[0] == ASKS
    assert said([plan, words, "按方案做"])[0] == dict.fromkeys(CLIPS, -3.0)


@pytest.mark.parametrize(
    ("turns", "does"),
    [
        (["第二段可以", "第三段再降1dB", "可以"], {"a": -3.0, "b": -3.0, "c": -4.0}),
        (["第三段降2dB，算了", "按方案做"], {"a": -3.0, "b": -3.0, "c": -3.0}),
        (["第三段降2dB，算了", "第三段再降2dB", "可以"], {"a": -3.0, "b": -3.0, "c": -5.0}),
        (["第二段可以", "不要这个方案了", "可以"], ASKS),
    ],
)
def test_the_plan_is_still_there_after_a_question(turns, does):
    assert said(["每段降3dB" + PLAN, *turns])[0] == does


def test_nothing_goes_on_from_a_change_that_was_called_off():
    assert said(["第二段降3dB", "第三段降2dB，算了", "再降1dB"])[0] == ASKS
    assert said(["第三段降3dB，算了", "可以"])[0] == ASKS


@pytest.mark.parametrize("wish", ["音量降2dB", "降2dB", "小声点", "再小声点", "声音小一点", "再降2dB", "改成降5dB"])
def test_a_wish_without_a_place_is_not_for_the_clip_that_is_fine(wish):
    """Before only "再降2dB" was asked about, and the others changed the clip that was praised."""
    for before in ["每段降3dB", "整体降3dB", "音乐降3dB", "第三段降3dB"]:
        does, question = said([before, f"第二段可以，{wish}"])
        assert does == ASKS and f"“{wish}”要改的是哪几段" in question
    assert said(["第二段降3dB", f"第二段可以，{wish}"])[0].keys() == {"b"}
    assert said(["每段降3dB", f"第二段可以，第三段{wish}"])[0].keys() == {"c"}


def test_what_is_no_wish_for_a_level_is_not_asked_about():
    assert "哪几段" not in said(["每段降3dB", "第二段可以，标题大一点"])[1]
    assert "哪几段" not in said(["每段降3dB", "第二段可以，导出"])[1]


def test_a_sound_that_stays_does_not_hide_the_praise():
    plan = "第一段降3dB，第三段降2dB" + PLAN
    for words in ["声音再大一点，旁白先别动，第三段好了", "第三段好了，画面别动，再升1dB"]:
        assert said([plan, words])[0] == said([plan, words, "可以"])[0] == ASKS
    question = said(["第二段降3dB", "第二段和第三段可以，画面别动，再升1dB"])[1]
    assert "“再升1dB”要改的是哪几段" in question


@pytest.mark.parametrize(("feel", "number"), [("第三段小声一点", "第三段降3dB"), ("旁白大声一点", "旁白升3dB")])
@pytest.mark.parametrize(
    "words",
    ["再降1dB", "再小声一点", "第三段再降1dB", "旁白降2dB", "第二段别动", "第二段也一样", "整体再降1dB", "不对，降5dB"],
)
def test_a_plan_by_feel_goes_on_like_the_same_one_in_numbers(feel, number, words):
    """Before "小声一点" was told again as "小一点", which is not known to be about sound, and what was added was lost."""
    assert said([feel + PLAN, words, "可以"])[0] == said([number + PLAN, words, "可以"])[0]


@pytest.mark.parametrize(
    ("turns", "does"),
    [
        (["第三段小声一点" + PLAN, "再降1dB", "可以"], {"c": -4.0}),
        (["第三段小声一点" + PLAN, "旁白降2dB", "可以"], {"c": -3.0, **dict.fromkeys(NARRATION, -4.0)}),
        (["每段小声一点" + PLAN, "第二段再降1dB", "可以"], {"a": -3.0, "b": -4.0, "c": -3.0}),
        (["旁白小声一点" + PLAN, "再降1dB", "可以"], dict.fromkeys(NARRATION, -6.0)),
        (["最后一段小声一点" + PLAN, "第二段别动", "可以"], {"c": -3.0}),
    ],
)
def test_what_is_added_to_a_plan_by_feel_is_done(turns, does):
    assert said(turns)[0] == does


@pytest.mark.parametrize("words", ["音量降2dB，旁白不变，第一段可以", "第一段可以，小声点", "第一段可以，降到-5dB"])
def test_the_clip_that_is_fine_is_not_changed_by_a_plan(words):
    turns = ["旁白降3dB" + PLAN, words]
    assert said(turns)[0] == said([*turns, "可以"])[0] == ASKS
    assert "要改的是哪几段" in said(turns)[1]


def test_a_plan_is_let_go_of_only_when_all_of_it_is_to_stay():
    plan = "每段降3dB" + PLAN
    assert said([plan, "最后一段可以，前两段保持不变，旁白再小一点"]) == (ASKS, held_back.ASIDE_QUESTION)
    assert said(["第二段降3dB" + PLAN, "第二段别动，第三段降1dB", "可以"])[0] == {"c": -1.0}


@pytest.mark.parametrize("wish", ["再降1dB", "再小声一点", "再小一点"])
def test_praise_of_another_place_behind_the_wish_changes_nothing_of_it(wish):
    """ "再降1dB，第三段可以" goes on from the 2nd; in "第三段可以，再降1dB" it may be of the 3rd."""
    alone = said(["第二段降3dB", wish])[0]
    for fine in ["第三段可以", "音乐挺好"]:
        assert said(["第二段降3dB", f"{wish}，{fine}"])[0] == alone
    assert said(["第二段降3dB", f"第三段可以，{wish}"])[0] == ASKS
    assert said(["每段降3dB", f"{wish}，第三段可以"])[0] == ASKS
    assert said(["整体降3dB", f"{wish}，旁白可以"])[0] == ASKS


@pytest.mark.parametrize(
    "words", ["整体小声一点，太吵了", "太吵了，整体小声一点", "太吵了，整体再小声一点", "太吵了，全部小声一点"]
)
def test_the_whole_is_the_whole_in_a_plan_beside_a_complaint(words):
    plan = "第二段降3dB" + PLAN
    assert said([plan, words, "可以"])[0] == said([plan, "整体小声一点", "可以"])[0] != {"b": -6.0}


def test_each_is_not_only_the_clip_that_is_complained_about():
    plan = "整体降3dB" + PLAN
    assert said([plan, "第三段太吵了，都再降1dB"]) == (ASKS, held_back.ASIDE_QUESTION)


@pytest.mark.parametrize("before", ["整体降3dB", "每段降3dB", "前两段降3dB"])
def test_a_part_of_the_plan_that_is_fine_is_not_changed_with_the_rest(before):
    turns = [before + PLAN, "再小一点，第二段挺好"]
    assert said(turns)[0] == said([*turns, "可以"])[0] == ASKS
    alone = said([before + PLAN, "再小一点，前两段挺好", "可以"])[0]
    assert alone == ({"a": -6.0, "b": -6.0} if before == "前两段降3dB" else ASKS)


@pytest.mark.parametrize("before", ["最后一段降3dB", "第三段降3dB"])
def test_a_part_that_the_plan_does_not_reach_is_no_question(before):
    assert said([before + PLAN, "再小一点，第一段挺好", "可以"])[0] == {"c": -6.0}


@pytest.mark.parametrize(
    "words",
    [
        "全部升1dB，第一段调低一点",
        "整体降3dB，第三段小一点，谢谢",
        "前两段升1dB，第一段小一点",
        "每段升1dB，第一段大一点",
    ],
)
def test_a_wish_for_a_part_of_it_is_not_lost(words):
    """Before only the first of the two was done, and nobody was told."""
    assert said([words])[0] == said(["第二段降3dB", words])[0] == "PLAN_TWO_VALUES"


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("第三段升1dB，第一段调低一点", {"a": -3.0, "c": 1.0}),
        ("第二段降3dB，调小一点", {"b": -3.0}),
        ("前两段降3dB，前两段小一点", {"a": -3.0, "b": -3.0}),
        ("第三段有点吵，每段降3dB", {"a": -3.0, "b": -3.0, "c": -3.0}),
    ],
)
def test_more_words_for_the_same_change_are_no_second_one(words, does):
    assert said([words])[0] == does


ALL_THREE = {**{sound: -5.0 for sound in ("music", "voice-a", "voice-b", "voice-c")}, "a": -3.0, "b": -3.0, "c": -3.0}


@pytest.mark.parametrize(
    "words",
    [
        "整体太吵了，再小一点",
        "整体太吵了，小声一点",
        "整体有点吵，再低一点",
        "全部太大声了，调小点",
        "整体太吵了，再降3dB",
    ],
)
def test_a_complaint_about_the_whole_is_mended_everywhere(words):
    """Before only the clip that was changed last was turned down, or the user was asked what kind of video it is."""
    assert said(["第二段降3dB", words])[0] == said([words.replace("再", "")])[0] == ALL_THREE
    in_plan = said(["第二段降3dB" + PLAN, words, "可以"])[0]
    assert in_plan == {**ALL_THREE, "b": -6.0}


@pytest.mark.parametrize("words", ["整体太小了，再大一点", "整体声音太小了，再大一点"])
def test_too_little_of_the_whole_is_too_quiet_after_changes_of_level(words):
    louder = {**{sound: 1.0 for sound in ("music", "voice-a", "voice-b", "voice-c")}, "a": 3.0, "b": 3.0, "c": 3.0}
    assert said(["第二段降3dB", words])[0] == louder


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("太吵了，第三段再降1dB", {"c": -1.0}),
        ("第三段太吵了，再降1dB", {"c": -1.0}),
        ("太吵了，再降1dB", {"b": -1.0}),
    ],
)
def test_a_wish_that_names_its_place_or_a_complaint_that_names_none_is_as_before(words, does):
    assert said(["第二段降3dB", words])[0] == does


@pytest.mark.parametrize("lead", ["", "接着", "然后", "先", "那么"])
@pytest.mark.parametrize("words", ["前两段还是太大声，算了", "第三段再小声一点，算了", "第三段降1dB，算了"])
def test_a_word_before_it_hides_no_second_thought(lead, words):
    turns = ["第二段降3dB" + PLAN, lead + words]
    assert said(turns)[0] == ASKS
    assert said([*turns, "按方案做"])[0] == {"b": -3.0}


def test_a_clip_called_by_what_is_in_it_can_be_fine():
    """Before "说话的那段可以" was taken for a request to cut a talk, and "小声点" behind it turned everything down."""
    turns = ["每段降3dB", "说话的那段可以"]
    assert said(turns) == (ASKS, KEPT)
    for wish in ("小声点", "音量降2dB", "再降2dB"):
        what, question = said([*turns, wish])
        assert what == ASKS and "哪一处" in question
    plan = ["每段降3dB" + PLAN, "说话的那段可以"]
    assert said(plan)[0] == ASKS
    assert said([*plan, "可以"])[0] == {"a": -3.0, "b": -3.0, "c": -3.0}


@pytest.mark.parametrize("words", ["删掉说话的那段可以", "剪短说话的那段可以吗", "把说话的那段放大可以"])
def test_what_is_asked_of_a_clip_is_no_praise_of_it(words):
    assert said(["每段降3dB", words])[1] != KEPT


@pytest.mark.parametrize("words", ["做吧，麻烦了", "那就做吧，麻烦了", "可以，麻烦你了", "好的，麻烦您了"])
def test_a_yes_with_many_thanks_is_a_yes(words):
    assert said(["第二段降3dB" + PLAN, words])[0] == {"b": -3.0}


@pytest.mark.parametrize("before", ["整体降3dB", "旁白升3dB"])
def test_what_cannot_be_heard_is_not_turned_down_further(before):
    for turns in ([before], [before + PLAN]):
        what, question = said([*turns, "旁白听不清，再降2dB"])
        assert what == ASKS and "反的" in question


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("音乐降1dB，听不清", {"b": -3.0, "music": -3.0}),
        ("旁白听不清，音乐降1dB", {"b": -3.0, "music": -3.0}),
        ("旁白听不清，旁白升1dB", {"b": -3.0, "voice-a": -1.0, "voice-b": -1.0, "voice-c": -1.0}),
        ("第二段听不清，第二段升1dB", {"b": -2.0}),
        ("旁白听不清，音乐升1dB", ASKS),
        ("第三段听不清，第二段升1dB", ASKS),
    ],
)
def test_what_mends_a_voice_that_cannot_be_heard_joins_the_plan(words, does):
    assert said(["第二段降3dB" + PLAN, words, "可以"])[0] == does


@pytest.mark.parametrize("word", ["配音", "画外音", "解说"])
@pytest.mark.parametrize(
    "talk_",
    [
        ("除了{}都降3dB",),
        ("整体降3dB，{}别动",),
        ("第二段降3dB，{}别动", "太吵了，再降1dB"),
        ("整体降3dB", "再降1dB，{}别动"),
        ("第二段降3dB" + PLAN, "{}别动，再降1dB", "可以"),
        ("整体降3dB", "{}降多了"),
        ("音乐降3dB", "{}和音乐再降1dB"),
        ("整体降3dB", "除了{}，再降1dB"),
        ("整体降3dB", "{}改回去"),
        ("把{}调到-6dB",),
        ("整体降3dB" + PLAN, "{}就不改了", "可以"),
    ],
)
def test_every_word_for_the_narration_is_the_same_voice(word, talk_):
    """Before "除了配音都降3dB" turned the narration down as well."""
    does = said([turn.format("旁白") for turn in talk_])[0]
    assert isinstance(does, dict)
    assert said([turn.format(word) for turn in talk_])[0] == does


@pytest.mark.parametrize(
    "words",
    [
        "给第二段加个配音",
        "配音换成女声",
        "用AI配音",
        "做一个影视解说",
        "配音稿太长了",
        "不用配音",
        "音轨 配音 降3dB",
        "配音.mp3降3dB",
        "配音",
    ],
)
def test_what_is_to_be_made_keeps_its_name(words):
    assert voices.in_one_word(words) == words


@pytest.mark.parametrize("words", ["旁白可以 ，音乐降2dB", "第二段可以 ， 音乐降2dB", "好的  ，音乐降2dB ！"])
def test_a_space_before_a_comma_is_nothing(words):
    assert said(["整体降3dB", words])[0] == said(["整体降3dB", words.replace(" ", "")])[0] == {"music": -4.0}


@pytest.mark.parametrize("wish", ["再降一点", "再调低一点", "再往下压一点", "降低点", "再小一点"])
@pytest.mark.parametrize("before", [(), ("第二段降3dB",), ("音乐降3dB",)])
def test_a_bit_less_of_the_whole_in_other_words(before, wish):
    assert said([*before, f"整体太吵了，{wish}"])[0] == said(["整体小声一点"])[0]


@pytest.mark.parametrize(
    "words",
    [
        "太暗了，再提一点",
        "再提一点，太暗了",
        "太长了，再减一点",
        "整体太暗了，再提一点",
        "画面有点糊，再加一点",
        "第二段太短了，再加一点",
        "太快了，再降一点",
    ],
)
@pytest.mark.parametrize("plan", [False, True])
def test_a_picture_that_is_wrong_moves_no_level(words, plan):
    """Before "太暗了，再提一点" after "第二段降3dB" turned the clip up again."""
    talk_ = ["第二段降3dB" + PLAN, words, "可以"] if plan else ["第二段降3dB", words]
    assert said(talk_)[0] in (({"b": -3.0},) if plan else ()) + (None, ASKS, "PLAN_TEMPLATE_UNAVAILABLE")


@pytest.mark.parametrize("words", ["太暗了，再大声一点", "声音还是不够清楚，再大一点"])
def test_a_level_said_as_such_is_done(words):
    assert said(["第二段降3dB", words])[0] == {"b": 3.0}


@pytest.mark.parametrize("before", [(), ("第二段降3dB",)])
@pytest.mark.parametrize(
    "words",
    [
        "整体降1dB，第三段不够响",
        "第三段不够响，整体降1dB",
        "整体降1dB，第三段还不够",
        "整体小声一点，音乐还不够响",
        "整体降1dB，不够响",
        "整体降1dB，声音不够",
        "整体小声一点，第三段太小声了",
        "整体再大声一点，音乐太吵了",
        "音乐听不清，整体降1dB",
        "每段降1dB，第三段太小声了",
        "前两段降1dB，第二段有点小",
        "还不够大声，再小一点",
    ],
)
def test_a_wish_for_all_of_it_does_not_drop_what_is_wrong_with_a_part(before, words):
    """Before "第三段不够响" beside "整体降1dB" was left out, and the third clip was turned down as well."""
    assert not isinstance(said([*before, words])[0], dict)


@pytest.mark.parametrize(
    "words",
    ["整体再小声一点，还不够", "还不够，整体再小声一点", "整体再小声一点，还不够小声", "整体小声一点，第三段太吵了"],
)
def test_a_reason_that_goes_the_same_way_is_no_question(words):
    assert said(["第二段降3dB", words])[0] == said(["整体小声一点"])[0]


@pytest.mark.parametrize("before", [(), ("第二段降3dB",), ("第二段1.5倍速",)])
@pytest.mark.parametrize("slow", ["还不够快", "不够慢", "速度还不够", "语速还是不够快"])
@pytest.mark.parametrize("wish", ["整体降1dB", "整体再小声一点"])
def test_not_fast_enough_is_no_reason_for_a_level(before, slow, wish):
    """Before "还不够快" beside "整体降1dB" was left out, and everything was turned down without a word on the speed."""
    for words in (f"{wish}，{slow}", f"{slow}，{wish}"):
        assert not isinstance(said([*before, words])[0], dict)


def test_not_loud_enough_goes_up():
    assert said(["第二段降3dB", "整体不够响，再大一点"])[0] == said(["整体大声一点"])[0]


@pytest.mark.parametrize(
    "words",
    [
        "第二段降1dB，第三段太小声了",
        "音乐降1dB，第三段太小声了",
        "每段降1dB，音乐太小声了",
        "音乐太大听不清旁白，降2dB",
        "音乐降1dB，旁白听不清",
    ],
)
def test_what_is_wrong_elsewhere_is_not_against_a_wish(words):
    assert not second_thoughts.is_against_itself(words)


@pytest.mark.parametrize(
    "words", ["第三段旁白听不清，音乐降1dB", "音乐降1dB，第一段和第三段旁白听不清", "第三段听不清，音乐小一点"]
)
def test_the_clip_where_nothing_can_be_heard_stays_in_the_plan(words):
    """Before the plan was to turn down all of the music, and a yes did so without asking."""
    out, _ = talk(["第二段降3dB，先给方案", words, "可以"], EACH_SOUND)
    assert out[-1] == "PLAN_MUSIC_REACHES_FURTHER"


@pytest.mark.parametrize("wait", ["先别执行", "先不要执行", "先别做", "暂时别动"])
@pytest.mark.parametrize("yes", ["可以", "按方案做"])
def test_a_plan_that_is_not_to_be_done_yet_is_done_after_the_yes(wait, yes):
    for words in (f"第三段降3dB，先给方案，{wait}", f"第三段降3dB，{wait}，先给方案"):
        out, _ = talk([words, yes], EACH_SOUND)
        assert out == ["PLAN_NOTHING_TO_RENDER", {"c": -3.0}]


def test_a_plan_that_is_taken_back_is_no_plan():
    assert said(["第三段降3dB，先给方案，算了"])[0] == ASKS


@pytest.mark.parametrize("name", ["整体再小声一点.mp3", "整体太吵了，再小一点.mp3", "配音降3dB.mp3"])
def test_the_name_of_a_file_is_not_put_in_other_words(name):
    _, state = talk(["背景音乐换个更好听的", name], EACH_SOUND)
    assert name in state.turns[-1]["spec"]["query"].replace(",", "，")
