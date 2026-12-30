"""A wish for something nicer without a value is asked about; every other request stays as it was.

Neither list was read by a real model: they are sentences written by hand, the second half of each after the rule.
"""

import json
from pathlib import Path

import pytest
from test_going_on import talk
from test_planned import EACH_SOUND

from harness import entry
from harness.intent import session, taste
from harness.intent import normalize as nz

ROOT = Path(__file__).resolve().parents[2]
OPEN = (
    "字幕换个更好看的颜色。",
    "字幕换个颜色",
    "字幕颜色改一下",
    "标题换个好看点的字体",
    "字幕字体换一种，其他别动",
    "音乐别动，字幕颜色换个亮眼的",
    "背景音乐换一首更有感觉的",
    "字幕颜色不好看，换一个",
    "字幕换个搭一点的配色",
    "字幕的颜色我不太喜欢，换一个吧",
    "能不能把字幕换成更漂亮的颜色",
    "bgm换个更带感的",
    "字幕用个更有设计感的字体",
    "第2条字幕换个好看的颜色",
    "字幕颜色换个别的，音乐不要动",
)
SAID = (
    "字幕改成黄色",
    "字幕颜色换成 FFD400",
    "字幕换个深一点的颜色",
    "字幕颜色跟标题一样",
    "你来定，字幕换个好看的颜色",
    "随便换个字幕颜色",
    "给几个好看的字幕颜色让我选",
    "字幕换什么颜色好看",
    "字幕颜色别换",
    "字幕颜色恢复成原来的",
    "字幕大一点",
    "整体换个高级的风格",
    "第2段删掉，字幕换个好看的颜色",
    "字幕颜色改成品牌色",
    "字幕换成和片头一样的字体",
    "字幕颜色你帮我挑一个就行",
    "背景音乐换成刚才那首",
    "背景音乐换成我发你的那首",
    "字幕颜色换成红色，字体不变",
    "字幕换个位置",
    "片头换个好看的镜头",
)


def reason(words, work=True):
    asked = entry.route_request(words, work_exists=work)
    return asked["next"], (asked["question"] or {}).get("reason")


@pytest.mark.parametrize("words", OPEN)
def test_a_wish_without_a_value_is_asked_about(words):
    assert reason(words) == ("ask", taste.REASON)


@pytest.mark.parametrize("words", SAID)
def test_a_value_a_direction_or_a_free_hand_is_not_asked_about(words):
    assert reason(words)[1] != taste.REASON


def test_it_takes_a_finished_work():
    assert reason(OPEN[0], work=False) == ("ask", "materials")


def test_only_the_open_colour_among_the_e5_requests_is_asked_about():
    tasks = json.loads((ROOT / "evals/tasks/e5/tasks.json").read_text(encoding="utf-8"))["tasks"]
    asked = {t["id"] for t in tasks for words in (t["request"], t["prompt"]) if reason(words)[1] == taste.REASON}
    assert asked == {"LR-X06"}


@pytest.mark.parametrize(
    "first,answer,request_,mode",
    [
        (OPEN[0], "黄色", "字幕颜色换成黄色", "REVISION"),
        (OPEN[0], "用浅灰吧", "字幕颜色换成浅灰", "REVISION"),
        (OPEN[0], "FFD400", "字幕颜色换成FFD400", "REVISION"),
        (OPEN[0], "更亮一点", "字幕颜色更亮一点", "REVISION"),
        (OPEN[0], "你来定", "字幕换个更好看的颜色,你来定", "REVISION"),
        (OPEN[0], "先出几个看看", "字幕换个更好看的颜色,先给方案", "PLAN"),
        ("标题换个好看点的字体", "思源黑体", "标题字体换成思源黑体", "REVISION"),
        ("背景音乐换一首更有感觉的", "b.mp3", "背景音乐换成b.mp3", "REVISION"),
        (OPEN[0], "第2段降3dB", "第2段降3dB", "REVISION"),  # something else is something else
        (OPEN[0], "要红色的吧", "字幕颜色换成红色", "REVISION"),
        (OPEN[0], "可以", "字幕换个更好看的颜色,先给方案", "PLAN"),  # to "我先出两三个对照给你挑"
        # the answer takes the place of the wish; where it holds and what stays are said as before
        ("第2条字幕换个好看的颜色", "黄色", "第2条字幕颜色换成黄色", "REVISION"),
        ("第二条字幕换个好看的颜色", "更亮一点", "第2条字幕颜色更亮一点", "REVISION"),
        ("所有字幕换个好看的颜色", "黄色", "所有字幕颜色换成黄色", "REVISION"),
        ("第2段：字幕换个好看的颜色，音乐别动", "白色吧", "第2段:字幕颜色换成白色,音乐别动", "REVISION"),
        ("字幕字体换一种，其他别动", "思源黑体", "字幕字体换成思源黑体,其他别动", "REVISION"),
        ("音乐别动，字幕颜色换个亮眼的", "黄色", "音乐别动,字幕颜色换成黄色", "REVISION"),
        ("第2段背景音乐换一首更有感觉的", "b.mp3", "第2段背景音乐换成b.mp3", "REVISION"),
        ("字幕颜色字体换一种", "思源黑体", "字幕字体换成思源黑体", "REVISION"),
        ("第1条字幕保留“大家好”，标题换个好看的颜色", "黄色", '第1条字幕保留"大家好",标题颜色换成黄色', "REVISION"),
    ],
)
def test_the_answer_completes_the_request(first, answer, request_, mode):
    talk = session.Session(work_exists=True)
    talk.compile(first)
    spec = talk.compile(answer)
    assert (spec["query"], spec["delivery_mode"]) == (request_, mode)
    assert (spec["ask"] or {}).get("reason") != taste.REASON


COLOUR, FONT, TUNE = OPEN[0], "标题换个好看点的字体", "背景音乐换一首更有感觉的"


@pytest.mark.parametrize("answer", ("先给方案", "先出方案", "先给计划", "好，先出几个看看", "我也不知道该换成什么"))
def test_a_plan_first_is_an_answer(answer):
    talk = session.Session(work_exists=True)
    talk.compile(COLOUR)
    spec = talk.compile(answer)
    assert (spec["query"], spec["delivery_mode"], spec["ask"]) == ("字幕换个更好看的颜色,先给方案", "PLAN", None)


@pytest.mark.parametrize(
    "answer,tune",
    [
        ("那年.mp3", "那年.mp3"),
        ("用心.mp3", "用心.mp3"),
        ("我要飞.mp3吧", "我要飞.mp3"),
        ("晴天用.mp3", "晴天用.mp3"),
        ("第一次.mp3", "第一次.mp3"),
        ("/a/b/那年.mp3", "/a/b/那年.mp3"),
        ("my song.mp3", "my song.mp3"),
        ("就用b.mp3", "b.mp3"),
        ("那就用 晴天.mp3", "晴天.mp3"),
        ("换成那年.mp3", "那年.mp3"),
        ("用《晴天》", "《晴天》"),
        # punctuation in a name begins no clause, and its words ask for nothing
        ("my,song.mp3", "《my,song.mp3》"),
        ("Mr. Smith; live.mp3", "《Mr. Smith; live.mp3》"),
        ("你好，明天.mp3", "《你好，明天.mp3》"),
        ("换成你好，明天.mp3", "《你好，明天.mp3》"),
        ("你好，2倍速.mp3", "《你好，2倍速.mp3》"),
        ("你好，音乐别动.mp3", "《你好，音乐别动.mp3》"),
        ("《你好，明天》", "《你好，明天》"),
        ("《第2段降3dB》", "《第2段降3dB》"),
        ("《音乐别动》", "《音乐别动》"),
        ("音乐别动.mp3", "音乐别动.mp3"),
        ("2倍速.mp3", "2倍速.mp3"),
        ("《方案》", "《方案》"),
        ("方案.mp3", "方案.mp3"),
        # "别" and "不" begin names as well as refusals
        ("别离.mp3", "别离.mp3"),
        ("不再见.mp3", "不再见.mp3"),
        ("不想长大.mp3", "不想长大.mp3"),
        ("不，b.mp3", "b.mp3"),
    ],
)
def test_a_name_is_kept_whole(answer, tune):
    talk = session.Session(work_exists=True)
    talk.compile(TUNE)
    spec = talk.compile(answer)
    assert spec["query"] == f"背景音乐换成{tune}" and spec["ask"] is None
    assert not spec["frozen"] and not any(i["params"] for i in spec["intents"])


@pytest.mark.parametrize(
    "first,answer,value",
    [(COLOUR, one, one) for one in ("橘色", "香槟金", "荧光绿", "藏青色", "亮黄", "#ffd400", "原来的颜色")]
    + [(FONT, one, one) for one in ("苹方", "PingFang SC", "得意黑", "圆体")]
    + [(COLOUR, "换成 奶油色的吧", "奶油色")],
)
def test_common_colours_and_fonts_are_read(first, answer, value):
    talk = session.Session(work_exists=True)
    talk.compile(first)
    spec = talk.compile(answer)
    assert spec["query"].endswith(f"换成{value}") and spec["ask"] is None


@pytest.mark.parametrize(
    "first,answer",
    [
        (FONT, "不要宋体"),
        (TUNE, "不要b.mp3"),
        (TUNE, "别用b.mp3"),
        (TUNE, "别换成b.mp3"),
        (TUNE, "不要那年.mp3"),
        (COLOUR, "不要黄色"),
    ]
    + [(COLOUR, "太黄"), (COLOUR, "黄或白"), (COLOUR, "跟标题一个色"), (FONT, "ab.mp3")]
    + [(TUNE, "晴天"), (TUNE, "换成晴天"), (TUNE, "换成好听的"), (TUNE, "选第二首")]
    + [(COLOUR, "黄色，还是红色吧"), (TUNE, "a.mp3，b.mp3"), (FONT, "export it")],
)
def test_a_refusal_or_an_unclear_answer_is_no_choice(first, answer):
    talk = session.Session(work_exists=True)
    talk.compile(first)
    spec = talk.compile(answer)
    assert taste.QUESTION in spec["ask"]["question"] and not spec["intents"]


@pytest.mark.parametrize(
    "first,answer,request_",
    [
        (COLOUR, "黄色，第3段别动", "字幕颜色换成黄色,第3段别动"),
        (COLOUR, "换成黄色，然后导出", "字幕颜色换成黄色,然后导出"),
        (COLOUR, "好的，黄色", "字幕颜色换成黄色"),
        (COLOUR, "不要红色，要黄色", "字幕颜色换成黄色"),
        (TUNE, "第一次.mp3，原声别动", "背景音乐换成第一次.mp3,原声别动"),
        (TUNE, "原声别动，《你好，明天》", "背景音乐换成《你好，明天》,原声别动"),
        (TUNE, "原声别动，别离.mp3", "背景音乐换成别离.mp3,原声别动"),
        (TUNE, "不要a.mp3，b.mp3", "背景音乐换成b.mp3"),
        # another change beside the choice
        ("第2条字幕换个好看的颜色", "黄色，第3段降3dB", "第2条字幕颜色换成黄色,第3段降3dB"),
        ("第2条字幕换个好看的颜色", "第3段降3dB，黄色", "第2条字幕颜色换成黄色,第3段降3dB"),
        (COLOUR, "黄色，深一点", "字幕颜色换成黄色,深一点"),
        (COLOUR, "黄色，好的", "字幕颜色换成黄色"),
        (TUNE, "b.mp3，第2段用c.mp3", "背景音乐换成b.mp3,第2段用c.mp3"),
        (TUNE, "第2段降3dB，你好，明天.mp3", "背景音乐换成《你好，明天.mp3》,第2段降3dB"),
        (FONT, "Inter, lower clip 1 by 3dB", "标题字体换成Inter,lower clip 1 by 3dB"),
        ("第一次.mp3别动，字幕换个更好看的颜色", "黄色", "第一次.mp3别动,字幕颜色换成黄色"),
        (
            "第1条字幕写着“大家好，欢迎”别动，标题换个好看的颜色",
            "黄色",
            '第1条字幕写着"大家好,欢迎"别动,标题颜色换成黄色',
        ),
    ],
)
def test_what_is_said_beside_the_choice_is_kept(first, answer, request_):
    talk = session.Session(work_exists=True)
    talk.compile(first)
    assert talk.compile(answer)["query"] == request_


@pytest.mark.parametrize("first", (OPEN[0], "第2条字幕换个好看的颜色", "字幕字体换一种，其他别动"))
@pytest.mark.parametrize("answer", ("你来定", "先出几个看看", "更亮一点"))
def test_the_answer_does_not_lead_to_another_question(first, answer):
    talk = session.Session(work_exists=True)
    talk.compile(first)
    spec = talk.compile(answer)
    assert spec["ask"] is None and spec["scenario"] == "raven-local-revision"


def say(*words):
    talk = session.Session(work_exists=True)
    return [talk.compile(one) for one in words]


@pytest.mark.parametrize(
    "words,request_",
    [
        (("标题换个好看点的字体", "黄色", "思源黑体"), "标题字体换成思源黑体"),
        (("第2条字幕换个好看的颜色", "那个啥", "嗯", "黄色"), "第2条字幕颜色换成黄色"),
        ((OPEN[0], "第3段别动", "黄色"), "字幕颜色换成黄色"),
        ((OPEN[0], "就是那种看起来高级一点的感觉", "黄色"), "字幕颜色换成黄色"),
        (("帮我截图", "那个啥", "5秒、10秒"), "在5秒、10秒截图"),
        (("帮我截图", "第3段别动", "第3秒"), "在第3秒截图"),
    ],
)
def test_the_question_stays_open_until_it_is_answered(words, request_):
    first, *between, last = say(*words)
    for spec in between:
        assert first["ask"]["question"] in spec["ask"]["question"] and not spec["intents"]
    assert last["query"] == request_ and (last["ask"] or {}).get("reason") not in ("change", taste.REASON)


@pytest.mark.parametrize(
    "words",
    ((OPEN[0], "撤销"), (OPEN[0], "那个啥", "撤销"), (OPEN[0], "那个啥", "算了"))
    + tuple((OPEN[0], one) for one in ("不换了", "算了不换了", "取消", "颜色不换了", "先这样吧")),
)
def test_the_request_can_be_dropped_while_the_question_is_open(words):
    dropped, later = say(*words, "黄色")[-2:]
    assert taste.QUESTION not in dropped["ask"]["question"]
    assert not later["intents"] and "字幕" not in later["query"]


@pytest.mark.parametrize("first", ("帮我截图", TUNE))
def test_a_request_of_its_own_is_not_taken_for_an_unclear_answer(first):
    spec = say(first, "换成1.5倍速")[-1]
    assert spec["ask"] is None and [i["params"] for i in spec["intents"] if i["params"]] == [{"speed": 1.5}]
    assert "没听明白" not in (say(first, "改成竖屏")[-1]["ask"] or {"question": ""})["question"]


def test_the_name_of_new_music_asks_for_nothing_and_what_stands_beside_it_does():
    assert not nz.analyze("背景音乐换成2倍速.mp3")["speeds"]
    assert nz.analyze("背景音乐换成别离.mp3，第2段降3dB")["gains_db"]
    assert nz.analyze("音乐换成2倍速，再加b.mp3")["speeds"] and nz.analyze("音乐改成2倍速然后配b.mp3")["speeds"]


@pytest.mark.parametrize("between", ((), ("那个啥",)))
def test_what_is_to_stay_is_remembered_while_the_question_is_open(between):
    words = [OPEN[0], *between, "第3段原声别动", "黄色"]
    assert say(*words)[-1]["query"] == "字幕颜色换成黄色"
    told = talk([*words, "第3段原声降1dB", "第2段降1dB"], EACH_SOUND)[0]
    assert told[-2:] == ["PLAN_CONTRADICTS_FREEZE", {"b": -1.0}]


@pytest.mark.parametrize("look", ("字幕换成黄色", "第2条字幕换成黄色", "音乐换成b.mp3"))
@pytest.mark.parametrize(
    ("change", "then", "params"),
    (
        ("第3段降3dB", "再降一点", {"gain_db": -6.0}),
        ("第3段降3dB，第2段画面别动", "降太多了", {"gain_db": 1.5}),
    ),
)
def test_the_next_words_go_on_from_the_change_beside_a_look(look, change, then, params):
    spec = say(f"{look}，{change}", then)[-1]
    (said,) = [i["params"] for i in spec["intents"] if i["target"] == "timeline-patch"]
    assert said == {"segment": {"index": 3, "noun": "段", "track": None}, **params}


@pytest.mark.parametrize("beside", ("", "，第2段画面别动", "，第3段太吵了"))
def test_all_of_the_sound_beside_a_look_is_all_of_it(beside):
    for words in (f"字幕换成黄色，整体降3dB{beside}", f"整体降3dB{beside}，字幕换成黄色"):
        (row,) = [i for i in say(words)[0]["intents"] if i["target"] == "timeline-patch"]
        assert row["params"]["segment"] == {"index": None, "noun": "段", "whole": True, "track": "audio"}
