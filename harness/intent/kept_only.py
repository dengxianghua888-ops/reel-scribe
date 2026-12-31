"""Words that name all that is to stay changed, so that the rest is let go of: "除了音乐都改回去" after a change that was
carried out, "除了音乐和第2段都不改了" and "只改音乐" of a plan. ``undone`` and ``take_back`` read those that name clips
alone; here a sound may stand among them, or a change of all the music among those that go.
"""

import re

from harness.intent import agreement, answers, further, parts, places, rules, take_back
from harness.intent import normalize as nz
from harness.plan import candidates

_SOUND = r"(?:背景音乐|音乐|配乐|(?i:bgm)|旁白|配音|解说|原声|人声)"
_ONE = rf"(?:@|{_SOUND})(?:的(?:改动|修改|调整|变化))?"
_AND = r"(?:和|与|跟|、|以及)"
_THESE = rf"(?P<these>{_ONE}(?:{_AND}{_ONE})*)"
_LEAD = r"(?:[那就请先还是把给我,\s]|帮我|麻烦)*"
_REST = r"(?:的?,?(?:其[他它余]|别的|剩[下余]|另外)?的?(?:改动|修改|调整|变化|地方|部分)?,?)(?:全部|全|都|统统|通通|一律)+(?:给我|帮我|再|先|就)*"
_END = r"(?:吧|了|啦|就好|就行|好|[!\s])*"
_BUT = rf"{_LEAD}(?:除[了开去]?{_THESE}(?:以外|之外|外)?|{_THESE.replace('these', 'those')}(?:以外|之外)){_REST}"
_GOES_BACK = re.compile(
    rf"{_BUT}(?:(?:改|变|调|换|退|弄|恢复|还原)(?:回去|回来)|恢复|还原|(?:恢复|还原|回)(?:到|成)?(?:原样|原状|原来的?样子?)|撤销掉?|撤回|撤掉|取消掉?){_END}"
)
_NO_MORE = re.compile(rf"{_BUT}(?:(?:不要?|不用|别)再?(?:改|动|调|处理)|不要){_END}")
_ONLY = re.compile(rf"{_LEAD}(?:只|仅|就)(?:需要?|用|想)?(?:改|动|调|保留|留){_THESE}{_END}")
_OTHERS = r"(?:其[他它余]|别的|剩[下余])"
_FINE = (
    r"的?(?:声音|音量|速度)?(?:都|就|这样|现在|已经|很|挺|还|我?觉得|改得)*"
    rf"(?:{agreement._FINE}|OK|ok|就这样)(?:了|的|啦|吧|呀)*"
)
_IS_FINE = re.compile(rf"{_LEAD}(?:{_ONE}(?:{_AND}{_ONE})*|{_OTHERS}(?:的|几?段|地方|部分)*){_FINE}")
_EVERY = r"(?:每[一1]?个?段|各个?段|所有的?(?:片段|段落?|地方)|[\d两几]个?段|整体|全部|声音|音量)"
_EVERY_IS_FINE = re.compile(
    rf"{_LEAD}{_EVERY}(?:都|就|现在|已经|很|挺|还)*(?:{agreement._FINE}|好多)(?:了|的|啦|吧|呀)*"
)
# "好多了", "这样清楚多了", "音乐和旁白好多了"
_IS_BETTER = re.compile(
    rf"{_LEAD}(?:{_ONE}(?:{_AND}{_ONE})*|这[样么下]|现在|整体|听起来|听着|感觉|声音|音量|效果|已经|[就都是的])*"
    r"(?:(?:好听?|舒服|清楚|清晰|自然|合适|顺)(?:多|很多|[1一]?[点些])了|差不多了?|刚刚?好|够(?:大声?|小声?|响|快|慢)?了)(?:的|呢|啦|呀|啊)*"
)
_BUT_THEN = re.compile(r"^\s*(?:只?不过|但是?|可是|然而)")

IN_PARTS = "“{}”里有几处我分不清该不该退。请直接说哪几处改回去，比如“第3段改回去”或“音乐改回去”。"
PRAISED_TOO = "“{}”会连{}一起改，可你刚说了“{}”。那里不动的话，请说“{}别动，{}”；要一起改，请只说“{}”。"
WHICH_THEN = "“{}”以后，“{}”要改的是哪几段？请连段号或声音一起说，比如“第3段{}”。"
_THE_REST = re.compile(r"其[他它余]|别的|剩[下余]")
END_OR_BACK = "“{}”是说就到这里，还是把别的改动撤回来？要撤回的话，请说“{}”。"
NOTHING_ELSE = "“{}”以外，这次对话里没有改过别的。要改什么，请直接说。"


def _around_places(words, found=places.groups):
    for place in reversed(found(words)):
        words = words[: place["span"][0]] + "@" + words[place["span"][1] :]
    return words


def _named(words, *patterns):
    """``(sounds, clips)`` the words keep: ``clips`` is ``None`` where only the work tells them; ``None`` for others."""
    here, core = places.groups(words), _around_places(words)
    found = next(filter(None, (pattern.fullmatch(core) for pattern in patterns)), None)
    if "@" in words or not found:
        return None
    each = next(filter(None, found.groupdict().values()))
    if each.count("@") != len(here):
        return None
    clips = [take_back.numbers(dict(place, but=False)) for place in here]
    return re.findall(_SOUND, each), None if None in clips else set().union(*clips)


def _in_two(ops, sounds, clips):
    """``(those that stay, those that go)``, or ``None`` where a change is of both in a way that no words tell apart."""
    for sound in sounds:
        ops = parts.apart(ops, parts.called(answers.sound_named(sound)))
    stay, go = [], []
    for op in ops:
        segment = op["params"].get("segment") or {}
        seen = "speed" in op["params"] and not segment.get("track")  # the picture goes faster too: more than its sound
        alike = [] if seen else [take_back.of_that_sound(op, sound) for sound in sounds]
        mine = None if segment.get("whole") or segment.get("but") else take_back.numbers(segment)
        if True in alike:
            stay.append(op)
        elif None in alike or not segment:
            return None
        elif not clips or mine == set():
            go.append(op)
        elif mine is None:  # all of the music is no sound of a clip; "整体降3dB" and a narration may be
            if segment.get("track") != "music" and "audio_id" not in segment:
                return None
            go.append(op)
        else:
            stay += [take_back.narrowed(op, mine & clips)] if mine & clips else []
            go += [take_back.narrowed(op, mine - clips)] if mine - clips else []
    return stay, go


def goes_back(words, turns):
    """``(request, question)`` for "除了音乐都改回去" after changes that were carried out, ``None`` for other words.

    ``turns`` as ``undone.asked`` takes them. Clips alone are for ``undone``, unless a whole sound was changed too.
    """
    if (over := _named(words, _NO_MORE)) and over[0]:  # said of what is done: is that all, or is it to go back?
        return None, END_OR_BACK.format(words, f"除了{_kept(words)}都改回去")
    named = _named(words, _GOES_BACK)
    whole = any((op["params"].get("segment") or {}).get("whole") for rows in turns for op in rows or ())
    if not named or not (named[0] or whole):
        return None
    if named[1] is None and not named[0]:  # "除了最后1段都改回去"
        return None
    if None in turns or named[1] is None:
        return None, IN_PARTS.format(words)
    split = [_in_two(rows, *named) for rows in turns]
    if None in split:
        return (None, IN_PARTS.format(words)) if named[0] else None
    gone = [go for _, go in split if go]
    if not gone:
        return None, NOTHING_ELSE.format(_kept(words))
    levels = [op["params"].get("gain_db") for go in gone for op in go]
    if len(gone) > 1 or not all(levels):
        return None, IN_PARTS.format(words)
    back = [dict(op, params=dict(op["params"], gain_db=-op["params"]["gain_db"])) for op in gone[0]]
    told = [answers.request(op["params"]) for op in back]
    if None in told or not take_back.read_alike(told):
        return None, IN_PARTS.format(words)
    return ",".join(told), None


def _kept(words):
    return re.sub(r"^.*?除[了开去]?|(?:以外|之外).*$|(?:,|的?其[他它余]|全|都|统统|通通|一律).*$", "", words)


def of_a_plan(words, query):
    """What is left of a plan by "除了音乐都不改了" or "只改音乐", ``None`` where the words or the plan do not tell.

    "除了音乐都别动" holds from now on as well. "只改第2段" is for ``take_back``.
    """
    clauses = take_back.clauses(words)
    fixes = [clause for clause in clauses if candidates.only_fixes(clause)]
    how = [clause for clause in clauses if agreement.agrees(clause) or rules.only_delivery(clause)]
    said = ",".join(clause for clause in clauses if clause not in (*fixes, *how) or _named(clause, _NO_MORE))
    only = _named(said, _ONLY)
    named = _named(said, _GOES_BACK, _NO_MORE) or (only if only and only[0] else None)
    request, delivery = agreement.apart(query)
    plan = rules.apply(request or query, work_exists=True)
    if not named or named[1] is None or not answers.plain_changes(plan):
        return None
    split = _in_two(plan["explicit_ops"], *named)
    if not split and not named[0] and only is None:  # "除了第2段都不改了" of "每段降3dB"
        clips = places.words({"places": [[n, n] for n in sorted(named[1])], "but": False})
        return take_back.without(query, ",".join([f"只改{clips}", *fixes, *how]))
    told = answers.said_again(split[0]) if split else [None]
    if not told or None in told or not take_back.read_alike(told):
        return None
    now = agreement.apart(agreement.told_to_go(words))[1]
    return ",".join([*told, *fixes, *filter(None, [now or delivery])])


def praises(clause):
    around = _BUT_THEN.sub("", _around_places(clause, places.all_groups), count=1)  # "再降一点,不过第3段可以"
    return bool(_IS_FINE.fullmatch(around) or _IS_BETTER.fullmatch(around))


# "说话的那段" of "说话的那段可以"; with a word for a deed it may be a request: "删掉说话的那段可以", "只保留说话的那段可以"
_DESCRIBED = re.compile(r"\s*[^,]{1,12}?的(?:那[1一]?[段条处个](?:片段|视频|镜头)?|地方|部分)")
_A_DEED = re.compile(
    r"[把将给要请帮删去剪裁切换加减调改降升提压放缩拉移撤关静只仅拷贴拼叠替插补转遮挡码抽选挑用找试存标套盖截]"
    r"|保留|留下|单独|复制|导出|输出|渲染|生成|合[成并]|重[做录复]|循环|定格|突出|强调|模糊|滤镜|美颜|翻译|识别|分离|播放|发布|配[上个]|旋转"
)


def _is_fine_there(clause):
    """Whether a clause praises a clip that it calls by what is in it: "说话的那段可以"."""
    told = _DESCRIBED.match(clause)
    if not told or _A_DEED.search(told.group()) or re.search(r"\d", clause):
        return False
    return praises("第1段" + clause[told.end() :])


def only_praise(words, every=False):
    """Whether words praise what was done and ask for nothing: "好多了,谢谢", "第2段好了", "说话的那段可以", and with
    ``every`` "整体可以"."""
    clauses = [clause for clause, _ in rules.clauses(nz.spoken(words))]
    said = [clause for clause in clauses if not rules.COURTESY.fullmatch(clause) and not agreement.thanks(clause)]
    # "第2段不用改了" also keeps it from any other change
    fine = (
        praises(clause) or _is_fine_there(clause) or (every and _EVERY_IS_FINE.fullmatch(clause)) for clause in said
    )
    return bool(said) and all(fine) and not any("不用" in clause for clause in said)


def yes_beside_praise(words):
    """The words without "第2段可以" beside a yes to a plan, "按方案做" or "直接出片"; as they are for any other."""
    said = [clause for clause, _ in rules.clauses(nz.spoken(words)) if clause.strip()]
    left = [clause for clause in said if not praises(clause) and not _EVERY_IS_FINE.fullmatch(clause)]
    yes = left and all(agreement.agrees(clause) or agreement.wants_it_out(clause) for clause in left)
    asks_nothing = not all(rules.COURTESY.fullmatch(clause) or agreement.thanks(clause) for clause in left)
    return ",".join(left) if yes and asks_nothing and left != said else words


def without_praise(words, done=False):
    """The words without "第2段可以" or "好多了" beside a wish that names a place or a sound of its own: "第2段可以,第3段再降
    1dB"; ``None`` for any other. ``done``: nothing waits for a yes, so that "好" before a wish is praise as well."""
    rest, fine, wishes = _praise_apart(words, done)
    names = rf"每[一1]?段|{_SOUND}|整[体个片]|全[部片]|所有|(?:^|[就也还])都再?(?=[降升减加调小大])" if done else _SOUND
    named = bool(wishes) and all(places.groups(clause) or re.search(names, clause) for clause in wishes)
    return ",".join(rest) if named and fine else None


def without_every(words):
    """The words without "每段可以" or "整体可以" beside a wish that names nothing: they are no place for it."""
    if not _beside_an_open_wish(words, every=True):
        return words
    rest = [clause for clause, _ in rules.clauses(nz.spoken(words)) if not _EVERY_IS_FINE.fullmatch(clause)]
    return ",".join(rest)


def praised_too(words, changes=(), whole=False, is_open=further.is_one):
    """The question whether a clip that is fine is to change with the others: "第2段可以,原声降1dB" is of that clip as
    well, "第2段可以,第3段再降1dB" is not. ``None`` where nothing of the kind is said, or for the music. After ``changes``
    of more than what is fine, "第2段可以,再降1dB" names no place for the rest; with ``whole`` that is not asked about.
    ``is_open``: whether a clause wishes for more or less and names no place."""
    _, fine, wishes = _praise_apart(words, done=True)
    if whole and (not wishes or not without_praise(words, done=True)):
        return None
    if not without_praise(words, done=True):
        if _goes_on_before(words, fine, wishes, changes):
            return None
        if is_fine_of_more(words, changes, is_open):
            wish = "，".join(further.without_but(clause) for clause in wishes if not further.stays(clause))
            return WHICH_THEN.format("，".join(fine), wish, wish)
        return _of_the_rest(fine, wishes, changes, is_open)
    rows = [row for clause in fine for group in places.all_groups(clause) for row in group["places"]]
    others = _THE_REST.search(",".join(fine))
    wide = [c for c in wishes if not places.groups(c) and rules.named_sound(c)["track"] != "music"]
    if not wide or not (rows or others):
        return None
    said, wish = "，".join(fine), "，".join(wide)
    if others:
        return WHICH_THEN.format(said, wish, wish)
    kept = places.words({"places": rows, "but": False})
    return PRAISED_TOO.format(wish, kept, said, kept, wish, wish)


def is_fine_of_more(words, changes, is_open=further.is_one):
    """Whether a wish that names nothing stands beside praise of clips or sounds that ``changes`` reached in part: "第2段和
    第3段可以,不过再降2dB" after a change of the 2nd alone, "音乐和旁白可以,再升1dB" after one of the music."""
    fine = _beside_an_open_wish(words, is_open=is_open)
    rows = [row for clause in fine for group in places.all_groups(clause) for row in group["places"]]
    ops = [{"params": params} for params in changes]
    clips = [op["params"].get("segment") or {} for op in ops]
    clips = [take_back.numbers(segment) for segment in clips if segment.get("track") in (None, "audio")]
    reached = [not all(clips) or clip in set().union(*clips) for clip in take_back.numbers({"places": rows}) or ()]
    for clause in fine:
        for sound in re.findall(_SOUND, _around_places(clause, places.all_groups)):
            reached.append(any(take_back.of_that_sound(op, sound) is not False for op in ops))
    return any(reached) and not all(reached)  # "第3段可以,再小一点" of a plan for the 2nd is of what is left


def _beside_an_open_wish(words, every=False, is_open=further.is_one):
    """The clauses that say of a clip or sound that it is fine, when what else is said only wishes for more or less and
    names nothing: "第2段可以" of "第2段可以,再降1dB". ``every``: "每段可以" as well."""
    rest, fine, wishes = _praise_apart(words, done=True)
    wishes = [clause for clause in wishes if not further.stays(clause)]  # "旁白别动" beside them wishes for nothing
    if every:
        fine = [*fine, *filter(_EVERY_IS_FINE.fullmatch, rest)]
        wishes = [clause for clause in wishes if clause not in fine]
    named = rf"{_SOUND}|{_EVERY}|{_OTHERS}" if every else _SOUND
    fine = [clause for clause in fine if places.all_groups(clause) or re.search(named, clause)]
    open_ = all(is_open(one) and not places.groups(one) and not re.search(_SOUND, one) for one in wishes)
    return fine if wishes and open_ else []


def leaves_open(words, changes, told):
    """Whether a wish beside praise does not say what of a plan it is for: "第2段可以,再降1dB". What is ``told`` goes on
    from ``changes``, all of them: not when "原声可以" is of one, that of a clip, and not of the music beside it."""
    fine = _beside_an_open_wish(words, every=True)
    if not fine or not told:
        return bool(fine)
    sounds = [sound for clause in fine for sound in re.findall(_SOUND, _around_places(clause, places.all_groups))]
    rows = [row for clause in fine for group in places.all_groups(clause) for row in group["places"]]
    clips = take_back.numbers({"places": rows}) or set()

    def is_fine(params):
        of_these = bool(clips & (take_back.numbers(params.get("segment") or {}) or set()))
        return of_these or any(take_back.of_that_sound({"params": params}, sound) for sound in sounds)

    def is_in_part(params):
        """Whether what is fine is some of a change and not all of it: "第2段挺好" after "整体降3dB"."""
        segment = params.get("segment") or {}
        reached = take_back.numbers(segment)
        if not clips or segment.get("track") not in (None, "audio") or segment.get("audio_id"):
            return False
        every = segment.get("whole") or segment.get("places") == [[1, -1]]
        return bool(clips & reached and reached - clips) if reached else bool(every)

    mine = [*map(is_fine, changes)]
    open_ = (any(mine) and not all(mine)) or any(map(is_in_part, changes))
    return open_ and not further.BUT_THEN.search(words)


def _goes_on_before(words, fine, wishes, changes):
    """Whether "再小声一点,音乐挺好" goes on from ``changes`` that have nothing to do with what is fine. Behind it "再小声一点"
    may be of the music."""
    said = [clause for clause, _ in rules.clauses(nz.spoken(words))]
    more = [clause for clause in wishes if not further.stays(clause)]
    if not (fine and more and changes) or max(map(said.index, more)) > min(map(said.index, fine)):
        return False
    if not all("再" in clause and not further.names_a_place(clause) for clause in more):
        return False

    def is_apart(params, clause):
        rows = [row for group in places.all_groups(clause) for row in group["places"]]
        if sound := re.search(_SOUND, clause):
            return not rows and take_back.of_that_sound({"params": params}, sound.group()) is False
        mine, clips = take_back.numbers(params.get("segment") or {}), take_back.numbers({"places": rows})
        return bool(mine and clips) and not mine & clips

    return all(is_apart(params, clause) for params in changes for clause in fine)


def _of_the_rest(fine, wishes, changes, is_open):
    """``praised_too`` for a wish that names nothing. "第2段可以,不过有点小" is of that clip, but after two that are fine
    it may be of either."""
    praised = [
        ([row for g in places.all_groups(clause) for row in g["places"]], re.search(_SOUND, clause)) for clause in fine
    ]
    praised = [(rows if rows != [[1, -1]] else [], sound) for rows, sound in praised]
    praised = [(rows, sound) for rows, sound in praised if rows or sound]
    others = _THE_REST.search(",".join(fine))
    if not others and not praised:
        return None
    several = len(praised) > 1
    open_ = [clause for clause in wishes if not places.groups(clause) and not re.search(_SOUND, clause)]
    open_ = [clause for clause in open_ if several or not further.BUT_THEN.match(clause)]
    open_ = [clause for clause in open_ if not _THE_REST.search(clause) and is_open(clause)]
    if not open_:
        return None

    def within(params, rows):
        segment = params.get("segment") or {}
        mine, clips = take_back.numbers(segment), take_back.numbers({"places": rows})
        return segment.get("places") == rows or bool(mine and clips and mine <= clips)  # "后2段" is not counted here

    def of_it(params):
        if others:
            return bool(take_back.numbers(params.get("segment") or {}))
        return any(
            (not rows or within(params, rows))
            and (not sound or take_back.of_that_sound({"params": params}, sound.group()))
            for rows, sound in praised
        )

    if all(map(of_it, changes)) and not (several and any(map(further.BUT_THEN.match, open_))):
        return None
    wish = "，".join(open_)
    return WHICH_THEN.format("，".join(fine), wish, wish)


def _praise_apart(words, done):
    """``(the words but the praise, the praise, those of the words that ask for something)`` as clauses."""

    def praise(clause, first):
        yes = agreement.agrees(clause) and not agreement.goes_ahead(clause)
        return praises(clause) or (done and first and yes)

    clauses = [clause for clause, _ in rules.clauses(nz.spoken(words))]
    fine = [clause for i, clause in enumerate(clauses) if praise(clause, i == 0)]
    rest = [clause for i, clause in enumerate(clauses) if not praise(clause, i == 0)]
    wishes = [c for c in rest if not (agreement.agrees(c) or rules.only_delivery(c) or rules.COURTESY.fullmatch(c))]
    return rest, fine, wishes
