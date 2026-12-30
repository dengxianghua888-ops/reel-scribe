"""A change that is already in the work is taken back: "第2段改回去", "撤销", "undo clip 2".

A level goes back by the step it went, so the clip is lowered or raised once more. A speed is set, not added, and what
it was before only the work tells: that goes back with the whole version if nothing else was changed in it, and is
left to the agent, who reads the versions of the work, if there was more.
"""

import re

from harness.intent import agreement, answers, by_id, kept_only, parts, places, rules, same_again, take_back
from harness.plan import candidates

LAST_VERSION = "撤回刚才的修改"
AS_BEFORE = "{}恢复原样"  # for the agent: "第2段恢复原样"
_KIND_CALLED = {None: "", "speed": "的速度", "level": "的音量"}

_LEAD = (
    r"(?:那么?|就|都|也|还是|先|请|帮我|给我|麻烦你?|能不能|可不可以|可以|能|要不|不如|我?想|把|算了|不对|错了|[,\s])*"
)
_END = r"(?:吧|了|啦|呀|啊|哈|吗|呢|[1一]下|就好|就行|好了?|[!?\s])*"
_KIND = (
    r"的?(?:(?P<level>(?:音量|声音)(?:改动|调整)?|降音)|(?P<speed>速度|倍速|变速|[加提减]速|放慢)|改动|修改|调整|变化)"
)
_ITS_KIND = re.compile(rf"{_KIND}$")
_WHAT = rf"(?:{_KIND}|的)?"
_WAS = (
    r"(?:(?:改|变|调|换|退|弄|用|恢复|还原|保留|要|是)*(?:回|到|成|为)*"
    r"(?:原来|之前|以前|先前|原先|原本|本来|最初|最开始|原)的?"
    r"(?:样子?|状态|(?P<its_level>音量|声音)|(?P<its_speed>速度|倍速|速)|(?P<its_size>大小))?)"
)
_TO_WHAT_IT_WAS = rf"(?:(?:改|变|调|换|退|弄|用|恢复|还原)(?:回去|回来)|恢复|还原|{_WAS})"
_BACK = [
    re.compile(rf"{_LEAD}@{_WHAT}{_LEAD}{_TO_WHAT_IT_WAS}{_END}"),  # "第2段改回去", "第2段还是原来的吧"
    re.compile(rf"{_LEAD}(?:撤销|撤回|撤掉|取消|还原|恢复)@{_WHAT}{_END}"),  # "取消第2段的改动", "取消第2段的加速"
    re.compile(rf"{_LEAD}(?:恢复|还原|用回|改回)@的?{_WAS}{_END}"),  # "恢复第2段原来的速度"
    re.compile(rf"{_LEAD}@{_KIND}{_LEAD}(?:撤销|撤回|撤掉|取消|不要了?){_END}"),  # "第2段的加速取消"
    re.compile(r"(?:please\s+)?(?:undo|revert|restore|reset)\s+(?:the\s+)?(?:changes?\s+(?:to|on|of|in)\s+)?@", re.I),
    re.compile(r"(?:please\s+)?(?:put|change|set)\s+@\s+back(?:\s+(?:as|to\s+(?:what|how))\s+it\s+was)?", re.I),
]
_CHANGES = r"(?:改动|修改|调整|变化)"
_ALL = r"(?:全部|全都|全(?!都)|都|统统|通通|一切|所有|一律)"
_SO_FAR = r"(?:(?:刚才|刚刚|之前|前面|这些|这几处|上面)+的?)?"
# "++" takes all of them at once: a repeated word is not to be split in every way there is
_EVERYTHING = rf"(?:{_SO_FAR}(?:{_ALL}|整个|整体)*的?{_CHANGES}?{_ALL}++)"  # "全部撤销", "刚才的改动全部撤销"
_ALL_BACK = re.compile(
    rf"{_LEAD}(?:{_EVERYTHING}{_LEAD})?(?:撤销掉?|撤回(?:来|去)?|撤掉|(?:改|变|调|换|退|弄)(?:回去|回来)|(?:(?:改|变|调|换|退|用)回|(?:用|是))*(?:原来|之前|以前|原先)的?(?:样子)?)"
    rf"{_END}|{_LEAD}{_EVERYTHING}{_LEAD}取消掉?{_END}|{_LEAD}{_SO_FAR}{_ALL}?的?{_CHANGES}{_ALL}*不要了?{_END}"
    rf"|{_LEAD}(?:撤销|撤回|撤掉|取消)(?:全部|所有|一切)的?{_CHANGES}?{_END}"
    r"|(?:please\s+)?(?:undo|revert)(?:\s+(?:it|that|this|the\s+last\s+(?:change|edit|step)))?"
    r"|(?:please\s+)?(?:undo|revert|reset)\s+(?:all|everything|(?:all\s+)?(?:of\s+)?(?:it|(?:the\s+)?changes))",
    re.I,
)
_AS_IT_WAS = re.compile(rf"{_LEAD}(?:恢复|还原|回)(?:(?:到|成|为)*{_WAS})?{_END}")
_A_SOUND = r"(?:音轨\s*)?(?P<sound>背景音乐|音乐|配乐|(?i:bgm)|旁白|配音|解说|原声|人声)(?:音?轨)?"
_OF_ALL = (
    r"(?:(?P<all>整体|整个|(?:全部|全|统统|通通|一切|所有|一律|都)++|作品|成片)|(?P<level>音量|声音)|(?P<speed>速度|变速)"
    rf"|{_A_SOUND})"
    r"(?:的?(?:(?P<of_level>音量|声音)(?:改动|调整)?|(?P<of_speed>速度|倍速|变速)|改动|修改|调整|变化))?"
)
_NOWHERE = [  # "声音改回去", "取消原声的改动"
    re.compile(rf"{_LEAD}{_OF_ALL}{_LEAD}{_TO_WHAT_IT_WAS}{_END}"),
    re.compile(rf"{_LEAD}(?:撤销|撤回|撤掉|取消|还原|恢复){_OF_ALL}{_END}"),
    re.compile(rf"{_LEAD}{_WAS}{_END}"),  # "恢复到原来的速度"
    re.compile(rf"{_LEAD}{_A_SOUND}的?(?:改动|修改|调整|变化)?{_LEAD}(?:取消|撤销|撤回|撤掉)掉?{_END}"),  # "音乐取消"
]
_EACH = re.compile(r"[都全]|统统|通通|所有|一切|一律|\b(?:all|everything|changes)\b", re.I)
_CANCEL = re.compile(rf"{_LEAD}取消{_END}")
_NEVER_MIND = re.compile(rf"{_LEAD}(?:算了|不(?:用|需要|必)?了?|到此为止){_END}")  # "不,谢谢"
_NO_MORE = re.compile(
    rf"{_LEAD}(?:@|{_ALL}++|{_A_SOUND})?{_WHAT}{_LEAD}(?:不要?|(?<!@)别)再?"
    r"(?:改|动|调|处理|(?P<up_or_down>降|升)|(?P<its_speed>[加减变提]速)|(?(speed)[加减变提]|(?!)))(?:了|吧|啦)+"
)
_NONE_OF_IT = re.compile(
    rf"{_LEAD}(?:都|全|全部|统统|整体)+(?:(?:不要?|别)再?(?:改|动|调|处理)|取消|撤掉|不要|算了){_END}"
)
_ENOUGH = re.compile(rf"{_LEAD}@?{_WHAT}{_LEAD}(?:不(?:用|需要|必)再?|不再)(?:改|动|调|处理)(?:了|吧|啦)*")
_WRONG = re.compile(r"(?:那|[,\s])*(?:不对|错了|算了)[,\s]")

WHICH_VERSION = "要退回到哪一步？只撤回最近一次改动，请说“撤回刚才的修改”；要更早的样子，请说恢复到第几版。"
END_OR_BACK = "“{}”是说就到这里，还是把刚才的改动撤回来？要撤回的话，请说“{}”。"
NOT_CHANGED = "这次对话里没有改过{}{}。要它变成什么样，请直接说，比如“{}{}”。"
THIS_ONE = "{}最近一次{}，更早也改过。只撤掉最近这一次，请说“{}”；要更早的样子，请说恢复到第几版。"
AS_WELL = "刚才那次是把改动撤回来。{}也要撤回的话，请说“{}改回去”；要改成别的，请连同数值一起说，比如“第3段升3dB”。"
ONCE_MORE = "“{}”也请一起再说一遍。"
KEPT_SINCE = (
    "你后来说过“{}”，撤回刚才的修改会把这里也退回去。要一起退回，请先说“{}可以动了”，再说一遍“撤销”；"
    "只退回别的地方，请说第几段，比如“第3段改回去”。"
)
IN_TWO = "先撤回再改别的，要分两步做。{}退回去以后再说“{}”。"
HOW_FAR = "{}前面改过不止一次，一共{}，最近一次{}。只撤掉最近一次，请说“{}”；全部撤掉，请说“{}”。"


def bare(words):
    """Whether words only say to go back, not what or how far: "撤销", "改回去", "恢复原样"."""
    return _all_back(alone(words))


def alone(words):
    """The words without the thanks and the way to deliver it beside them: "撤销" of "撤销，谢谢，导出"."""
    said = [agreement.WONDERS.sub("", clause) for clause in take_back.clauses(words) if not agreement.agrees(clause)]
    return ",".join(clause for clause in said if clause and not rules.only_delivery(clause))


def _all_back(said):
    return bool(_ALL_BACK.fullmatch(said) or ((found := _AS_IT_WAS.fullmatch(said)) and not _kind(found)))


def _of_no_clip(said):
    """The match of words that name what is to go back, but no clip: "声音改回去", "恢复到原来的速度"."""
    found = filter(None, (pattern.fullmatch(said) for pattern in _NOWHERE))
    return next((one for one in found if any(one.groupdict().values())), None)


def as_well(words, after):
    """``(words, question)`` with "第3段也一样" as "第3段改回去" where it goes on from a change that is taken back: in the
    clause before it, or in the turn before with what ``of_what`` told of that. What it did there is no step for
    another clip."""
    out = []
    for clause in (one for several in take_back.clauses(words) for one in each_kind(several)):
        if after and (alike := same_again.heard(clause)) and alike[0]:
            if alike[1] or len(after) > 1:  # "第3段也升": as much as that, or back to what it was?
                return words, AS_WELL.format(alike[0], alike[0])
            clause = _of_the_same(alike[0], min(after)) + "改回去"
        elif not (agreement.agrees(clause) or candidates.only_fixes(clause) or rules.only_delivery(clause)):
            after = _of_clips(clause)
        out.append(clause)
    return ",".join(out) if out != take_back.clauses(words) else words, None


def _of_the_same(where, what):
    """The words for a clip with what goes back there: ``what`` went back before, unless they name it themselves, as
    "第3段的速度" does."""
    named = _ITS_KIND.search(where)
    if _SOUND.search(where) or (named and (named["level"] or named["speed"])):
        return where
    return (where[: named.start()] if named else where) + what  # "第3段的改动"


def of_what(words):
    """What the words take back, as they say it: ``{"的速度"}``, ``{"音乐的音量"}``, ``{""}`` for all that was done, and an
    empty set for words that take nothing back. "音量改回去" names no clip, but leaves the speeds alone all the same."""
    found = _of_no_clip(alone(words))
    sound = found and found.groupdict().get("sound")
    kind = found and _kind(found, sound)
    return {(sound or "") + _KIND_CALLED[kind]} if found and kind != _UNCLEAR else _of_clips(words)


def _of_clips(words):
    """``of_what`` for words that name clips."""
    parted = [found for clause in take_back.clauses(words) if (found := _parted(clause)) and found[3]]
    return {(whose or "") + _KIND_CALLED[_kind(found, whose)] for _, _, whose, found, _ in parted}


_UNCLEAR = "unclear"  # "声音恢复到原来的速度", "恢复到原来的大小" of a picture or of a sound


def _kind(found, sound=None):
    """What the words of a match name: ``"speed"``, ``"level"`` as every sound does, or ``None`` for all of it."""
    named = {name.removeprefix("its_").removeprefix("of_") for name, said in found.groupdict().items() if said}
    speed = "speed" in named
    level = bool(sound or named & {"level", "sound"} or ("up_or_down" in named and not speed))  # "速度不降了"
    if (level and speed) or ("size" in named and not level):
        return _UNCLEAR
    return "level" if level else "speed" if speed else None


def asked(words, turns, after=False):
    """``(request, None, what of it takes back)``, ``(None, question, None)`` or ``None`` when the words take nothing
    back. What takes back is ``True`` for all of the request, or the words of that part.

    ``turns`` are the changes of the turns that were carried out, the newest first, as steps from the version before:
    empty for work whose steps are not known, ``None`` for a version that was restored. ``after``: the last of them
    took something back as well, so that "其他段" are the others than those, also where that restored the version
    before the last change.
    """
    said = [agreement.WONDERS.sub("", c) for c in take_back.clauses(words) if not agreement.agrees(c)]
    how = [c for c in said if rules.only_delivery(c)]
    others = _numbers_of(next((rows for rows in turns if rows is not None), ())) if after else set()
    said = ",".join(c for c in said if c and c not in how)  # "撤销，可以吗"
    if how and any(pattern.fullmatch(said) for pattern in (_ENOUGH, _NO_MORE, _CANCEL)):
        return None, agreement.KEPT_QUESTION, None  # "不改了，导出吧"
    request, question, alone = _asked(said, turns, others) or (None, None, None)
    if question:
        return None, question + (ONCE_MORE.format("，".join(how)) if how else ""), None
    return (",".join([request, *how]), None, alone) if request else None


def _changed_at(clip, steps):
    """What the steps changed of one clip, for ``candidates.frees_for``: not the own sound or the speed of another."""

    def elsewhere(op):
        clips = take_back.numbers(op["params"].get("segment") or {})
        return clips and clip not in clips and candidates.sounds_changed([op["params"]]) <= {"own", "speed"}

    return candidates.sounds_changed(op["params"] for op in steps if not elsewhere(op))


def held_since(rows, kinds, tracks, steps, only=None):
    """The question whether to go back a version all the same, or ``None`` when that changes nothing that is to stay.

    ``rows``, ``kinds`` and ``tracks`` are the places ("第2段别动"), the kinds of thing with their names (``{"voice":
    ["旁白"]}``) and the tracks by their ids ("音轨 bed 别动") that were fixed after the last change was carried out,
    ``steps`` what that changed, empty when only the work tells. ``only`` is ``(kinds, whose voice, their names)`` where
    all but those is to stay since: "字幕以外都别动".
    """
    if only and not (steps and all(_let_change(op, *only[:2]) for op in steps)):
        return KEPT_SINCE.format(f"除了{'和'.join(only[2])}，其他都别动", "都")
    fixed, unread, part = set(), [], {}  # ``part`` for "第2段原声别动"
    changed = candidates.sounds_changed(op["params"] for op in steps)
    for row in rows:
        clips = {n for n in candidates.places_left_alone(row["said"], _MANY)[0] if not _far(n)}
        fixed |= set() if "only" in row else clips
        for n in clips if "only" in row else ():
            part.setdefault(n, set()).update(row["only"])
        unread += _not_by_number(row)
        for free in candidates.lifts(row["said"], _MANY):
            now = set(free["places"])
            for n in part.keys() & (now or part.keys()):  # "旁白可以动了" is of every clip
                part[n] = candidates.sounds_left(part[n], free)
            now = {n for n in now if not steps or candidates.frees_for(free, _changed_at(n, steps))}
            fixed, unread = fixed - now, [(clause, far and far - now) for clause, far in unread]
            unread = [] if free["everything"] else [(clause, far) for clause, far in unread if far != set()]
            fixed = set() if free["everything"] else fixed
    clips = [take_back.numbers(op["params"].get("segment") or {}) for op in steps]
    if steps:  # "第2段原声别动" is no matter of its narration; what is heard goes at another speed as well
        reached = changed | ({"own", "over"} if "speed" in changed else set())
        part = {n: held for n, held in part.items() if held & reached}
    fixed, whole = fixed | {n for n in part if part[n]}, bool(fixed or unread)
    hit = fixed & set().union(*clips) if clips and None not in clips else fixed
    alike = kinds.keys() & set().union(*map(_kinds_of, steps)) if steps else kinds
    names = [name for kind in sorted(alike) for name in kinds[kind]]
    names += [rules.track_named(t).strip() for t in tracks if not steps or any(_may_be_of(t, op) for op in steps)]
    names += [places.words({"places": [[n, n] for n in sorted(hit)], "but": False})] if hit else []
    if hit and not whole:
        names[-1] += "的" + answers.in_part(set().union(*(part[n] for n in hit)))
    if unread and not names:
        return KEPT_SINCE.format("，".join(clause for clause, _ in unread), "都")
    if not names:
        return None
    named = "和".join(names) + (" " if names[-1].startswith("音轨") else "")  # "音轨 bed 可以动了"
    return KEPT_SINCE.format(named + "别动", named)


def _let_change(op, kinds, whose):
    """Whether what "字幕以外都别动" lets change takes in all that a change was of."""
    if "speed" in op["params"]:
        return {"video", "sound"} <= set(kinds)
    segment = op["params"].get("segment") or {}
    if "sound" in kinds or segment.get("audio_id") or (segment.get("whole") and segment.get("track") == "audio"):
        return "sound" in kinds
    if segment.get("track") == "music":
        return "music" in kinds
    voice = {"own": True, "over": False}
    mine = segment.get("own", None if segment.get("track") == "voice" else True)
    return "voice" in kinds and any(one == "any" or voice[one] is mine for one in whose or ["any"])


def _far(n):
    return n > _MANY // 2  # "最后1段"


def _not_by_number(row):
    """``[(clause, the clips it fixes from the end or None)]`` for what fixes more than clips by their numbers.

    "最后1段可以动了" sets just those clips free again; ``None`` is for what no place tells: "选中的片段别动".
    """
    out = []
    for clause in filter(candidates.only_fixes, take_back.clauses(row["said"])):
        here, only = candidates.places_left_alone(clause, _MANY)
        far = {n for n in here if _far(n)}
        if only or row["frozen"] or row["frozen_all_except"] or candidates.unplaced(clause):
            out.append((clause, None))
        elif far:
            out.append((clause, far))
    return out


def _may_be_of(track, op):
    """Whether a change may be one of this track: a change of "音乐" is of the one that only the work can tell."""
    segment = op["params"].get("segment") or {}
    if "speed" in op["params"] or segment.get("audio_id", track) != track:
        return False
    told = segment.get("track") in ("music", "voice") and segment.get("own") is not True
    return bool("audio_id" in segment or segment.get("whole") or told)


_MANY = 1000  # more clips than a Work has


def _kinds_of(op):
    """The kinds of thing a change of sound or speed reaches, as "声音别动" and "画面别动" name them."""
    if "speed" in op["params"]:
        return {"video", "sound", "voice"}
    segment = op["params"].get("segment") or {}
    of = {"music": {"music"}, "voice": {"voice"}}.get(segment.get("track"))
    return {"sound"} | (of or ({"voice", "music"} if segment.get("whole") or segment.get("audio_id") else {"voice"}))


def _numbers_of(rows):
    return set().union(*(take_back.numbers(op["params"].get("segment") or {}) or () for op in rows))


def over_again(words):
    """The other changes where a clause lets go of all that was asked for: "第2段降1dB" of "全部撤销,第2段降1dB"."""
    parts = take_back.clauses(words)
    rest = [c for c in parts if not (_all_back(c) or _NONE_OF_IT.fullmatch(c) or rules.UNDO_IT.fullmatch(c))]
    if len(rest) == len(parts) or any((found := _parted(c)) and found[3] for c in rest):
        return None
    beside = (
        agreement.agrees,
        candidates.only_fixes,
        rules.only_delivery,
        take_back.as_before,
        rules.COURTESY.fullmatch,
    )
    return ",".join(rest) if any(not any(says(c) for says in beside) for c in rest) else None


def _asked(said, turns, others):
    if rest := over_again(said):
        last = turns[0] is not None and len(turns) == 1
        return None, IN_TWO.format(f"请先说“{LAST_VERSION}”，" if last else WHICH_VERSION, rest), None
    if _all_back(said):
        one = _ALL_BACK.fullmatch(said) and not _EACH.search(
            said
        )  # "都改回去" is more than the last change where there was more
        last = turns[0] is not None and (one or len(turns) == 1)  # once more after "撤销" would bring it back
        return (LAST_VERSION, None, True) if last else (None, WHICH_VERSION, None)
    if but_for := kept_only.goes_back(said, turns):  # "除了音乐都改回去"
        return *but_for, but_for[0] and True
    if (found := _of_no_clip(said)) and not by_id.goes_back(said, turns):
        last = _all_of_it(turns[0], found) and not any(_some_of_it(rows, found) for rows in turns[1:])
        words = LAST_VERSION if last else _levels_back(turns, found)
        return (words, None, True) if words else (None, WHICH_VERSION, None)
    if _ENOUGH.fullmatch(said):
        return None, agreement.KEPT_QUESTION, None
    if (more := _NO_MORE.fullmatch(said)) or any(row.fullmatch(said) for row in (_CANCEL, _NONE_OF_IT)):
        kind, sound = (_kind(more), more["sound"]) if more else (None, None)
        kind = None if kind == _UNCLEAR else kind  # "声音不加速了"
        if kind and None not in turns and not any(_is_of(op, kind) for rows in turns for op in rows):
            return None, agreement.KEPT_QUESTION, None  # "速度不改了" where only levels were changed
        whole = kind is None or all(_is_of(op, kind) and take_back.of_that_sound(op, sound) for op in turns[0] or ())
        back = LAST_VERSION if whole else (sound or _KIND_CALLED[kind][1:]) + "改回去"
        return None, END_OR_BACK.format(said, back), None
    told, out = [c for c in take_back.clauses(_WRONG.sub("", said)) if not take_back.as_before(c)], []
    for clause in list(told):
        if places.takes_out(clause):  # "除了第2段,其他段改回去"
            others = take_back.numbers(dict(places.groups(clause)[0], but=False)) or set()
            told.remove(clause)
            continue
        if track := by_id.goes_back(clause, turns):  # "音轨 bed 改回去"
            found = track
        elif (every := _of_no_clip(clause)) and len(told) > 1 and _kind(every) not in (None, _UNCLEAR):
            back = _levels_back(turns, every)  # "音乐改回去,第3段降1dB"
            found = (back, None if back else WHICH_VERSION)
        elif (found := _of_a_clip(clause, turns, others, sure=bool(_WRONG.match(said)))) is None:
            continue
        request, question = found
        if not request:
            return None, question + (take_back.NOT_YET if len(told) > 1 else ""), None
        out.append((clause, request))
    if not out:
        return None
    if len(told) == 1:
        return out[0][1], None, True
    return _beside_others(told, dict(out))


def called_off(words, query, plan):
    """Whether words said of a request nobody has done let go of all of it: "都不改了", of a plan "不改了" as well.

    To a question about one of several changes "不改了" may be about that one alone.
    """
    said = alone(words)
    if plan:  # "撤销，第2段别动"
        said = ",".join(c for c in take_back.clauses(said) if not candidates.only_fixes(c))
    if "@" in said or not said or agreement.no_and_yes(words) or (plan and agreement.no_need_but_go(words)):
        return False
    if every := _of_no_clip(said):
        asked_for = rules.apply(agreement.apart(query)[0] or query, work_exists=True)["explicit_ops"]
        return _all_of_it(asked_for, every)
    if plan and (more := _NO_MORE.fullmatch(said)) and _kind(more):  # "音量不改了" leaves the speeds of the plan
        asked_for = rules.apply(agreement.apart(query)[0] or query, work_exists=True)["explicit_ops"]
        return _all_of_it(asked_for, more)
    alike = (_NO_MORE, _CANCEL, _ENOUGH, _NEVER_MIND) if plan else ()
    if plan and (_all_back(said) or rules.UNDO_IT.fullmatch(said)):
        return True
    return any(pattern.fullmatch(said) for pattern in (_NONE_OF_IT, *alike))


_ONE_SOUND = _A_SOUND.replace("?P<sound>", "?:")
_ONE = rf"(?:@(?:的?{_ONE_SOUND})?|{_ONE_SOUND})"  # "第2段", "第2段的原声", "音乐"
_AND = re.compile(r"和|与|跟|、|以及")
_SEVERAL = re.compile(
    rf"(?P<lead>{_LEAD}(?:撤销|撤回|撤掉|取消|还原|恢复)?)(?P<each>{_ONE}(?:(?:{_AND.pattern}){_ONE})+)(?P<gone>.*)"
)
_CALLED_OFF = re.compile(rf"{_LEAD}{_A_SOUND}(?:{_KIND})?{_LEAD}(?:取消|撤掉|撤销|撤回){_END}")


def each_kind(clause):
    """ "音乐和原声不改了" as "音乐不改了" and "原声不改了", "音乐和第2段都改回去" as one of the music and one of the clip;
    ``[clause]`` for any other. "第2段的原声和音乐" may both be of the clip."""
    here, core = places.groups(clause), clause
    for place in reversed(here):
        core = _around(core, place["span"])
    found = _SEVERAL.fullmatch(core)
    if "@" in clause or not found or found["each"].count("@") != len(here):
        return [clause]
    each, aims = _AND.split(found["each"]), iter(clause[slice(*place["span"])] for place in here)
    out = [found["lead"] + (one.replace("@", next(aims)) if "@" in one else one) + found["gone"] for one in each]
    first = next((n for n, one in enumerate(each) if one.startswith("@") and one != "@"), len(each))
    unclear = any("@" not in one for one in each[first:])
    return out if not unclear and all(a_kind(one) or _of_one_place(one) for one in out) else [clause]


def _of_one_place(clause):
    """Whether a clause takes back what is done, or is to be done, to one place."""
    return bool(take_back.says(clause) or ((parted := _parted(clause)) and parted[3]))


def a_kind(words):
    """``(kind, sound)`` of the changes that words without a clip let go of, or ``None``: "音乐不改了", "音量改回去"."""
    said = alone(words)
    found = _of_no_clip(said) or _NO_MORE.fullmatch(said) or _CALLED_OFF.fullmatch(said)
    kind = _kind(found) if found else None
    return None if kind in (None, _UNCLEAR) else (kind, found.groupdict().get("sound"))


def without_a_kind(words, query):
    """The plan without its changes of the one kind that words let go of, ``None`` when they name none: "音量不改了" and
    "整体音量改回去" leave its speeds. "速度不改了" of a plan without any leaves it as it is. What is fixed beside it
    stays: "音量不改了,第1段别动"."""
    fixes = [clause for clause in take_back.clauses(words) if candidates.only_fixes(clause)]
    words = ",".join(clause for clause in take_back.clauses(words) if clause not in fixes) if fixes else words
    if not (found := a_kind(words)):
        return None
    (kind, sound), no_more, now = (
        found,
        _NO_MORE.fullmatch(alone(words)),
        agreement.apart(agreement.told_to_go(words))[1],
    )
    request, delivery = agreement.apart(query)
    plan = rules.apply(request or query, work_exists=True)
    ops = plan["explicit_ops"]
    if one := parts.called(answers.sound_named(sound)):  # "音乐不改了" of "整体降3dB"
        ops = parts.apart(ops, one)
    alike = [_is_of(op, kind) and take_back.of_that_sound(op, sound) for op in ops]
    if None in alike:  # "原声不改了" of a plan for "音轨 bed"
        return None
    left = [op for op, gone in zip(ops, alike, strict=True) if not gone]
    told = answers.said_again(left)
    if len(left) == len(ops):  # "速度改回去" may be about what was done before the plan
        return ",".join(filter(None, [request or query, *fixes, now or delivery])) if no_more else None
    if not answers.plain_changes(plan) or None in told or not take_back.read_alike(told):
        return None
    return ",".join([*told, *fixes, *filter(None, [now or delivery])]) if left else ""


def _is_of(op, kind):
    return kind == ("speed" if "speed" in op["params"] else "level")


def unwanted(words):
    """Words about clips whose change is not done yet, in those of ``take_back``: "第2段不改了" for "第2段改回去"."""
    parts = take_back.clauses(words)
    out = [_no_more(parted) if (parted := _parted(c)) and parted[3] else c for c in parts]
    return words if out == parts else ",".join(out)


def _no_more(parted):
    """The same said of a change that is not done: of the speed or the level alone where that is what it names."""
    _, this, _, back, _ = parted
    return this + {"speed": "不加速了", "level": "不降了"}.get(_kind(back), "不改了")


def _all_of_it(rows, found):
    """Whether what the last turn changed is what the words name, and nothing else: "声音改回去" after levels only."""
    kind, sound = _kind(found), found.groupdict().get("sound")
    if rows is None or not kind:
        return rows is not None
    return bool(rows and kind != _UNCLEAR) and all(
        _is_of(op, kind) and take_back.of_that_sound(op, sound) for op in rows
    )


def _some_of_it(rows, found):
    """Whether an earlier turn changed some of what the words name, or may have where only the work tells."""
    kind, sound = _kind(found), found.groupdict().get("sound")
    if not rows or not kind:
        return True
    return kind != _UNCLEAR and any(_is_of(op, kind) and take_back.of_that_sound(op, sound) is not False for op in rows)


def tracks_left(words, spec, turns):
    """The note that only the clips' own sound goes back by "第2段改回去" after "整体降3dB": the music goes on there."""
    rows = [i["params"].get("segment") or {} for i in spec["intents"] if i["target"] == "timeline-patch"]
    own = any(row.get("own") is True and answers.has_a_place(row) for row in rows) and "原声" not in words
    if not own or not any(parts.every_sound(op) or parts.all_but_music(op) for ops in turns for op in ops or ()):
        return []
    why = "撤回的是片段自带的声音；作品里另有音乐或旁白轨的，那些没有跟着改回去，要的话请单独说"
    return [{"field": "audio_tracks", "value": "没有改回去", "why": why}]


def levels_back(words, turns):
    """``_levels_back`` for words of their own: "音量改回去" while a plan for something else waits."""
    found = _of_no_clip(alone(words))
    return _levels_back(turns, found) if found else None


def _levels_back(turns, found):
    """The words that take back all levels of a sound where one turn alone changed it, or ``None``: "整条音乐升3dB" for
    "音乐改回去" after "整体降3dB"."""
    kind, sound = _kind(found), found.groupdict().get("sound")
    if kind != "level" or None in turns:
        return None
    one, touched = parts.called(answers.sound_named(sound)), []
    for rows in turns:
        rows = parts.apart(rows, one) if one else rows
        alike = [(op, _is_of(op, kind) and take_back.of_that_sound(op, sound)) for op in rows]
        if any(same is None or (same and "over" in (op["params"].get("segment") or {})) for op, same in alike):
            return None
        touched += [ops] if (ops := [op for op, same in alike if same]) else []
    if len(touched) != 1 or not all(op["params"].get("gain_db") for op in touched[0]):
        return None
    words = [answers.request(_opposite(op)["params"]) for op in touched[0]]
    return ",".join(words) if None not in words and take_back.read_alike(words) else None


def _beside_others(told, back):
    """All the wishes in one request, or ``None`` when one of them is no plain change of another place."""
    requests = [back.get(clause, clause) for clause in told]
    found = rules.apply(",".join(requests), work_exists=True)
    aims = [op["params"].get("segment") or {} for op in found["explicit_ops"]]
    aims = [aim for aim in aims if not aim.get("whole") or parts.may_be_own(aim)]  # the music is no sound of a clip
    clips = [take_back.numbers(aim) for aim in aims]
    apart = None not in clips and LAST_VERSION not in requests and sum(map(len, clips)) == len(set().union(*clips))
    if not answers.plain_changes(found) or not apart:
        return None
    return ",".join(requests), None, len(back) == len(told) or ",".join(back.values())


def _around(clause, span):
    return clause[: span[0]] + "@" + clause[span[1] :]


def _parted(clause, others=()):
    """``(place, its words, sound, match of _BACK, clause with "@" for the place)``, ``None`` without one place."""
    named = [dict(place, but=False) for place in places.groups(clause) or places._counted(clause)]
    if len(named) == 1 and (rest := _ALL_BUT.search(_around(clause, named[0]["span"]))):  # "除了第3段都改回去"
        first, last = named[0]["span"]
        named[0] |= {"but": True, "span": (rest.start(), last + rest.end() - first - 1)}
    if not named and others and (rest := _OTHERS.search(clause)):
        named = [{"places": [[n, n] for n in sorted(others)], "but": True, "noun": "段", "span": rest.span()}]
    if len(named) != 1:
        return None
    place = named[0]
    (first, last), this = place["span"], places.words(place)
    sound = _SOUND.match(clause, last)
    core = _around(clause, (first, sound.end() if sound else last))
    whose = sound.group("sound") if sound else None
    found = next(filter(None, (pattern.fullmatch(core) for pattern in _BACK)), None)
    found = found if found and _kind(found, whose) != _UNCLEAR else None
    return place, this + (whose or ""), whose, found, core


def _of_a_clip(clause, turns, others, sure):
    """``(request, question)`` for a clause that takes back what was done to clips, or ``None`` when it does not.

    ``others``: the clips that "其他段" are the others than. ``sure``: the words began with "不对".
    """
    if not (parted := _parted(clause, others)):
        return None
    place, this, whose, found, core = parted
    more = _NO_MORE.fullmatch(core)
    found = found or (more if sure else None)
    if not found:
        kind, changed = _kind(more, whose) if more else None, any(_touched(rows, place, whose, None) for rows in turns)
        if more and any(_touched(rows, place, whose, kind) != [] for rows in turns):
            return None, END_OR_BACK.format(clause, f"{this}{'' if whose else _KIND_CALLED.get(kind, '')}改回去")
        if kind == "speed" and changed:
            return None, _not_changed(this, kind)  # "第2段不加速了" after "第2段降3dB"
        if kind and not whose and changed:
            return None, agreement.KEPT_QUESTION  # "第2段音量不改了" where only its speed was changed
        return (f"{this}别动", None) if more or _ENOUGH.fullmatch(core) else None
    return _back(turns, place, whose, _kind(found, whose), this)


_OTHERS = re.compile(r"(?:其[他它余]|剩[下余]|别的|另外)(?:的?[几各两]?(?:个?片)?段|的)")
_ALL_BUT = re.compile(
    r"(?:除[了开去]?@(?:以外|之外|外)?的?(?:(?:其[他它余]|别的|剩[下余])(?:的?[几各]?(?:个?片)?段|的)?|(?=都|全))|除[了开去]?@(?:以外|之外|外)(?:的?各段)?)"
)
_SOUND = re.compile(r"的?(?P<sound>背景音乐|音乐|配乐|(?i:bgm)|旁白|配音|解说|原声|人声)")


def _touched(rows, place, sound, kind):
    """The changes of one turn that are of the clips of ``place``, or ``None`` when only the work tells."""
    out = []
    if rows and answers.sound_named(sound) in (None, "声音", "音量", "原声"):
        rows = parts.apart(rows, parts.OWN, clip_by_clip=True)  # "第2段改回去" after "整体降3dB"
    for op in rows or [None]:
        segment = (op and op["params"].get("segment")) or {}
        others = not parts.may_be_own(segment) if not sound else op and take_back.of_that_sound(op, sound) is False
        if segment.get("whole") and others:
            continue  # all of the music is no sound of the clip
        if (here := _shared(op, segment, place)) is None:
            return None
        alike = here and (kind is None or _is_of(op, kind)) and take_back.of_that_sound(op, sound)
        if alike is None:
            return None
        if alike:
            if here["params"]["segment"].get("had"):  # "第3段" where the last one had it before: is it the 3rd?
                return None
            out.append(here)
    return out


def steps_of(op, held=0):
    """A change as what each clip got of it: those that had it before got less or nothing (``same_again.with_value``).

    One that only the work tells ("最后一段") stays in the segment as ``had``. ``held`` is what the turns before made
    of the change: what comes on top of that is the same for all that got some of it.
    """
    segment = op["params"].get("segment") or {}
    if held and "had_db" in segment:
        return [dict(op, params=same_again.in_words(op["params"]))]
    had = [_all_named(row) for row in segment.get("had", ())]
    mine, every = take_back.numbers(dict(segment, but=False)), segment.get("places") == [[1, -1]]
    if not had or None in had or not (mine or every):
        return [op]
    had, plain = set().union(*had), dict(op, params=same_again.in_words(op["params"]))
    if segment.get("but"):  # "每段都这样" after a change of the 2nd: all but that one
        return [plain if had <= mine else op]
    got = op["params"].get("gain_db", 0) - segment.get("had_db", op["params"].get("gain_db", 0))
    rest = [take_back.narrowed(plain, had, but=True)] if every else []
    rest = rest or ([take_back.narrowed(plain, mine - had)] if mine - had else [])
    here = had if every else mine & had
    if not got or not here:
        return rest
    less = take_back.narrowed(plain, here)
    return [*rest, dict(less, params=dict(less["params"], gain_db=round(got, 3)))]


def _all_named(row):
    """The clips of one row of ``had`` by their numbers, ``None`` when it takes the work to tell them."""
    each = [take_back.numbers(place) for place in (row, *row.get("among", ()))]
    return None if None in each else set.intersection(*each)


def _shared(op, segment, place):
    """A change for just the clips of ``place``; ``False`` when it is of other clips, ``None`` when the work tells."""
    if op and places.where(segment) == places.where(places.segment(place, None)):
        return op
    if place["places"] == [[1, -1]] and not place["but"] and answers.has_a_place(segment):
        return op  # "每段都改回去"
    every = segment.get("places") == [[1, -1]] and not segment.get("but")
    every = every or (segment.get("whole") and segment.get("own"))
    if every and (place["but"] or not take_back.numbers(place)):  # each of them had it: "后两段", "除了第2段"
        return take_back.narrowed_to(op, place)
    if place["but"]:
        mine = take_back.numbers(segment)
        out = take_back.numbers(dict(place, but=False))
        if mine is None or out is None:  # "除了最后1段": which one that is, the work tells
            return None
        return take_back.narrowed(op, mine - out) if mine - out else False
    clips, mine = take_back.numbers(place), take_back.numbers(dict(segment, but=False))
    if not clips or not (mine or every):
        return None
    both = clips if every else clips - mine if segment.get("but") else mine & clips
    return take_back.narrowed(op, both) if both else False


def _back(turns, place, sound, kind, this):
    """``(request, question)`` to take back what was done to the clips of ``place``."""
    as_before = AS_BEFORE.format(this + _KIND_CALLED[kind])  # "第2段的速度恢复原样" leaves its level alone
    each = [_touched(rows, place, sound, kind) for rows in turns]
    known = each[: each.index(None)] if None in each else each
    touched = [ops for ops in known if ops]
    if not touched:
        return (as_before, None) if known != each else (None, _not_changed(this, kind))
    if (len(touched) > 1 or known != each) and not (known == each and _nets_out(touched[1:])):
        return None, _how_far(touched, this, known == each)
    if all(op["params"].get("gain_db") for op in touched[0]):
        return ",".join(answers.request(_opposite(op)["params"]) for op in touched[0]), None
    alone = known[0] and [_key(op) for op in known[0]] == [_key(op) for op in turns[0]]
    return LAST_VERSION if alone else as_before, None


def _not_changed(this, kind):
    return NOT_CHANGED.format(this, _KIND_CALLED[kind], this, "1.5倍速" if kind == "speed" else "升3dB")


def _key(op):
    segment = op["params"]["segment"]
    clips = take_back.numbers(segment) or places.where(segment)
    return clips, sorted(op["params"]), answers.whose(segment)


def _opposite(op):
    return dict(op, params=dict(op["params"], gain_db=-op["params"]["gain_db"]))


def _nets_out(before):
    """Whether the changes before the last one cancel out: what was before the last is what was there at first."""
    steps = [ops[0]["params"].get("gain_db") if len(ops) == 1 else None for ops in before]
    return None not in steps and len({str(_key(ops[0])) for ops in before}) == 1 and not round(sum(steps), 3)


def _how_far(touched, this, all_known):
    """The question whether only the last change is meant or the ones before it as well."""
    if "以外" in this:
        return WHICH_VERSION
    steps = [ops[0]["params"].get("gain_db") if len(ops) == 1 else None for ops in touched]
    if None in steps or len({str(_key(ops[0])) for ops in touched}) > 1:
        return WHICH_VERSION
    last, total = ({"gain_db": round(value, 3)} for value in (steps[0], sum(steps)))
    back = this + answers.amount({"gain_db": -last["gain_db"]})
    if not all_known or not total["gain_db"]:
        return THIS_ONE.format(this, answers.amount(last), back)
    every = this + answers.amount({"gain_db": -total["gain_db"]})
    return HOW_FAR.format(this, answers.amount(total), answers.amount(last), back, every)
