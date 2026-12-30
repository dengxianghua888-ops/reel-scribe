"""The change that was just made, for another place: "第3段也一样", "其他段也这样", "旁白也降".

The words hold no value of their own, so the request is said again with the one from before ("第3段降3dB") and read
like any other. Clips that already had the same change are left out: a second "降3dB" would lower them twice. "第3段"
and "最后一段" may be one clip, which only the Work tells, so there the segment says who ``had`` it and the compiler
leaves them out. "第2段旁白也一样" after "第2段降3dB" is another sound if the Work has a narration there, and the one
that was changed if not (``had_own``). "第3段也降" after a level was set outright, "第3段也加速" after a speed, says the
``way`` it is to go, which the compiler checks as well. Where the value is told anew before it is done ("再降1dB"), such
a clip gets what is missing: ``had_db`` is what it had.
"""

import re
from collections import Counter

from harness.intent import agreement, answers, places, rules
from harness.plan import candidates

_LEAD = r"(?P<lead>(?:那|然后|再加上|再|还有|以及|对了|麻烦|请|帮我|把|[,\s])*)"
_WAYS = {
    "down": r"[降减调]?低|[降减调]小|小声?|[降减]|轻",
    "up": r"[提调升]?高|[加调增]大|大声?|升|响",
    "fast": r"加快|加速|快",
    "slow": r"减速|放慢|慢",
}
_WAY = "|".join(f"(?P<{name}>{words})" for name, words in _WAYS.items())
_SAME = re.compile(
    _LEAD
    + r"(?P<where>\S.*?)\s*(?:都|全|就)*(?:也|同样|照样)(?:都|要|想|是|得|给我|同样|照样|[跟和](?:刚才|上面|前面)(?:那样)?)*"
    + rf"(?:[1一]样|(?:这样|那样|这么|那么|照)?(?:[改做弄来]|处理|变速?|调整?)?|(?:这样|那样)|{_WAY})(?:[1一]下)?[吧啊了呢的,\s]*",
)
_LIKE_THIS = re.compile(  # "每段都这样", "每段都一样", without "也"
    _LEAD
    + r"(?P<where>\S.*?)\s*(?:都|全|全都|统统|就)+(?:要|改成)?(?:[1一]样|这样|这么|照这[个样])(?:[改做弄来]|处理|调整?)?[吧啊了,\s]*"
)
_AND_ALSO = re.compile(r"(?:那|再|[,\s])*(?:还有|再加上|以及)(?P<where>\S.*?)[吧啊呢,\s]*")
_ENGLISH = (
    re.compile(
        r"(?:(?:and|now|please|do|apply|make)\s+)*(?:the\s+)?same\s+(?:change\s+)?(?:for|to|with|on)\s+(?P<where>.+)",
        re.I,
    ),
    re.compile(r"(?:(?:and|now|please)\s+)*(?P<where>.+?)[,\s]+(?:too|as\s+well)(?:\s*,?\s*please)?", re.I),
)
_SOUND = re.compile(r"(?P<rest>.*?)的?(?P<sound>原声|旁白|配音|解说|背景音乐|音乐|配乐|(?i:bgm))")
_SAID = {"原声": "原声", "旁白": "旁白", "配音": "旁白", "解说": "旁白"}
_REST = re.compile(
    r"(?:的|[1一2-9几两各]?个?|段落?|片段|镜头|画面|都|那些|\s|(?i:\b(?:the|clips?|segments?|shots?|ones?)\b))*"
)
_YET = re.compile(rf"^{rules.AND_YET}")
_AND = re.compile(r"(?:和|跟|与|、|以及|还有)\s*$")
_KEYS = ("gain_db", "gain_to_db", "speed")
_WHOSE = ("track", "own", "audio_id")  # what tells the sounds of one place apart
_BEYOND = ("had", "had_own", "had_db", "named", "way")
_EVERY = {"places": [[1, -1]], "but": False}
_ALL = {"whole": True}

SEVERAL = "刚才改了不止一处，照哪一处来改，我拿不准。请把改法说出来，比如“第3段降3dB”。"
OTHER_KIND = "刚才那次改动里没有可以照着用的数值。请说清楚要改多少，比如“第3段降3dB”或“第3段改成1.5倍速”。"
BY_ID = "要把{}也这样改的话，请连同数值再说一遍，比如“{}”。"
SEVERAL_PLACES = "要照着刚才那样改的不止一处，我一次只能接一处。请分开说，比如先说“第3段也一样”。"
WHICH = "要照着刚才那样改的是哪几段，我拿不准。请直接说第几段，比如“第3段也一样”或“其他段也一样”。"
WHOLE = "刚才改的是整个声音，{}如果在里面，已经一起改了。{}另有单独一条的话，请连同数值再说一遍，比如“{}降3dB”。"
ONE_TRACK = "刚才改的是音轨 {} 这一条。别处要改哪种声音、改多少，请说出来，比如“第3段音乐降3dB”。"
ALL_OF_IT = "前面改的是{}，{}已经一起改了。还要再改的话，请连同数值再说一遍，比如“{}降3dB”。"
NOT_THE_CLIPS = "刚才改的是{}，不分段。{}要改的如果是原声，请回我“{}的原声也一样”。"
IN_PART = "{}前面已经这样改过，再整条一起改，那里会重复。还是要整条一起改的话，请连同数值说，比如“{}降3dB”。"
MAYBE = "前面按编号改过音轨 {}，{}如果就是这一条，已经一起改了。要改的是另一条的话，请连同数值再说一遍，比如“{}降3dB”。"
DONE = "{}刚才已经这样改过了。还要改别的地方的话，请说第几段；要再改一次，请连同数值再说一遍。"


def _wishes(words):
    """``(the clauses that ask for something, those beside them)``: "其他别动", "但音乐别动", "先给方案"."""
    said = [clause.strip() for clause, _ in rules.clauses(words)]  # "好的，第3段也一样，其他别动" is one wish
    said = [
        clause for clause in said if clause and not agreement.agrees(clause) and not rules.COURTESY.fullmatch(clause)
    ]
    kept = {clause: _YET.sub("", clause) for clause in said}
    kept = {
        clause: plain
        for clause, plain in kept.items()
        if rules.REST_KEPT.fullmatch(plain) or candidates.only_fixes(plain) or rules.only_delivery(plain)
    }
    return [clause for clause in said if clause not in kept], [*kept.values()]


def heard(words):
    """``(where, way, kept)`` for words that ask for the same again: the direction they name, if any, and the clauses
    beside it that leave something alone or tell the delivery."""
    said, kept = _wishes(words)
    words = ",".join(said)
    for pattern in (_SAME, _LIKE_THIS, _AND_ALSO, *_ENGLISH):
        if said := pattern.fullmatch(words):
            way = next((name for name in _WAYS if said.groupdict().get(name)), None)
            return said.group("where").strip(" ,"), way, kept
    return None


def _goes(params, way):
    """Whether a change goes the way that was named; a level or speed that was set may be either, see ``_with_way``."""
    if way in ("down", "up"):
        return "gain_to_db" in params or ("gain_db" in params and (params["gain_db"] > 0) == (way == "up"))
    if way in ("fast", "slow"):
        return "speed" in params
    return True


def _changes(rows):
    """The parameters of a turn that only changed sound or speed, or ``None``."""
    params = [row["params"] for row in rows if row["target"] or row["candidates"]]
    plain = all(row["target"] == "timeline-patch" and answers.request(row["params"]) for row in rows if row["target"])
    return params if params and plain and all(any(k in p for k in _KEYS) for p in params) else None


def _whose(segment):
    return {k: segment[k] for k in _WHOSE if k in segment}


def _called(segment):
    """The word for the one sound a change was about: a clip's own when it names none."""
    own = {True: "原声", False: "旁白"}.get(segment.get("own"))
    return own or ("音乐" if segment.get("track") == "music" else "原声")


def _holds(segment, sound):
    """Whether a change of ``segment`` was one of ``sound`` too: "整体降3dB" of every sound, "第2段降3dB" of the clip's
    own. Whether a narration is part of that only the Work tells, see ``_own_sound_had_it``."""
    whose = rules.named_sound(sound)
    several = (None, "audio") if segment.get("whole") or sound == "原声" else ()

    def named(one):
        return one.get("track") in (*several, whose["track"]) and one.get("own") in (None, whose.get("own"))

    if segment.get("audio_id"):
        return False  # one track, and only the Work tells which sound it is
    out = segment.get("without") or {}
    return named(segment) and not (out and named(out)) and not (out.get("music") and whose["track"] == "music")


def _spread(segment):
    """``(the clips a segment is, whether it is every clip but these)``, ranges from the front taken apart."""
    index = segment.get("index")
    out = []
    for first, last in segment.get("places") or ([[index, index]] if index else []):
        out += [[n, n] for n in range(first, last + 1)] if 0 < first <= last else [[first, last]]
    return out, bool(segment.get("but"))


def same_change(params, other):
    """Whether two changes do the same, wherever that is."""
    return all(params.get(k) == other.get(k) for k in _KEYS)


def same_thing(params, other):
    """Whether two changes set the same of one place, its speed or its level, whatever they set it to."""
    mine, theirs = params.get("segment") or {}, other.get("segment") or {}
    sound = all(mine.get(k) == theirs.get(k) for k in _WHOSE) or not any(mine.get(k) for k in _WHOSE)
    return sound and ("speed" in params) == ("speed" in other) and places.where(mine) == places.where(theirs)


def _had_it(params, sound, before):
    """``(a change of all of sound, the segments)`` that gave ``sound`` as many changes like the last one as the sound
    just changed had: there it would be one too many.

    ``before`` are the changes until then, the newest first. What was done to both all through the piece, as by
    "整体降3dB", tells them not apart.
    """
    last, alike = params["segment"], [p["segment"] for p in before if same_change(p, params)]
    rows = [segment for segment in (last, *alike) if "unread" not in segment]
    everywhere = [segment for segment in rows if segment.get("whole") and _holds(segment, sound)]
    named = last.get("whole") or last.get("track")  # "第3段降3dB" was of the clip's own sound, not of a narration
    of = sound if named and _holds(last, sound) else _called(last)
    of = None if last.get("audio_id") or last.get("without") else of
    due = 1 + sum(1 for s in rows[1:] if of and s.get("whole") and _holds(s, of)) - len(everywhere)
    if due < 1:
        return everywhere[0], []
    found = [segment for segment in rows if not segment.get("whole") and _holds(segment, sound)]
    times = Counter(places.where(segment) for segment in found)
    return None, [segment for at, segment in {places.where(s): s for s in found}.items() if times[at] >= due]


def _told_apart(segments):
    """Whether the numbers alone tell which clips are the same; "最后一段" may be the 3rd, "第2段到最后一段" hold it."""
    rows = [place for segment in segments for place in _spread(segment)[0]]
    if len(segments) < 2 or any(_spread(segment) == ([[1, -1]], False) for segment in segments):
        return True
    return all(a == b for a, b in rows) and len({a > 0 for a, _ in rows}) == 1


def _together(segments):
    """All the clips of several segments as ``_spread`` gives them."""
    listed, but = [], False
    for segment in segments:
        more, but_these = _spread(segment)
        if more == [[1, -1]] and not but_these:
            return [], True
        if but and but_these:
            listed = [p for p in listed if p in more]
        elif but or but_these:
            out, these = (listed, more) if but else (more, listed)
            listed, but = [p for p in out if p not in these], True
        else:
            listed += [p for p in more if p not in listed]
    return listed, but


def _all_the_others(where):
    return bool(places.OTHERS.search(where) and _REST.fullmatch(places.OTHERS.sub(" ", where)))


def _named(where):
    """What ``places.named`` makes of the words, which may say "除了第1段,其他段" in two clauses."""
    out, _, rest = where.rpartition(",")
    return places.named(out if out and places.takes_out(out) and _all_the_others(rest) else where)


def _aim(where):
    """The clips the words name, as ``{"places", "but"}``, or ``None`` when they are unclear."""
    if _all_the_others(where):
        return dict(_EVERY)
    aim = _named(where)
    return None if aim is None or "unread" in aim or aim.get("part") else {k: aim[k] for k in ("places", "but")}


def _still_to_change(aim, had):
    """The clips of ``aim`` that did not have the change yet: ``{}`` for none, ``None`` if unclear."""
    listed, but = _together(had)
    named, all_but = _spread(aim)
    if aim == _EVERY:
        if not listed:
            return {} if but else aim
        return {"places": listed, "but": not but}
    if all_but and but:
        return None  # "除了第1段都…" after a change of all but the 2nd: say which
    if all_but:
        return {"places": named + [p for p in listed if p not in named], "but": True}
    left = [p for p in named if (p in listed) == but]
    return {"places": left, "but": False} if left else {}


def _all_but(aim, stay):
    """The clips of ``aim``, which are every clip or all but some, without those that are to stay as they are."""
    if not stay:
        return aim
    out = aim["places"] if aim["but"] else []
    return {"places": out + [p for row in stay for p in row["places"] if p not in out], "but": True}


def _left_alone(kept):
    """The clips that clauses like "第1段别动" name."""
    rows = [c for c in kept if rules.PLACE_KEPT.fullmatch(c) and not re.search("除|外", c)]
    return [{"places": [p for group in places.groups(c) for p in group["places"]], "but": False} for c in rows]


def asked(words, turns):
    """What ``_asked`` tells, also for several wishes of that kind: "第3段也一样，第1段也一样"."""
    words = words.strip(" ,.!。")
    one, (said, kept) = _asked(words, turns), _wishes(words)
    if one is None or one[0] or len(said) < 2:
        return one
    each = [_asked(clause, turns) for clause in said]
    if any(row is None or not row[0] for row in each):
        return one
    return ",".join([*(row[0] for row in each), *kept]), None, [params for row in each for params in row[2]]


def _asked(words, turns):
    """``(request, None, had)``, ``(None, question, None)``, or ``None`` when the words do not ask for the same again.

    ``turns`` are the intents of the latest turns that were carried out, the newest first. ``had`` are the parameters
    of the changes whose segment tells what the words of the request cannot (``beyond_words``), for ``spare``.
    """
    again, last = heard(words), _changes(turns[0]) if turns else None
    if not again or not last:
        return None
    (where, way, kept), sound = again, None
    by_id = rules.TRACK_ID.search(where)
    if not by_id and (named := _SOUND.fullmatch(where)):
        where, sound = named.group("rest"), _SAID.get(named.group("sound"), "音乐")
        if _AND.search(where):
            return None, SEVERAL_PLACES, None
    if (where or not sound) and not by_id and _named(where) is None and not _all_the_others(where):
        return None  # "第3段的字幕也一样" is about something else
    if len({places.where(p.get("segment")) for p in last}) > 1:
        return None, SEVERAL, None
    wanted = [p for p in last if _goes(p, way) and not (sound and "speed" in p)]
    if sound:  # of "第1段原声降3dB，第1段旁白降6dB" the one that was about it
        wanted = [p for p in wanted if _holds(p.get("segment") or {}, sound)] or wanted
    if not wanted:
        return None, OTHER_KIND, None
    if by_id:  # which sound that is, and whether it had the change, only the Work tells
        track = f"音轨 {by_id.group('id')}"
        return None, BY_ID.format(f"{track} ", f"{track} {answers.amount(wanted[0])}"), None
    before = []
    for rows in turns[1:]:
        if (changed := _changes(rows)) is None:
            break
        before += changed
    out = [
        _there(params, where, sound, [*(p for p in last if p is not params), *before], _left_alone(kept))
        for params in wanted
    ]
    if question := next((text for _, text in out if text), None):
        return None, question, None
    out = [((_with_way(p, way), said), None) for (p, said), _ in out]
    requests = [answers.aim(p["segment"], said) + answers.amount(p) for (p, said), _ in out]
    request = ",".join([*dict.fromkeys(requests), *kept])
    told = [dict(p, segment={**p["segment"], **(rules.named_sound(said) if said else {})}) for (p, said), _ in out]
    return request, None, told


def _with_way(params, way):
    """The change with the ``way`` it is to go in its segment, where only the Work tells: what was set outright."""
    return dict(params, segment=dict(params["segment"], way=way)) if way and way in _ways(params) else params


def _ways(params):
    return ("down", "up") if "gain_to_db" in params else ("slow", "fast") if "speed" in params else ()


def way_of(params, sign):
    """The ``way`` a change goes that takes what was set outright up or down."""
    return _ways(params)[sign > 0]


def beyond_words(params):
    """What a segment tells that no words of a request do: which clips ``had`` the change, or had it in their own sound
    (``had_own``), how much of it (``had_db``) where the change is another by now, the clips that were ``named`` where
    some of them are left out as they had it, and the ``way`` it is to go."""
    segment = params.get("segment") or {}
    return {k: segment[k] for k in _BEYOND if k in segment}


def had_it(params):
    """Whether some clips of a change had it, or a part of it, before: they are to get what is missing."""
    return any(key in beyond_words(params) for key in ("had", "had_own"))


def in_words(params):
    """The change without what ``beyond_words`` tells."""
    return dict(params, segment={k: v for k, v in params["segment"].items() if k not in _BEYOND})


def only_the_way(params):
    """The change without the clips that had it: those of one sentence get it together."""
    return dict(params, segment={k: v for k, v in params["segment"].items() if k == "way" or k not in _BEYOND})


def with_value(params, key, value):
    """The change with another value. Of a step up or down, clips that had the one before are to have as much as the
    others in the end; what is set outright is the same for all."""
    if key != "gain_db":
        return dict(only_the_way(params) if params.get("segment") else params, **{key: value})
    segment = params.get("segment") or {}
    if not {"had", "had_own"} & set(segment):
        return dict(params, gain_db=value)
    was = segment.get("had_db", params["gain_db"])
    segment = {k: v for k, v in segment.items() if k != "had_db"}
    return dict(params, gain_db=value, segment=segment if value == was else dict(segment, had_db=was))


def anew(params, before):
    """A step up or down with what it takes from the one ``before`` it, in the place of which it is said: the clips of
    that one which ``had`` it already get what is missing. Its other clips never had it, and which clips the two share
    may take the work to tell: "最后一段降5dB" for "第2段、第3段降3dB"."""
    mine, was = params.get("segment") or {}, before.get("segment") or {}
    had = {key: was[key] for key in ("had", "had_own") if key in was}
    if not had or "gain_db" not in params or "gain_db" not in before or answers.whose(mine) != answers.whose(was):
        return params
    if places.where(mine) != places.where(theirs := was.get("named", was)):
        had = {key: [{**row, "among": [*row.get("among", ()), _place(theirs)]} for row in had[key]] for key in had}
    had = {key: [*mine.get(key, ()), *had[key]] for key in had}
    known = {key: was[key] for key in ("had_db", "named") if key in was}
    return with_value(dict(before, segment={**known, **mine, **had}), "gain_db", params["gain_db"])


def revalued(changes, request):
    """The changes, after those of ``request`` that are said in their place: "降5dB" to a plan that lowers clips by 3."""
    out = [op["params"] for op in rules.apply(request, work_exists=True)["explicit_ops"]]
    for before in changes:
        out = [anew(params, before) for params in out]
    return [*filter(beyond_words, out), *changes]


def _known_of(change, segment):
    """What ``beyond_words`` tells of a change as far as it holds for ``segment``, ``None`` if that is another sound.

    An answer may have told the sounds apart since: "原声" to "要改原声还是音轨？", or "可以" to "没有单独的旁白，要改
    原声吗？", where the clips that count are those that had the change in their own sound.
    """
    was, now, beyond = change["segment"], segment, beyond_words(change)
    if answers.whose(was) == answers.whose(now) or all(was.get(k) == now.get(k) for k in _WHOSE):
        return beyond
    if was.get("track") != now.get("track") or was.get("audio_id") or now.get("audio_id"):
        return None
    if was.get("own") is False and now.get("own"):
        had = {"had": beyond["had_own"]} if "had_own" in beyond else {}
        return had | {k: beyond[k] for k in ("had_db", "way") if k in beyond}
    return beyond if was.get("own") is None else None


def _part_of(segment, whole):
    """Whether a place is some of the clips of another, both told by numbers from the front."""
    rows = [_spread(one) for one in (segment, whole)]
    plain = all(listed and not but and all(a == b > 0 for a, b in listed) for listed, but in rows)
    return plain and all(row in rows[1][0] for row in rows[0][0])


def spare(spec, changes, parts=False):
    """``spec`` with what ``beyond_words`` tells about these changes: the same values, for the same place and sound,
    or with ``parts`` for some of the clips, where another change was told for the rest since.

    The way holds wherever an answer puts the change: "可以" to "要整条音乐一起改吗？" goes the way that was said.
    """
    for intent in spec["intents"]:
        params, segment = intent["params"], intent["params"].get("segment") or {}
        alike = [p for p in changes if intent["kind"] == "atomic" and same_change(p, params)]
        there = [p for p in alike if places.where(p["segment"]) == places.where(segment)]
        there = there or [p for p in alike if parts and _part_of(segment, p["segment"])]
        there.sort(key=lambda p: any(p["segment"].get(k) != segment.get(k) for k in _WHOSE))  # the same sound first
        known = [more for p in there if (more := _known_of(p, segment)) is not None]
        ways = [{"way": p["segment"]["way"]} for p in alike if "way" in p["segment"]]
        if more := next(iter(known + ways), None):
            intent["params"] = dict(params, segment=dict(segment, **more))
    return spec


def _there(params, where, sound, before, kept):
    """``((the change with its segment there, the sound to name), None)`` or ``(None, question)``."""
    segment = params.get("segment") or {}
    clips = not segment.get("whole") and (segment.get("index") is not None or "places" in segment)
    if segment.get("audio_id") and sound != "原声":  # only the Work tells what the track is and where it sounds
        return None, ONE_TRACK.format(segment["audio_id"])
    # without a track of its own, a voice is heard in the sound that was just changed
    inside = sound in ("原声", "旁白") and segment.get("track") in (None, "voice") and segment.get("own") is None
    if inside and not (clips and (where or sound == "旁白")):
        return None, WHOLE.format(sound, sound, sound)
    about = sound or (_called(segment) if clips else "原声")
    all_of_it, had = _had_it(params, about, before)
    if question := _not_again(params, where, sound, before, all_of_it):
        return None, question
    own = _own_sound_had_it(params, before) if about == "旁白" else {}
    stay = []
    if where:
        aim = _aim(where)
        stay = kept if aim and (aim["but"] or aim == _EVERY) else []
        if clips and _all_the_others(where):  # than those just changed, whichever sound it was there
            had += [row for row in _had_it(params, _called(segment), before)[1] if row not in had]
    elif had and not clips and about != "原声":
        return None, IN_PART.format(answers.aim(had[0], sound), sound)
    elif had:
        aim = dict(zip(("places", "but"), _spread(segment), strict=True)) if clips else dict(_EVERY)
    else:
        same = {k: v for k, v in segment.items() if k not in _BEYOND} if clips else _ALL
        return ({**{k: params[k] for k in _KEYS if k in params}, "segment": {**same, **own}}, sound), None
    named, told = _all_but(aim, stay), {}
    if aim and had and not _told_apart([*had, *stay, *([] if aim == _EVERY else [aim])]):
        aim, told = named, {"had": [_place(row) for row in had]}
    elif aim:
        aim = _still_to_change(aim, [*had, *stay])
        if aim and had and not _all_the_others(where) and places.where(aim) != places.where(named):
            told = {"had": [_place(row) for row in had], "named": _place(named)}
    if aim is None:
        return None, WHICH
    if not aim:
        named = (where if places.groups(where) else "每一段") if where else answers.aim(segment, sound) if clips else ""
        return None, DONE.format(named or sound)
    aim = {**places.segment({**aim, "noun": "段"}, None), **told, **own}
    if clips and not sound:  # "第2段原声降3dB": the same sound of the next clip
        aim |= _whose(segment)
    return ({**{k: params[k] for k in _KEYS if k in params}, "segment": aim}, sound), None


def _place(segment):
    return {k: segment[k] for k in ("index", "places", "but") if k in segment}


def _own_sound_had_it(params, before):
    """``{"had_own"}``: the clips whose own sound had the change, for where no narration is laid over it."""
    everywhere, had = _had_it(params, "原声", before)
    had = [_EVERY] if everywhere else [_place(row) for row in had]
    return {"had_own": had} if had else {}


def _not_again(params, where, sound, before, all_of_it):
    """The question when ``sound``, or a clip named without one, is not to get the change of ``params`` without more
    words: ``all_of_it`` is the change that gave it all through the piece."""
    segment = params["segment"]
    if all_of_it:
        if not where and answers.aim(all_of_it) == f"整条{sound}":
            return DONE.format(sound)
        where = "每段" if where and _all_the_others(where) else where  # there are no others after a change of it all
        named = f"{where}的{sound}" if where and sound else where or sound
        return ALL_OF_IT.format(answers.aim(all_of_it), named, named)
    if segment.get("whole") and not sound and not _holds(segment, "原声"):  # music and narration go on over the clips
        where = "每段" if _all_the_others(where) else where
        return NOT_THE_CLIPS.format(answers.aim(segment), where, where)
    by_id = [p["segment"]["audio_id"] for p in before if same_change(p, params) and p["segment"].get("audio_id")]
    by_id = [track for track in by_id if sound and rules.may_be(track, rules.named_sound(sound))]
    return MAYBE.format(by_id[0], sound, sound) if by_id else None
