"""Take back part of a request that nobody has done yet: "第2段不改了", "只改第1段", or "不要" to a question about one clip.

The rest of the request is said again, as ``answers`` does with an answer in it, so that the same rules read both.
Words that could mean the clip itself ("第2段不要了", "只要第1段") are none of these.
"""

import re

from harness.intent import agreement, answers, parts, places, reach, rules, same_again
from harness.intent import normalize as nz
from harness.plan import candidates

_SPEED = r"加速|提速|减速|放慢|加快|变快|变慢|[变调改]速度?"
_LEVEL = r"(?:降|调|升|加|减|改)(?:低|高)?(?:音量|声音)|[降升]|提高|调低|调高"
_ANY = r"处理|改动?|[动变调弄碰管]"
_VERB = rf"(?:(?P<speed>{_SPEED})|(?P<level>{_LEVEL})|{_ANY})"
_LEAD = r"(?:那么?|就|还是|先|麻烦你?|请|也|都|再|但是?|不过|算了|[,\s])*"
_SOUND = r"(?P<sound>背景音乐|音乐|配乐|(?i:bgm)|旁白|配音|解说|画外音|原声|人声|声音|音量)?"
_PACE = r"(?P<pace>速度|倍速|变速|[加提减]速)"
_OR_PACE = rf"(?:{_SOUND}|{_PACE})"
_END = r"(?:了|吧|啦|呀|啊|哈|就好|就行|就是|[!\s])*"
_NOT = r"(?:不用|不必|不需要|不要|不|别)(?:再)?"
_OFF = r"跳过|取消|撤销|撤掉|撤回"
_ITS = r"的?(?:改动|修改|调整|要求|那处|那个|(?P<speed>变速|[加提减]速|放慢|倍速)|(?P<level>降音|音量(?:改动|调整)?))?"
_TAKEN = [
    re.compile(rf"{_LEAD}@的?{_OR_PACE}{_LEAD}{_NOT}{_VERB}{_END}"),  # "第2段不改了", "第2段速度就不改了"
    re.compile(rf"{_LEAD}@的?{_PACE}{_LEAD}(?:不(?:用|要|需要)|{_NOT}[加减变提])了{_END}"),  # "第2段的变速不用了"
    re.compile(rf"{_LEAD}{_NOT}{_VERB}@的?{_SOUND}{_END}"),  # "先不改第2段", "别加速第2段了"
    re.compile(rf"{_LEAD}@的?{_SOUND}{_LEAD}(?:保持|维持)(?:不变|原样|原状|现状){_END}"),
    re.compile(rf"{_LEAD}(?:{_OFF})@{_ITS}{_END}"),  # "取消第2段的改动"
    re.compile(rf"{_LEAD}@{_ITS}{_LEAD}(?:{_OFF}|算了){_END}"),  # "第2段跳过"
]
_UNNEEDED = re.compile(rf"{_LEAD}@{_LEAD}不用{_END}")  # after a question about that clip: "第2段不用了"
_ONLY = [
    re.compile(rf"{_LEAD}只(?:要|用|需要?|想)?{_VERB}@的?{_SOUND}{_END}"),  # "只改第1段"
    re.compile(rf"{_LEAD}@的?{_SOUND}(?:就行|就好|就可以|就够|即可){_END}"),  # "第1段和第3段就行"
]
_UNSURE = re.compile(rf"{_LEAD}(?:@的?{_LEAD}(?:不用|不要){_END}|不要@{_END}|只(?:要|用|留|保留)@{_END})")
_OTHERS = re.compile(r"(?:其[他它余]|别的|剩下)的?[几各]?(?:个?片)?段")
_NO = re.compile(r"(?:不(?:要|用|用了)?|(?i:no(?: thanks)?))[吧啊呀哦\s]*")
_GO_ON = re.compile(
    r"算了|不对|错了|(?:其[他它余]|别的|剩下)(?:的|[几各]?[段处个])?的?(?:都|也|还是|就)*(?:照[旧改做常样]|继续|可以|没问题|要改?|改)[改做了吧\s]*"
)

NOT_YET = "这句里别的改动还没有做，说清以后请再说一遍。"


def says(answer):
    """Whether an answer takes something back by its place."""
    return any(_read(clause, None) for clause in clauses(answer))


def unsure(answer):
    """``(question, the words it is about)`` for words that may be about the clip or about the change, or ``None``:
    "第2段不要了", "只要第1段"."""
    for clause in clauses(answer):
        named = places.groups(clause)
        clips = numbers(named[0]) if len(named) == 1 else None
        if clips and _UNSURE.fullmatch(_around(clause, named[0])):
            this, only = _called(clips), "只" in clause
            words = f"只改{this}" if only else f"{this}不改了"
            other = "把其他段删掉" if only else f"把{this}删掉"
            asks = f"“{clause}”是说改动，还是要{other}？只说改动的话，请说“{words}”。"
            return asks + not_yet(answer, clause), clause
    if (clash := _clash(clauses(answer))) is None:
        return None
    only, this = clash[0], _called(clash[1])
    if only:
        return f"又说只改{this}，又说了一处别的段也会改到的，对不上。只改{this}的话，请说“只改{this}”。", answer
    return (
        f"又说{this}不改，又说了一处会改到{this}的，对不上。{this}不改的话，请说“{this}不改了，其他段降3dB”这样的话。",
        answer,
    )


def not_yet(words, clause):
    """What to add to a question about one clause where others ask for something too, or ``""``."""
    others = [agreement.WONDERS.sub("", c) for c in clauses(words) if c != clause and not agreement.agrees(c)]
    return NOT_YET if any(c and not (rules.only_delivery(c) or candidates.only_fixes(c)) for c in others) else ""


def not_in(query, answer):
    """The question what "取消第3段" means beside a plan that leaves clip 3 alone already, or ``None``."""
    ops = rules.apply(agreement.apart(query)[0] or query, work_exists=True)["explicit_ops"]
    planned = [numbers(op["params"].get("segment") or {}) for op in ops]
    said = [clause for clause in clauses(answer) if not agreement.agrees(clause) and not candidates.only_fixes(clause)]
    rows = [(clause, read) for clause in said if (read := _read(clause, None))]
    taken = [read for _, read in rows]
    if not planned or None in planned or not taken or any(only for only, *_ in taken):  # "第3段不要动"
        return None
    clips = set().union(*(row[1] for row in taken))
    if clips & set().union(*planned):
        return None
    this = _called(clips)
    return (
        f"方案里没有改{this}。方案照旧的话，请说“{this}别动”；"
        f"要把作品里前面做过的改动撤回来，请说“{this}改回去”，会一起放进方案。{NOT_YET if len(rows) < len(said) else ''}"
    )


def as_before(clause):
    """Whether a clause only leaves the rest as it is: "其他照旧"."""
    return bool(_GO_ON.fullmatch(clause))


def yes_or_no(clause):
    """Whether words are a yes or a no and nothing else, which tells not what "第2段不要了" means."""
    return bool(answers.says_yes(clause) or agreement.agrees(clause) or _NO.fullmatch(clause))


def about_the_same(words, said):
    """Whether what is said names a clip that the words before it named."""
    return bool(named(words) & named(said))


def named(words):
    """The clips that words name by numbers."""
    return {n for place in places.groups(nz.spoken(words)) for n in numbers(place) or ()}


def _clash(clauses):
    """``(only, clips)`` when what is said besides changes such clips among others: "第2段不改了,整体降1dB"."""
    gone, kept = _whole(clauses, False), _whole(clauses, True)
    said = ",".join(_besides(clause, gone) for clause in clauses if not _read(clause, None))
    aims = [op["params"].get("segment") or {} for op in rules.apply(said, work_exists=True)["explicit_ops"]]
    for only, clips in ((False, gone), (True, kept)):
        if any(_reaches(aim, clips) for aim in aims):
            return only, clips
    return None


def _whole(clauses, which):
    """The clips that are taken back altogether, or with ``which`` the only ones to change, not one sound or the speed.

    "第1段别动" is none: the plan compiler keeps such a clip out of "整体降1dB".
    """
    taken = [_read(clause, None) for clause in clauses if not candidates.only_fixes(clause)]
    return {n for only, named, *of in filter(None, taken) if only is which and of == [None, None] for n in named}


def _from_the_end(said):
    """Whether a place is counted from the end: only the plan compiler knows which clips "后两段" and "倒数第2段" are."""
    aims = [op["params"].get("segment") or {} for op in rules.apply(said, work_exists=True)["explicit_ops"]]
    firsts = [first for aim in aims for first in (aim.get("index"), *(row[0] for row in aim.get("places") or []))]
    return any(first is not None and first < 0 for first in firsts)


def left_alone(clauses, more):
    """The clips that are taken back, as "第2段别动", where ``more`` may name one of them too, see ``_from_the_end``."""
    gone = _whole(clauses, False)
    return [f"{_called(gone)}别动"] if gone and _from_the_end(more) else []


def _besides(clause, clips):
    """What is said besides, with "其他段" as the clips other than the ones that are not changed."""
    return _OTHERS.sub(f"除了{_called(clips)},其他段", clause, count=1) if clips else clause


def _reaches(aim, clips):
    """Whether a place holds some of the clips and others too; a clip named by itself is meant."""
    if not clips or aim.get("whole"):
        return bool(clips) and aim.get("track") != "music" and not aim.get("audio_id")
    rows = aim.get("places") or []
    held = {n for n in clips for first, last in rows if 0 < first <= n and (last < 0 or n <= last)}
    if aim.get("but"):
        return held != clips
    return bool(held) and numbers(aim) != held


def without(query, answer, *, segment=None, asked=()):
    """The request without what an answer takes back, ``""`` when nothing is left, ``None`` when it takes nothing back.

    ``segment`` is the one the open question was about and ``asked`` the answers it may get: a "不要" to a question
    that wants a yes takes back that change. What the answer changes besides ("第2段不改了,第3段降6dB") is done.
    """
    request, delivery = agreement.apart(query)
    found = rules.apply(request or query, work_exists=True)
    said, now = agreement.apart(agreement.told_to_go(answer))
    left, about = found["explicit_ops"], segment if {"yes", "anyway", "together"} & set(asked) else None
    if not said or not left or not answers.plain_changes(found) or None in answers.said_again(left):
        return None
    if _clash(parts := clauses(said)):
        return None
    taken, kept, rest = set(), [], []
    for clause in parts:
        if about and _NO.fullmatch(clause):  # "不,可以" is neither
            left = None if any(map(answers.says_yes, parts)) else _without_the_asked(left, about)
            taken.add(None)
        elif read := _read(clause, about):
            fixes = candidates.only_fixes(clause)
            perhaps = any(_perhaps_of(op, read[1]) for op in left)
            left = taken_from(left, *read, fixes=fixes)
            taken |= read[1]
            kept += [f"{_called(read[1])}{read[2] or ''}别动"] if perhaps or fixes else []
        else:
            rest += [] if agreement.agrees(clause) or _GO_ON.fullmatch(clause) else [clause]
            continue
        if left is None:
            return None
    if not taken:
        return None
    more = ",".join(_besides(clause, taken - {None}) for clause in rest)
    kept += left_alone(parts, more)
    words = _with(left, more, segment) if more else answers.said_again(left)
    if words is None or not read_alike([*words, *kept]):
        return None
    return ",".join([*words, *kept, *filter(None, [now or delivery])]) if words else ""


def _perhaps_of(op, clips):
    """Whether only the Work tells if a change is of one of the clips: "最后1段" may be the 2nd."""
    mine = reach.of(op["params"].get("segment"))
    return bool(mine) and reach.untold(mine, (False, clips))


def changes_left(changes, answer, segment=None):
    """The changes without the clips an answer takes back, where ``without`` tells them in words: these still tell which
    clips had the change before (``same_again.beyond_words``)."""
    left = [{"params": params} for params in changes]
    for clause in clauses(agreement.apart(answer)[0]):
        if read := _read(clause, segment):
            left = taken_from(left, *read) or left
    return [op["params"] for op in left]


def _with(ops, rest, segment):
    """The words for changes with what an answer changes besides, where it names a place: "不,原声降3dB" is about the one
    it says no to, which is not to go then."""
    new = [op["params"].get("segment") or {} for op in rules.apply(rest, work_exists=True)["explicit_ops"]]
    if not all(answers.has_a_place(aim) or (aim.get("whole") and "整" in rest) for aim in new):
        return None
    return answers.put_in_place(ops, rest, segment, adds=True)


def read_alike(words):
    """Whether several changes said together still are what each of them is alone, but for "再" and "改成" beside another
    (``rules.over_another``)."""

    def read(said):
        ops = rules.apply(said, work_exists=True)["explicit_ops"]
        rows = [dict(op["params"].get("segment") or {}, over=None) for op in ops]
        plain = [dict(op, params=dict(op["params"], segment=aim)) for op, aim in zip(ops, rows, strict=True)]
        return [
            repr((places.where(aim), [aim.get(k) for k in answers.OF_A_PLACE], answers.said_again([op])))
            for op, aim in zip(plain, rows, strict=True)
        ]

    return sorted(read(",".join(words))) == sorted(row for one in words for row in read(one))


def clauses(answer):
    """The clauses of an answer; "前2段不改了" is told by the number of each clip: "第1段、第2段不改了"."""
    said = [clause.strip() for clause, _ in rules.clauses(nz.spoken(answer).strip(" ,.!。")) if clause.strip()]
    return [told if read(told := places.one_by_one(clause)) else clause for clause in said]


def _around(clause, place):
    """A clause with ``@`` for the place it names."""
    first, last = place["span"]
    return clause[:first] + "@" + clause[last:]


def _called(clips):
    return places.words({"places": [[n, n] for n in sorted(clips)], "but": False})


def numbers(segment):
    """The clips a segment names by numbers from the front, or ``None``: "最后一段" may be any of them, and which clips
    "除了第2段" are takes the work to tell."""
    if segment.get("but"):
        return None
    if segment.get("index") is not None:
        rows = [[segment["index"]] * 2]
    else:
        rows = segment.get("places") or []
    plain = rows and all(isinstance(n, int) and 0 < n < 1000 for row in rows for n in row)
    return {n for first, last in rows for n in range(first, last + 1)} if plain else None


def read(clause):
    """``_read`` for a clause that answers no question about one clip."""
    return _read(clause, None)


def _read(clause, about):
    """``(only, clips, sound, "speed" or "level" or None)`` for a clause that takes back, or that says all that is left.

    ``about`` is the segment of a question that a no may answer.
    """
    named = places.groups(clause)
    but, clips = (reach.of(named[0]) if len(named) == 1 else None) or (True, None)
    if but or not clips:
        return None
    said = _around(clause, named[0])
    if about and clips <= (numbers(about) or set()) and _UNNEEDED.fullmatch(said):
        return False, clips, None, None
    for only, patterns in ((False, _TAKEN), (True, _ONLY)):
        for found in filter(None, (pattern.fullmatch(said) for pattern in patterns)):
            told = {"sound": None, "pace": None, "speed": None, "level": None, **found.groupdict()}
            kind = "speed" if told["speed"] or told["pace"] else "level" if told["level"] or told["sound"] else None
            return only, clips, told["sound"], kind
    return None


_WHAT_STAYS = {
    "原声": ["own"],
    "旁白": ["over"],
    "音乐": ["music"],
}  # "人声", "声音" and "音量": of the clip and over it


def only_stays(words):
    """Whether words tell nothing but what is to stay: "第2段别动", "第2段画面别动", "第2段原声别动,第3段别动"."""

    def stays(clause):
        if candidates.only_fixes(clause) or len(named := places.groups(clause)) != 1:
            return candidates.only_fixes(clause)
        first, last = named[0]["span"]
        return candidates.only_fixes((clause[:first] + clause[last:]).removeprefix("的"))

    return candidates.only_fixes(words) or (bool(said := clauses(words)) and all(map(stays, said)))


def staying_in_part(words):
    """``[{"said": "第2段别动", "only": ["own"]}]`` for "第2段原声别动": of these clips that sound alone is to stay.

    "第2段原声不改了" is for one request, and "第2段别动" is no part of a clip.
    """
    return apart_from_staying(words)[0]


def apart_from_staying(words):
    """``(the rows of staying_in_part, the other words)``. The music goes on under the clips beside it, so "第2段音乐别动"
    is left in the words as well: "整体降3dB" goes around it."""
    out, rest = [], []
    for clause in clauses(words):
        only, clips, sound, kind = read(clause) or (True, (), None, None)
        if only or not kind or not _STAYS.search(clause):
            rest.append(clause)
            continue
        plain = places.words({"places": [[n, n] for n in sorted(clips)], "but": False}) + "别动"
        named = ["speed"] if kind == "speed" else _WHAT_STAYS.get(answers.sound_named(sound), ["own", "over"])
        out.append({"said": plain, "only": named})
        rest += [clause] if named == ["music"] else []
    return out, ",".join(rest)


_STAYS = re.compile(r"(?:别|不要|不许|不用|不能)(?:再)?(?:动|碰)|保持|维持")


def beside_fixed(ops, clauses):
    """The changes for all of the piece as those of the clips that "第2段别动" does not fix, others as they are."""
    for read in filter(None, (_read(clause, None) for clause in clauses)):
        if any(parts.every_sound(op) or parts.all_but_music(op) for op in ops):
            left = taken_from(parts.apart(ops, parts.OWN, clip_by_clip=True), *read, fixes=True)
            ops = ops if left is None else left
    return ops


def taken_from(ops, only, clips, sound, kind, fixes=False):
    """What is left of the changes, or ``None`` when the words fit none of them or not surely. A clip that is fixed
    ("第2段别动") stays beside "整体降3dB", which is read without it then."""
    if fixes:
        ops = parts.beside_a_fixed_clip(ops)
    elif kind != "speed" and answers.sound_named(sound) in (None, "声音", "音量", "原声"):
        ops = parts.apart(ops, parts.OWN, clip_by_clip=True)  # "第2段不改了" of "整体降3dB"
    elif answers.sound_named(sound) == "旁白":
        ops = parts.apart(ops, parts.called("旁白"), clip_by_clip=True)
    out, held = [], False
    for op in ops:
        segment = op["params"].get("segment") or {}
        alike = kind in (None, "speed" if "speed" in op["params"] else "level") and of_that_sound(op, sound)
        if alike and segment.get("whole"):  # the music goes on under a clip that is not changed
            alike = None if parts.may_be_own(segment) else False
        if alike is None:
            return None
        if not alike:
            out += [] if only else [op]
            continue
        but, mine = reach.of(segment) or (False, None)
        if not but and _perhaps_of(op, clips):  # "第2段别动" beside it holds that clip back, see ``without``
            if only or kind or sound:
                return None
            out, held = [*out, op], True
            continue
        if mine is None or (only and reach.untold((but, mine), (False, clips))):
            return None
        if but:  # all but these: how many clips there are is for the plan compiler to know
            stays = clips - mine if only else mine | clips
        else:
            stays = mine & clips if only else mine - clips
        if stays == mine and (not but or not only):
            out.append(op)
        elif stays:
            out.append(narrowed(op, stays, but=but and not only))
    return out if held or (out != ops and (out or not only)) else None


def narrowed(op, clips, but=False):
    was = op["params"]["segment"]
    rows = sorted(clips, key=lambda n: (n < 0, n))  # "第1段、最后1段"
    return narrowed_to(op, {"places": [[n, n] for n in rows], "but": but, "noun": was.get("noun", "段")})


def narrowed_to(op, aim):
    """``op`` for the clips of ``aim`` alone, as ``places.read`` tells them: "后2段", "除了第2段"."""
    was = op["params"]["segment"]
    kept = {k: v for k, v in was.items() if k in (*answers.OF_A_PLACE, "over")} | same_again.beyond_words(op["params"])
    return dict(op, params=dict(op["params"], segment={**places.segment(aim, was.get("track")), **kept}))


def of_that_sound(op, sound):
    """Whether a change is one of the sound that is named; the sound of a clip itself is "原声" and "人声" as well.

    ``None`` where it is of other sounds too, as "整体降3dB" is, or where only the Work tells: "音轨 bed" is no "原声",
    but it may be the music, which "音轨 music" is.
    """
    if sound is None or sound in ("声音", "音量"):
        return True
    segment, named = op["params"].get("segment") or {}, answers.sound_named(sound)
    if track := segment.get("audio_id"):
        kinds = [kind for kind in ("music", "voice") if re.search(rules.TRACK_WORDS[kind], track)]
        if named == "原声" or len(kinds) != 1:
            return False if named == "原声" else None
        return (named == "音乐") == (kinds == ["music"])  # "音轨 music", "音轨 voice-b"
    if segment.get("whole") and segment.get("track") == "audio":
        out = segment.get("without") or {}
        voices = ("原声", "旁白", "人声") if _own_name(out) == "人声" else (_own_name(out),)
        return False if named in (*voices, "音乐" if out.get("music") else None) else None
    own = _own_name(segment)
    if own == "人声" and named in ("原声", "旁白"):
        return None
    return named in {None: ("原声", "人声"), "原声": ("原声", "人声"), "旁白": ("旁白", "人声")}.get(own, (own,))


def _own_name(segment):
    """The word for the sound that a segment names, ``None`` for a clip without one."""
    named = {"music": "音乐", "voice": "人声"}.get(segment.get("track"))
    return {True: "原声", False: "旁白"}.get(segment.get("own"), named)


def _without_the_asked(ops, segment):
    """The changes but the one that was asked about; ``None`` when that may be one of several."""
    left = [op for op in ops if not answers.same_aim(op, segment)]
    return left if len(left) == len(ops) - 1 else None
