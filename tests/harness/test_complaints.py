"""What is said of how loud a sound is: "听不清", "音乐盖住人声了", "太吵了", alone, beside a change and after one."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests/harness")]

from test_going_on import talk  # noqa: E402
from test_planned import ASKS, EACH_SOUND, WAITS  # noqa: E402

from harness.intent import further, session, taste  # noqa: E402
from harness.intent import normalize as nz  # noqa: E402

LOWER, LOUDER = {"music": -5.0}, dict.fromkeys(("voice-a", "voice-b", "voice-c"), 1.0)


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("人声听不清，音乐小一点", LOWER),
        ("听不清人声，音乐小一点", LOWER),
        ("音乐小一点，人声听不清", LOWER),
        ("音乐太吵了，听不清人声，小一点", LOWER),
        ("音乐太吵了，盖住人声了，小一点", LOWER),
        ("音乐盖过人声了，小一点", LOWER),
        ("音乐把人声盖住了，音乐降3dB", LOWER),
        ("人声被音乐盖住了，小一点", LOWER),
        ("音乐盖住旁白了，旁白大一点", LOUDER),
        ("听不清，旁白大一点", LOUDER),
        ("旁白听不清，大一点", LOUDER),
        ("音乐盖住了旁白，音乐小一点，旁白大一点", LOWER | LOUDER),
        ("第二段听不清楚，大声一点", {"b": 3.0}),
        ("第二段旁白听不清，大一点", {"voice-b": 1.0}),
        ("第三段降3dB，旁白听不清", {"c": -3.0}),  # no reason to turn the narration down
        ("第二段听不清，第三段降3dB", {"c": -3.0}),
    ],
)
def test_a_complaint_is_the_reason_for_the_change_beside_it(words, does):
    assert talk([words], EACH_SOUND)[0] == [does]


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        ("音乐降3dB", "还是听不清", LOWER),
        ("音乐降3dB", "还是听不见人声", LOWER),
        ("音乐降3dB", "人声还是听不清", LOWER),
        ("音乐降3dB", "音乐还是盖住人声了", LOWER),
        ("音乐降3dB", "再小一点", LOWER),
        ("第二段降3dB", "再小点", {"b": -3.0}),
        ("旁白升3dB", "还是听不清", LOUDER),
        ("第二段升3dB", "还是听不清楚", {"b": 3.0}),
        # the change went the other way, or was of another sound: which way to go now is not for a rule to tell
        ("音乐升3dB", "还是听不清", None),
        ("旁白降3dB", "还是听不清", None),
        ("第二段降3dB", "还是听不清", None),
        ("整体降3dB", "还是听不清", None),
        ("音乐降3dB", "第二段还是听不清", None),
        ("旁白升3dB", "还是被音乐盖住", None),
    ],
)
def test_still_not_heard_is_more_of_the_change_that_was_to_help(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize(
    "words",
    ["音乐太吵了", "音乐有点吵", "音乐太吵了，听不清人声", "音乐盖住人声了", "声音太小了", "旁白听不清", "整体太吵了"],
)
def test_a_complaint_alone_is_about_the_work_as_it_is(words):
    for turns in ([words], ["第二段降3dB", words]):
        out, state = talk(turns, EACH_SOUND)
        assert out[-1] is None
        spec = state.turns[-1]["spec"]
        assert [i["target"] for i in spec["intents"]] == ["raven-local-revision"]
        assert spec["session"]["base_turn"] == (0 if len(turns) > 1 else None), "the last change is not lost"


@pytest.mark.parametrize("words", ["音乐不好听", "音乐太吵了，换一首", "音乐太长了"])
def test_another_matter_than_how_loud_it_is_goes_where_it_went(words):
    _, state = talk([words], EACH_SOUND)
    assert state.turns[-1]["spec"]["intents"][0]["target"] != "raven-local-revision"


def test_a_plan_waits_beside_a_complaint():
    assert talk(["第二段降3dB，先给方案", "音乐太吵了"], EACH_SOUND)[0] == [WAITS, WAITS]


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("好多了，旁白大一点", LOUDER),
        ("不错，旁白大一点", LOUDER),
        ("好，旁白大一点", LOUDER),
        ("音乐可以了，旁白大一点", LOUDER),
        ("音乐好多了，旁白大一点", LOUDER),
        ("这样清楚多了，第二段再降1dB", {"b": -1.0}),
        ("好多了，再小一点", LOWER),
        ("可以，不过再小一点", LOWER),
        ("好多了，不过有点小了", {"music": -0.5}),
        ("好多了，就是有点小了", {"music": -0.5}),
        ("好，再降一点", LOWER),
    ],
)
def test_praise_before_the_next_wish(words, does):
    assert talk(["音乐降3dB", words], EACH_SOUND)[0][-1] == does


def test_a_yes_beside_a_plan_is_no_praise():
    out, _ = talk(["第二段降3dB，先给方案", "好，旁白大一点", "可以"], EACH_SOUND)
    assert out == [WAITS, WAITS, {"b": -3.0} | LOUDER]


@pytest.mark.parametrize("words", ["好多了", "好多了，谢谢", "清楚多了", "音乐好多了"])
def test_praise_alone_keeps_the_work_as_it_is(words):
    out, state = talk(["音乐降3dB", words], EACH_SOUND)
    assert out[-1] == ASKS and state.turns[-1]["spec"]["ask"]["question"].startswith("好，作品保持现在这一版")
    assert talk(["第二段降3dB", words, "第三段也这样"], EACH_SOUND)[0][-1] == {"c": -3.0}


@pytest.mark.parametrize("before", ["音轨 music 升3dB", "音轨 voice-b 升3dB", "整体升3dB", "音乐升3dB"])
def test_what_may_be_the_music_is_not_turned_up_for_a_voice(before):
    for words in ("还是听不清", "人声还是听不清"):
        assert talk([before, words], EACH_SOUND)[0][-1] is None, words


@pytest.mark.parametrize(
    ("before", "words"),
    [
        ("音乐降3dB", "音乐还是听不清"),  # the music itself, which went down
        ("音乐降3dB", "还是听不清音乐"),
        ("旁白升3dB", "原声还是听不清"),  # another sound than the one that went up
        ("第二段升3dB", "旁白还是听不清"),
    ],
)
def test_more_of_a_change_that_makes_it_worse_is_not_made(before, words):
    assert not isinstance(talk([before, words], EACH_SOUND)[0][-1], dict)


def test_what_is_hard_to_hear_goes_on_from_the_change_that_helps():
    assert talk(["音乐降3dB", "音乐还是盖住人声"], EACH_SOUND)[0][-1] == {"music": -5.0}
    assert talk(["原声升3dB", "人声还是听不清"], EACH_SOUND)[0][-1] == {"a": 3.0, "b": 3.0, "c": 3.0}


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        ("音乐降3dB", "现在太小了", {"music": -0.5}),  # half of it goes back
        ("音乐降6dB", "又太小了", {"music": 1.0}),
        ("音乐降3dB", "现在太大了", LOWER),
        ("音乐降3dB", "太大声了", LOWER),
        ("旁白升3dB", "现在太吵了", dict.fromkeys(LOUDER, -3.5)),
        ("音乐降3dB", "没什么变化", LOWER),
        ("音乐降3dB", "听不出区别", LOWER),
        ("旁白升3dB", "再来一点", LOUDER),
        ("第二段降3dB", "不明显", {"b": -3.0}),
        ("第二段降3dB", "有点小", {"b": 1.5}),
        ("第二段降3dB", "好多了，不过有点小", {"b": 1.5}),
        ("第二段降3dB", "太大声", {"b": -3.0}),
        ("第二段降3dB", "现在小一点", ASKS),  # it is so, or it is to be so
        ("旁白升3dB", "太吵了", None),  # that may be the music
        ("第二段降3dB", "音乐太大声了", None),
        ("第二段降3dB", "第三段现在太大了", None),
        ("音乐音量设为-6dB", "现在太小了", ASKS),  # nobody said which way that went
        ("音乐降3dB，旁白升3dB", "现在太小了", ASKS),
    ],
)
def test_how_it_is_now_is_too_much_or_too_little_of_the_change(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


def test_too_little_of_a_plan_may_be_the_number_itself():
    out, state = talk(["音乐降3dB，先给方案", "太小了"], EACH_SOUND)
    assert out[-1] in (WAITS, ASKS) and "1.5" not in state.turns[-1]["spec"]["query"]


@pytest.mark.parametrize(
    ("before", "words"),
    [
        ("第二段降3dB", "音乐不够"),  # that would be less of it
        ("第二段降3dB", "音乐不明显"),
        ("第二段降3dB", "再来一点音乐"),
        ("音乐降3dB", "再来一点音乐"),
        ("第二段降3dB", "旁白不够"),
        ("第二段降3dB", "第三段不够"),  # the third did not change
        ("第二段降3dB", "第三段没变化"),
        ("第三段放慢到0.8倍", "速度不够"),
    ],
)
def test_too_little_of_what_did_not_change_is_no_more_of_the_change(before, words):
    assert not isinstance(talk([before, words], EACH_SOUND)[0][-1], dict)


def test_too_little_of_what_changed_is_more_of_it():
    assert talk(["第二段降3dB", "第二段不够"], EACH_SOUND)[0][-1] == {"b": -3.0}
    assert talk(["音乐升3dB", "再来一点音乐"], EACH_SOUND)[0][-1] == {"music": 1.0}
    assert talk(["第二段降3dB", "变化不大"], EACH_SOUND)[0][-1] == {"b": -3.0}


@pytest.mark.parametrize("words", ["没变化", "完全没变", "没效果", "声音没变化", "没生效"])
def test_no_change_at_all_may_be_a_change_that_is_missing(words):
    out, state = talk(["第二段降3dB", words], EACH_SOUND)
    question = state.turns[-1]["spec"]["ask"]["question"]
    assert out[-1] == ASKS and "没有生效" in question and "“第2段再降3dB”" in question
    assert talk(["第二段降3dB", words, "第2段再降3dB"], EACH_SOUND)[0][-1] == {"b": -3.0}


def test_nothing_was_heard_of_a_plan():
    assert talk(["第二段降3dB，先给方案", "没什么变化", "可以"], EACH_SOUND)[0][-1] != {"b": -6.0}


@pytest.mark.parametrize(
    ("said", "then"),
    [
        ("不", "黄色"),
        ("没变化", "黄色"),
        ("第一段别动", "黄色"),
    ],
)
def test_which_colour_is_asked_until_it_is_answered(said, then):
    first, wish = "第二段降3dB", "字幕换个更好看的颜色"
    done, s = talk((first, wish, said))
    assert done[-1] == ASKS and "想换成什么样的" in s.turns[-1]["spec"]["ask"]["question"]
    done, s = talk((first, wish, said, then))
    assert done[-1] is None and s.turns[-1]["spec"]["query"] == "字幕颜色换成黄色"


@pytest.mark.parametrize(
    ("wish", "said", "becomes"),
    [
        *[
            ("第2条字幕换个好看的颜色", f"{said}第三条", "第3条字幕颜色换成黄色")
            for said in ("不对，是", "说错了，是", "不，", "不对，", "改成", "应该是", "")
        ],
        ("第2条字幕换个好看的颜色", "是第三条，不是第二条", "第3条字幕颜色换成黄色"),
        ("第2条字幕换个好看的颜色", "不对，是第三条字幕", "第3条字幕颜色换成黄色"),
        ("第2条字幕换个好看的颜色", "不对，是第三段", "第3段字幕颜色换成黄色"),
        ("字幕换个更好看的颜色", "说错了，是第三段", "第3段字幕颜色换成黄色"),
        ("第2段：字幕换个好看的颜色，音乐别动", "不对，是第三段", "第3段:字幕颜色换成黄色,音乐别动"),
        ("第一条别动，第2条字幕换个颜色", "不对，是第三条", "第1条别动,第3条字幕颜色换成黄色"),
        ("最后一条字幕换个好看的颜色", "不对，是第三条", "第3条字幕颜色换成黄色"),
        ("前两条字幕换个颜色，音乐别动", "不对，是后两条", "后2条字幕颜色换成黄色,音乐别动"),
        ("第2条字幕换个好看的颜色", "不对，是第一条和第三条", "第1条和第3条字幕颜色换成黄色"),
        ("第2条字幕换个好看的颜色", "不对，是第一条到第三条", "第1条到第3条字幕颜色换成黄色"),
        ("第2条字幕换个好看的颜色", "不对，是所有", "所有字幕颜色换成黄色"),
    ],
)
def test_the_place_that_was_meant_is_the_one_that_gets_the_colour(wish, said, becomes):
    done, s = talk(("第二段降3dB", wish, said))
    assert done[-1] == ASKS and "想换成什么样的" in s.turns[-1]["spec"]["ask"]["question"]
    done, s = talk(("第二段降3dB", wish, said, "黄色"))
    assert done[-1] is None and s.turns[-1]["spec"]["query"] == becomes


@pytest.mark.parametrize(
    "said", ["不对，是第三条，黄色", "说错了，是第三条，换成黄色", "黄色，是第三条", "第三条，黄色"]
)
def test_the_place_that_was_meant_and_the_colour_in_one_breath(said):
    assert talk(("第2条字幕换个好看的颜色", said))[1].turns[-1]["spec"]["query"] == "第3条字幕颜色换成黄色"


@pytest.mark.parametrize(
    ("place", "kept"),
    [
        ("最后一条", "最后1条"),
        ("最后两条字幕", "最后2条"),
        ("前两条", "前2条"),
        ("后两条", "后2条"),
        ("每一条", "每1条"),
        ("倒数第二条", "倒数第2条"),
        ("最后一段", "最后1段"),
        ("开头那条", "开头那条"),
        ("第一条和第三条", "第1条和第3条"),
        ("第一条到第三条", "第1条到第3条"),
        ("所有字幕", "所有"),
        ("所有", "所有"),
    ],
)
def test_the_place_that_was_meant_is_kept_as_it_was_said(place, kept):
    wish = "第2条字幕换个好看的颜色"
    for said in (f"不对，是{place}，黄色", f"黄色，不过是{place}", f"是{place}，黄色"):
        assert talk((wish, said))[1].turns[-1]["spec"]["query"] == f"{kept}字幕颜色换成黄色"
    query = talk((f"{wish}，音乐别动", f"不对，是{place}，黄色，其他别动"))[1].turns[-1]["spec"]["query"]
    assert query == f"{kept}字幕颜色换成黄色,音乐别动,其他别动"


@pytest.mark.parametrize("place", ["最后一条", "前两条", "倒数第二条", "每条", "中间那条", "最后一段", "片尾"])
def test_the_colour_is_asked_for_any_place(place):
    wish = f"{place}字幕换个好看的颜色"
    for turns in ((wish,), ("第2条字幕换个好看的颜色", f"不对，是{place}")):
        done, s = talk(turns)
        assert done[-1] == ASKS and s.turns[-1]["spec"]["ask"]["reason"] == taste.REASON
        query = talk((*turns, "黄色"))[1].turns[-1]["spec"]["query"]
        assert query == f"{nz.normalize(place)}字幕颜色换成黄色"


@pytest.mark.parametrize("said", ["片尾", "开头", "最后5秒", "中间那段", "开头，结尾"])
def test_a_part_of_the_video_is_still_an_answer_about_the_time(said):
    s = talk(("截个图", said))[1]
    assert s.turns[-1]["spec"]["ask"]["question"] != session.OTHER_TIME_QUESTION
    assert not s.turns[-1]["spec"]["query"].endswith("截个图")


@pytest.mark.parametrize("place", ["其他的", "除了第三条"])
def test_the_colour_does_not_go_to_captions_that_nobody_can_tell(place):
    done, s = talk(("第2条字幕换个好看的颜色", f"不对，是{place}，黄色"))
    assert done[-1] == ASKS and s.turns[-1]["spec"]["ask"]["question"] == session.OTHER_PLACE_QUESTION


TUNES = ["背景音乐换个更好听的", "第2段背景音乐换个更好听的"]


@pytest.mark.parametrize("wish", TUNES)
@pytest.mark.parametrize(
    "said, name",
    [
        ("第三段，音乐.mp3", "第三段，音乐.mp3"),
        ("第3段,音乐.MP3", "第3段,音乐.MP3"),
        ("片尾，晴天.wav", "片尾，晴天.wav"),
        ("前两段，音乐.flac", "前两段，音乐.flac"),
        ("换成第三段，音乐.mp3", "第三段，音乐.mp3"),
        ("好的，第三段，音乐.mp3", "第三段，音乐.mp3"),
        ("不过第三段，音乐.mp3", "不过第三段，音乐.mp3"),
        ("不过你好，明天.mp3", "不过你好，明天.mp3"),
        ("第三段，用心.mp3", "第三段，用心.mp3"),
        ("好多了，再小一点.mp3", "好多了，再小一点.mp3"),
        ("最后一段，再见.mp3", "最后一段，再见.mp3"),
        ("Clip 3, Final.mp3", "Clip 3, Final.mp3"),
    ],
)
def test_a_place_that_a_file_name_begins_with_is_part_of_the_name(wish, said, name):
    spec = talk((wish, said))[1].turns[-1]["spec"]
    assert spec["query"] == f"{wish.split('换')[0]}换成《{name}》" and spec["ask"] is None


@pytest.mark.parametrize("wish", TUNES)
@pytest.mark.parametrize("place", ["不对，第三段", "是第三段", "不对，是第三段", "应该是第三段", "不过是第三段"])
def test_a_place_that_is_said_to_be_meant_is_no_part_of_a_file_name(wish, place):
    assert talk((wish, f"{place}，音乐.mp3"))[1].turns[-1]["spec"]["query"] == "第3段背景音乐换成音乐.mp3"
    assert talk((wish, "第三段，换成音乐.mp3"))[1].turns[-1]["spec"]["query"] == "第3段背景音乐换成音乐.mp3"


@pytest.mark.parametrize("wish", TUNES)
@pytest.mark.parametrize("name", ["十秒.mp3", "三倍速.mp3", "百分之五十.wav", "在来一次.mp3", "５月.mp3"])
@pytest.mark.parametrize("place", ["是第三段，", "不对，是第三段，", "第三段，换成", "不是第二段，是第三段，"])
def test_the_name_of_a_file_beside_a_corrected_place_stays_as_it_was_typed(wish, name, place):
    said = talk((wish, place + name))[1].turns[-1]["spec"]["query"]
    assert said.replace("《", "").replace("》", "") == f"第3段背景音乐换成{name}"
    assert talk((wish, f"{place}《{name}》"))[1].turns[-1]["spec"]["query"] == f"第3段背景音乐换成《{name}》"


def test_a_corrected_place_leaves_the_comma_of_a_file_name():
    spec = talk((TUNES[1], "是第三段，晚安，明天.mp3，谢谢"))[1].turns[-1]["spec"]
    assert spec["query"] == "第3段背景音乐换成《晚安，明天.mp3》"


@pytest.mark.parametrize("said", ["第三段，雨天，音乐.mp3", "第一段，第二段，音乐.mp3", "第三段，音乐.mp3吧"])
def test_a_place_that_may_be_part_of_a_file_name_or_not_is_asked_about(said):
    done, s = talk((TUNES[1], said))
    assert done[-1] == ASKS and s.turns[-1]["spec"]["ask"]["question"] == session.OTHER_PLACE_QUESTION


@pytest.mark.parametrize("wish", ["第二段截个图", "提取第二段的声音"])
def test_a_time_in_another_clip_is_not_taken_for_one_of_the_whole_video(wish):
    done, s = talk((wish, "不对，是第三段，5秒"))
    assert done[-1] == ASKS and s.turns[-1]["spec"]["ask"]["question"] == session.OTHER_TIME_QUESTION
    assert talk((wish, "5秒"))[1].turns[-1]["spec"]["ask"]["question"] != session.OTHER_TIME_QUESTION


@pytest.mark.parametrize(
    ("wish", "said"),
    [
        ("所有字幕换个颜色", "不对，是第三条"),
        ("第2条字幕换个好看的颜色", "除了第三条"),
        ("第2条字幕换个好看的颜色", "不对，是第三条，再大一点"),
    ],
)
def test_a_place_that_can_not_be_put_in_leaves_nothing_for_the_old_one(wish, said):
    for more in ((), ("黄色",)):
        spec = talk((wish, said, *more))[1].turns[-1]["spec"]
        assert "颜色换成黄色" not in spec["query"] and not any("第2条" in str(row) for row in spec["intents"])


@pytest.mark.parametrize("said", ["不用了", "不，谢谢", "算了"])
def test_which_colour_is_let_go_of(said):
    done, s = talk(("第二段降3dB", "字幕换个更好看的颜色", said, "黄色"))
    assert done[-1] == ASKS and not s.turns[-1]["spec"]["intents"]


def test_the_name_of_new_music_is_no_praise():
    done, s = talk(("第二段降3dB", "背景音乐换一首更有感觉的", "好多了，音乐别动.mp3"))
    assert done[-1] is None and "好多了,音乐别动.mp3" in s.turns[-1]["spec"]["query"].replace("，", ",")


@pytest.mark.parametrize("praise", ["好多了", "好多了，谢谢"])
def test_praise_leaves_the_work_alone_when_nobody_said_it_was_done(praise):
    s = session.Session(work_exists=True)
    s.compile("第二段降3dB")
    spec = s.compile(praise)
    assert not spec["intents"] and spec["ask"]["question"] == session.KEPT_QUESTION


def test_no_change_after_an_edit_of_the_speech_asks_what_is_missing():
    done, s = talk(("把“嗯”删掉，其他不动", "没变化"))
    assert done[-1] == ASKS and "没有生效吗" in s.turns[-1]["spec"]["ask"]["question"]


def test_yes_to_leaving_it_as_it_is_is_no_yes_to_the_plan_before():
    plan, wish = "第二段降3dB，先给方案", "字幕换个更好看的颜色"
    done, s = talk((plan, wish, "不用了", "可以"))
    assert done[-1] == ASKS and s.turns[-1]["spec"]["ask"]["question"] == session.KEPT_QUESTION


@pytest.mark.parametrize(
    ("before", "words"),
    [
        *[("第二段降3dB", f"第三段{how}") for how in ("变化不大", "没什么变化", "效果很小", "听不出区别")],
        *[("音乐降3dB", f"旁白{how}") for how in ("变化不大", "效果很小", "差别不大")],
        *[("第二段降3dB", words) for words in ("音乐差别不大", "第一段和第三段变化不大", "第二段音乐变化不大")],
        *[("第二段降3dB", f"{places}变化不大") for places in ("第二段和第三段", "第三段和第二段", "第一到三段")],
        ("第二段降3dB", "第二段和第三段还不够"),
        ("第二段降3dB，第三段升2dB", "第二段和第三段变化不大"),
    ],
)
def test_too_little_heard_of_what_did_not_change_changes_nothing(before, words):
    """The "大" and "小" of "变化不大" are of the change and do not say which way a new place is to go."""
    assert not isinstance(talk([before, words], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        ("第二段降3dB", "第二段变化不大", {"b": -3.0}),
        ("音乐降3dB", "音乐变化不大", {"music": -5.0}),
        ("每段降3dB", "第二段和第三段变化不大", {"b": -3.0, "c": -3.0}),
        ("第二段降3dB，第三段降2dB", "第二段和第三段变化不大", {"b": -3.0, "c": -3.0}),
        ("旁白升3dB", "旁白没什么变化", dict.fromkeys(("voice-a", "voice-b", "voice-c"), 1.0)),
    ],
)
def test_too_little_heard_of_what_changed_is_more_of_it(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


VOICES = dict.fromkeys(("voice-a", "voice-b", "voice-c"), -5.0)


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        *[("每段降3dB", f"第二段{how}", {"b": -3.0}) for how in ("不够", "还不够", "变化不大")],
        *[("整体降3dB", f"第二段{how}", {"b": -3.0}) for how in ("不够", "变化不大")],
        ("每段降3dB", "后两段不够", {"b": -3.0, "c": -3.0}),
        ("每段降3dB", "第二段降多了2dB", {"b": 2.0}),
        ("整体降3dB", "第二段降多了", {"b": 1.5}),
        ("除了第二段都降3dB", "第一段不够", {"a": -3.0}),
        ("音乐降3dB", "音乐还不够", {"music": -5.0}),
        ("整体降3dB", "音乐还不够", {"music": -5.0}),
        ("整体降3dB", "旁白还不够", VOICES),
        ("每段降3dB", "原声还不够", dict.fromkeys("abc", -3.0)),
    ],
)
def test_one_of_all_that_changed_changed_too(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize(
    ("before", "words"),
    [
        ("除了第二段都降3dB", "第二段不够"),
        ("除了音乐整体降3dB", "音乐还不够"),
        ("每段降3dB", "音乐还不够"),
        ("每段降3dB", "旁白还不够"),
        ("第二段降3dB", "音乐还不够"),
        ("音乐降3dB", "旁白还不够"),
    ],
)
def test_what_was_left_out_did_not_change(before, words):
    assert not isinstance(talk([before, words], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize(
    ("before", "words"),
    [
        *[("第二段降3dB", f"{how}小了") for how in ("变", "现在", "这下", "又", "嗯，变", "好多了，不过变")],
        *[("第二段降3dB", f"变小{how}") for how in ("声了", "了一点", "了，谢谢", "了，可以", "了，挺好")],
        ("第二段降3dB", "变大了"),
        ("第二段升3dB", "变大了"),
        ("第二段升3dB", "现在大了"),
        ("音乐降3dB", "变小了"),
        ("整体降3dB", "变小了"),
    ],
)
def test_that_it_changed_is_no_complaint(before, words):
    assert talk([before, words], EACH_SOUND)[0][-1] == ASKS


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        *[("第二段降3dB", words, {"b": 1.5}) for words in ("变得太小了", "有点小了", "现在小过头了", "变得有点小")],
        ("第二段降3dB", "变小了，再小一点", {"b": -3.0}),
        ("第二段升3dB", "现在吵了", {"b": -1.5}),
        ("第二段降3dB", "现在太大了", {"b": -3.0}),
    ],
)
def test_that_it_is_too_much_is_one(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        ("每段原声降3dB", "第二段可以，不过有点小", {"b": 1.5}),
        ("每段原声降3dB", "第二段好多了，就是有点小", {"b": 1.5}),
        ("整体降3dB", "第二段可以，不过有点小", {"b": 1.5}),
        ("整体降3dB", "音乐可以，不过有点小", {"music": -0.5}),
        ("整体降3dB", "音乐可以，不过变化不大", {"music": -5.0}),
        ("第二段和音乐都降3dB", "第二段可以，不过有点小", {"b": 1.5}),
        ("音乐降3dB，旁白降2dB", "音乐挺好，但是还不够", {"music": -5.0}),
        ("第一段降3dB，第三段降2dB", "第三段可以，不过有点小", {"c": 1.0}),
        ("第一段和第三段都降3dB", "第三段可以，但是有点小", {"c": 1.5}),
        ("第一段和第三段都降3dB", "第一段和第三段可以，但是有点小", {"a": 1.5, "c": 1.5}),
        ("每段降3dB", "第二段可以，不过再降1dB", {"b": -1.0}),
        ("每段降3dB", "第二段可以，不过降多了1dB", {"b": 1.0}),
        ("每段降3dB", "第二段可以，不过还不够", {"b": -3.0}),
        ("每段降3dB", "好多了，就是有点小了", dict.fromkeys("abc", 1.5)),
        ("第一段降3dB，第三段降3dB", "第三段可以，不过有点小，第一段再降1dB", {"a": -1.0, "c": 1.5}),
    ],
)
def test_but_is_of_what_was_praised(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize(
    ("before", "words"),
    [
        *[("音乐降3dB", f"第二段可以，不过{how}") for how in ("有点小", "还不够", "再小一点", "降多了1dB")],
        *[("第二段降3dB", f"{of}可以，不过有点小") for of in ("第三段", "其他段", "音乐", "第一段第三段", "结尾")],
        ("每段原声降3dB", "音乐可以，不过有点大"),
        ("第一段降3dB，第三段降2dB", "第一段可以，第三段可以，不过有点小"),
    ],
)
def test_but_is_of_nothing_else(before, words):
    assert not isinstance(talk([before, words], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("第三段可以，不过降多了", {"a": -3.0, "c": -1.0}),
        ("第三段可以，不过降多了1dB", {"a": -3.0, "c": -1.0}),
        ("第三段可以，不过再降1dB", {"a": -3.0, "c": -3.0}),
        ("第三段可以，不过再小一点", {"a": -3.0, "c": -5.0}),
    ],
)
def test_but_of_a_plan_is_of_what_was_praised(words, does):
    assert talk(["第一段降3dB，第三段降2dB，先给方案", words, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, does]


def test_the_note_says_what_is_changed():
    spec = talk(["整体降3dB", "第二段可以，不过有点小"], EACH_SOUND)[1].turns[-1]["spec"]
    assert "第2段再升1.5dB" in str(spec) and "整体声音再升" not in str(spec)


@pytest.mark.parametrize("before", ["每段降3dB", "整体降3dB", "音乐降3dB", "第一段降3dB，第三段降2dB"])
@pytest.mark.parametrize("words", ["后两段可以，再小一点", "后两段好多了，有点小", "后两段可以。再降1dB"])
def test_the_last_two_that_are_fine_are_not_the_rest(before, words):
    assert talk([before, words], EACH_SOUND)[0][-1] == ASKS


@pytest.mark.parametrize(
    ("plan", "words", "does"),
    [
        ("第二段降3dB", "第三段可以，再小一点", {"b": -6.0}),
        ("第二段降3dB", "音乐可以，还不够", {"b": -6.0}),
        ("第二段降3dB", "第二段可以，再小一点", {"b": -6.0}),
        ("第二段降3dB", "第三段可以，再降1dB", {"b": -4.0}),
        ("音乐降3dB", "第二段好多了，降多了1dB", {"music": -4.0}),
    ],
)
def test_a_plan_goes_on_with_what_is_left(plan, words, does):
    assert talk([f"{plan}，先给方案", words, "可以"], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize(
    "words", ["第二段可以，再小一点", "音乐可以，还不够", "后两段可以，再小一点", "第二段可以，降多了1dB"]
)
def test_a_plan_does_not_guess_what_is_left(words):
    assert not isinstance(talk(["整体降3dB，先给方案", words, "可以"], EACH_SOUND)[0][-1], dict)


UP_AND_DOWN = "第一段降3dB，第二段升2dB"


@pytest.mark.parametrize("words", ["太吵了", "第三段太吵了", "音乐太吵了", "现在太小了", "变化不大"])
def test_after_one_up_and_one_down_a_complaint_tells_no_way(words):
    assert not isinstance(talk([UP_AND_DOWN, words], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        *[
            ("第二段降3dB", f"{place}，再降2dB", {"c": -2.0})
            for place in (
                "第三段太吵了",
                "第三段有点大",
                "第三段听不清",
                "最后一段太吵了",
                "第三段还是太大声",
                "第三段",
            )
        ],
        ("音乐降3dB", "第三段太吵了，再降2dB", {"c": -2.0}),
        (UP_AND_DOWN, "第三段太吵了，再降2dB", {"c": -2.0}),
        ("第二段降3dB", "音乐太吵了，再降1dB", {"music": -3.0}),
        ("第二段降3dB", "第三段太吵了，再小一点", {"c": -3.0}),
        ("第二段降3dB", "后两段太吵了，再小一点", {"b": -3.0, "c": -3.0}),
        ("第二段和音乐都降3dB", "后两段太吵了，再小一点", {"b": -3.0, "c": -3.0}),
        ("第二段和音乐都降3dB", "第三段太吵了，再小一点", {"c": -3.0}),
        ("第二段降3dB，第三段降2dB", "第一段，再小一点", {"a": -3.0}),
        ("每段降3dB", "第二段太大声，再降2dB", {"b": -2.0}),
        ("每段降3dB", "后两段太吵了，太吵了", {"b": -3.0, "c": -3.0}),
        ("每段降3dB", "第二段还是太大声，再降2dB", {"b": -2.0}),
        ("每段降3dB", "第二段还是太大声，再小一点", {"b": -3.0}),
        ("第二段降3dB", "再降1dB，第三段太吵了", {"c": -1.0}),
        ("每段降3dB", "再小一点，第二段变化不大", {"b": -3.0}),
        ("第二段降3dB", "第二段太小了，降多了1dB", {"b": 1.0}),
        ("每段降3dB", "第二段，降多了", {"b": 1.5}),
        ("第二段降3dB", "第三段太吵了，再降2dB，第一段太小了，再升1dB", {"a": 1.0, "c": -2.0}),
        ("每段降3dB", "除了第二段，再小一点", {"a": -3.0, "c": -3.0}),
        ("第二段降3dB", "第三段别动，再降2dB", {"b": -2.0}),
        ("第二段降3dB", "其他段别动，再小一点", {"b": -3.0}),
        ("第二段降3dB", "第二段可以，第三段太吵了，再小一点", {"c": -3.0}),
        ("音乐降3dB", "音乐还是有点大，盖住人声了，再小一点", {"music": -5.0}),
        ("音乐降3dB", "第三段太吵了，旁白听不清，再小一点", {"c": -3.0}),
    ],
)
def test_a_wish_is_of_the_place_named_beside_it(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("第一段降3dB，有点小", {"a": -3.0}),
        ("太吵了，第一段降3dB", {"a": -3.0}),
        ("音乐降3dB，太吵了", {"music": -5.0}),
        ("再降1dB，第三段降3dB", {"b": -1.0, "c": -3.0}),
    ],
)
def test_a_complaint_beside_a_request_is_no_second_one(words, does):
    assert talk(["第二段降3dB", words], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize("before", ["第二段降3dB", "第二段和音乐都降3dB", "第二段降3dB，第三段降2dB"])
@pytest.mark.parametrize("words", ["除了第二段，再小一点", "再小一点，除了第二段", "其他段太吵了，再小一点"])
def test_the_clip_taken_out_is_not_the_one_that_changes(before, words):
    assert talk([before, words], EACH_SOUND)[0][-1] is None


@pytest.mark.parametrize(
    ("before", "does"),
    [("音乐降3dB", {"music": -5.0}), ("第二段降3dB", {"b": -3.0}), ("第二段和音乐都降3dB", {"b": -3.0, "music": -5.0})],
)
@pytest.mark.parametrize("words", ["旁白听不清，再小一点", "再小一点，旁白听不清", "旁白听不清，还不够"])
def test_what_drowns_a_voice_goes_down_and_not_the_voice(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


def test_a_drowned_voice_itself_goes_up():
    assert set(talk(["音乐降3dB", "旁白听不清，再大一点"], EACH_SOUND)[0][-1]) == {"voice-a", "voice-b", "voice-c"}


def test_a_long_message_is_read_once_over(monkeypatch):
    reads, apply = [], further.rules.apply
    monkeypatch.setattr(further.rules, "apply", lambda *a, **kw: reads.append(a) or apply(*a, **kw))
    story = [f"我们在海边走了{n}圈然后一起去吃了午饭" for n in range(60)]
    change = [{"gain_db": -3.0, "segment": {"index": 2}}]
    assert further.in_words("，".join([*story, "再小一点"]), change)[1]
    assert len(reads) < 60


@pytest.mark.parametrize(
    ("before", "words"),
    [
        *[("每段降3dB", words) for words in ("太吵了，第三段有点小", "太吵了，第三段听不清", "第三段听不清，太吵了")],
        *[("每段降3dB", words) for words in ("第三段有点小，变化不大", "第三段听不清，还不够", "有点小，第三段太吵了")],
        *[("第二段升3dB", f"第二段太吵了，{how}") for how in ("变化不大", "还不够")],
        ("第二段降3dB", "第二段太吵了，降多了1dB"),
        ("第二段和音乐都降3dB", "第三段听不清，再小一点"),
        ("第二段和音乐都降3dB", "再大一点，第三段太吵了"),
    ],
)
def test_a_wish_does_not_go_against_the_complaint_beside_it(before, words):
    assert not isinstance(talk([before, words], EACH_SOUND)[0][-1], dict)
