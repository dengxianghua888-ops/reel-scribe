"""A request that waits for a value, when the user says that another place was meant: "第2条字幕换个好看的颜色", then
"不对，是第3条"."""

import re

from harness.plan import candidates

from . import normalize as nz
from . import places, rules

_AT = r"最后|倒数|开头|中间|结尾|末尾|[前后]面|片[头尾]"
_LEAD = re.compile(
    r"^(?:不过|但是?|应该|其实)*(?:改成|换成|改为|是|说的是|要改的是|我要改|要改|改)?(?:的是)?"
    rf"(?=第|除|所有|全部|其[他它余]|[前后每各]|{_AT})"
)
_ABOUT = re.compile(r"字幕|标题|花字|贴纸|背景音乐|音乐|配乐|旁白|配音")
_ENDS = re.compile(r"[\s吧啊呀哦的那这]+$")
_SOME = re.compile(r"(?:最后|倒数|[前后])第?\s*(?:\d+|几)?\s*[条段句个]|[每各]\s*1?\s*[条段句个]")
# of captions: a picture of "片尾" is one of a time
_OF_CAPTIONS = re.compile(rf"所有|全部|片[头尾]|(?:{_AT})的?[那这]\s*1?\s*[条段句个]")
_WIDE = re.compile(r"所有|全部|全都|每|各|整|都|除|最后|开头|[前后]\s*\d")


def named(clause, query):
    """The place in a clause that is a place and no more, "是第3条字幕" as well when ``query`` is about captions; "" for
    one that ``moved`` can not put into a request, ``None`` for any other clause."""
    clause = _ENDS.sub("", _LEAD.sub("", clause.strip()))
    about = _ABOUT.search(clause)
    if about and about.end() == len(clause) and about.group() in query:
        clause = _ENDS.sub("", clause[: about.start()])
        if re.fullmatch(r"所有|全部", clause):
            return clause
    if _SOME.fullmatch(clause) or (_ABOUT.search(query) and _OF_CAPTIONS.fullmatch(clause)):
        return clause
    if places.OTHERS.fullmatch(clause):  # "是其他的": those are not said
        return ""
    aim = places.named_only(clause)
    if not aim:
        return None
    found = places.groups(clause)
    return clause if len(found) == 1 and found[0]["span"] == (0, len(clause)) else ""


def answered(query, place, answer):
    """``answer(query)`` for ``place`` instead of the one that ``query`` names, ``None`` when it can not be put in.

    A number that is in none of the words stands for it: an answer knows "第3条", and would lose "最后1条" or the rest of
    "第1条到第3条"."""
    here = next(f"第{n}条" for n in range(9001, 10000) if str(n) not in query)
    now = moved(query, here)
    request = answer(now) if now else None
    return request.replace(here, place) if request and here in request else None


def moved(query, place):
    """``query`` for ``place`` instead of the one place it names, or in front of what it is about when it names none.
    ``None`` when it is about more than that: "所有字幕换个颜色"."""
    heard, whole = nz.spoken(query), nz.normalize(query)
    rows = [(clause, start) for clause, start in rules.clauses(heard) if not candidates.only_fixes(clause)]
    found = [(start + g["span"][0], start + g["span"][1]) for clause, start in rows for g in places.groups(clause)]
    rest = "".join(places.blanked(clause) for clause, _ in rows)
    if not found:  # "最后1条字幕换个颜色"
        found = [(start + m.start(), start + m.end()) for clause, start in rows for m in _SOME.finditer(clause)]
        rest = _SOME.sub("", rest)
    others = _WIDE.search(rest) or places.names_a_clip(rest) or re.search(r"\d", rest)
    if len(heard) != len(whole) or not rows or len(found) > 1 or others:
        return None
    if not found:
        about = next((start + m.start() for clause, start in rows if (m := _ABOUT.search(clause))), rows[0][1])
        found = [(about, about)]
    ((start, end),) = found
    return whole[:start] + place + whole[end:]
