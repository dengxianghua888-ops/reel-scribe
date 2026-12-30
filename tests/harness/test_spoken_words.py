"""A plain edit of the speech in a finished work is routed at once; a request about anything else stays as it was.

The sentences were written by hand, batch by batch. The rule was changed after every batch but the last of each list
(LAST_ASKED, LAST_LEFT), which ran once and stands as it came out. No real model has read them.
"""

import json
from pathlib import Path

import pytest

from harness import entry
from harness.intent import route, spoken_words

ROOT = Path(__file__).resolve().parents[2]
E5 = json.loads((ROOT / "evals/tasks/e5/tasks.json").read_text(encoding="utf-8"))["tasks"]
SPEECH = [t for t in E5 if t["card"] == spoken_words.SPEECH_EDIT]
PLAIN = ("S18", "S19", "S20")  # a level, a start and a colour: no matter of what is said

SAID = (
    "把口头禅都剪掉",
    "把所有的“就是说”删掉",
    "口误的地方去掉",
    "把嗯嗯啊啊的都去了",
    "开头磕巴的那几下剪掉",
    "把重复的话去掉",
    "同一句说了三遍，留最后一遍",
    "第二遍更好，第一遍删掉",
    "念错的那句去掉，留后面念对的",
    "停顿太长的地方剪短",
    "把句子之间的停顿缩短一点",
    "把换气声去掉",
    "啰嗦的地方剪掉，观点别丢",
    "精简到 20 秒以内，结论和条件要留",
    "压到 15 秒，论点不能丢",
    "删掉举例，只留观点",
    "把没说完的那句删掉",
    "去掉语气词，别的不动",
    "把口播里的废话去掉，音乐不要动",
    "能不能把口头禅去掉",
    "帮我把磕巴的地方清理一下",
    "嗯啊这些语气词全删了",
    "我讲错的那几句剪掉",
    "这里重说了一次，把前面说错的删掉",
    "结尾那句重复的话不要了",
    "剪紧一点，废话都去掉",
    "把“然后”都去掉",
    "卡壳的地方剪掉，其他保持原样",
    "口播太啰嗦了，精简到一分钟以内，核心观点要保留",
    "呼吸声太重的地方去掉",
    "那句没讲完的话删了，留完整的",
    "“对吧”说得太多了，删掉一些",
    "开头那段废话剪掉，从正题开始",
    "每句话之间留半秒停顿",
    "重复说的内容只留一遍",
    "这几遍里挑最顺的一遍留下",
    "把犹豫和停顿都剪掉，10 秒以内",
    "举的例子去掉，结论留着",
    "讲话中间的长停顿剪掉",
    "把结巴的地方都去掉",
    "这句念错了，删掉",
    "他说了三遍一样的话，留第二遍",
    "把“就是”“然后”这些词清掉",
    "没用的废话都删了",
    "中间停顿太久，缩短到半秒",
    "口误剪掉，后面改口的留着",
    "把清嗓子的声音去掉",
    "只保留结论和条件",
    "控制在 12 秒以内，别丢掉结论",
    "把前面那遍删了，用后面那遍",
    "语气词去干净",
    "去掉多余的停顿和气口",
    "剪短到 40 秒，观点和例子都保留",
    "重说的部分只要最后一次的",
    "废话太多，剪掉",
    "把口播精剪一下，口头禅去掉",
    "把没说完的半句话去掉",
    "把这段话里的停顿都剪掉",
    "这段口播太水了，把废话剪干净",
    "那个那个的都删掉吧",
    "有几处说错了又重来，把错的剪掉",
    "我中间咳嗽和停顿的地方剪掉",
    "嘴瓢的那句不要，留下一遍",
    "把每句开头的“嗯”去了",
    "精剪到 30 秒，观点要完整",
    "把跑题的废话去掉，结论保留",
    "“我觉得”太多了，删一半",
    "重复的地方去掉，只留一次",
    "停顿都收紧到 0.3 秒左右",
    "念稿念错的地方剪了",
    "去掉例子，论点留下",
    "说话磕巴的地方修一下，剪掉就行",
    "最后一遍说得最好，前面几遍都删掉",
    "把多余的“这个”“那个”剪掉",
    "第一遍有口误，用第二遍",
    "压缩到 20 秒，不要丢条件和数字",
)
LAST_ASKED = (
    "把那些“呃”都剪了",
    "口播里换气的声音去掉一些",
    "这段话太啰嗦，剪到 25 秒",
    "留第三遍，其他几遍不要",
    "把卡壳和重复的词剪掉，语气保持自然",
    "停顿控制在 0.5 秒以内",
    "结论要留，铺垫的废话剪掉",
    "口吃的地方剪干净一点",
    "例子太多了，删掉一个",
    "删掉“其实”和“就是说”",
    "中间有一段没说完，去掉",
    "这遍口误太多，留上一遍",
)
# Still asked about, or sent elsewhere, as before
MISSED = (
    "口头禅剪掉以后音量不变",
    "嗯这个字全部去掉",
    "一句话来回说了好几遍，留最顺的",
    "口头禅、语气词、长停顿都处理掉",
    "讲错重来的部分，错的那次删掉",
    "把说重复的那句拿掉",
    "观点不变，压缩到 1 分钟",
)
SOMETHING_ELSE = (
    "把废话剪掉，再配上音乐",
    "口头禅去掉，再出一个竖屏版",
    "去掉口头禅，翻译成英文",
    "剪到 30 秒以内，产品卖点和数字都要留着",
    "剪到 15 秒，节奏快一点",
    "采访里嘉宾的口头禅去掉",
    "把字幕里的“嗯”去掉",
    "字幕里的错别字改掉",
    "第2段的口头禅去掉",
    "废话有点多",
    "哪些是废话",
    "这段说了两遍",
    "口头禅不要动",
    "把旁白的停顿改成 1 秒",
    "转场停顿太久，剪短",
    "把教程里操作说错的步骤去掉",
    "数字放大一点",
    "条件写到字幕里",
    "把对话里的停顿剪掉",
    "换成我重新录的那遍",
    "会议里的结论剪成一条",
    "第一遍的音乐更好，换回去",
    "重复的镜头去掉",
    "把画面停顿的地方去掉",
    "音乐重复了两遍，留一遍",
    "把废话最多的那段换成产品图",
    "口误那句加个字幕说明",
    "停顿的地方插入空镜",
    "把重复的话做成一个合集",
    "去掉口头禅，节奏再快一点",
    "按第一遍的语气重新配音",
    "废话剪掉后发抖音",
    "把结论做成标题",
    "观点那句放大字幕",
    "把条件那行字去掉",
    "把背景里的呼吸声换成音乐",
    "停顿处加转场",
    "两个人抢话的地方去掉",
    "口头禅剪掉了吗",
    "要不要把停顿剪掉",
    "为什么停顿这么长",
    "把举例的画面换掉",
    "剪成三条，每条一个观点",
    "结论放到开头",
    "重复的字幕删掉",
    "把说错的字幕改过来",
    "那遍录音的底噪去掉",
    "剪到 10 秒以内",
    "删掉第3条字幕，口头禅也去掉",
    "去掉口播，只留音乐",
    "去掉口头禅，加上字幕",
    "把停顿换成转场",
    "重复的画面剪掉",
    "第二遍副歌删掉",
    "观点做成金句卡片",
    "废话剪掉之后导出竖屏",
    "把主持人的废话剪掉",
    "那句口误静音",
    "口误的地方打码",
    "说错的价格改成 99 元",
    "讲师口头禅太多，去掉",
    "这段结论太长，做个摘要",
    "把背景音乐里重复的一段剪掉",
    "停顿的画面定格",
    "剪到 1 分钟，条件是要有高潮",
    "换气声调小一点",
    "口头禅保留，画面剪短",
    "字幕里的语气词去掉",
    "把第二遍的字幕删掉",
    "废话去掉，语速快一点",
    "废话那段换成我新录的",
    "把观点写成三条要点",
    "停顿的时候放一张产品图",
    "去掉口头禅，再调个色",
    "把口播改成女声",
    "口误别剪，标出来就行",
    "把例子换成真实案例",
    "这一遍的颜色更好，用这遍",
    "剪掉黑屏的停顿",
    "录屏里停顿的地方加速",
    "直播里的废话剪掉，做成切片",
    "把犹豫的表情特写剪进去",
    "结论之前加个悬念",
    "把没说完的地方补录一句",
    "重复的地方太多了",
    "保留口头禅，这样自然",
    "第 3 句的“嗯”去掉",
    "把条件和数字列出来",
    "删掉第二遍的画面，声音留着",
    "停顿剪掉，再给个横版",
    "去掉口头禅，再磨个皮",
    "废话剪掉，顺便降噪",
    "停顿剪短，画面别跳",
    "把废话去掉，加个进度条",
    "口头禅去掉，人声大一点",
    "剪掉停顿，再做一版英文的",
    "删掉重复的话，结尾加二维码",
    "这条片子废话多，重新剪",
    "去掉废话，做成三十秒的预告",
    "把犹豫的那个人剪掉",
    "第二遍的灯光更好，留第二遍",
    "留最后一遍的掌声",
    "剪掉说错的弹幕",
    "删掉重复的商品",
    "把重复的片段去掉",
    "条件反射那段剪掉",
    "举例用的图表去掉",
    "结论页剪掉",
    "把录像里重复的动作剪掉",
    "呼吸灯那段去掉",
    "去掉停顿的卡点效果",
    "把嗯这个角色的戏份剪掉",
    "口头禅去掉，另外把开头改成提问",
    "说错的地方配个音效",
    "废话剪掉，时长控制在一分钟，竖版",
    "把第一遍彩排剪掉",
    "把讲价格的话剪掉",
    "剪掉两遍鼓掌之间的停顿",
    "原声里的停顿去掉，换旁白",
    "去掉口误，保留笑声，音乐压低",
)
LAST_LEFT = (
    "第10秒的画面太暗",
    "从第3秒开始配乐",
    "前面的不要太快",
    "从第2秒开始加字幕",
    "把说错的地方用字幕更正",
    "废话去掉，剩下的配上动画",
    "口误的那个镜头换掉",
    "停顿那里切到产品",
    "去掉口头禅需要多久",
    "口头禅是哪几个",
    "把两遍都留着，做个对比",
    "第一遍配第二遍的声音",
    "重复的话保留，画面删一半",
    "去掉结尾的广告",
    "把观众的提问剪掉",
    "删掉重复的素材",
    "结论不对，重新说一遍",
    "把废话最少的一条发出去",
    "停顿时长统计一下",
    "删掉停顿，把语调调高",
    "把这条片子剪到 30 秒",
    "犹豫的镜头留着",
    "把说话的人抠出来",
    "去掉回声",
    "没说完的那段接上第三段",
)


def by_rule(words, work=True):
    return route.route(words, work_exists=work)["decision"].get("rule") == spoken_words.RULE


@pytest.mark.parametrize("words", ("request", "prompt"))
@pytest.mark.parametrize("task", SPEECH, ids=lambda t: t["id"])
def test_no_speech_request_of_e5_is_asked_about(task, words):
    """With the sentences that say what the work is, as an agent may pass them on, or without."""
    step = entry.route_request(task[words], work_exists=True)
    assert step["question"] is None and step["next"] in ("read", "operations")
    if task["id"] not in PLAIN:
        assert [r["id"] for r in step["read"]] == [spoken_words.SPEECH_EDIT]


@pytest.mark.parametrize("words", (*SAID, *LAST_ASKED))
def test_a_cut_of_the_speech_is_routed_at_once(words):
    step = entry.route_request(words, work_exists=True)
    assert step["next"] == "read" and [r["id"] for r in step["read"]] == [spoken_words.SPEECH_EDIT]


@pytest.mark.parametrize("words", (*SOMETHING_ELSE, *LAST_LEFT, *MISSED))
def test_anything_else_is_left_to_retrieval(words):
    assert not by_rule(words)


def test_it_takes_a_finished_work_and_words_that_ask_for_a_change():
    assert by_rule("把口头禅去掉") and not by_rule("把口头禅去掉", work=False)
    assert not by_rule("口头禅") and not by_rule("口头禅太多了")


@pytest.mark.parametrize("words", ("从第 1 秒开始，前面的不要", "第10秒后面的都不要了", "只有一段口播。第1段声音降3dB"))
def test_a_time_is_a_place_too(words):
    step = entry.route_request(words, work_exists=True)
    assert step["question"] is None and step["read"][0]["id"] == "raven-local-revision"
