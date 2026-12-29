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
    ],
)
def test_the_answer_completes_the_request(first, answer, request_, mode):
    talk = session.Session(work_exists=True)
    talk.compile(first)
    spec = talk.compile(answer)
    assert (spec["query"], spec["delivery_mode"]) == (request_, mode)
    assert (spec["ask"] or {}).get("reason") != taste.REASON


def test_an_answer_of_the_wrong_kind_is_asked_about_once_more():
    talk = session.Session(work_exists=True)
    talk.compile("标题换个好看点的字体")
    ask = talk.compile("黄色")["ask"]
    assert taste.QUESTION in ask["question"]
