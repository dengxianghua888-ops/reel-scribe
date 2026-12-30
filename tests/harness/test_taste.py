"""A wish for something nicer without a value is asked about; every other request stays as it was.

Neither list was read by a real model: they are sentences written by hand, the second half of each after the rule.
"""

import json
from pathlib import Path

import pytest

from harness import entry
from harness.intent import session, taste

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
        (("帮我截图", "那个啥", "5秒、10秒"), "在5秒、10秒截图"),
        (("帮我截图", "第3段别动", "第3秒"), "在第3秒截图"),
    ],
)
def test_the_question_stays_open_until_it_is_answered(words, request_):
    first, *between, last = say(*words)
    for spec in between:
        assert first["ask"]["question"] in spec["ask"]["question"] and not spec["intents"]
    assert last["query"] == request_ and (last["ask"] or {}).get("reason") not in ("change", taste.REASON)


@pytest.mark.parametrize("words", ((OPEN[0], "撤销"), (OPEN[0], "那个啥", "撤销"), (OPEN[0], "那个啥", "算了")))
def test_the_request_can_be_dropped_while_the_question_is_open(words):
    dropped, later = say(*words, "黄色")[-2:]
    assert taste.QUESTION not in dropped["ask"]["question"]
    assert not later["intents"] and "字幕" not in later["query"]
