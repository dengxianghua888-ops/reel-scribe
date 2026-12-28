"""A change that is already in the work is taken back: "第2段改回去", "撤销", "undo clip 2".

A level goes back by the step it went, so the clip is lowered or raised once more. A speed is set, not added, and what
it was before only the work tells: that goes back with the whole version if nothing else was changed in it, and is
left to the agent, who reads the versions of the work, if there was more.
"""

import re

from harness.intent import agreement, answers, places, rules, take_back

LAST_VERSION = "撤回刚才的修改"
AS_BEFORE = "{}恢复原样"  # for the agent: "第2段恢复原样"

_LEAD = (
    r"(?:那么?|就|都|也|还是|先|请|帮我|给我|麻烦你?|能不能|可不可以|可以|能|要不|不如|我?想|把|算了|不对|错了|[,\s])*"
)
_END = r"(?:吧|了|啦|呀|啊|哈|吗|呢|[1一]下|就好|就行|好了?|[!?\s])*"
_KIND = (
    r"的?(?:(?P<level>(?:音量|声音)(?:改动|调整)?|降音)|(?P<speed>速度|倍速|变速|[加提减]速|放慢)|改动|修改|调整|变化)"
)
_WHAT = rf"(?:{_KIND}|的)?"
_WAS = r"(?:原来|之前|以前|先前|原先|原本|本来|原)的?(?:样子?|音量|声音|速度|状态|大小)?"
_TO_WHAT_IT_WAS = (
    rf"(?:(?:改|变|调|换|退|弄|用|恢复|还原)(?:回去|回来|(?:回|到|成|为)*{_WAS})|恢复|还原|(?:用|保留|要|是)*{_WAS})"
)
_BACK = [
    re.compile(rf"{_LEAD}@{_WHAT}{_LEAD}{_TO_WHAT_IT_WAS}{_END}"),  # "第2段改回去", "第2段还是原来的吧"
    re.compile(rf"{_LEAD}(?:撤销|撤回|撤掉|取消|还原|恢复)@{_WHAT}{_END}"),  # "取消第2段的改动", "取消第2段的加速"
    re.compile(rf"{_LEAD}@{_KIND}{_LEAD}(?:撤销|撤回|撤掉|取消){_END}"),  # "第2段的加速取消"
    re.compile(r"(?:please\s+)?(?:undo|revert|restore|reset)\s+(?:the\s+)?(?:changes?\s+(?:to|on|of|in)\s+)?@", re.I),
    re.compile(r"(?:please\s+)?(?:put|change|set)\s+@\s+back(?:\s+(?:as|to\s+(?:what|how))\s+it\s+was)?", re.I),
]
_ALL_BACK = re.compile(
    rf"{_LEAD}(?:撤销|撤回|撤掉|(?:改|变|调|换|退|弄)(?:回去|回来)|(?:(?:改|变|调|换|退|用)回|(?:用|是))*(?:原来|之前|以前|原先)的?(?:样子)?)"
    rf"{_END}|(?:please\s+)?(?:undo|revert)(?:\s+(?:it|that|this|the\s+last\s+(?:change|edit|step)))?",
    re.I,
)
_AS_IT_WAS = re.compile(rf"{_LEAD}(?:恢复|还原|回)(?:到|成|为)*{_WAS}{_END}|{_LEAD}(?:恢复|还原){_END}")
_OF_ALL = (
    r"(?:(?P<all>整体|整个|全部|所有|都|作品|成片)|(?P<level>音量|声音)|(?P<speed>速度|变速)"
    r"|(?P<sound>背景音乐|音乐|配乐|(?i:bgm)|旁白|配音|解说|原声|人声))(?:的?(?:音量|声音|改动|修改|调整|变化))?"
)
_NOWHERE = [  # "声音改回去", "取消原声的改动"
    re.compile(rf"{_LEAD}{_OF_ALL}{_LEAD}{_TO_WHAT_IT_WAS}{_END}"),
    re.compile(rf"{_LEAD}(?:撤销|撤回|撤掉|取消|还原|恢复){_OF_ALL}{_END}"),
]
_CANCEL = re.compile(rf"{_LEAD}取消{_END}")
_NO_MORE = re.compile(rf"{_LEAD}@?{_WHAT}{_LEAD}不要?再?(?:改|动|调|处理|降|升|加速|减速|变速)(?:了|吧|啦)+")
_NONE_OF_IT = re.compile(rf"{_LEAD}(?:都|全都?|全部|统统|整体)+(?:不要?再?(?:改|动|调|处理)|取消|撤掉|不要|算了){_END}")
_ENOUGH = re.compile(rf"{_LEAD}@?{_WHAT}{_LEAD}(?:不(?:用|需要|必)再?|不再)(?:改|动|调|处理)(?:了|吧|啦)*")
_WRONG = re.compile(r"(?:那|[,\s])*(?:不对|错了|算了)[,\s]")

WHICH_VERSION = "要退回到哪一步？只撤回最近一次改动，请说“撤回刚才的修改”；要更早的样子，请说恢复到第几版。"
NOT_YET = "这句里别的改动还没有做，说清以后请再说一遍。"
END_OR_BACK = "“{}”是说就到这里，还是把刚才的改动撤回来？要撤回的话，请说“{}”。"
NOT_CHANGED = "这次对话里没有改过{}{}。要它变成什么样，请直接说，比如“{}{}”。"
THIS_ONE = "{}最近一次{}，更早也改过。只撤掉最近这一次，请说“{}”；要更早的样子，请说恢复到第几版。"
HOW_FAR = "{}前面改过不止一次，一共{}，最近一次{}。只撤掉最近一次，请说“{}”；全部撤掉，请说“{}”。"


def asked(words, turns):
    """``(request, None, None)``, ``(None, question, None)`` or ``None`` when the words take nothing back.

    ``turns`` are the changes of the turns that were carried out, the newest first, as steps from the version before:
    empty for work whose steps are not known, ``None`` for a version that was restored.
    """
    said = ",".join(c for c in take_back.clauses(words) if not agreement.agrees(c))  # "不改了，谢谢"
    if (every := _ALL_BACK.fullmatch(said)) or _AS_IT_WAS.fullmatch(said):
        last = turns[0] is not None and (every or len(turns) == 1)  # once more after "撤销" would bring it back
        return (LAST_VERSION, None, None) if last else (None, WHICH_VERSION, None)
    if found := next(filter(None, (pattern.fullmatch(said) for pattern in _NOWHERE)), None):
        return (LAST_VERSION, None, None) if _all_of_it(turns[0], found) else (None, WHICH_VERSION, None)
    if _ENOUGH.fullmatch(said):
        return None, agreement.KEPT_QUESTION, None
    if _NO_MORE.fullmatch(said) or _CANCEL.fullmatch(said):
        return None, END_OR_BACK.format(said, LAST_VERSION), None
    parts, out = [c for c in take_back.clauses(_WRONG.sub("", said)) if not take_back.as_before(c)], []
    for clause in parts:
        if (found := _of_a_clip(clause, turns, sure=bool(_WRONG.match(said)))) is None:
            continue
        request, question = found
        if not request:
            return None, question + (NOT_YET if len(parts) > 1 else ""), None
        out.append((clause, request))
    if not out:
        return None
    if len(parts) == 1:
        return out[0][1], None, None
    return _beside_others(parts, dict(out))


def called_off(words, query, plan):
    """Whether words said of a request nobody has done let go of all of it: "都不改了", of a plan "不改了" as well.

    To a question about one of several changes "不改了" may be about that one alone.
    """
    said = ",".join(c for c in take_back.clauses(words) if not agreement.agrees(c))
    if "@" in said:
        return False
    if every := next(filter(None, (pattern.fullmatch(said) for pattern in _NOWHERE)), None):
        asked_for = rules.apply(agreement.apart(query)[0] or query, work_exists=True)["explicit_ops"]
        return _all_of_it(asked_for, every)
    alike = (_ALL_BACK, _AS_IT_WAS, _NO_MORE, _CANCEL, _ENOUGH) if plan else ()
    return any(pattern.fullmatch(said) for pattern in (_NONE_OF_IT, *alike))


def unwanted(words):
    """Words about clips whose change is not done yet, in those of ``take_back``: "第2段不改了" for "第2段改回去"."""
    parts = take_back.clauses(words)
    out = [_no_more(parted) if (parted := _parted(c)) and parted[3] else c for c in parts]
    return words if out == parts else ",".join(out)


def _no_more(parted):
    """The same said of a change that is not done: of the speed or the level alone where that is what it names."""
    _, this, _, back, _ = parted
    kind = {k for k, said in back.groupdict().items() if said}
    return this + ("不加速了" if "speed" in kind else "不降了" if "level" in kind else "不改了")


def _all_of_it(rows, found):
    """Whether what the last turn changed is what the words name, and nothing else: "声音改回去" after levels only."""
    if rows is None or found.group("all"):
        return rows is not None
    fast = bool(found.group("speed"))
    return bool(rows) and all(
        ("speed" in op["params"]) == fast and take_back.of_that_sound(op, found.group("sound")) for op in rows
    )


def _beside_others(parts, back):
    """All the wishes in one request, or ``None`` when one of them is no plain change of another place."""
    requests = [back.get(clause, clause) for clause in parts]
    found = rules.apply(",".join(requests), work_exists=True)
    clips = [take_back.numbers(op["params"].get("segment") or {}) for op in found["explicit_ops"]]
    apart = None not in clips and LAST_VERSION not in requests and sum(map(len, clips)) == len(set().union(*clips))
    return (",".join(requests), None, None) if answers.plain_changes(found) and apart else None


def _parted(clause):
    """``(place, its words, sound, match of _BACK, clause with "@" for the place)``, ``None`` without one place."""
    named = places.groups(clause)
    if len(named) != 1:
        return None
    place = dict(named[0], but=False)
    (first, last), this = place["span"], places.words(place)
    sound = _SOUND.match(clause, last)
    core = f"{clause[:first]}@{clause[sound.end() if sound else last :]}"
    whose = sound.group("sound") if sound else None
    found = next(filter(None, (pattern.fullmatch(core) for pattern in _BACK)), None)
    return place, this + (whose or ""), whose, found, core


def _of_a_clip(clause, turns, sure):
    """``(request, question)`` for a clause that takes back what was done to clips, or ``None`` when it does not.

    ``sure``: the words began with "不对".
    """
    if not (parted := _parted(clause)):
        return None
    place, this, whose, found, core = parted
    more = _NO_MORE.fullmatch(core)
    found = found or (more if sure else None)
    if not found:
        if more and any(_touched(rows, place, whose, None) != [] for rows in turns):
            return None, END_OR_BACK.format(clause, f"{this}改回去")
        return (f"{this}别动", None) if more or _ENOUGH.fullmatch(core) else None
    told = {"level": None, "speed": None, **found.groupdict()}
    kind = "level" if told["level"] or whose else "speed" if told["speed"] else None
    return _back(turns, place, whose, kind, this)


_SOUND = re.compile(r"的?(?P<sound>背景音乐|音乐|配乐|(?i:bgm)|旁白|配音|解说|原声|人声)")


def _touched(rows, place, sound, kind):
    """The changes of one turn that are of the clips of ``place``, or ``None`` when only the work tells."""
    out = []
    for op in rows or [None]:
        segment = (op and op["params"].get("segment")) or {}
        if segment.get("whole") and (segment.get("track") == "music" or segment.get("own") is False) and not sound:
            continue  # all of the music is no sound of the clip
        if (here := _shared(op, segment, place)) is None:
            return None
        of_kind = kind in (None, "speed" if "speed" in op["params"] else "level")
        if here and of_kind and take_back.of_that_sound(op, sound):
            out.append(here)
    return out


def _shared(op, segment, place):
    """A change for just the clips of ``place``; ``False`` when it is of other clips, ``None`` when the work tells."""
    if op and places.where(segment) == places.where(places.segment(place, None)):
        return op
    clips, mine = take_back.numbers(place), take_back.numbers(dict(segment, but=False))
    every = segment.get("places") == [[1, -1]] or (segment.get("whole") and segment.get("own"))
    if not clips or not (mine or every):
        return None
    both = clips if every else clips - mine if segment.get("but") else mine & clips
    return take_back.narrowed(op, both) if both else False


def _back(turns, place, sound, kind, this):
    """``(request, question)`` to take back what was done to the clips of ``place``."""
    each = [_touched(rows, place, sound, kind) for rows in turns]
    known = each[: each.index(None)] if None in each else each
    touched = [ops for ops in known if ops]
    if not touched:
        return (AS_BEFORE.format(this), None) if known != each else (None, _not_changed(this, kind))
    if (len(touched) > 1 or known != each) and not (known == each and _nets_out(touched[1:])):
        return None, _how_far(touched, this, known == each)
    if all(op["params"].get("gain_db") for op in touched[0]):
        return ",".join(answers.request(_opposite(op)["params"]) for op in touched[0]), None
    alone = known[0] and [_key(op) for op in known[0]] == [_key(op) for op in turns[0]]
    return LAST_VERSION if alone else AS_BEFORE.format(this), None


def _not_changed(this, kind):
    return NOT_CHANGED.format(
        this, "的速度" if kind == "speed" else "", this, "1.5倍速" if kind == "speed" else "升3dB"
    )


def _key(op):
    segment = op["params"]["segment"]
    clips = take_back.numbers(segment) or places.where(segment)
    return clips, sorted(op["params"]), segment.get("track"), segment.get("own")


def _opposite(op):
    return dict(op, params=dict(op["params"], gain_db=-op["params"]["gain_db"]))


def _nets_out(before):
    """Whether the changes before the last one cancel out: what was before the last is what was there at first."""
    steps = [ops[0]["params"].get("gain_db") if len(ops) == 1 else None for ops in before]
    return None not in steps and len({str(_key(ops[0])) for ops in before}) == 1 and not round(sum(steps), 3)


def _how_far(touched, this, all_known):
    """The question whether only the last change is meant or the ones before it as well."""
    steps = [ops[0]["params"].get("gain_db") if len(ops) == 1 else None for ops in touched]
    if None in steps or len({str(_key(ops[0])) for ops in touched}) > 1:
        return WHICH_VERSION
    last, total = ({"gain_db": round(value, 3)} for value in (steps[0], sum(steps)))
    back = this + answers.amount({"gain_db": -last["gain_db"]})
    if not all_known or not total["gain_db"]:
        return THIS_ONE.format(this, answers.amount(last), back)
    every = this + answers.amount({"gain_db": -total["gain_db"]})
    return HOW_FAR.format(this, answers.amount(total), answers.amount(last), back, every)
