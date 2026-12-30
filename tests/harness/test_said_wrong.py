"""Small things people say after a change: "说错了,是第3段", "第2段够了", "后两段改回去", "音乐和第2段都再降1dB"."""

import pytest

from harness.intent import session
from test_going_on import talk
from test_planned import EACH_SOUND

WAITS, ASKS, STAYS = "PLAN_NOTHING_TO_RENDER", "PLAN_BLOCKED_BY_QUESTION", "PLAN_CONTRADICTS_FREEZE"
EARLIER = "PLAN_BASE_NOT_CURRENT"  # back to the version before it, then the right clip


@pytest.mark.parametrize("wrong", ["不对，", "说错了，", "我说错了，", "刚才说错了，", "口误，", "弄错了，", "不，"])
def test_said_wrong_is_a_correction(wrong):
    plan = "第二段降3dB，先给方案"
    assert talk([plan, f"{wrong}第三段", "可以"])[0] == [WAITS, WAITS, {"c": -3.0}]
    assert talk([plan, f"{wrong}是第三段", "可以"])[0] == [WAITS, WAITS, {"c": -3.0}]
    assert talk([plan, f"{wrong}升3dB", "可以"])[0] == [WAITS, WAITS, {"b": 3.0}]
    assert talk(["第二段降3dB", f"{wrong}升3dB"])[0] == [{"b": -3.0}, {"b": 6.0}]  # what it has comes off
    assert talk(["第二段降3dB", f"{wrong}是第三段"])[0] == [{"b": -3.0}, EARLIER]


@pytest.mark.parametrize("wrong", ["搞错了", "弄错了", "说错了", "口误", "我说错了", "不对"])
def test_said_wrong_needs_no_comma(wrong):
    plan = "第二段降3dB，先给方案"
    for clip in ("第三段", "是第三段", "应该是第三段"):
        assert talk([plan, f"{wrong}{clip}", "可以"])[0] == [WAITS, WAITS, {"c": -3.0}], clip
    assert talk([plan, f"{wrong}是降5dB", "可以"])[0] == [WAITS, WAITS, {"b": -5.0}]
    assert talk(["第二段降3dB", f"{wrong}升3dB"])[0] == [{"b": -3.0}, {"b": 6.0}]


def test_one_clip_and_not_the_other():
    for words in ("是第三段，不是第二段", "应该是第三段，不是第二段", "不是第二段，是第三段"):
        assert talk(["第二段降3dB，先给方案", words, "可以"])[0][-1] == {"c": -3.0}, words


@pytest.mark.parametrize(
    "words",
    ["第3条字幕打错了，改成“你好”", "音乐选错了，换一首", "改错字", "不，谢谢", "不要第三段", "不错", "说错的地方剪掉"]
    + ["说错了第三段的台词", "把说错了的那句删掉", "第三段说错了"],
)
def test_other_words_with_a_no_or_a_mistake_in_them_are_no_correction(words):
    assert not session.split_correction(words.replace("，", ","))[0]


@pytest.mark.parametrize("words", ["第二段够了", "够了", "够大声了", "差不多了"])
def test_enough_leaves_the_work_as_it_is(words):
    out, state = talk(["第二段降3dB", words])
    assert out[-1] == ASKS and state.turns[-1]["spec"]["ask"]["question"].startswith("好，作品保持现在这一版")


@pytest.mark.parametrize("words", ["第二段小一点，第三段大一点", "音乐调小，第三段调大", "第二段快一点，第三段慢一点"])
def test_each_clip_its_own_way_is_a_local_revision_and_no_question_of_pace(words):
    out, state = talk([words])
    assert out == [None] and state.turns[-1]["spec"]["intents"][0]["target"] == "raven-local-revision"


@pytest.mark.parametrize("change", ["每段降3dB", "整体降3dB"])
def test_any_clips_go_back_after_a_change_of_all(change):
    for words, clips in {
        "后两段改回去": "bc",
        "最后一段改回去": "c",
        "除了第二段都改回去": "ac",
        "除了最后一段都改回去": "ab",
    }.items():
        assert talk([change, words])[0][-1] == dict.fromkeys(clips, 3.0), words
    # which clip the last one is, and what else it got, only the work tells
    assert talk([change, "第三段再降1dB", "最后一段改回去"])[0][-1] is None
    assert talk(["第二段和第三段降3dB", "后两段改回去"])[0][-1] is None


def test_all_but_some_clips_are_not_to_change_in_a_plan_for_every_clip():
    plan = "每段降3dB，先给方案"
    for words in ("除了第二段都不改了", "除了第二段，其他都不改了", "只改第二段"):
        assert talk([plan, words, "可以"])[0] == [WAITS, WAITS, {"b": -3.0}], words
    assert talk([plan, "除了第二段和第三段都不改了，直接改"])[0][-1] == {"b": -3.0, "c": -3.0}


def test_every_clip_the_same():
    assert talk(["第二段降3dB", "每段都一样"])[0][-1] == {"a": -3.0, "c": -3.0}
    assert talk(["第二段降3dB", "每段都一样，先给方案", "可以"])[0][-1] == {"a": -3.0, "c": -3.0}


VOICES = ("voice-a", "voice-b", "voice-c")


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("音乐和第二段都降1dB", {"music": -3.0, "b": -1.0}),
        ("音乐和第二段、第三段降1dB", {"music": -3.0, "b": -1.0, "c": -1.0}),
        ("音乐和最后一段都降2dB", {"music": -4.0, "c": -2.0}),
        ("旁白和第二段都降1dB", {**dict.fromkeys(VOICES, -3.0), "b": -1.0}),
        ("第二段的旁白和第三段的原声降1dB", {"voice-b": -3.0, "c": -1.0}),
        ("第二段的原声和音乐降1dB", "PLAN_MUSIC_REACHES_FURTHER"),  # the music under that clip
        ("第二段和音乐降1dB", {"b": -1.0, "music": -3.0}),
        ("音乐、旁白和第二段都降1dB", {**dict.fromkeys(("music", *VOICES), -3.0), "b": -1.0}),
        ("除了音乐和第二段都降1dB", "PLAN_SEGMENT_UNCLEAR"),
    ],
)
def test_a_sound_and_clips_in_one_list(words, does):
    assert talk([words], EACH_SOUND)[0] == [does]


@pytest.mark.parametrize(
    ("plan", "words", "does"),
    [
        ("音乐降3dB", "音乐和旁白都再降1dB", {"music": -6.0, **dict.fromkeys(VOICES, -3.0)}),
        ("第二段降3dB", "旁白和音乐都小一点", {"b": -3.0, "music": -5.0, **dict.fromkeys(VOICES, -5.0)}),
        ("第二段降3dB", "音乐和第三段都降1dB", {"b": -3.0, "c": -1.0, "music": -3.0}),
        (
            "整体降3dB",
            "音乐和第二段都再降1dB",
            {"a": -3.0, "b": -4.0, "c": -3.0, "music": -6.0, **dict.fromkeys(VOICES, -5.0)},
        ),
    ],
)
def test_a_list_beside_a_plan_leaves_nothing_of_the_plan_out(plan, words, does):
    assert talk([f"{plan}，先给方案", words, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, does]
    assert talk([f"{plan}，先给方案", f"{words}，直接改"], EACH_SOUND)[0] == [WAITS, does]


@pytest.mark.parametrize(
    "no", ["不", "不，谢谢", "不用了", "不需要了", "不用了，谢谢", "算了", "到此为止", "不，就这样"]
)
def test_a_no_leaves_the_work_as_it_is(no):
    out, state = talk(["第二段降1dB，先给方案", no, "可以"])
    assert out == [WAITS, ASKS, ASKS]  # a yes after it does not bring the plan back
    out, state = talk(["第二段降1dB", no])
    assert out[-1] == ASKS and "作品保持现在这一版" in state.turns[-1]["spec"]["ask"]["question"]
    assert talk(["第二段降1dB", no, "再降一点"])[0][-1] == {"b": -3.0}
    assert talk(["第三段换成别的素材", no, "可以"])[0][-1] == ASKS  # nor what nobody has done yet


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        ("第二段降5dB", "再降1dB", {"b": -1.0}),
        ("第二段降5dB", "再升2dB，直接改", {"b": 2.0}),
        ("第二段降5dB", "音量再降1dB", {"b": -1.0}),
        ("第二段降5dB", "整体再降1dB", {"a": -1.0, "b": -1.0, "c": -1.0} | dict.fromkeys(EACH_SOUND, -3.0)),
        ("音乐降5dB", "音量再降1dB", {"music": -3.0}),
        ("音轨 voice-b 降5dB", "再降1dB", {"voice-b": -3.0}),
        ("第二段降5dB，第三段升1dB", "再降1dB", {"b": -1.0, "c": -1.0}),
        ("第二段降5dB", "降多了2dB", {"b": 2.0}),
        ("第二段降5dB", "多降了2dB", {"b": 2.0}),
        ("第二段降5dB", "少降了1dB", {"b": -1.0}),
        ("第二段升3dB", "升多了1dB，直接出片", {"b": -1.0}),
        ("第二段和第三段降5dB", "第二段降多了2dB", {"b": 2.0}),
    ],
)
def test_so_much_more_or_less_goes_on_from_the_change_before(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize("words", ["旁白降多了2dB", "第三段降多了2dB", "升多了2dB"])
def test_too_much_of_what_was_not_changed_is_not_guessed_at(words):
    assert not isinstance(talk(["第二段降5dB", words], EACH_SOUND)[0][-1], dict)


def test_so_much_too_much_of_a_plan_changes_its_number():
    assert talk(["第二段降5dB，先给方案", "降多了2dB", "可以"])[0] == [WAITS, WAITS, {"b": -3.0}]
    assert talk(["第二段降5dB，先给方案", "少降了1dB", "可以"])[0] == [WAITS, WAITS, {"b": -6.0}]


def test_a_no_beside_a_yes_is_no_answer():
    done, _ = talk(["第二段音乐降1dB", "不，可以"], {"music": ("a", 0, 3)})
    assert done == ["PLAN_MUSIC_REACHES_FURTHER", ASKS]
    assert not isinstance(talk(["第二段降3dB，先给方案", "不，可以"])[0][-1], dict)


@pytest.mark.parametrize(
    "words",
    [
        *("不用了，直接做", "不用了，直接导出吧", "不需要，直接改", "不用，开始吧"),
        *("不用了，直接做，谢谢", "不用了，直接导出，谢谢", "谢谢，不用了，直接做", "不用了，直接做，辛苦了"),
        *("不用了，可以，不用问我了", "不用了，按这个来，不用问我了"),
        *("不，直接出片", "不，直接做", "不，直接导出，谢谢"),
    ],
)
def test_no_need_of_a_plan_is_no_no_to_the_change(words):
    assert talk(["第二段降3dB，先给方案", words], EACH_SOUND)[0][-1] == {"b": -3.0}


def test_no_need_after_the_work_is_done_leaves_it():
    assert talk(["第二段降3dB", "不用了，导出吧"], EACH_SOUND)[0][-1] == ASKS


def test_no_beside_an_export_does_not_do_the_plan():
    assert talk(["第二段降3dB，先给方案", "不，导出吧"], EACH_SOUND)[0][-1] == ASKS
