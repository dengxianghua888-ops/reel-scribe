"""Wishes that only the change before them makes plain: "再降一点", "降太多了", "不够" after "第3段降3dB".

They say which way to go, and what is to go there was said a turn earlier. They are put in the words the rules know,
"再小声一点" or "再快一点", and are then read like these: a step on top of what there is. "少降一点" is no wish to have
all of it back: a change of less than two steps goes back by half.
"""

import copy
import functools
import re

from harness.intent import agreement, answers, places, rules, take_back
from harness.intent import normalize as nz
from harness.plan import candidates

_BIT = r"(?:[一1]?(?:点|些)|[一1]下)"
_ON = r"(?:再|还要?|继续|稍微|稍|多|往[下上])"
_DOWN = r"(?:降[低小]?|压[低小]?|减[小低弱慢]?|调[低小慢]|低)"
_UP = r"(?:升高?|提[高升]?|加[大高快]?|抬高?|调[高大快]|高)"
_SAYS = rf"(?:(?P<down>{_DOWN})|(?P<up>{_UP}))"
_SAYS_TOO = _SAYS.replace("down>", "down_>").replace("up>", "up_>")
_FURTHER = re.compile(rf"{_ON}+(?:{_SAYS}|(?P<down__>[小轻弱])|(?P<up__>[大响])){_BIT}|{_SAYS_TOO}多{_BIT}")
_LESS = re.compile(rf"再?少{_SAYS}{_BIT}|{_SAYS_TOO}少{_BIT}")
_HOW = r"(?:得)?(?:还是|太|有点|有些|稍微)"
_TOO_MUCH = re.compile(rf"{_SAYS}(?:{_HOW}+[多过狠猛]了?|得?[多过狠猛]了){_BIT}?")
_TOO_LITTLE = re.compile(rf"{_SAYS}(?:{_HOW}+少了?|得?少了|得?(?:还是?)?(?:不太|不)够多?){_BIT}?")
_STILL = re.compile(
    r"(?:还是|还|依然|仍然?)(?:太|有点|有些|偏|挺|很)?"
    rf"(?:(?P<down>大声|[大吵响高]|快)|(?P<up>小声|[小轻弱低]|慢))了?{_BIT}?"
)
_NOT_ENOUGH = re.compile(
    r"还?是?(?:不太|不)够(?:(?P<up>大声|响|快)|(?P<down>小声|轻|慢))?"
    rf"|再(?:来|多){_BIT}"
)
_HARDLY = re.compile(  # of what was heard, and not of a plan
    r"(?:还是?|好像|效果|感觉|都|也|根本)*(?:(?:不太|不)明显|没(?:什么|啥|多大|太大)(?:变化|区别|差别|效果)"
    r"|(?:变化|区别|差别|效果)(?:不大|很小|太小)|(?:听|看)不(?:太)?出(?:来)?(?:有)?(?:什么|啥)?(?:变化|区别|差别))"
)
# no word of how much: the change may be missing from what was heard
_NOT_THERE = re.compile(
    r"(?:还是?|好像|感觉|怎么|完全|根本|[1一]点儿?|都|也|声音|音量|速度)*没(?:有)?(?:任何)?(?:变化?|区别|差别|效果|反应|生效)"
)
_OVER = re.compile(r"(?:有点|有些|太|又|好像|感觉)*(?:过头?|过火)了")
# "现在太小了" after a lower level is too much of it, "现在太大了" is too little
_NOW = re.compile(
    r"(?:(?:现在|又|变得?|这下)+(?:太|有点|有些|偏|过于)?|太|有点|有些|偏)"
    rf"(?:(?P<down>大声|[大吵响]|快)|(?P<up>小声|[小轻弱]|慢))(?:过头)?了{_BIT}?"
    r"|(?:现在|又|变得?|这下)*(?:太|有点|有些|偏|过于)"  # "不过有点小"; "现在小一点" is what is wanted
    r"(?:(?P<down_>大声|[大吵响]|快)|(?P<up_>小声|[小轻弱]|慢))(?=[\s,.!~吧啊呀呢]*$)"
)
_SO_MUCH = r"(?P<much>\d+(?:\.\d+)?\s*(?i:db))"
_BY = (  # how much too much or too little it was: "降多了2dB", "少升了1dB"
    (re.compile(rf"{_SAYS}得?多了{_SO_MUCH}|多{_SAYS_TOO}了{_SO_MUCH.replace('much', 'much_')}"), -1),
    (re.compile(rf"{_SAYS}得?少了{_SO_MUCH}|少{_SAYS_TOO}了{_SO_MUCH.replace('much', 'much_')}"), 1),
)
_BY_MORE = re.compile(rf"(?:再|还要?|继续)+(?:往[下上])?{_SAYS}{_SO_MUCH}")
# what each says of the change before: 1 for more of it, -1 for less, 0 for nothing
_WISHES = (
    (_LESS, -1),
    (_TOO_MUCH, -1),
    (_TOO_LITTLE, 1),
    (_FURTHER, 0),
    (_STILL, 0),
    (_NOT_ENOUGH, 1),
    (_HARDLY, 1),
    (_OVER, -1),
    (_NOW, 0),
)
_COMPLAINTS = (_TOO_MUCH, _TOO_LITTLE, _STILL, _HARDLY, _OVER, _NOW, rules.DROWNED)
_FEELS = (_HARDLY, _NOW)  # how it is, with no word of what to do
_DIRECT = (_FURTHER, _STILL, _NOT_ENOUGH)  # may say which way to go, whatever was changed
_SAYS_WHICH = re.compile(r"[大小吵响高低轻弱快慢升降加减提]|听不清")
_TURNED = (_LESS, _TOO_MUCH)  # "少降" is up
# with 1 where "升" is up in it: "再升1dB", and -1 where it is down: "升多了"
_TOLD_AT_ONCE = ((_FURTHER, 1), (_BY_MORE, 1), *_BY)
_TOLD = (*_TOLD_AT_ONCE, (_TOO_MUCH, -1), (_TOO_LITTLE, 1), (_STILL, 1))
BUT_THEN = re.compile(r"\s*(?:只?不过|但是?|可是|就是|只是|可惜|然而)")
_YET = re.compile(r"\s*(?:不过|但是?|可是)\s*")  # known wherever a place is read
_FILLER = re.compile(r"[把将让给请帮我的地了吧啊呀呢嘛哦\s,.!~]|稍微|麻烦|只?不过|但是?|可是|就是")
# around a place, all that points at it: "就第3段", "我说的是第3段", "第3段那里"
_BUT = r"(?:只?不过|但是?|可是|那么?|\s)*"
_IT_IS = r"(?:我|你|刚|才|其实|应该|这[次回]|就|只|而|还|想|要|改|说|指|讲|的)*"
_POINTS = re.compile(
    rf"^{_BUT}(?:{_IT_IS}是[说指讲]?|改|只有)(?=\s)|[这那](?:[1一]?[次回处]|里|边|儿)|[轮换改]到|针对|[在对就只仅]"
)
_DENIES = re.compile(rf"{_BUT}{_IT_IS}不是")
# another matter than the change before: "亮度再降一点"
_LOOKS_WRONG = re.compile(
    r"(?:太|有[1一]?点儿?|有些|还是|不够|过于|偏|还)\s*"
    r"(?:[暗亮糊灰淡艳花黄红蓝绿青紫暖冷抖歪斜长短快慢]|模糊|鲜艳|清楚|清晰|拖沓|啰嗦|难看|丑)"
)
_OF_A_LEVEL = re.compile("[声响轻吵静音听]|dB", re.IGNORECASE)
_SOUNDS = re.compile("|".join(words for kind, words in rules.TRACK_WORDS.items() if kind != "captions"))
# "第2遍" and "整体" are places as well, "第2版" is none
_MORE_PLACES = re.compile(r"[整全所每各]|音轨|第\d+(?!\d|\s*版)|最后\d|(?i:track|whole|every|all|each)")
_ANY_SOUND = re.compile(rules.TRACK_WORDS["audio"])
_SPEEDS = re.compile(r"速度|倍速|语速")
_FASTER = re.compile(r"加速|提速|加快|快|(?i:\b(?:faster|speed(?:ed)?[\s-]+(?:\w+\s+)*?up|quicker)\b)")
_SLOWER = re.compile(r"减速|降速|放慢|慢|(?i:\bslow(?:er|ed)?\b)")
NOT_SEEN = "“{}”是说刚才的改动没有生效吗？请说一下打开的是哪个文件、哪一处没有变。"
UNCHANGED = "“{}”是说听不出差别，还是改动没有生效？要改得更多，请直接说{}；没有生效的话，请说一下打开的是哪个文件。"
# letters in a clause: what goes on for longer without a stop is no plain wish, and slow to look through
_TIME = re.compile(r"第?\s*\d+(?:\.\d+)?\s*[秒分帧]")
_ONE_BREATH = 120
_WORDS = {"level": ("再小声一点", "再大声一点"), "speed": ("再慢一点", "再快一点")}
_WHOLE = re.compile("整体上?|整个|整片|全片|全部")
_THE_OTHERS = "其他段"  # which they are is not for the rules to say
_ANY = {"level": "降1dB", "speed": "改成1.5倍速"}  # any change, to see what place the words beside it name
_STEP = {"level": rules.LEVEL_STEP, "speed": 0.25}  # that of "再快一点", see ``session.STEPS``


def in_words(words, changes, speeds=(), heard=True, fine=lambda clause: False):
    """``(the words, [(what was said, the words for it, what is assumed or None)])`` with such a wish in plain words.

    ``changes`` are the ``params`` of the turn before; words stay as they are when these are not of one kind.
    ``speeds`` has for each of them which way a speed went and what it was before, see ``way_of``.
    ``heard``: they were carried out. "太小了" of a plan may be the 3 dB themselves. ``fine`` tells a clause of praise.
    """
    speeds = [*speeds] or [(0, None)] * len(changes)
    if nz.spoken(words) != nz.normalize(words):  # a quoted text may be what a caption says
        return words, []
    text, told = nz.normalize(words), []
    if _went(changes, speeds)[0] == "level" and _is_of_the_picture([clause for clause, _ in rules.clauses(text)]):
        return words, []
    now = in_short(text, heard)
    if now != text:
        words = text = now
    clauses = rules.clauses(text)
    for i, (clause, start) in reversed([*enumerate(clauses)]):
        if not is_one(clause):
            continue
        others = [said for said, _ in clauses[:i]], [said for said, _ in clauses[i + 1 :]]
        there = not _place_of(clause)[1] and _beside(clause, *others, fine)  # "第3段太吵了,再降2dB"
        if there:
            itself = in_words(there, changes, speeds, heard, fine)[1]
            mine, ways, aim = _of_that_place(clause, there, others[0], changes, speeds)
            if itself and _says_the_same(clause, itself[0][1], mine or changes, ways or speeds, heard):
                text = text[:start] + text[start + len(clause) :]  # "第2段还是太大声,太吵了"
                continue
            if itself and _complains(clause) and not re.search(r"\d", clause):
                continue
            alone = bool(aim) and not itself
            if not mine:
                now = _says_which_way(clause, there, changes, speeds, aim if alone else "")
                if now == "":
                    return words, []
                if now:
                    text = text[:start] + now + text[start + len(clause) :]
                    told.insert(0, (clause, now, None))
                continue
        else:
            before, drowned = [said for said in others[0] if not _is_drowned(said)], sum(others, [])
            drowned = [said for said in drowned if _is_drowned(said)]
            mine, ways, alone = _gone_on_from(clause, before, changes, speeds, heard)
            if drowned and not alone and not _place_of(clause)[1]:  # not of the voice that is drowned
                twice = not re.search(r"\d", clause) and any(_drowned(said, mine) for said in drowned)
                alone = not twice and all(answers.aim(params.get("segment")) for params in mine)
        kind, way = _went(mine, ways)
        if not kind:
            continue
        lean = _leans(there, kind) if there else 0
        if kind == "level" and (by := _by_so_much(clause, way, mine, alone or (heard and not there))):
            if lean == (-1 if "升" in by else 1):
                return words, []
            text = text[:start] + by + text[start + len(clause) :]
            told.insert(0, (clause, by, None))
            continue
        if not (
            found := _drowned(clause, mine) if rules.DROWNED.search(clause) else _wish(clause, kind, way, heard)
        ) or not _of_the_change(clause, found, mine, kind, way):
            continue
        (begin, end), sign, less = found
        if lean == -sign:  # "太吵了,第3段有点小" is not to lower the 3rd
            return words, []
        now, note = clause[:begin] + _WORDS[kind][sign > 0] + clause[end:], None
        if alone:
            now = ",".join(answers.aim(params["segment"]) + _WORDS[kind][sign > 0] for params in mine)
        if less:
            back = _back(mine, ways, clause[:begin] + _ANY[kind] + clause[end:])
            if not back:
                return words, []
            if any(size < _STEP[kind] for _, size in back):
                now = ",".join(request for request, _ in back)
                if there and not alone and len(back) == 1:  # the place stands beside it
                    now = now.removeprefix(answers.aim(mine[0]["segment"]))
                note = f"“{clause}”没说少多少，先按“{now.replace(',', '，')}”算；要多少可以直接说数字"
                note = {"field": "speed" if kind == "speed" else "gain_db", "value": back[0][1], "why": note}
        text = text[:start] + now + text[start + len(clause) :]
        told.insert(0, (clause, now, note))
    return (_said_once(text, told), told) if told else (words, [])


def _said_once(text, told):
    """One step for "第3段可以动了,太吵了,再小一点", where why and what to do both are "第3段再小声一点"."""
    why, what = ({now for said, now, _ in told if _complains(said) == is_why} for is_why in (True, False))
    twice, out = {now for now in why & what if names_a_place(now)}, []
    for clause, _ in rules.clauses(text) if twice else []:
        out += [] if clause in twice and clause in out else [clause]
    return ",".join(out) if twice else text


def unchanged(words, changes):
    """The question about "没变化", which says that the change is hard to hear, or that it is not there at all."""
    clauses = [clause for clause, _ in rules.clauses(nz.spoken(words)) if not rules.COURTESY.fullmatch(clause)]
    if len(clauses) != 1 or not _NOT_THERE.fullmatch(clauses[0].strip(" ,.!~了啊呀呢")):
        return None
    if not changes:
        return NOT_SEEN.format(clauses[0])
    way, aims = _went(changes, [(0, None)] * len(changes)), [where for _, where in _changed(changes, "降1dB")]
    more = (
        f"“{aims[0]}再{'升' if way[1] > 0 else '降'}3dB”" if way[0] == "level" and way[1] and all(aims) else "改成多少"
    )
    return UNCHANGED.format(clauses[0], more)


def is_one(clause):
    """Whether a clause is such a wish, whatever it goes on from: "再降1dB", "还是太大声"."""
    patterns = [*(pattern for pattern, _ in (*_WISHES, *_BY)), _BY_MORE, rules.DROWNED]
    return any(_is_said_all(clause, pattern) for pattern in patterns)


def _is_of_the_picture(clauses):
    """Whether what is wrong beside a wish without a place, "再提一点", is the picture, the length or the speed: "太暗了"."""
    left = [clause for clause in clauses if not _OF_A_LEVEL.search(clause)]
    wrong = [clause for clause in left if _LOOKS_WRONG.search(clause)]
    return bool(wrong) and any(is_one(clause) and not _place_of(clause)[1] for clause in left if clause not in wrong)


def only_feels(clause):
    """Whether a clause says how it is and not what to do: "太吵了", "变化不大"."""
    return any(_is_said_all(clause, pattern) for pattern in _FEELS)


def is_of_a_place(clause):
    """Whether a clause names a place and no more, or says of one that it stays, how it is or what to do there."""
    return is_a_place(clause) or stays(clause) or _asks(clause) or _complains(_blank(clause).strip(" 段"))


def is_of_changes(clause, changes, all_too=False):
    """Whether a wish names no place, or one that the changes before it were made at; ``all_too`` takes "整体" as such."""
    if places.OTHERS.search(clause) or _takes_out(clause):
        return False
    segment, there = _place_of(clause)
    return not there or (segment is not None and (_covered(changes, [segment]) or (all_too and is_every(segment))))


def may_touch(place, changes):
    """Whether a place takes in something that was changed, "前两段" after "第2段降3dB", or may: how many clips there are
    is not known here, so that "后两段" may."""
    segment, there = _place_of(place)
    if not there or segment is None or is_of_changes(place, changes):
        return True
    of = [params.get("segment") or {} for params in changes]
    counted = any(end < 0 for spot in segment.get("places") or [] for end in spot)
    return counted or any(
        _covered([{**params, "segment": segment}], [there]) for params, there in zip(changes, of, strict=True)
    )


def takes_in(clause, params):
    """Whether a clause names all that a change is of: "整体别动" for one of the 2nd, not "第2段别动" for one of each clip."""
    segment, there = _place_of(clause)
    return bool(there and segment) and _covered([{**params, "segment": segment}], [params.get("segment") or {}])


def is_elsewhere(clause, changes):
    """Whether a clause names a place other than all of those that ``changes`` were made at: "第2段" after "每段降3dB",
    "说话的那段" after any. What only stays as it is does not count, nor does a time: "在第5秒截图"."""
    clause = _TIME.sub(" ", clause)
    segment, there = _place_of(clause)
    if not there or stays(clause):
        return False
    if places.OTHERS.search(clause) or _takes_out(clause) or segment is None:
        return True
    there = take_back.numbers(segment) or set()

    def is_of_it(place):
        clips = take_back.numbers(place)
        same = bool(clips) and clips <= there and answers.whose(place) == answers.whose(segment)
        return same or place == segment or _within(place, segment)

    of_it = all(is_of_it(params.get("segment") or {}) for params in changes)
    return not (is_every(segment) or (of_it and _covered(changes, [segment])))


def are_several(changes):
    """Whether ``changes`` are of more than one clip or sound."""
    clips = [take_back.numbers(params.get("segment") or {}) for params in changes]
    return len(changes) > 1 or any(clip is None or len(clip) > 1 for clip in clips)


def what_is_wanted(words):
    """ "再小一点" of "说话的那段太吵了,再小一点", "再降1dB" of "说话的那段再降1dB", or ``None`` for none or several."""
    text = nz.normalize(words)
    found = {(m.start(), m.group()) for pattern in (_FURTHER, _BY_MORE) for m in pattern.finditer(text)}
    return found.pop()[1] if len(found) == 1 else None


def names_a_place(clause):
    return _place_of(clause)[1]


def names_a_clip(clause):
    """Whether it names more than a sound: "让旁白突出" may be why another one goes down."""
    return names_a_place(clause) and (places.names_a_clip(clause) or not _SOUNDS.search(clause))


def is_not_clear(clause, changes):
    """Whether a clause is a place and no more, and one that the rules can not tell, "音乐和旁白", or "整体" when that is
    not what ``changes`` were of."""
    if places.OTHERS.search(clause) or _takes_out(clause):
        return False
    segment, there = _place_of(clause)
    if is_every(segment):
        every_clip = any((params.get("segment") or {}).get("places") == [[1, -1]] for params in changes)
        return not (every_clip or _FILLER.sub("", _WHOLE.sub("", clause)) or _covered(changes, [segment]))
    return there and not segment and is_a_place(re.sub("[和跟与及、]|以及", "", clause))


def _is_said_all(clause, pattern):
    return len(clause) <= _ONE_BREATH and any(
        _is_all(clause, m, kind) for kind in _WORDS for m in pattern.finditer(clause)
    )


def way_of(speed, before, said, earlier=""):
    """Which way a new speed went: 1, -1, or 0 where nothing tells. A speed says what it is now, not what it was: 1.5
    is slower for a clip that ran at 2. ``before`` is that speed if it is known; else the words that asked for it tell
    ("放慢到1.5倍速"), those of an ``earlier`` turn only as far as they fit the speed."""
    if before:
        return (speed > before) - (speed < before)
    for words in (said, earlier):
        up, down = bool(_FASTER.search(words)), bool(_SLOWER.search(words))
        if up != down:
            way = 1 if up else -1
            return way if words == said or (speed - 1) * way > 0 else 0
    return 0


def _place_of(said):
    """``(the segment, or None when it is not clear, whether there is one)`` for what a clause such as "音乐可以" is
    about."""
    segment, there = _place(said)
    return copy.deepcopy(segment), there


@functools.lru_cache(maxsize=512)
def _place(said):
    """``_place_of``, once for a clause: each other clause of a long message is looked at beside every wish."""
    if places.OTHERS.search(said) or places.describes_a_clip(said):
        return None, True
    if not (places.names_a_clip(said) or _SOUNDS.search(said) or _MORE_PLACES.search(said)):
        return None, False
    if len(said) > _ONE_BREATH:
        return None, True  # said on and on without a stop, it is about more than one place, and slow to look through
    for end in range(len(said), 0, -1):
        if rows := [*filter(None, _named(said[:end] + _ANY["level"]))]:
            rest = said[end:]
            if len(rows) > 1 or places.names_a_clip(rest) or _SOUNDS.search(rest):  # "第2段和音乐都可以"
                return None, True
            return rows[0], True
    return None, places.names_a_clip(said)


def is_every(segment):
    """Whether it is "整体": "整体好多了" is about all that was changed."""
    every = segment and segment.get("whole") and segment.get("track") == "audio"
    return bool(every) and not segment.get("audio_id") and not segment.get("without")


def _beside(clause, before, after, fine):
    """The clause beside one without a place that tells where it is: the last one before that names a place, unless that
    is praise, or the next one after it that does, when either is the reason for the other: "再降1dB,第3段太吵了", "太吵了,
    第1段降3dB". ``None`` for no such clause."""
    louder = any(m.groupdict().get(up) for p in _DIRECT for m in p.finditer(clause) for up in ("up", "up_", "up__"))
    louder = louder or any(m.group("up") for m in _BY_MORE.finditer(clause))
    before, after = ([said for said in some if not denied(said)] for some in (before, after))
    for said in reversed(before):
        if _place_of(said)[1] and not stays(said) and (louder or not _is_drowned(said)):
            return None if fine(said) else said
    said = next((said for said in after if _place_of(said)[1]), None)
    if not said or stays(said) or fine(said) or (not louder and _is_drowned(said)):
        return None
    why = _complains(clause) and (_asks(said) or is_one(said))  # "太吵了,第2段再小一点", but not "还不够,第2段再小一点"
    return said if is_a_place(said) or _complains(said) or why else None


def without_but(said):
    return said[found.end() :] if (found := BUT_THEN.match(said)) else said  # "不过音乐别动"


def _takes_out(said):
    return places.takes_out(without_but(said))


def stays(said):
    """Whether a clause says of a place that it is left alone: "音乐别动", "其他段不变"."""
    said = without_but(said)
    return candidates.only_fixes(said) or bool(rules.REST_KEPT.search(said))


def _is_a_place(said):
    """Whether a clause is a place and no more: "再降2dB,第3段"."""
    return not _FILLER.sub("", _SOUNDS.sub("", places.blanked(said)))


def is_a_place(said):
    """Whether a clause is a place and what points at it: "就第3段", "这次是第3段"."""
    return not _FILLER.sub("", _POINTS.sub("", _blank(said)))


def _blank(said):
    """The clause with its places and sounds left blank."""
    return _SOUNDS.sub(lambda m: " " * len(m.group()), places.blanked(said))


def in_short(text, heard):
    """The words that ``in_words`` reads: ``plain``, and of a plan ``_without_why``."""
    return plain(text) if heard else _without_why(plain(text))


_AS_WELL = re.compile("还有|另外|此外|然后|接着")
_SO = r"\s*那么?就(?!是|\s*\d)"  # "那就音乐再小一点"
_BEGINS = re.compile(rf"(?P<words>{_SO}|{places.OPENING.pattern})[\s,]*")
_SAYS_SOMETHING = re.compile("先|(?<!那)(?<!那么)就(?!是)")
_AS_IT_IS = re.compile(rf"\s*再(?:小声|大声|[轻响快慢]){_BIT}\s*")  # known to the session without ``in_words``


def without_empty_words(utterance, praises):
    """What was said without words at its very beginning that ask for nothing: "第2段太吵了" for "我觉得第2段太吵了".

    "还有第2段" is one more place and "还有声音再小一点" may be about all that is heard: those words are left out only of
    what is to stay ("另外音乐别动") or is fine. "先" and "就第2段" say something themselves.
    """
    said = nz.spoken(utterance)
    begins = _BEGINS.match(said)
    if not begins or _SAYS_SOMETHING.search(begins.group()) or nz.is_in_a_file_name(said, begins.end()):
        return utterance
    at = re.match(rf"\s*{re.escape(begins.group('words').strip())}[\s,，]*", utterance)
    clause = next((clause for clause, _ in rules.clauses(said[begins.end() :]) if clause.strip()), "")
    if not at or not clause:
        return utterance
    named = _place_of(clause)[1]
    if _AS_WELL.search(begins.group()):
        plain = stays(clause) or (named and praises(clause)) or rules.TRACK_ID.match(clause)
    else:
        plain = named or _SOUNDS.search(clause) or _AS_IT_IS.fullmatch(clause) or is_one(clause) or _complains(clause)
        plain = plain or stays(clause) or (agreement.agrees(clause) and said[begins.end() :] != clause)
    return utterance[at.end() :] if plain else utterance


def without_reasons(words):
    """The words without "旁白听不清" beside what is to be done about it."""
    clauses = [clause for clause, _ in rules.clauses(words)]
    left = [clause for clause in clauses if not _is_drowned(clause)]
    return ",".join(left) if left and left != clauses else words


def _without_opening(text):
    """ "第3段太吵了,再小一点" for "还有第3段太吵了,再小一点". Behind a wish "还有第3段" is one more place for it."""
    clauses = rules.clauses(text)
    for i, (clause, start) in enumerate(clauses):
        begins = places.OPENING.match(clause)
        begins = None if begins and nz.is_in_a_file_name(clause, begins.end()) else begins
        said = clause[begins.end() :] if begins and not _YET.fullmatch(begins.group()) else ""
        # "只是声音再升2dB" goes on from the change before; "还有声音再升2dB" may be about all that is heard
        sound = said and _SOUNDS.search(said) and not _AS_WELL.search(begins.group())
        if _place_of(clause)[1] or sound or (said and i == 0 and not _SOUNDS.search(said)):  # "我觉得有点大"
            for_a_wish = is_a_place(said) and any(is_one(later) for later, _ in clauses[i + 1 :])
            if said and (is_one(said) or _AS_IT_IS.fullmatch(said) or _complains(said) or for_a_wish):
                return text[:start] + said + text[start + len(clause) :]
            return text
        if is_one(clause):
            break
    return text


def plain(text):
    """The words with "第3段" for "我说的是第3段" beside a wish that names no place, and "前2段再小一点" for "前2段,再小一点"."""
    text = _without_opening(text)
    clauses = rules.clauses(text)
    if not any(is_one(clause) and not _place_of(clause)[1] for clause, _ in clauses):
        return text
    for clause, start in reversed(clauses):
        blank = _blank(clause)
        at = [i for i, (now, was) in enumerate(zip(blank, clause, strict=False)) if now != was]
        if at and len(blank) == len(clause) and is_a_place(clause):
            text = text[:start] + clause[at[0] : at[-1] + 1] + text[start + len(clause) :]
    clauses = rules.clauses(text)
    for i, (place, start) in reversed([*enumerate(clauses)]):
        if not _is_a_place(place) or not _names_one(place):
            continue
        after, before = clauses[i + 1 : i + 2], clauses[max(i - 1, 0) : i]
        if after and _joins(after[0][0]):
            return text[:start] + place.strip() + text[after[0][1] :].lstrip()
        if before and _joins(before[0][0]):
            wish, begin = before[0]
            return text[:begin] + place.strip() + wish.strip() + text[start + len(place) :]
    return text


def _without_why(text):
    """The words without the complaint that stands beside a wish which goes the same way, when one of them says where:
    "第2段再小一点" for "第2段太吵了,再小一点". Why a part of a plan is to change adds nothing to it."""
    clauses = [clause for clause, _ in rules.clauses(text)]
    wishes = [i for i, clause in enumerate(clauses) if _is_told(clause, _TOLD)]
    wishes = [i for i in wishes if _is_told(clauses[i], _TOLD_AT_ONCE)] or wishes  # "第2段还是太大声,再降2dB"
    whys = [i for i, clause in enumerate(clauses) if _complains(clause) and not re.search(r"\d+\s*dB", clause)]
    whys = [i for i in whys if i not in wishes]
    if len(whys) != 1 or len(wishes) != 1 or abs(whys[0] - wishes[0]) != 1:
        return text
    why, wish = clauses[whys[0]], clauses[wishes[0]]
    (at, there), (_, placed) = _place_of(why), _place_of(wish)
    ways = {_is_told(wish, [told]) for told in _TOLD} - {0}
    if (there and placed) or len(ways) != 1 or not any(_leans(why, kind) in ways for kind in _WORDS):
        return text
    aim = "" if placed or not there else answers.aim(at) if at else None
    if aim is None or _takes_out(why):
        return text
    clauses[wishes[0]] = aim.removeprefix("整条") + wish.strip()  # "音乐再降一点", as they would say it
    return ",".join(clause for i, clause in enumerate(clauses) if i != whys[0])


def _is_told(clause, told):
    """Which way a clause tells it to go: 1 for "再大一点" and "降多了", -1 for "再降1dB", 0 when it does not."""
    for pattern, sign in told:
        if _is_said_all(clause, pattern):
            says = {name.rstrip("_") for m in pattern.finditer(clause) for name in _said(m)}
            if len(says & {"up", "down"}) == 1:
                return sign if "up" in says else -sign
    return 0


def _said(m):
    return [name for name, text in m.groupdict().items() if text]


def _joins(wish):
    return is_one(wish) and not _place_of(wish)[1] and not BUT_THEN.match(wish)  # "第2段,不过有点小"


def _names_one(place):
    """Whether it names clips or a sound that the rules can tell, "前2段", "最后1段" or "音乐", and not all there is."""
    segment, _ = _place_of(place)
    return bool(segment) and not is_every(segment) and not segment.get("but") and not _takes_out(place)


def denied(said):
    """The place that a clause says it is not, "第2段" of "不是第2段", or None."""
    found = _DENIES.match(said)
    return said[found.end() :] if found and is_a_place(said[found.end() :]) else None


def _is_drowned(said):
    """Whether it says that a voice can not be heard: "旁白听不清,再降2dB" after "音乐降3dB" is a wish for the music."""
    return (
        bool(rules.DROWNED.search(said))
        and rules.named_sound(said)["track"] == "voice"
        and not places.names_a_clip(said)
    )


def complains(clause):
    """Whether a clause says what is wrong with how it is: "太吵了", "还是太大声", "还不够", "降多了"."""
    return _complains(clause) or (_is_said_all(clause, _NOT_ENOUGH) and "够" in clause)


def _complains(clause):
    return any(_is_said_all(clause, pattern) for pattern in _COMPLAINTS)


def place_in(clause):
    """The place that a clause names as a segment, or its words where the rules do not tell it; ``None`` for no place."""
    segment, there = _place_of(clause)
    return (segment or clause) if there else None


def place_words(clause):
    """The words of a clause that name its place, "第2段" of "第2段太吵了"; ``None`` when they do not stand together."""
    blank = _blank(clause)
    at = [i for i, (now, was) in enumerate(zip(blank, clause, strict=False)) if now != was]
    together = at and len(blank) == len(clause) and at[-1] - at[0] == len(at) - 1
    return clause[at[0] : at[-1] + 1] if together else None


def leans(clause):
    """``_leans`` of a level for a clause of its own: 1 for "第3段有点小" and "不够响", -1 for "太吵了", 0 for "再降2dB"."""
    return _leans(clause, "level") if complains(clause) or rules.DROWNED.search(clause) else 0


def _leans(said, kind):
    """Which way a complaint wants what it is about to go: up for "第3段有点小" and "第3段听不清", 0 when it does not say."""
    if kind == "level" and rules.DROWNED.search(said):
        return 1
    for pattern in (_NOW, _STILL, _NOT_ENOUGH, _TOO_MUCH, _TOO_LITTLE):
        for m in pattern.finditer(said):
            says = {name.rstrip("_") for name, text in m.groupdict().items() if text}
            if says and _fits(m, kind):
                return (1 if "up" in says else -1) * (-1 if pattern in _TURNED else 1)
    return 0


def _asks(clause):
    return bool(rules.apply(clause, work_exists=True)["explicit_ops"])


def _of_that_place(clause, said, before, changes, speeds):
    """``(the changes of the turn before at the place that _beside found, their speeds, the words for the place)``: no
    changes when one of these places was not changed or is told what to do anew, and no words when the rules find it
    themselves."""
    first, number = said in before, re.search(r"\d", clause)
    segment, _ = _place_of(said)
    if _takes_out(said):
        # the rules read "除了第2段,再小一点" after "每段降3dB", and take the wrong clips after a change of clips by number
        wide = first and len(changes) == 1 and take_back.numbers(changes[0].get("segment") or {}) is None
        return [], [], "" if wide else _THE_OTHERS
    if places.OTHERS.search(said):
        return [], [], _THE_OTHERS
    several = first and [c for c in before[: before.index(said)][-1:] if _complains(c) and _place_of(c)[1]]
    if not segment or _asks(said) or several:  # "第3段太吵了,第1段也太吵了,再小一点"
        return [], [], ""
    rows = _rows(changes, [segment]) if _covered(changes, [segment]) else []  # "第2段和第3段,变化不大"
    rows = rows if all(answers.aim(where) for _, where in rows) else []
    clips = take_back.numbers(segment) or ()
    counted = not segment.get("whole") and len(clips) != 1  # "前2段,再小一点" is not of what was changed alone
    aim = "" if _is_a_place(said) and (number or not counted) else answers.aim(segment)
    return [dict(changes[i], segment=where) for i, where in rows], [speeds[i] for i, _ in rows], aim


def _says_the_same(clause, words, changes, speeds, heard):
    """Whether a wish goes the way of ``words``, those for the clause beside it: "再小一点,第2段变化不大"."""
    kind, way = _went(changes, speeds)
    found = None if not kind or re.search(r"\d", clause) else _wish(clause, kind, way, heard)
    return bool(found) and _WORDS[kind][found[1] > 0] in words


def _says_which_way(clause, there, changes, speeds, aim):
    """A clause that needs no change before it, "再小一点" or "再降2dB", in the words the rules know, with the words for
    its place. Without these it goes on from a change alone; more than one would take it for all of them. "" for one that
    goes against the complaint about that place."""
    kind, _ = _went(changes, speeds)
    one = len(changes) == 1 and not (_complains(clause) and _asks(there))
    if not kind or not (aim or one or (_is_a_place(there) and not _takes_out(there))):
        return None
    if aim and kind == "level" and _is_said_all(clause, _BY_MORE):
        return aim + _BY_MORE.search(clause).group() if aim != _THE_OTHERS else None
    for pattern in _DIRECT:
        for m in pattern.finditer(clause):
            says = {name.rstrip("_") for name, said in m.groupdict().items() if said}
            if says and _is_all(clause, m, kind) and _fits(m, kind):
                if _leans(there, kind) == (-1 if "up" in says else 1):
                    return ""
                now = _WORDS[kind]["up" in says]
                return aim + now if aim else clause[: m.start()] + now + clause[m.end() :]
    return None


def _gone_on_from(clause, before, changes, speeds, heard):
    """``(the changes, their speeds, whether these are told apart)`` that a clause goes on from. "不过有点小" after
    "第2段可以" is of that clip alone, whatever else was changed, and of nothing when that clip was not. Without the "不过"
    ``kept_only.praised_too`` asks about what was heard; of a plan it is what is left, as far as that can be told."""
    but = BUT_THEN.match(clause)
    if (heard and not but) or _place_of(clause)[1]:
        return changes, speeds, False
    of = [segment for segment, there in map(_place_of, before) if there and not is_every(segment)]
    if not of:
        return changes, speeds, False
    asks = any(map(_asks, before))
    rows = _rows(changes, of) if len(of) == 1 and of[0] and not asks else []  # not "第2段可以,第3段可以,不过有点小"
    if rows and not _covered(changes, of):  # "第2段和第3段可以,不过再降2dB" is not to be done to the 2nd alone
        return [], [], True
    all_ = [(i, params.get("segment") or {}) for i, params in enumerate(changes)]
    if not but and rows != all_:
        known = [
            segment.get("whole") or take_back.numbers(segment) for segment in (*of, *(at for _, at in all_)) if segment
        ]
        rows = all_ if not rows and len(of) == 1 and not asks and all(known) and len(known) > len(all_) else []
    rows = rows if all(answers.aim(segment) for _, segment in rows) else []
    return [dict(changes[i], segment=segment) for i, segment in rows], [speeds[i] for i, _ in rows], True


def _went(changes, speeds):
    """What the changes were of, ``"level"`` or ``"speed"``, and which way: 1, -1, 0 where that was not said, as for a
    level that is set outright, or ``None`` for both."""
    if changes and all("speed" in params for params in changes):
        signs = {way for way, _ in speeds}
        return "speed", signs.pop() if len(signs) == 1 else None
    if not changes or not all("gain_db" in params or "gain_to_db" in params for params in changes):
        return None, None
    signs = {(params.get("gain_db", 0) > 0) - (params.get("gain_db", 0) < 0) for params in changes}
    return "level", signs.pop() if len(signs) == 1 else None


def _drowned(clause, changes):
    """What ``_wish`` finds, for "还是听不清": more of a change that let a voice be heard, one of less music or of that
    voice made louder. After any other change the words do not tell which way to go."""
    kind, way = _went(changes, [(0, None)] * len(changes))
    found = rules.DROWNED.search(clause)
    if kind != "level" or not way or "还" not in clause or not _is_all(clause, found, kind):
        return None
    of = [params.get("segment") or {} for params in changes]
    named = rules.named_sound(clause)
    faint = "听" in found.group() and re.search(rules.TRACK_WORDS["music"], clause)  # "音乐还是听不清"
    if way < 0:
        only = all(segment.get("track") == "music" for segment in of) and not places.names_a_clip(clause)
        only = only and (not faint or re.search(rules.TRACK_WORDS["voice"], clause))
        return ((0, len(clause)), way, False) if only else None  # "人声还是听不清" after "音乐降3dB"
    # "第2段升3dB" is its own sound; "音轨 bed" and "整体" may be the music, or have it with them
    voices = not faint and named["track"] != "music" and all(row.get("track") in (None, "voice") for row in of)
    own = {row.get("own", None if row.get("track") else True) for row in of}
    voices = voices and named.get("own") in (None, *own) and (named.get("own") is None or len(own) == 1)
    return (found.span(), way, False) if voices else None  # "原声还是听不清" after "旁白升3dB" is of another sound


def _wish(clause, kind, way, heard=True):
    """``(its span, which way, whether that is less of the change)`` for a clause that is one such wish and no more, but
    for a place it may name; "降太多了" is none after "升2dB"."""
    for pattern, more in _WISHES:
        for m in pattern.finditer(clause):
            says = {name.rstrip("_") for name, said in m.groupdict().items() if said}
            if not _is_all(clause, m, kind) or not _fits(m, kind) or not (says or more):
                continue
            if says:
                sign = (1 if "up" in says else -1) * (-1 if pattern in _TURNED else 1)
            else:
                sign = (way or 0) * more
            if more and says and way != 0 and sign != (way or 0) * more:
                return None
            if pattern is _HARDLY and not heard:
                return None
            if pattern is _NOW:
                return _how_it_is(clause, m, sign, way) if heard else None
            return (m.span(), sign, more < 0 and way != 0) if sign else None
    return None


def _of_the_change(clause, found, changes, kind, way):
    """Whether a wish that does not say which way to go is of the change before: "第3段不够" is not after "第2段降3dB",
    and "音乐不够" is a wish for louder music, whatever it was made before. The "大" of "变化不大" is no way to go."""
    (begin, end), _, less = found
    hardly = _HARDLY.fullmatch(clause[begin:end])
    named = _named(clause[:begin] + _ANY[kind] + clause[end:])
    if less or (not hardly and _SAYS_WHICH.search(clause[begin:end])):
        return not less or _covered(changes, named)  # "前2段降多了" after "第2段降3dB"
    rest = clause[:begin] + clause[end:]
    # "音乐变化不大" and "音乐还不够" are of its change, "音乐不明显" and "音乐不够" may not be
    of_it = "明显" not in hardly.group() if hardly else "还" in clause[begin:end]
    if not of_it and way < 0 and (_SOUNDS if kind == "level" else _SPEEDS).search(rest):
        return False
    return _covered(changes, named)


def _by_so_much(clause, way, changes, aim):
    """ "降多了2dB" after "第2段降5dB" as "第2段再升2dB", "少降了1dB" and "再降1dB" as "第2段再降1dB"; ``None`` for
    other words, and for a place or sound that did not change. Without ``aim`` it is no more than the number: a plan knows
    its places, and so does "第2段太小了,降多了1dB"."""
    for pattern, more in (*_BY, (_BY_MORE, 0)):
        for m in pattern.finditer(clause):
            said = {name.rstrip("_"): text for name, text in m.groupdict().items() if text}
            up = "up" in said
            if not _is_all(clause, m, "level") or (more and (not way or up != (way > 0))):
                continue
            by = f"再{'升' if up == (more >= 0) else '降'}{said['much']}"
            some = clause[: m.start()] + "降1dB" + clause[m.end() :]
            if not aim:
                named = _named(some)  # "声音降多了1dB" is of the sounds that changed, and of no other one
                before = clause[: m.start()] if named else _ANY_SOUND.sub("", clause[: m.start()])
                return before + by + clause[m.end() :] if more and _covered(changes, named) else None
            if not more and (places.names_a_clip(clause) or (_SOUNDS.search(clause) and _named(some))):
                return None  # "音乐再降1dB" says it all, "音量再降1dB" does not
            aims = [where for _, where in _changed(changes, some)] if _covered(changes, _named(some)) else []
            return ",".join(where + by for where in aims) if all(aims) and aims else None
    return None


def _how_it_is(clause, m, sign, way):
    """What ``_wish`` finds for "现在太小了": too little of the change before, or too much of it, of which half goes
    back. Of another sound or place it is no more than a complaint, and so is "太吵了" after a louder voice. "变小了" may
    be all that was wanted."""
    if not re.search("太|有点|有些|偏|过|吵", m.group()):
        return None
    elsewhere = _FILLER.sub("", clause[: m.start()] + clause[m.end() :])
    if elsewhere or not way:
        return None
    noise = "吵" in m.group() and way > 0 and not re.search("现在|又|变|这下", m.group())
    return None if noise else (m.span(), sign, sign != way)


def _named(some):
    """The places and sounds that the words for a change name."""
    named = [row["params"].get("segment") or {} for row in rules.apply(some, work_exists=True)["explicit_ops"]]
    return [segment for segment in named if "unread" not in segment and not _any_sound(segment, some)]


def _within(named, changed):
    """Whether a place or sound is one of "每段", "整体" or "除了第2段", which say no numbers: "第1段不够" after these."""
    if any(changed.get(k) for k in ("without", "audio_id")) or named.get("audio_id"):
        return False
    if changed.get("but"):
        clips, others = take_back.numbers(named), take_back.numbers(dict(changed, but=False))
        return bool(clips and others) and not clips & others and answers.whose(named) == answers.whose(changed)
    if changed.get("whole"):
        return changed.get("track") == "audio"
    whose, own = answers.whose(changed), named.get("track") == "voice" and named.get("own") is True
    of_it = named.get("whole") and own and whose[0] == "own"  # "原声" after "每段降3dB", not after "每段旁白降3dB"
    return changed.get("places") == [[1, -1]] and bool(of_it or answers.whose(named) == whose)


def _changed(changes, some):
    """``[(which change, the words for its place)]`` for the changes a wish is about, see ``_rows``."""
    return [(i, answers.aim(segment)) for i, segment in _rows(changes, _named(some))]


def _rows(changes, named):
    """``[(which change, the segment of it)]`` for the places a wish names, or for all when it names none. There is none for
    a place or sound that did not change."""
    out = []
    for i, params in enumerate(changes):
        for place in named or [None]:
            row = {"params": params}
            if place and _within(place, params.get("segment") or {}):
                row = {"params": {"segment": place}}
            elif place and not answers.same_aim(row, place):
                clips, mine = take_back.numbers(place), take_back.numbers(params.get("segment") or {})
                shared = clips & mine if clips and mine else None
                if not shared or answers.whose(place) != answers.whose(params["segment"]):
                    continue
                row = take_back.narrowed(row, shared)
            if (now := (i, row["params"].get("segment"))) not in out:
                out.append(now)
    return out


def _covered(changes, named):
    """Whether something was changed at all of the places a wish names: "第2段和第3段变化不大" after "第2段降3dB" is about one
    that was not."""
    for place in named:
        rows = _rows(changes, [place])
        whole = any(_within(place, changes[i].get("segment") or {}) or where == place for i, where in rows)
        clips = set().union(*(take_back.numbers(where) or () for _, where in rows))
        if not whole and not (clips and clips >= (take_back.numbers(place) or {None})):
            return False
    return bool(named) or bool(changes)


def _back(changes, speeds, some):
    """``[(the words for less of a change, how much less)]`` for the changes a wish is about, see ``_changed``."""
    out = []
    for i, where in _changed(changes, some):
        params, (way, before) = changes[i], speeds[i]
        if not where:
            return []
        if "speed" in params:  # without a word of what it was: from 1, unless it went the other way
            before = before or (1 if (params["speed"] - 1) * way > 0 else None)
            size = min(_STEP["speed"], abs(params["speed"] - before) / 2 if before else _STEP["speed"])
            out.append((f"{where}改成{round(params['speed'] - way * size, 3):g}倍速", round(size, 3)))
        else:
            size = round(min(_STEP["level"], abs(params["gain_db"]) / 2), 2)
            out.append((f"{where}再{'升' if params['gain_db'] < 0 else '降'}{size:g}dB", size))
    return out


def _any_sound(segment, words):
    """Whether "声音" or "音量" names no sound of its own; "整体声音" does."""
    named = segment.get("without") or segment.get("audio_id") or re.search(r"整[体个条]|全[部片]|所有", words)
    return bool(segment.get("whole")) and segment.get("track") == "audio" and not named


def _is_all(clause, m, kind):
    rest = places.blanked(clause[: m.start()] + "," + clause[m.end() :])
    if re.search(r"\d", rest):
        return False
    return not _FILLER.sub("", (_SOUNDS if kind == "level" else _SPEEDS).sub("", rest))


def _fits(m, kind):
    """Whether the word for how it is now fits: "还是太快" says nothing of a level."""
    return not re.search(r"[快慢]" if kind == "level" else r"[大小]声|[大小吵响轻弱]|听不", m.group(0))
