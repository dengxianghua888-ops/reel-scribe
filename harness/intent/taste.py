"""A choice of taste nobody has made yet: "字幕换个更好看的颜色".

It names a part of the finished work and which of its looks is to change, but no value: which colour is nicer is the
user's to say. Retrieval takes such words for a request about style, and an agent that is sent there picks a colour
and commits it, with a scene card or without one (X06 in evals/reports/E2.md and E5.md). ``settle`` asks instead.

It asks only when every word was read: the part, the look, the wish to change it, a word of taste, and what holds a
sentence together. A value ("黄色"), a direction ("深一点"), something to follow ("和标题一样", "刚才那首"), or
the choice left to the agent ("你来定", "挑一个") leaves a word over, and the request stays as it was.
"""

import re

from .named_change import _asks

REASON = "choice"
QUESTION = "想换成什么样的？可以直接说具体的颜色、字体或曲名；拿不准的话，我先出两三个对照给你挑，选定了再改。"

_PART = r"(?:字幕|标题|花字|贴纸|片[头尾]字幕?)"
_LOOK = r"(?:颜色|配色|色彩|字体)"
_MUSIC = r"(?:背景音乐|音乐|配乐|(?<![A-Za-z])(?i:bgm)(?![A-Za-z]))"
_WISH = r"(?:换(?:掉|成|为)?|改(?:成|为|得|掉)?|[调弄变][成得]?|用)"
_TASTE = (
    r"(?:好看|漂亮|高级|舒服|顺眼|好听|洋气|大气|时髦|亮眼|醒目|柔和|清新|活泼|温柔|酷|带感|合适|特别|别致|搭|别的|其他的?"
    r"|不一样的?|有?(?:设计|高级|氛围|质|美|时尚)感|有(?:感觉|氛围|意思))"
)
_DISLIKED = (
    r"(?:我?(?:不太?|不怎么|没那么)(?:喜欢|满意|好看|好听|合适)|(?:有点|太|比较)?(?:普通|难看|难听|丑|土)(?:了|啊)?)"
)
_WHERE = r"第\s*\d+\s*[条句段]|所有|全部的?"
_FILLER = (
    r"麻烦你?|请|能不能|可不可以|可以|想要?|帮我|给我|把|给|将|我|再|就|更加?|比较|稍微|[一1]?(?:点儿?|些|下)|[一1]?[个种首款套]"
    r"|的|得|了|吧|呗|啊|呢|[\s。!！~]"
)
_KNOWN = re.compile("|".join((_WHERE, _DISLIKED, _TASTE, _PART, _LOOK, _MUSIC, _WISH, _FILLER)))
_ANOTHER = re.compile(rf"(?:{_WISH}|{_TASTE}|{_FILLER})+")  # "字幕颜色不好看,换一个"

_LEAD = re.compile(r"(?:那|就|要|想要|用|还是|我(?:要|想要|选)|[换改](?:成|为)?)+")
_BIT = r"(?:更|再)?(?:[深浅亮暗淡]|鲜艳|柔和|醒目)(?:[一1]?[点些])?的?"
_COLOUR = r"(?:[深浅亮暗淡]?(?:[白黑红黄蓝绿橙紫灰粉棕金银青]|米白|米黄|天蓝|墨绿|奶白)色?|#?[0-9A-Fa-f]{6})"
_FONT = r"[^\s,]{1,10}(?:[体黑宋楷]|字体)"
_TUNE = r"《[^》]+》|[^\s,]+\.(?:mp3|wav|m4a|aac|flac)"
_YOURS = re.compile(r"你(?:来|看着)?(?:定|决定|挑|选|办)(?:吧|就行|就好)?|(?:随便|随意|都行|都可以)(?:吧|啦)?")
_SHOW = re.compile(
    r"(?:那|就|你|先|给我|帮我)*(?:出|给|做|来)(?:我)?[几两三一123]+[个种版](?:对照|方案|候选)?(?:给?我?(?:看看|挑挑?|选选?))?(?:吧)?"
    r"|(?:还?没想好|不知道|拿不准)(?:呢|啊)?"
)


def _open(words):
    """Whether ``words`` ask for another look, or other music, and say nothing about which."""
    named = re.search(_LOOK, words) and re.search(_PART, words) or re.search(_MUSIC, words)
    return bool(named and re.search(_WISH, words) and not _KNOWN.sub("", words))


def settle(decision, r1, *, work_exists):
    """``decision``, or the question which value is wanted when that is all the words leave open."""
    if not work_exists or r1["ask"] or r1["fast_path"] or r1["delivery_mode"] != "REVISION":
        return decision
    if decision["kind"] not in ("route", "disambiguate") and decision.get("missing") != ["scenario"]:
        return decision
    asks = [re.sub(r"^.*[:：]", "", clause) for clause, _ in _asks(r1["normalized"])]  # "请完成委托:字幕换个颜色"
    if len(asks) == 2 and _ANOTHER.fullmatch(asks[1]):
        asks = ["".join(asks)]
    return {"kind": "ask", "missing": [REASON]} if len(asks) == 1 and _open(asks[0]) else decision


def answered(query, words):
    """The request ``query`` with the choice that ``words`` make, or ``None`` when they are no answer to it."""
    said = words.strip(" 。.!！~")
    if _YOURS.fullmatch(said):
        return f"{query.rstrip(' 。.!！~')},你来定"
    if _SHOW.fullmatch(said):
        return f"{query.rstrip(' 。.!！~')},先给方案"
    part, look, value = (
        re.search(_PART, query),
        re.search(_LOOK, query),
        _LEAD.sub("", re.sub(r"(?:吧|呗|就行|就好|好了)$", "", said), count=1),
    )
    if part and look:
        if re.fullmatch(_BIT, value):  # which way, and no value: the request is no longer a matter of taste alone
            return f"{part.group()}{look.group()}{value}"
        wanted = _FONT if look.group() == "字体" else _COLOUR
        return f"{part.group()}{look.group()}换成{value}" if re.fullmatch(wanted, value) else None
    return f"背景音乐换成{value}" if re.fullmatch(_TUNE, value) else None
