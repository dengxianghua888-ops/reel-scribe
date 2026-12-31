"""A change to the finished work whose place and outcome are both said: "第2条字幕提前0.2秒结束".

Retrieval compares such words with whole workflows and finds two about equally near, so the user was asked
"是只改这一处，还是整体节奏都要调整？" although they had said it. ``settle`` answers for them: every clause that
asks for something names a place in the work and what becomes of it, and none speaks of the whole film, another
version, language or style. Anything less stays as retrieval left it.
"""

import re

from . import rules

LOCAL_REVISION = "raven-local-revision"
RULE = "named-change"

_THING = r"(?:个?(?:片段|镜头|画面)|段|条(?:字幕)?|句(?:字幕)?)"
_PLACE = re.compile(
    rf"(?:倒数)?第\s*\d+\s*{_THING}|(?:最后|结尾|开头|中间)的?那?[1一]?{_THING}|(?<![说讲提])的那[1一]?{_THING}|片[头尾]字幕"
    r"|这\d?段(?=整体)|第\s*\d+(?:\.\d+)?\s*秒"
    r"|\b(?:clip|segment|shot|caption)\s*#?\d+\b"
    r"|\b(?:first|second|third|fourth|fifth|last)\s+(?:clip|segment|shot|caption)\b",
    re.IGNORECASE,
)
_BGM = r"(?<![A-Za-z])(?i:bgm)(?![A-Za-z])"  # "\b" finds none in "bgm从": a Chinese character is a letter to it
_HEARD_OR_READ = rf"(?:字幕|音乐|配乐|旁白|{_BGM})"
_STARTS = r"从[^,]*?(?:才|再|开始)+\s*(?:进(?!入)|响|放|播|出现)"
_CHANGE = re.compile(
    r"删|去掉|去除|拿掉|剪掉|裁掉|切掉|撤(?:掉|回|销|了)|取消|恢复|换(?:成|为|掉|上|[1一]?下?位置)|替换|对调|互换|交换"
    r"|(?:改|调|变|写|设)(?:成|为|到|[大小高低快慢])|静音|消音|关(?:掉|了|闭)|合并|[挪移]到|加粗|居中|定格|倒放|提前|推[迟后]|延[后迟]|[早晚]\s*[\d半]"
    r"|缩(?:短|到|成|小)|拉长|延长|加长|放大|往[上下左右前后]|[上下左右]移|去\s*\d|剪\s*\d"
    rf"|{_HEARD_OR_READ}[^,]*{_STARTS}|{_STARTS}[^,]*{_HEARD_OR_READ}"  # "音乐从第2段才开始进"
    r"|[前后]面的?(?:部分|内容)?(?:都|就|全)?不要(?=了?$)"  # "从第1秒开始,前面的不要"
    r"|[降升加减压提](?:低|高|到|掉)?\s*-?\d|\b(?:delete|remove|mute|swap|replace|trim)\b",
    re.IGNORECASE,
)
# "第2段小一点,第3段大一点": what it is of may be open, not that it is these two
_BY_FEEL = re.compile(r"(?:大声|小声|[大小轻响高低快慢])[1一]?[点些](?![了的])")
_LEVEL = re.compile(r"[调关压放开弄改降拉提加升减][小低轻弱大高响](?![了的])|" + _BY_FEEL.pattern)
# A part that runs through the work is a place too once its new value is said: "字幕改成28号"
_PART = re.compile(rf"字幕|音乐|配乐|{_BGM}")
_VALUE = re.compile(r"\d+(?![\d\s]*[种首个])|[白黑红黄蓝绿橙紫灰粉]色?|加粗|居中")  # "5首里最燃的" is no value
# Kept as it is ("第3段不要删", "音乐接着放"), or what follows from the change by itself: "时长不变", "画面保留", "后面的往前接"
_KEPT = re.compile(
    r"不变|不动|(?:别|不要|不用|不许|不能)再?(?:动|改|删|剪|换|调|碰)[掉除]?|保持|保留|留着|(?:别|不要|不能|不许)断"
    r"|(?:接着|继续|照常|照样)(?:往下)?(?:放(?![大慢])|播|响|走|$)|(?:后面|前面)的?(?:往前|往后|接)"
)
_WIDER = re.compile(
    r"(?<!段)整体|整[部条个支]|全[片部程篇]|通篇|从头|节奏|总时长|片长|(?<!段)(?<!段的)时长|版|平台|抖音|小红书|快手|视频号|B站"
    r"|竖屏|横屏|竖版|横版|比例|\d+:\d+|译|双语|[中英日韩法德]文|[英日韩法德俄粤]语|配音|风格|模板|参考|参照|模仿|按照?第|照着|像(?!素)"
    r"|合集|集锦|精华|混剪|高光|精彩|预告|重新?[剪做写]|生成|(?<![A-Za-z])AI(?![A-Za-z])"
    r"|什么|怎么|哪|多[长少大久]|会不会|能不能|为何|分析|看看|吗|[?？]"
    r"|\b(?:whole|entire|version|style|pace|pacing|translate|why|what|which|how)\b",
    re.IGNORECASE,
)


# What comes along with the request and asks for nothing: "素材在 media/ 目录", "逐词稿是 talk.json", "只有一段口播"
_WHERE_THINGS_ARE = re.compile(
    r"(?:是|在|位于)[^,]*(?:目录|文件夹?|作品|\.[A-Za-z][A-Za-z0-9]{1,7}\b)|^只有\s*\d+\s*[段条个](?:口播|视频|录音|素材|片段|对话|音乐)$"
)


def _asks(normalized, by_feel=True):
    """The clauses that ask for something, without those that say what stays or where things are.

    Without ``by_feel`` "小一点" is no change: it may be a word of a name."""
    for clause, _ in rules.clauses(rules.joined_exception(normalized)):
        open_ = _KEPT.sub(" ", clause)
        changes = _CHANGE.search(open_) or (by_feel and _BY_FEEL.search(open_))
        if changes or not (_KEPT.search(clause) or _WHERE_THINGS_ARE.search(clause)):
            yield clause, bool(changes)


def _sounds_so(clause):
    return bool(_LEVEL.search(clause) and re.search(rules.SOUND_NAMES, clause))


def _said_in_full(asks):
    """Whether each clause names its place and its change, or names the place for the next one to change."""
    place = part = waiting = False
    for clause, changes in asks:
        here, value = bool(_PLACE.search(clause)), bool(_VALUE.search(clause) or _sounds_so(clause))
        if here or _PART.search(clause):
            place, part = here, not here
        elif not changes:
            return False
        if changes and not (place or (part and value)):
            return False
        waiting = not changes  # "第1条字幕有错字": what is to become of it has to follow
    return bool(asks) and not waiting


_SAYS_IT = r"(?:觉得|感觉|好像|听起来|听着|现在|整体|整个|全片|视频|片子|里面?|[的都就还是也]|有点儿?|有些|太|过于|偏|稍微|实在|真的|\s)"
_IS_HEARD = re.compile(
    rf"{_SAYS_IT}*(?:{rules.DROWNED.pattern}|(?:(?P<sound>{rules.SOUND_NAMES}){_SAYS_IT}*)?(?P<how>大声|小声|[吵响闹]|(?(sound)[大小轻低高弱]|(?!))))"
    r"(?:了|啦|啊|呀|[1一]?点儿?|一些|\s)*"
)


def only_how_loud(words):
    """Whether all that is said is how loud something is: "音乐太吵了,听不清人声" is no wish for another montage."""
    clauses = [clause for clause, _ in _asks(words)]
    return bool(clauses) and all(_IS_HEARD.fullmatch(clause) for clause in clauses)


def settle(decision, r1, *, work_exists):
    """``decision``, or the route to a local revision when the words already say the place and the change."""
    open_ = decision["kind"] in ("route", "disambiguate") or decision.get("missing") == ["scenario"]
    if not work_exists or not open_ or r1["ask"] or r1["delivery_mode"] not in ("REVISION", "PLAN"):
        return decision
    asks = list(_asks(r1["normalized"]))
    if only_how_loud(r1["normalized"]):
        return {"kind": "route", "capability": LOCAL_REVISION, "rule": RULE}
    if any(_WIDER.search(clause) for clause, _ in asks) or not _said_in_full(asks):
        return decision
    return {"kind": "route", "capability": LOCAL_REVISION, "rule": RULE}
