"""Which clips a clause is about: "第2段和第3段", "第2到4段", "除了第2段", "第2段之后的", "每段".

``read`` takes normalized words ("第2段", not "第二段") and never settles for the number alone: what stands next
to it may turn it round ("第2段以外"), move it on ("第2段的下一段") or narrow it ("第2段最后1秒"). Words it does
not know make the place ``unread``, so that a compiler asks instead of changing the clip that happens to be named.

A segment of a task spec is ``{"index", "noun", "track"}`` when one clip is meant. Otherwise ``index`` is None and
it also has ``places`` (``[[first, last], ...]``, counted from the end when negative) with ``but`` (every clip
except these), or ``unread``, the words nobody could place.
"""

import re

from . import normalize as nz

_CLIP = r"(?:个?(?:片段|镜头|画面)|段落?)"
_NOUN = rf"(?:{_CLIP}|[个条首处句张])"
_N = r"(?:\d+(?![\d.:]*\d)|[一二两三四五六七八九])(?!\s*(?:dB|倍|秒|分|帧|%|[x×]))"
_EN = r"(?:clips?|segments?|segs?|parts?|shots?|sections?)"
_NTH = r"(?:first|second|third|fourth|fifth|last)"
_ITEM = re.compile(
    rf"(?P<edge>最后面?|末尾|结尾|开头|最前面)[的那第]*[1一]?(?P<edge_noun>{_CLIP}|个)"
    rf"|(?P<back>倒数)?第(?P<n>{_N})(?:\s*(?P<noun>{_NOUN}))?"
    rf"|(?:the\s+)?(?P<nth>{_NTH})(?:\s+(?P<nth_noun>{_EN}))?\b|(?P<en_noun>{_EN})\s*#?\s*(?P<en>{_N})"
    rf"|(?P<bare>{_N})(?:\s*(?P<bare_noun>{_CLIP}))?",  # "第1、2、3段"
    re.IGNORECASE,
)
_AND = r"\s*(?:、|和|跟|与|以及|及|还有|&|\+|\band\b)\s*"
_TO = r"\s*(?:到|至|~|-|–|\bto\b|\bthrough\b)\s*"
_LINK = re.compile(rf"(?P<to>{_TO})|{_AND}", re.IGNORECASE)
_LAST = re.compile(
    rf"(?:最后面?|倒数|末尾|结尾|后面?)[的这那]*(?P<n>{_N})\s*个?{_CLIP}|\b(?:the\s+)?last\s+(?P<en>\d+|two|three|four)\s+{_EN}\b",
    re.IGNORECASE,
)
_FRONT = re.compile(
    rf"(?:最前面?|开头|前面?|头)[的这那]*(?P<n>{_N})\s*个?{_CLIP}|\b(?:the\s+)?first\s+(?P<en>\d+|two|three|four)\s+{_EN}\b",
    re.IGNORECASE,
)
_EN_COUNT = {"two": 2, "three": 3, "four": 4}
_WHOLE = r"(?:每[1一]?个?|所有|全部|各个?|全体)"
_EVERY = re.compile(
    rf"每[1一]?{_CLIP}|(?:所有|全部|各个?|全体)的?{_CLIP}"
    rf"|\b(?:all|every|each)\s+(?:of\s+)?(?:the\s+)?{_EN}\b|\beverything(?=\s*,?\s*(?:except|but|other\s+than|excluding|apart|besides)\b)",
    re.IGNORECASE,
)
_ALL_OF_THEM = re.compile(rf"{_CLIP}(?=全部|统统|都)")
OTHERS = re.compile(
    r"其[他它余]|剩[下余]|别的|另外(?=的|几|所有)|\b(?:the\s+)?(?:rest|others?|remaining|everything\s+else)\b",
    re.IGNORECASE,
)

_BUT_BEFORE = re.compile(
    r"(?<![删去清移扣])除(?:了|去|开)?\s*$"
    r"|\b(?:except(?:\s+for)?|but|excluding|other\s+than|besides|apart\s+from)\s*(?:the\s+)?$",
    re.IGNORECASE,
)
_BUT_AFTER = re.compile(r"\s*的?(?:以外|之外|除外|外(?![景观套放部壳面边]))")
_FROM = re.compile(r"(?:从|自)\s*$|\bfrom\s+(?:the\s+)?$", re.IGNORECASE)
_UNTIL = re.compile(
    r"(?:(?:从|自)?(?:开头|片头|头|最前面?|一开始)|直)(?:到|至)\s*$|\b(?:up\s+to|until|till)\s+$", re.IGNORECASE
)
_THAN = re.compile(  # another place is meant, or one to compare with
    r"(?:(?<![看听感觉注意轮])[到至]|离|距|不是|(?<!比)如|像|比|跟|和|与|同|参考|参照|按照?|依照?|照着?)\s*$"
    r"|(?:不要|不许|(?<!能)不能|不用|先别|别)(?:再)?(?:动|改|碰|调|管)?\s*$|不(?:动|改|碰|调|管)\s*$"
    r"|\b(?:following|than|like|as|with|match(?:ing)?|not|don'?t\s+(?:touch|change))\s+(?:the\s+)?$"
    r"|\b(?:end|start|beginning|middle|half|part|rest|seconds?|minutes?)\s+of\s+(?:the\s+)?$",
    re.IGNORECASE,
)
_NOT_THIS_ONE = re.compile(r"都|全|其[他它余]|剩[下余]|别的|所有|每|各|统统|一律|^\s*(?:,|$)")
_REST_STAYS = re.compile(r"外\s+$")  # "除了第2段降3dB,其他别动" as one clause, with the words that keep the rest blank
_EN_SIDE = re.compile(r"\b(?P<way>after|before)\s+(?:the\s+)?$", re.IGNORECASE)
_TO_THE_END = r"(?:一直)?(?:到|至)(?:最后(?:[1一]个?段)?|结尾|片尾|末尾|结束)"
_ONWARDS = re.compile(  # the bare "第2段开始" may be where the clip begins
    rf"\s*(?:(?:开始|起)?\s*{_TO_THE_END}|(?:开始|起)往后|起|\bon(?:wards?)?\b(?!\s+the)|\band\s+(?:on|after|later)\b)",
    re.IGNORECASE,
)
_ONWARDS_FROM = re.compile(rf"\s*(?:开始|往后|(?:开始|起)?{_TO_THE_END})")  # with "从" before the place
_SIDE = re.compile(
    rf"\s*的?(?:之(?P<way>[后前])|(?P<loose>[后前])[面边头](?=的?(?:都|所有|全部|各|几|每|其|{_CLIP})))(?!\s*(?:了|的?\d))"
)
_NEXT = re.compile(rf"\s*的?(?:(?P<up>下|后)|(?P<down>上|前))(?:面|边)?的?(?:那?[1一]|那){_CLIP}")

# What may stand beside the place and is about the whole of it
_SPARE = re.compile(
    r"'s\b|\([^()]*\)|\"[^\"]*\"|[\s,:]+|其[他它余]|剩[下余]|别的|另外|所有|全部?|各个?|每[1一]?个?|几个?|整[个体]?|那些|片段|镜头|画面(?![和与跟及、])|段落?|1?个"
    r"|的|都|也|统统|一律|均|分别|再|还|要|想|需要|请|麻烦|帮我|给我|我|就|先|把|将|给|让|它|这|那|里面?|本身|统一|统1"
    r"|应该|应当|最好|可不可以|可以|能不能|能否|能|必须|得|该|继续|接着|往[上下]|向[上下]|最多|至少|大概|大约|约|差不多|尽量|真的|确实"
    r"|(?:说话|讲话|主持人|嘉宾|采访|受访者|[我你他她]们?)的?(?:声音?|音量)?|素材|内容|节奏"  # who speaks in it
    r"|(?:背景音乐|音乐|配乐|人声|原声|对白|旁白|解说|配音|口播|声音|音量|音频|响度|增益|播放|语速|速度|倍速|视频|画面|字幕)[和与跟及、]?"
    r"|(?![往以之后前上下外到至起开直接和与跟或除])[^,\d]{1,8}?(?:画面|镜头|片段)"  # what it shows: "第1段那只猫的画面"
    r"|听不(?:太|大)?(?:清楚?|见|到)了?(?=\s*(?:$|,))|听(?:起来|着|上去)|感觉|觉得|显得|好像|有1?[点些]|太|过于|偏|比较|实在|很|1?[点些](?=[吵响大小轻低高快慢])"
    r"|(?:大声|小声|拖沓|[吵响闷弱强拖])了?|[大小轻低高快慢长短]了?(?=\s*(?:$|,))"
    r"|[讲说念拍录唱]得(?=[^,]{1,8}(?:$|,))|(?:不[太够]?好|难听|无聊|平淡|[乱卡])了?(?=\s*(?:$|,))"
    r"|稍微?|稍稍|略微?|整体|单独|直接|适当|一起|同时|一下|现在|目前|只(?=\s*[降减调升提增加改变设把将])"
    r"|(?i:bgm|\b(?:volume|audio|sound|music|voice|speed|level|gain|is|are|too|a|bit|little|loud|quiet|fast|slow"
    rf"|please|by|about|around|roughly|the|its?|both|all|just|only|{_EN})\b)"
)
_CHANGE = re.compile(  # the change itself; what follows is its value
    r"[降减调升提增加压拉放变改设置换用按恢还]|以(?![后前上下内外])|成|为(?!止)|[到至]?\s*[-+]?\d|消音|静音"
    r"|慢动作|慢镜头|升格|快[放进]|[做弄搞]成|[多少]\s*\d"
    r"|[大小低高快慢轻响](?=\s*(?:[1一]?[点些]|声|放|到|至|成|为|了|[-+]?\d|,|$))"
    r"|(?i:\b(?:lower|raise|reduce|increase|boost|decrease|cut|turn|bring|down|up|set|make|change|speed|slow|play|to|at)\b)"
)
# A piece of a clip, or one part of its sound: a change of the clip reaches all of it
_PIECE = re.compile(
    r"[前后上下]半[段部]?|1半|(?:[前后头]|最后|最前|开头|开始|结尾)的?(?:几|\d+(?:\.\d+)?)\s*(?:秒|分|帧)"
    r"|\d+(?:\.\d+)?\s*(?:秒|分钟)|\d+:\d+|片[头尾]|开头|结尾|末尾|中间|尾巴|中段|后段|前段"
    r"|的(?:地方|部分|时候|那句|那里|那几)|那[句里会]"
    r"|[左右]声?道|[左右]边|[高中低]频|[高低]音(?!量)|背景(?:音(?!乐)|声)|环境[音声]|噪[音声]|杂音|底噪|风声|呼吸声?"
    r"|掌声|笑声|欢呼|音效|混响|回声|齿音|爆音"
    r"|\b(?:left|right)\s+channel\b|\b(?:first|last|second)\s+(?:half|\d+|few)\b|\b(?:bass|treble|noise)\b"
    r"|\b\d+\s*(?:s|sec|seconds?)\b",
    re.IGNORECASE,
)

# A clip that is told by what is in it or how it is: "说话的那段", "最吵的那段", but not "刚才改的那段"
_DESCRIBED = re.compile(
    r"(?<=[\u4e00-\u9fff])(?<![改调动降升减加过了])(?<!刚才)(?<!刚刚)(?<!之前)(?<!上面)的[这那]?[\d几些]*个?(?:段落?|片段|镜头)(?!都)"
)
# What a sentence about a place may begin with: "不过前2段再降1dB", "那最后1段太吵了", but not "那2段" or "那片段都"
OPENING = re.compile(
    r"\s*(?:(?:嗯|哦|噢|呃|只?不过|但是?|可是|只是|就是|其实|另外|还有|此外|然后|接着|对了|我?(?:觉得|感觉|认为)"
    r"|先|就|那么?(?=[第前后最头开末每各整全音配人原对旁解]|就是))\s*)+(?!\s*(?:\d|片段|镜头|画面))"
)
# What may stand before "每段" or "片段都" without saying that only some of them are meant
_NO_CHOICE = re.compile(
    rf"[\s:的和、]|(?:[这那本][1一]?[个条部支])?(?:视频|片子|影片|成片|作品|时间线|素材)|{_WHOLE}|里面?|[中上内在]|整[个体条]?"
    r"|请|麻烦|帮我?|我|你|要|想|需要|希望|先|再|还|就|也|都|继续|接着|然后|最后(?!面)|现在|目前|直接|一起|同时|统[1一]"
    r"|应该|应当|最好|必须|得|可不可以|可以|能不能|能否|能"
    r"|(?:[减调升提增加压拉放降][大小低高快慢轻响]?|[变改设置换用按恢还])(?![的了过])"
)
_ITS_SOUND = re.compile(
    r"背景音乐|音乐|配乐|人声|原声|对白|旁白|解说|配音|声音|音量|音频|响度|增益|播放|语速|速度|倍速|字幕|画面"
)


def _at(m):
    """``(clip number, noun)`` of one place; -1 is the last clip, -2 the one before it."""
    if m.group("edge"):
        return (1 if m.group("edge") in ("开头", "最前面") else -1), m.group("edge_noun")
    if m.group("nth"):
        return nz.EN_ORDINALS[m.group("nth").lower()], m.group("nth_noun") and "段"
    n = m.group("n") or m.group("en") or m.group("bare")
    n = int(n) if n.isdigit() else int(nz.CN_DIGITS[n])
    return -n if m.group("back") else n, m.group("noun") or m.group("bare_noun") or (m.group("en_noun") and "段")


def groups(text):
    """``[{"places": [[first, last], ...], "noun", "span"}]``: what "和", "、" and "到" join is one group.

    One of its places has a noun: "第2到4段" is a place, "第一，…" an order of work.
    """
    out, at = [], 0
    while at < len(text):
        m = _ITEM.search(text, at)
        if not m:
            break
        at = m.end()
        if m.group("bare"):
            continue
        n, noun = _at(m)
        places, end = [[n, n]], m.end()
        while (link := _LINK.match(text, end)) and (more := _ITEM.match(text, link.end())):
            n, own = _at(more)
            noun, end = noun or own, more.end()
            if link.group("to"):
                places[-1][1] = n
            else:
                places.append([n, n])
        if not noun and m.group("nth") and _BUT_BEFORE.search(text[: m.start()]):
            noun = "段"  # "every clip but the first"
        if noun:
            out.append({"places": places, "noun": noun, "span": (m.start(), end)})
            at = end
    return out


def _counted(text):
    """The groups that count from an end or take every clip: "前2段", "最后2段", "每段"."""
    out = []
    for pattern, ends in ((_FRONT, lambda n: [1, n]), (_LAST, lambda n: [-n, -1])):
        for m in pattern.finditer(text):
            said = (m.group("n") or m.group("en")).lower()
            n = int(said) if said.isdigit() else {**nz.CN_DIGITS, **_EN_COUNT}[said]
            if n > 1 or m.group(0).startswith("头"):  # "前1段" may be the one before
                out.append({"places": [ends(n)], "noun": "段", "span": m.span()})
    every = _EVERY if groups(text) else re.compile(f"{_EVERY.pattern}|{_ALL_OF_THEM.pattern}", re.IGNORECASE)
    return out or [{"places": [[1, -1]], "noun": "段", "span": m.span()} for m in every.finditer(text)]


def all_groups(words):
    """All that ``groups`` finds, and "前2段", "后2段" and "每段" too, but not the "段都" of "其他段都"."""
    counted = [] if OTHERS.search(words) else _counted(words)
    return sorted([*groups(words), *counted], key=lambda g: g["span"])


def one_by_one(clause):
    """ "前2段别动" as "第1段、第2段别动", "第2段到第4段别动" and "后2段别动" too: each of a few clips by its number."""
    found = groups(clause) or _counted(clause)
    rows = found[0]["places"] if len(found) == 1 else []
    if not any(first != last for first, last in rows) or not all((first > 0) == (last > 0) for first, last in rows):
        return clause
    clips = [[n, n] for first, last in rows for n in range(first, last + 1)]
    start, end = found[0]["span"]
    told = words({"places": clips, "but": False, "noun": found[0]["noun"]})
    return clause[:start] + told + clause[end:] if 0 < len(clips) < 10 else clause


def _some_of_them(clause, group):
    """Whether words before "每段", "前2段" or "片段都" pick some of the clips: "选中的片段都", "有人说话的每段".

    Which ones those are is not known here. English says it after the noun, where ``_all_read`` sees it.
    """
    start, end = group["span"]
    before = re.split(r"[,;。!?把将给让]|对(?![白话])", clause[:start])[-1]
    opening = OPENING.match(clause, start - len(before))  # "不过前2段" of "好,不过前2段再降1dB"
    before = _NO_CHOICE.sub("", clause[opening.end() : start] if opening and opening.end() <= start else before)
    if not re.match(_CLIP, clause[start:end]):  # "音乐每段都降", but "音乐片段都降" may be some of them
        before = _ITS_SOUND.sub("", before)
    return bool(re.search(r"[\u4e00-\u9fff]", before))


def _related(clause, group):
    """``(places, but, span)`` once the words beside the group are taken in; ``span`` is all that was read.

    ``None`` when they point somewhere this cannot name.
    """
    (start, end), places = group["span"], group["places"]
    before, after = clause[:start], clause[end:]
    (first, first_end), (_, last), one = places[0], places[-1], len(places) == 1

    def read_as(places, *, but=False, ahead=None, behind=None):
        return places, but, (ahead.start() if ahead else start, end + (behind.end() if behind else 0))

    outside = _BUT_AFTER.match(after)
    if ahead := _BUT_BEFORE.search(before):
        if not outside and _REST_STAYS.search(after):
            return read_as(places, ahead=ahead)
        return (
            read_as(places, but=True, ahead=ahead, behind=outside) if outside or _meant_for_all(clause, end) else None
        )
    if outside:
        return read_as(places, but=True, behind=outside)
    if ahead := _FROM.search(before):
        behind = _ONWARDS_FROM.match(after) or _ONWARDS.match(after)
        if one and first != first_end:
            return read_as(places, ahead=ahead)  # "从第2段到第4段"
        return read_as([[first, -1]], ahead=ahead, behind=behind) if behind and one else None
    if ahead := _UNTIL.search(before):
        return read_as([[1, last]], ahead=ahead, behind=re.match(r"\s*为止", after)) if one else None
    if _THAN.search(before):
        return None
    if not one:
        return read_as(places)
    if ahead := _EN_SIDE.search(before):
        later = ahead.group("way").lower() == "after"
        return read_as([[last + 1, -1]] if later else [[1, first - 1]], ahead=ahead)
    if behind := _NEXT.match(after):
        n = last + 1 if behind.group("up") else first - 1
        return read_as([[n, n]], behind=behind) if n else None
    if behind := _SIDE.match(after):
        later = "后" in (behind.group("way"), behind.group("loose"))
        return read_as([[last + 1, -1]] if later else [[1, first - 1]], behind=behind)
    if behind := _ONWARDS.match(after):
        return read_as([[first, -1]], behind=behind)
    return read_as(places)


def _meant_for_all(clause, end):
    return bool(_NOT_THIS_ONE.search(clause[end:]) or _counted(clause[:end]) or OTHERS.search(clause[:end]))


def _all_read(after):
    """Whether what stands between the place and its change is about the whole clip, and nothing else is."""
    at = 0
    while at < len(after) and not _CHANGE.match(after, at):
        m = _SPARE.match(after, at)
        if not m:
            return False
        at = m.end()
    return True


_THERE = re.compile(r"那(?:里|儿|边|处)|这(?:里|儿|边)|处")


def _said(places, excluded, noun):
    return {"places": [list(p) for p in places], "but": excluded, "noun": noun}


def read(clause, also=()):
    """What ``clause`` changes: ``{"places": [[first, last], ...], "but": bool, "noun"}``, ``{"unread": words}``
    or ``None`` when it names no place. A place may count from the end (-1); ``but`` is every clip except these.

    ``also`` are the places the rest of the request names: "其他段" are the clips without them.
    """
    found, others, unread = groups(clause), OTHERS.search(clause), {"unread": clause.strip()}
    every = [g for g in _counted(clause) if not any(_meet(g, f) for f in found)]
    if not found and not every:
        if not others:
            return None
        whole = also and _all_read(clause[others.end() :]) and not _PIECE.search(clause)
        return _said(also, True, "段") if whole else unread
    if len(found) > 1 or len(every) > 1:
        return unread
    group = (found or every)[0]
    related = _related(clause, group)
    if related is None:
        return unread
    places, excluded, (start, end) = related
    if there := _THERE.match(clause, end):
        end = there.end()  # "音乐在第2段那里降3dB"
    if (others or (found and every)) and not excluded:
        return unread  # "第2段和其他段": which are the others?
    if excluded and any(g["places"] != [[1, -1]] for g in every):
        return unread  # "前3段,除了第2段"
    left = clause[:start] + " " * (end - start) + clause[end:]
    if any(_some_of_them(left[: g["span"][0]] + clause[slice(*g["span"])], g) for g in every):
        return unread
    if not all(_all_read(left[g["span"][1] :]) for g in [group, *every]) or _PIECE.search(left):
        return unread
    return _said(places, excluded, group["noun"])


_ONLY_A_PLACE = re.compile(r"[\s,的和、也都把将对是呢吧]*")


def _named_alone(clause):
    """Whether the clause is a place and nothing else: "第3段" in "第2段降3dB,第3段", "前两段"."""
    left, found = clause, groups(clause)
    found += [g for g in _counted(clause) if not any(_meet(g, f) for f in found)]
    for g in sorted(found, key=lambda g: g["span"], reverse=True):
        left = left[: g["span"][0]] + "," + left[g["span"][1] :]
    return left != clause and bool(_ONLY_A_PLACE.fullmatch(left))


_BESIDE = re.compile(r"[\s,的和、也都把将对是呢吧这那些里先就还有]*")
_JOINED = re.compile(rf"{_AND}$", re.IGNORECASE)
_SOME_CLIPS = re.compile(  # "选中的片段", "那几段"; the bare "镜头" is a kind of thing
    rf".(?:片段|镜头)$|(?:[几\d]|[这那]些)个?段$|^[这那][1一]?个?段$|段的?往[后前]|\b(?:these|those|selected)\b.*\b{_EN}$",
    re.IGNORECASE,
)


def named(words):
    """``{"places", "but"}`` for words that say which clips and nothing else, whatever is then said about them:
    "最后2段", "第2段之后的", "第1段和最后2段", "除了第2段以外的各段". For a part of a clip it is that clip, with
    ``part``. ``{"unread": words}`` when they are about clips that cannot be told ("选中的片段"), ``None`` when they
    name none or are about something of them ("第2段的时长").
    """
    words = words.strip().replace("个画面", "个片段")
    unread = {"unread": words} if _SOME_CLIPS.search(re.sub(r"的?(?:以外|之外|外)?$", "", words)) else None
    text = re.sub(r"(?<=段)的?以(?=[后前])", "之", words)
    text += " 都" if words.isascii() else "都"  # "第2段后面都" is all that follow it
    found = groups(text)
    counted = [g for g in _counted(text) if not any(_meet(g, f) for f in found)]
    if not found and (not counted or re.fullmatch(_CLIP, words)):
        return unread
    out, but, left = [], False, text
    for g in sorted([*found, *counted], key=lambda g: g["span"]):
        start = g["span"][0]
        if out and (link := _JOINED.search(left[:start])):  # "第1段和最后2段": no "like the last two"
            left = left[: link.start()] + "," * (start - link.start()) + left[start:]
        related = _related(left, g)
        if related is None:
            return unread
        places, excluded, (start, end) = related
        if g in counted and _some_of_them(" " * start + left[start:] if excluded else left, g):
            return unread
        if excluded:
            but, out = True, []  # "除了第2段以外的各段": the clips are all but these
        left = left[:start] + " " * (end - start) + left[end:]
        out += places if excluded or not but else []
    every = any(g["places"] == [[1, -1]] for g in counted)
    if (but and len(found) > 1) or (every and found and not but):
        return unread
    if not _BESIDE.fullmatch(left):
        part = len(found) == 1 and not counted and not but and _BESIDE.fullmatch(_PIECE.sub("", left))
        return {"places": out, "but": False, "part": True} if part else unread
    return {"places": out, "but": but}


def among(aim, count):
    """The positions of ``named`` places among ``count`` clips, also those that are not there, like the 5th of 3."""
    out = set()
    for first, last in aim["places"]:
        first, last = (n if n >= 0 else count + 1 + n for n in (first, last))
        out |= set(range(first, last + 1))
    return sorted(set(range(1, count + 1)) - out if aim["but"] else out)


def _meet(one, other):
    return one["span"][0] < other["span"][1] and other["span"][0] < one["span"][1]


def names_a_clip(words):
    """Whether the words name a clip, several, the others, or a part of one: anything but the whole piece."""
    return bool(groups(words) or _counted(words) or OTHERS.search(words) or _PIECE.search(words))


def describes_a_clip(words):
    """Whether they tell which clip by what is in it, "说话的那段": the program can not know which one it is."""
    return bool(_DESCRIBED.search(words))


def blanked(words):
    """``words`` with what says which clips left blank: "除了第2段，其他小声一点" keeps "小声一点"."""
    for g in sorted([*groups(words), *_counted(words)], key=lambda g: g["span"], reverse=True):
        start, end = g["span"]
        words = words[:start] + " " * (end - start) + words[end:]
    return OTHERS.sub(" ", re.sub(r"除了|除开|除去|以外|之外|外(?=其|别的|剩|都|的)", " ", words))


def takes_out(clause):
    """Whether the clause only takes a place out of what the others say: "除了第2段", "第2段除外"."""
    found = groups(clause)
    if len(found) != 1:
        return False
    (start, end) = found[0]["span"]
    ahead, behind = _BUT_BEFORE.search(clause[:start]), _BUT_AFTER.match(clause[end:])
    left = clause[: ahead.start() if ahead else start] + "," + clause[end + (behind.end() if behind else 0) :]
    return bool(ahead or behind) and bool(_ONLY_A_PLACE.fullmatch(left))


def named_only(text):
    """What ``read`` makes of words that are a place and nothing else ("第3段", "除了第1段"), or ``None``."""
    aim = read(text) if _named_alone(text) or takes_out(text) else None
    return aim if aim and "unread" not in aim else None


def _named_in(clause, kept):
    """The places one clause names for "其他段" in another one, or ``None`` when it is not plain to read."""
    if not (found := groups(clause)):
        return None if _counted(clause) and not kept else []
    if kept == "partly":
        return None  # "第2段音乐别动,其他的降3dB": the other clips, or the other sounds?
    said = {"places": [p for g in found for p in g["places"]]} if kept else read(clause)
    return None if "unread" in said or said.get("but") else said["places"]


def _of_the_rest(named, i):
    """The places the clauses other than ``i`` name, or ``None`` when one of them is not plain to read."""
    out = []
    for places in (*named[:i], *named[i + 1 :]):
        if places is None:
            return None
        out += [p for p in places if p not in out]
    return out


def counts_all(clause):
    """Whether a clause names every clip: "每段降3dB"."""
    return any(place["places"] == [[1, -1]] for place in _counted(clause))


def aims(parts, asks, kept, beside=None):
    """``{clause number: what it changes}`` for the clauses that ``asks`` marks, each read as ``read`` does.

    ``parts`` are the clauses of a request and ``kept`` marks those that say what stays as it is, "partly" when
    that is not a place alone. The clauses around a change may name its place ("第2段太吵,降3dB") or take one out of it
    ("都降3dB,除了第2段"); ``beside`` has those that do not, by the clause of the change.
    """
    out, wanted = {}, [i for i, ask in enumerate(asks) if ask]
    own = {i: bool(groups(parts[i])) for i in wanted}
    named = [_named_in(clause, stays) for clause, stays in zip(parts, kept, strict=True)] if wanted else []
    for n, i in enumerate(wanted):
        before, after = wanted[n - 1] if n else None, wanted[n + 1] if n + 1 < len(wanted) else None
        no_place = (beside or {}).get(i, ())
        lead = [k for k in range(0 if before is None else before + 1, i) if not kept[k] and k not in no_place]
        trail = [k for k in range(i + 1, len(parts) if after is None else after) if not kept[k] and k not in no_place]
        also = _of_the_rest(named, i) or ()
        if own[i]:
            # what lies between two changes goes with the one that names no place itself
            lead = lead if before is None or own[before] else []
            trail = trail if after is None or own[after] else []
            loose = [k for k in (*lead, *trail) if _named_alone(parts[k]) or takes_out(parts[k])]
            whole = ",".join(parts[k] for k in sorted([*loose, i]))
            out[i] = {"unread": whole.strip()} if loose else read(parts[i], also)
            continue
        trail = [k for k in trail if groups(parts[k])]
        out[i] = read(",".join(parts[k] for k in [*lead, i, *trail]), also)
    fixed = [clause for k, clause in enumerate(parts) if kept[k] is True and "除" not in clause]
    stay = [p for clause in fixed for g in groups(clause) for p in g["places"]]
    alone = all(first == last > 0 for first, last in stay)
    return {i: _without(aim, stay) if aim and stay and alone else aim for i, aim in out.items()}


def _without(aim, stay):
    """``aim`` without the clips that stay as they are: "每段降3dB,但第2段别动" changes the others.

    Only a stretch of clips gives some up. "第2段降3dB,第2段别动" says two things, which is for the user to settle.
    """
    if "unread" in aim or aim["but"]:
        return aim
    if aim["places"] == [[1, -1]]:
        return {**aim, "places": stay, "but": True}
    out, off = [], {first for first, _ in stay}
    for first, last in aim["places"]:
        if not isinstance(first, int) or not 0 < first < last:
            out.append([first, last])
            continue
        left = [n for n in range(first, last + 1) if n not in off]
        out += [[n, n] for n in left] if len(left) <= last - first else [[first, last]]
    return {**aim, "places": out} if out else aim


def segment(aim, track):
    """The segment of a task spec for what ``read`` made of a clause."""
    if "unread" in aim:
        return {"index": None, "noun": "段", "track": track, "unread": aim["unread"]}
    (first, last), *more = aim["places"]
    if first == last and not more and not aim["but"]:
        return {"index": first, "noun": aim["noun"], "track": track}
    return {"index": None, "noun": aim["noun"], "track": track, "places": aim["places"], "but": aim["but"]}


def where(segment):
    """What tells one segment from another, whatever it is called: a clip number, or all that is said of several."""
    if not segment or segment.get("index") is not None:
        return (segment or {}).get("index")
    if "places" in segment:
        return "but" if segment["but"] else "of", tuple(tuple(p) for p in segment["places"])
    if segment.get("whole"):
        return "whole"
    return ("unread", segment["unread"]) if "unread" in segment else None


def positions(segment, count):
    """The clips a segment is, counted from 1 among ``count``; ``None`` when they are not all there or none is."""
    index, out = segment.get("index"), set()
    for first, last in segment.get("places") or [[index, index]]:
        if not isinstance(first, int):
            return None
        # one after the last clip and one before the first are 0: nothing is there
        first, last = first + (count + 1 if first <= 0 else 0), last + (count + 1 if last < 0 else 0)
        if not 1 <= first <= last <= count:
            return None
        out |= set(range(first, last + 1))
    return sorted(set(range(1, count + 1)) - out if segment.get("but") else out) or None


def words(segment):
    """A segment as words that read back as the same one: "第1段", "第2段、第3段", "除了第2段以外的各段"."""

    def name(n):
        return f"第{n}段" if n > 0 else "最后一段" if n == -1 else f"倒数第{-n}段"

    if "unread" in (segment or {}):
        return segment["unread"]
    if "whole" in (segment or {}):
        return "每一段"
    if "all" in (segment or {}):
        return "整体"
    index, rows = (segment or {}).get("index") or 1, []
    for first, last in (segment or {}).get("places") or [[index, index]]:
        if [first, last] == [1, -1]:
            rows.append("每一段")
        else:
            rows.append(name(first) if first == last else f"{name(first)}到{name(last)}")
    return f"除了{'、'.join(rows)}以外的各段" if (segment or {}).get("but") else "、".join(rows)


def names_a_piece(words):
    """Whether the words are about a part of a clip or one of its sounds: "第2段最后1秒", "第2段狗叫的声音"."""
    return bool(_PIECE.search(words) or re.search(r"段[^\s,\d]{2,8}的声音", words))
