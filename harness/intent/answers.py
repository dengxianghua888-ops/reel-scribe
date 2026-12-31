"""A short answer to what the compiler asked about a change of sound or speed: "原声", "第3段", "6dB", "可以".

The request before is said again with the answer in it ("第3段原声降3dB"), so that the same rules read both. Only a
request nobody has done yet can be completed, and only by words that are such an answer and nothing else.

``asked`` maps answers to what they mean, as the compiler gives them (``CompileError.answers``): ``yes``, ``anyway``
("仍然要设成 -6 dB 吗？", where nothing but a yes or a value will do), ``together`` ("整段一起改"), ``both``
("两条都改") or a word of the question ("原声", "第1条"), each to the words for what is to change, or to several such.
``tracks`` does so for the ids of the tracks it names, which may be any word: an answer that is one of them and means
something else as well is asked about again. ``of`` are the sounds a yes may repeat ("好，整条音乐一起改"), those of
what it means otherwise: "整段声音一起改" is no yes to "要整条音乐一起改吗？". With ``places`` the question was which
clips to leave alone.
"""

import re

from harness.intent import normalize as nz
from harness.intent import agreement, alone, places, rules
from harness.plan import candidates

OF_A_PLACE = ("track", "own", "audio_id", "alone")  # what of a clip a segment is about
_IN_PART = {"own": "原声", "over": "旁白", "music": "音乐", "speed": "速度"}  # what alone stays of a clip
FREES = "可以动了"  # what an answer means when it frees something instead of completing the request
_NO = re.compile(r"不(?!过)|别|没(?!问题)|算了|(?i:\b(?:no|not|don'?t)\b)")
# "不，只改原声", "音乐不动，改原声": a no, with what to do instead after it
_INSTEAD = re.compile(
    r"(?:(?:不(?:是|要|用|用了|行|对)?|别)(?:[动改变])?(?P<this>声音|音乐|旁白|原声|人声)?|"
    r"(?P<that>声音|音乐|旁白|原声|人声)(?:先|就|都)?(?:不动|别动|不改|别改|不变|不要动))[,\s]+"
)
# "原声不动", "别动原声": beside an answer it goes on being so
_STAYS = re.compile(
    r"(?:但是?|不过|[,\s])*(?:(?P<that>声音|音乐|旁白|原声|人声)(?:先|就|都)?(?:不动|别动|不改|别改|不变|不要动)"
    r"|(?:先?别|先?不要?)(?:动|改)(?P<this>声音|音乐|旁白|原声|人声))"
)
_LEAD_IN = re.compile(
    r"(?:那|还有|再加上|不过|但|就|还是|先|应该|我|你|要|想|改|用|按|选|换|动|只|是|成|到|为|好的?|行|嗯|可以|没问题|对|[,\s])*"
)
_LET_GO = re.compile(
    r"(?:[吧啊呀了哦呢的也]|[1一]样|[这那]样|要|就好|就行|即可|也行|也可以|也好|那?(?<!第)(?<!第\d)[1一]?[条个种]|[1一]起|[都全]|改|变速?|降|调|动|[,.!\s])*$"
)
_YES = re.compile(r"好|行|可以|没问题|嗯|是|对|要|同意|确认|确定|(?i:\b(?:ok|okay|yes|sure)\b)")
_TOGETHER = re.compile(r"[1一]起|整[条首段个体]|都|全部|(?i:\b(?:together|both|all)\b)")
_OF_THE_WORK = re.compile(r"整(?:体|片|个(?:视频|片子|影片|作品|成片))|全[片程]|从头到尾")
_OF_A_YES = re.compile(
    r"没问题|可以|同意|确认|确定|不过|但是?|就?这样|整[条首段个体]|全部|[1一]起|声音|音乐|旁白|原声|人声|画面|变速"
    r"|仍然|仍旧?|照样|还是要|[那就也都只好行嗯是对要改变降升调动的吧啊呀了哦]|(?i:\b(?:ok|okay|yes|sure|please|together|both|all)\b)|[\W_]"
)
_DECLINES = re.compile(r"(?:不(?:是|要|用|用了|行|了)?|算了|(?i:no))[吧啊呀了哦\s]*")
_AGREE = ("yes", "anyway", "together", "both", "of")
_NO_WORD = (*_AGREE, "places", "tracks", "value")  # what the compiler calls an answer, not what one is
_BOTH = re.compile(
    r"(?:(?P<count>[2-9两])|几|所有)?[条个种]?声?音?都(?:想?要|选|改|变|降|升|调|动)?(?:[吧啊了呀的\s])*"
    r"|(?i:both(?: of (?:them|these))?)"
)
NAMED = re.compile(r"声音|音乐|旁白|原声|人声|画面")
_WIDE = {"声音": ["原声", "旁白", "音乐"], "人声": ["原声", "旁白"]}
_SOUNDS = {"原声": "原声", "旁白|配音|解说|画外音": "旁白", "背景音乐|音乐|配乐|(?i:bgm)": "音乐", "声音|音量": "声音"}
_TOO = re.compile(r"也(?!可以|行|好|没)|还有|再加上")  # "第3段也降": the place joins the one before
_STEPS = re.compile(r"再|更|又")  # goes on from a value, which "第2段改成2倍速" does not
_HEARD = re.compile(r"声|音|旁白|配乐|(?i:bgm)")
_BUT = re.compile(r"除|以外|之外|不(?:含|包括|算)|(?i:\b(?:except|but|without)\b)")  # the sound it names is left out
_EVERY = re.compile(r"全部|全都|所有|都[改要]?|统[1一]|每[1一]?段|(?:所有|全部)的?片段")
ALL_OF_IT = re.compile(  # "整体", "整个视频": the answer to "要改的是哪几段"
    r"(?:整体|全片|整[个条部片]的?(?:视频|片子|影片|作品|成片)?|视频|成片)的?(?:声音|音量|速度)?(?:都要?|全都要?)?"
)
_VALUE = re.compile(
    r"(?:音量|速度|[调设改变降升加减提压拉放]|[高低大小快慢]|成|到|为|掉|[1一]共|[+-]|\s)*"
    r"\d+(?:\.\d+)?\s*(?:dB|倍速?|[x×](?![a-z]))"
)


_BITS = ("小一点", "大一点")


def aim(segment, sound=None):
    """The words for a segment, or ``""`` when none is known; ``sound`` stands in for the one it names."""
    segment = segment or {}
    if sound is None:
        if "unread" in segment:  # "第2段音乐临时降3dB": all of the music is more than was asked for
            return ""
        sound = {"music": "音乐", "voice": "人声"}.get(segment.get("track"), "")
        sound = {True: "原声", False: "旁白"}.get(segment.get("own"), sound)
        if segment.get("audio_id"):
            return (places.words(segment) if has_a_place(segment) else "") + rules.track_named(segment["audio_id"])
        if segment.get("without"):
            return f"除了{aim(segment['without'])}{'和音乐' if segment['without'].get('music') else ''}以外的整体声音"
        if segment.get("whole") and not sound:
            return "整体声音"
        if has_a_place(segment):
            sound = "字幕" if segment.get("track") == "captions" else sound
            sound = sound if alone.called(segment) is None else alone.called(segment)
    if segment.get("whole"):
        return f"整条{sound}"
    return places.words(segment) + sound if has_a_place(segment) else sound


def has_a_place(segment):
    return bool(segment.get("index")) or "places" in segment


_OVER = {"more": "再", "instead": "改成"}  # beside a change that may be of the same clip, see ``rules._over_another``


def _change(op):
    """The words for the value of an operation, or ``None`` when it has none."""
    params = op["params"]
    over = (params.get("segment") or {}).get("over")
    if op["rule"] == "op.level" and abs(params["gain_db"]) == rules.LEVEL_STEP:  # no more was added to it
        return _BITS[params["gain_db"] > 0]
    if "gain_db" in params:
        return f"{_OVER.get(over, '')}{'升' if params['gain_db'] > 0 else '降'}{abs(params['gain_db']):g}dB"
    if "gain_to_db" in params:
        level = params["gain_to_db"]
        return f"{'单独把' if over else ''}音量设为{'+' if level > 0 else ''}{level:g}dB"  # without its sign no level is read
    return f"{'单独' if over else ''}改成{params['speed']:g}倍速" if "speed" in params else None


def amount(params):
    """The value of an intent as words of a request: "降3dB"; ``None`` when it has none."""
    return _change({"rule": "op.gain", "params": params})


def request(params):
    """The change of an intent as words of a request: "第2段音乐降3dB"; ``None`` when they cannot be put so."""
    where, what = aim(params.get("segment")), amount(params)
    return where + what if where and what else None


def _value(words, query, ops, way=None):
    """``(the words for the value an answer gives, the rest of it)``; a bare "6dB" goes the way the request went, which
    is ``way`` where a level was set."""
    found = _VALUE.search(words)
    if not found:
        return None, words
    rest = words[: found.start()] + "," + words[found.end() :]
    (op, *more) = rules.explicit_ops(rules.default_rules(), nz.analyze("第1段 " + found.group(0)), materials=0) or [
        None
    ]
    if op and not more and op["complete"]:
        unset = not any({"gain_db", "gain_to_db"} & set(op["params"]) for op in ops)
        if "gain_db" in op["params"] and unset and nz.level_without_sign(nz.spoken(query)):
            op = {"rule": op["rule"], "params": {"gain_to_db": op["params"]["gain_db"]}}  # "-6dB" after "降到6dB"
        return _change(op), rest
    level = re.search(r"(?<![-\d.])(\d+(?:\.\d+)?)\s*dB", found.group(0))
    ways = {value > 0 for value, _ in nz.analyze(query)["gains_db"]}
    ways |= {op["params"]["gain_db"] > 0 for op in ops if "gain_db" in op["params"]} | (
        {way == "up"} if way in ("up", "down") else set()
    )
    if level and "-" not in found.group(0) and len(ways) == 1:
        return f"{'升' if ways.pop() else '降'}{float(level.group(1)):g}dB", rest
    return None, words


def _core(words):
    return _LET_GO.sub("", words[_LEAD_IN.match(words).end() :]).strip()


def _left_alone(said, ops):
    """The request again with the clips an answer names left alone: "第2段" after "“选中的片段别动”是哪几段？"."""
    named = places.named_only(_core(re.sub(r"(?:都|也)*(?:别|不要|不能|不)(?:再)?(?:动|改|变)", "", said)))
    changes = [(aim(op["params"].get("segment")), _change(op)) for op in ops]
    if not named or any(not where or not what for where, what in changes):
        return None
    return ",".join([places.words(places.segment(named, None)) + "别动", *(where + what for where, what in changes)])


def _kept(said):
    """``(the rest of an answer, the clauses that leave a sound alone)``: "原声不动，改音轨", "改音轨，原声别动"."""
    rest, kept = [], []
    for clause, _ in rules.clauses(said):
        if stays := _STAYS.fullmatch(clause.strip()):
            kept.append(f"{stays['that'] or stays['this']}别动")
        elif candidates.only_fixes(clause):
            kept.append(clause.strip())
        else:
            rest.append(clause)
    return (",".join(rest), kept) if rest and kept else (said, [])


def _at_odds(kept, freed):
    """Whether an answer leaves alone what it lets change: "原声不动，好的" to "原声可以动的话……"."""

    def sounds(words):
        return {one for name in NAMED.findall(words) for one in _WIDE.get(name, [name])}

    names = freed[: -len(FREES)].split("和")
    return any(sounds(freed) & sounds(clause) or any(name in clause for name in names) for clause in kept)


def _aimed(words, segment, asked):
    """``(what an answer says is to change, how it says so)``: "asked", "place" or "sound"; ``(None, None)``."""
    core = _core(words)
    track, by_id = _track(words, core, asked.get("tracks") or {})
    if by_id:
        return track, "asked"
    means, how = _meant(words, core, segment, asked)
    if track is None:
        return means, how
    return (track, "asked") if how != "asked" or means == track else (None, None)  # "both" may be a track, or both


def _called(named, words):
    """What one of ``words`` stands for, or ``None``; "Music" and "music" may be two."""
    for alike in (str, str.lower):
        for name, means in named.items():
            if alike(nz.spoken(name)) in map(alike, words - {""}):
                return means
    return None


def _track(words, core, tracks):
    """``(the track an answer names by its id, whether it calls it a track as the question does: "音轨 旁白")``."""
    by_id = {found[1] for one in (core, words) if (found := re.match(r"音轨[\s\"“]*(?=\S)(.+?)[\s\"”]*$", one))}
    by_id |= {re.sub(r"[\s\"”]*[那这][1一]?[条个][吧啊呀]?$", "", one) for one in by_id}  # "音轨 都改 那条"
    if means := _called(tracks, by_id):
        return means, True
    return _called(tracks, {core, words}), False


def _meant(words, core, segment, asked):
    """``_aimed`` for the words of an answer that are no id of a track."""
    if "both" in asked and (every := _BOTH.fullmatch(words[_LEAD_IN.match(words).end() :])):
        count = every["count"] and int(every["count"].replace("两", "2"))
        if count in (None, len(asked["both"])):
            return asked["both"], "asked"
        tracks = [one for one in asked["both"] if one != asked.get("原声")]  # "两条都改" beside the clips' own sound
        return (tracks, "asked") if count == len(tracks) else (None, None)
    called = {core, words, re.sub(r"^音轨\s*(?=\S)", "", core)}  # "音轨 旁白" where no track is called so
    if means := _called({k: v for k, v in asked.items() if k not in _NO_WORD}, called):
        return means, "asked"
    if asked.get("tracks") and re.fullmatch(r"第\d+[条个]", core):
        return None, None  # "第2条" where there is one track is no clip
    plain = not _NO.search(words) and "?" not in words and not _OF_A_YES.sub("", words)
    plain_yes = _YES.search(words) or _TOGETHER.search(words)
    for reply, says in (("together", _TOGETHER.search(words)), ("yes", plain_yes), ("anyway", plain_yes)):
        repeats = set(NAMED.findall(words)) <= set(NAMED.findall(asked.get("of") or asked.get(reply, "")))
        if plain and says and repeats and reply in asked:
            return asked[reply], "asked"
    if _NO.search(words):
        return None, None
    named = places.named_only(re.sub(r"整个?(?=第)|整段", "", core))
    if named:
        known = ("alone",) if _BUT.search(segment.get("unread", "")) else OF_A_PLACE
        kept = {k: segment[k] for k in known if k in segment}
        return aim({**places.segment(named, None), **kept}), "place"
    open_to_all = not aim(segment) or "unread" in segment or segment.get("all")  # "都改" to "各段现在的倍速不一样"
    if _EVERY.fullmatch(core or words.strip(" ,")) and open_to_all:
        return "每一段" + (alone.called(segment) or ""), "place"
    if "unread" in segment and ALL_OF_IT.fullmatch(core or words.strip(" ,")):
        return "整体" if "倍" in segment["unread"] else "整体声音", "place"
    for names, sound in _SOUNDS.items():
        if re.fullmatch(rf"(?:整[条首段])?的?(?:{names})", core):
            return aim({"whole": True} if re.match("整[条首]", core) else segment, sound), "sound"
    return None, None


def same_aim(op, segment):
    """Whether a change is of this place and this sound."""
    mine, segment = op["params"].get("segment") or {}, segment or {}
    same = all(mine.get(k) == segment.get(k) for k in (*OF_A_PLACE, "without"))
    return same and places.where(mine) == places.where(segment)


def whose(segment):
    """Which sound of its place a segment is about. "第2段", "第2段音量" and "第2段原声" are all the clip's own one."""
    track, by_id = segment.get("track"), segment.get("audio_id")
    if not segment.get("whole") and not by_id and (track in (None, "audio") or segment.get("own") is True):
        return "own", segment.get("alone")
    left_out = segment.get("without")  # "除了音乐整体再降1dB" is not of all that "整体降3dB" is of
    return (*(segment.get(k) for k in OF_A_PLACE), *(sorted(map(str, left_out.items())) if left_out else ()))


def kind_of(params):
    """What a change is of, for ``but_for`` of a clip that is held: "speed", "own", "music", "voice:True"."""
    if "speed" in params:
        return "speed"
    return ":".join(str(told) for told in whose(params.get("segment") or {}) if told is not None)


def plain_changes(found, asked=()):
    """Whether a request asked for changes of sound or speed and nothing else, which saying it again would lose."""
    ops = found["explicit_ops"]
    beyond = [c for c in found["free_clauses"] if "places" not in asked or not candidates.unplaced(c)]
    return bool(ops) and all(op["rule"] in rules._OVER_CLIPS for op in ops) and not beyond


def says_yes(words):
    """Whether the words are a yes to a question and nothing else."""
    return bool(_YES.search(words)) and not _NO.search(words) and not _OF_A_YES.sub("", words)


def beside_a_yes(answer):
    """``(whether an answer agrees beside something else, the rest of it)``: "可以,第3段降6dB", "不要,第3段降6dB"."""
    clauses = [clause.strip() for clause, _ in rules.clauses(nz.spoken(answer))]
    agrees = [clause for clause in clauses if says_yes(clause)]
    rest = [c for c in clauses if c not in agrees and not _DECLINES.fullmatch(c)]
    return bool(agrees and rest), ",".join(rest)


def in_its_place(query, answer, segment=None):
    """The request with what an answer says of one of its own places, or ``None`` when that is no such answer.

    "第2段改成2倍速" after "第1段降3dB,第2段改成3倍速" was asked about: the 1st is still to be turned down. ``segment`` is
    the one the question was about, whose sound the answer may tell: "第2段原声降3dB" after "第2段人声降6dB".
    """
    request, delivery = agreement.apart(query)
    said, now = agreement.apart(beside_a_yes(answer)[1])  # "第3段降6dB,先给方案"
    found = rules.apply(request or query, work_exists=True)
    if not said or len(found["explicit_ops"]) < 2 or not plain_changes(found):
        return None
    words, delivery = put_in_place(found["explicit_ops"], said, segment), now or delivery
    return ",".join([*words, *([delivery] if delivery else [])]) if words else None


def put_in_place(ops, said, segment=None, *, adds=False):
    """The words for changes with those that ``said`` tells in the place of the ones they are about, or ``None``.

    With ``adds`` they may be about none of these, and are to be made as well.
    """
    said, left = said.strip(" ,.!。"), list(ops)
    told = rules.apply(said, work_exists=True)
    new = told["explicit_ops"]
    if not plain_changes(told) or not all(op["complete"] for op in new) or _STEPS.search(said):
        return None
    for op in new:
        alike = [old for old in left if ("speed" in old["params"]) == ("speed" in op["params"])]
        there = [old for old in alike if same_aim(old, op["params"].get("segment"))]
        there = there or [old for old in alike if same_aim(old, segment) and _same_place(old, op)]
        left = [old for old in left if old not in there]
    words = said_again(left)
    return None if None in words or (len(left) == len(ops) and not adds) else [*words, said]


def said_again(ops):
    """The words for each of some changes: "第2段降3dB"; ``None`` for one that has none."""
    rows = [(aim(op["params"].get("segment")), _change(op)) for op in ops]
    # "第2段小一点" could be about the picture
    rows = [
        (at, what.replace("一点", "声一点") if at and what in _BITS and not _HEARD.search(at) else what)
        for at, what in rows
    ]
    return [where + what if where and what else None for where, what in rows]


def sound_named(word):
    """What the compiler calls a sound: "音乐" for "bgm"."""
    return word and next((sound for names, sound in _SOUNDS.items() if re.fullmatch(names, word)), word)


def _same_place(op, other):
    return places.where(op["params"].get("segment")) == places.where(other["params"].get("segment"))


def completed(query, answer, *, asked=None, segment=None, correcting=False, names=()):
    """The request ``query`` with ``answer`` in it, or ``None`` when the words are no such answer.

    ``segment`` is the one the question was about, when the request makes several changes. ``correcting`` is for
    "不对，降5dB", where a value and a sound together are no request of their own either. ``names`` are the files
    supplied.
    """
    request, delivery = agreement.apart(query)
    if request and delivery:  # "第2段降3dB,先给方案", then "不对,降5dB": still a plan
        out = completed(request, answer, asked=asked, segment=segment, correcting=correcting, names=names)
        return f"{out},{delivery}" if out and not out.endswith(FREES) else out
    asked, found = asked or {}, rules.apply(query, work_exists=True, names=names)
    ops = found["explicit_ops"]
    if not plain_changes(found, asked):
        return None
    said = nz.spoken(answer).strip(" ,.!。")
    if "places" in asked:
        return _left_alone(said, ops)
    said, kept = _kept(said) if asked else (said, [])
    segment = (asked and segment) or ops[0]["params"].get("segment")
    of = [op for op in ops if same_aim(op, segment)]
    others = [(aim(op["params"].get("segment")), _change(op)) for op in ops if op not in of]
    if not of or (others and not asked) or any(not where or not what for where, what in others):
        return None
    if "speed" in of[0]["params"] and not segment:  # "只把画面改成1.5倍速", then "第2段"
        segment = alone.noted({}, found["normalized"])
    was = _change(of[0]) if len(of) == 1 else None  # two values for one place are no value yet
    instead = _INSTEAD.match(said) if asked else None
    way = (segment or {}).get("way")
    value, rest = _value(said[instead.end() :] if instead else said, query, of, way)
    kept += [f"{instead['that']}别动"] if instead and instead["that"] else []
    place, how = _aimed(rest, segment or {}, {k: v for k, v in asked.items() if not instead or k not in _AGREE})
    if value and not place and not _core(rest):
        place, how = aim(segment), "value"
    if place and place[-len(FREES) :] == FREES:
        return None if value or _at_odds(kept, place) else ",".join([*kept, place])
    if value and not correcting and (how == "place" or (how == "sound" and value != was)):
        return None  # "音乐降5dB" after "第1段人声降3dB" is a request of its own
    if value and "of" not in asked and _OF_THE_WORK.search(rest):
        return None  # "整体降1dB" is more than the clip that was asked about
    if not place or not (value or was) or (not value and ("value" in asked or ("anyway" in asked and how != "asked"))):
        return None  # "第3段" is no yes to "仍然要设成 -6 dB 吗？"
    aims = [place] if isinstance(place, str) else [*place]
    if how == "place" and _TOO.search(rest):
        aims.insert(0, aim(segment))
    value = value or was
    if value in _BITS:  # "第2段小一点" could be about the picture
        aims = [one if _HEARD.search(one) else f"{one}声音" for one in aims]
    return ",".join([*(where + what for where, what in others), *(one + value for one in aims), *kept])


def in_part(kinds):
    """What alone stays of a clip as the user calls it; both that is heard of it is "声音"."""
    both = {"own", "over"} <= set(kinds)
    return "和".join(
        ["声音"] * both
        + [name for kind, name in _IN_PART.items() if kind in set(kinds) - ({"own", "over"} if both else set())]
    )
