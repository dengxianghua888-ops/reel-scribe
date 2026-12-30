"""A choice of taste nobody has made yet: "字幕换个更好看的颜色".

It names a part of the finished work and which of its looks is to change, but no value: which colour is nicer is the
user's to say. Retrieval takes such words for a request about style, and an agent that is sent there picks a colour
and commits it, with a scene card or without one (X06 in evals/reports/E2.md and E5.md). ``settle`` asks instead.

It asks only when every word was read: the part, the look, the wish to change it, a word of taste, and what holds a
sentence together. A value ("黄色"), a direction ("深一点"), something to follow ("和标题一样", "刚才那首"), or
the choice left to the agent ("你来定", "挑一个") leaves a word over, and the request stays as it was.
"""

import re

from . import normalize as nz
from . import rules
from .named_change import LOCAL_REVISION, _asks

REASON = "choice"
PLAN_FIRST = "先给方案"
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
_DIRECTED = re.compile(rf"把?(?:{_WHERE}|{_PART}|的)*{_PART}的?{_LOOK}{_BIT}")  # "字幕颜色更亮一点"
_COLOUR = r"(?:[深浅亮暗淡]?(?:[白黑红黄蓝绿橙紫灰粉棕金银青]|米白|米黄|天蓝|墨绿|奶白)色?|#?[0-9A-Fa-f]{6})"
_FONT = r"[^\s,]{1,10}(?:[体黑宋楷]|字体)"
_TUNE = r"《[^》]+》|[^\s,]+\.(?:mp3|wav|m4a|aac|flac)"
_YOURS = re.compile(r"你(?:来|看着)?(?:定|决定|挑|选|办)(?:吧|就行|就好)?|(?:随便|随意|都行|都可以)(?:吧|啦)?")
_SHOW = re.compile(
    r"(?:那|就|你|先|给我|帮我)*(?:出|给|做|来)(?:我)?[几两三一123]+[个种版](?:对照|方案|候选)?(?:给?我?(?:看看|挑挑?|选选?))?(?:吧)?"
    r"|(?:还?没想好|不知道|拿不准)(?:呢|啊)?|(?:可以|好|行)(?:的|啊|呀|吧)?"  # to "我先出两三个对照给你挑"
)


def _open(words):
    """Whether ``words`` ask for another look, or other music, and say nothing about which."""
    named = re.search(_LOOK, words) and re.search(_PART, words) or re.search(_MUSIC, words)
    return bool(named and re.search(_WISH, words) and not _KNOWN.sub("", words))


def settle(decision, r1, *, work_exists):
    """``decision``, or the question which value is wanted when that is all the words leave open.

    With the choice left to the agent, or a direction for it, the same words are a local revision.
    """
    if not work_exists or r1["ask"] or r1["fast_path"] or r1["delivery_mode"] not in ("REVISION", "PLAN"):
        return decision
    if decision["kind"] not in ("route", "disambiguate") and decision.get("missing") != ["scenario"]:
        return decision
    asks = [re.sub(r"^.*[:：]", "", clause) for clause, _ in _asks(r1["normalized"])]  # "请完成委托:字幕换个颜色"
    left = len(asks) > 1 and bool(asks[-1] == PLAN_FIRST or _YOURS.fullmatch(asks[-1]))
    asks = asks[:-1] if left else asks
    if len(asks) == 2 and _ANOTHER.fullmatch(asks[1]):
        asks = ["".join(asks)]
    if len(asks) != 1:
        return decision
    if _DIRECTED.fullmatch(asks[0]) or (left and _open(asks[0])):
        return {"kind": "route", "capability": LOCAL_REVISION, "rule": REASON}
    return {"kind": "ask", "missing": [REASON]} if r1["delivery_mode"] == "REVISION" and _open(asks[0]) else decision


def _with(query, change):
    """``query`` with ``change(what the clauses that ask say)`` in their place; the other clauses stay as said."""
    said, heard = nz.normalize(query), rules.joined_exception(nz.spoken(query))  # of the same length
    asking, clauses, asked = {clause for clause, _ in _asks(heard)}, [], ""
    for clause, start in rules.clauses(heard):
        if clause not in asking:
            clauses.append(said[start : start + len(clause)])
            continue
        if not asked:
            lead = re.match(r".*[:：]|", clause).group()  # "第2段:字幕换个颜色"
            at, clause = len(clauses), clause[len(lead) :]
        asked += clause
    new = asked and change(asked)
    return ",".join([*clauses[:at], lead + new, *clauses[at:]]) if new else None


def answered(query, words):
    """The request ``query`` with the choice that ``words`` make, or ``None`` when they are no answer to it.

    The choice takes the place of the wish, and nothing else: "第2条字幕" stays the second one, "其他别动" stays said.
    """
    said = words.strip(" 。.!！~")
    if _YOURS.fullmatch(said):
        return f"{query.rstrip(' 。.!！~')},你来定"
    if _SHOW.fullmatch(said):
        return f"{query.rstrip(' 。.!！~')},{PLAN_FIRST}"
    value = _LEAD.sub("", re.sub(r"的?(?:吧|呗|就行|就好|好了)?$", "", said, count=1), count=1)

    def change(asked):
        named = "".join(dict.fromkeys(re.findall(f"{_WHERE}|{_PART}", asked)))
        looks = re.findall(_LOOK, asked) if re.search(_PART, asked) else []
        if not looks:
            return f"{named}背景音乐换成{value}" if re.fullmatch(_TUNE, value) else None
        if re.fullmatch(_BIT, value):
            return f"{named}{looks[0]}{value}"
        look = next((look for look in looks if re.fullmatch(_FONT if look == "字体" else _COLOUR, value)), None)
        return look and f"{named}{look}换成{value}"

    return _with(query, change)
