"""The change that was just made, for another place: "第3段也一样", "其他段也这样", "旁白也降".

The words hold no value of their own, so the request is said again with the one from before ("第3段降3dB") and read
like any other. Clips that already had the same change are left out: a second "降3dB" would lower them twice.
"""

import re

from harness.intent import agreement, answers, places, rules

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
_LIKE_THIS = re.compile(  # "每段都这样", without "也"
    _LEAD
    + r"(?P<where>\S.*?)\s*(?:都|全|全都|统统|就)+(?:要|改成)?(?:这样|这么|照这[个样])(?:[改做弄来]|处理|调整?)?[吧啊了,\s]*"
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
_AND = re.compile(r"(?:和|跟|与|、|以及|还有)\s*$")
_KEYS = ("gain_db", "gain_to_db", "speed")

SEVERAL = "刚才改了不止一处，照哪一处来改，我拿不准。请把改法说出来，比如“第3段降3dB”。"
OTHER_KIND = "刚才那次改动里没有可以照着用的数值。请说清楚要改多少，比如“第3段降3dB”或“第3段改成1.5倍速”。"
SEVERAL_PLACES = "要照着刚才那样改的不止一处，我一次只能接一处。请分开说，比如先说“第3段也一样”。"
WHICH = "要照着刚才那样改的是哪几段，我拿不准。请直接说第几段，比如“第3段也一样”或“其他段也一样”。"
WHOLE = "刚才改的是整个声音，{}如果在里面，已经一起改了。{}另有单独一条的话，请连同数值再说一遍，比如“{}降3dB”。"
DONE = "{}刚才已经这样改过了。还要改别的地方的话，请说第几段。"


def _heard(words):
    """``(where, way)`` for words that ask for the same again; ``way`` is the direction they name, if any."""
    said = [clause.strip() for clause, _ in rules.clauses(words)]  # "好的，第3段也一样，其他别动" is one wish
    words = ",".join(c for c in said if c and not agreement.agrees(c) and not rules.REST_KEPT.fullmatch(c))
    for pattern in (_SAME, _LIKE_THIS, _AND_ALSO, *_ENGLISH):
        if said := pattern.fullmatch(words):
            way = next((name for name in _WAYS if said.groupdict().get(name)), None)
            return said.group("where").strip(" ,"), way
    return None


def _goes(params, way):
    """Whether a change goes the way that was named; a level that was set outright may be either."""
    if way in ("down", "up"):
        return "gain_to_db" in params or ("gain_db" in params and (params["gain_db"] > 0) == (way == "up"))
    if way in ("fast", "slow"):
        return "speed" in params and (params["speed"] > 1) == (way == "fast")
    return True


def _changes(rows):
    """The parameters of a turn that only changed sound or speed, or ``None``."""
    params = [row["params"] for row in rows if row["target"] or row["candidates"]]
    plain = all(row["target"] == "timeline-patch" and answers.request(row["params"]) for row in rows if row["target"])
    return params if params and plain and all(any(k in p for k in _KEYS) for p in params) else None


def _spread(segment):
    """``(the clips a segment is, whether it is every clip but these)``, ranges from the front taken apart."""
    index = segment.get("index")
    out = []
    for first, last in segment.get("places") or ([[index, index]] if index else []):
        out += [[n, n] for n in range(first, last + 1)] if 0 < first <= last else [[first, last]]
    return out, bool(segment.get("but"))


def _is_like(params, other):
    """Whether two changes do the same to the same sound, wherever that is."""

    def told(p):
        segment = p.get("segment") or {}
        return [p.get(k) for k in _KEYS], segment.get("track"), segment.get("own")

    return told(params) == told(other)


def _had_it(params, before):
    """The clips that already had this change, as ``_spread`` gives them; ``None`` when that is no plain list."""
    listed, but = _spread(params["segment"])
    if listed == [[1, -1]] and not but:
        return [], True
    for row in before:
        if _is_like(params, row) and "whole" not in row["segment"] and "unread" not in row["segment"]:
            more, but_these = _spread(row["segment"])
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


def _still_to_change(where, had):
    """The clips named that did not have the change yet: ``{"places", "but"}``, ``{}`` for none, ``None`` if unclear."""
    listed, but = had
    aim = _named(where)
    if _all_the_others(where):
        aim = {"places": [[1, -1]], "but": False}
    if aim is None or "unread" in aim or aim.get("part"):
        return None
    named, all_but = _spread(aim)
    if named == [[1, -1]] and not all_but:
        if not listed:
            return {} if but else aim
        return {"places": listed, "but": not but}
    if all_but and but:
        return None  # "除了第1段都…" after a change of all but the 2nd: say which
    if all_but:
        return {"places": named + [p for p in listed if p not in named], "but": True}
    left = [p for p in named if (p in listed) == but]
    return {"places": left, "but": False} if left else {}


def asked(words, turns):
    """``(request, None)``, ``(None, question)``, or ``None`` when the words do not ask for the same again.

    ``turns`` are the intents of the latest turns that were carried out, the newest first.
    """
    heard, last = _heard(words.strip(" ,.!。")), _changes(turns[0]) if turns else None
    if not heard or not last:
        return None
    (where, way), sound = heard, None
    if named := _SOUND.fullmatch(where):
        where, sound = named.group("rest"), _SAID.get(named.group("sound"), "音乐")
        if _AND.search(where):
            return None, SEVERAL_PLACES
    if (where or not sound) and _named(where) is None and not _all_the_others(where):
        return None  # "第3段的字幕也一样" is about something else
    if len({places.where(p.get("segment")) for p in last}) > 1:
        return None, SEVERAL
    wanted = [p for p in last if _goes(p, way) and not (sound and "speed" in p)]
    if not wanted:
        return None, OTHER_KIND
    before = []
    for rows in turns[1:]:
        if (changed := _changes(rows)) is None:
            break
        before += changed
    out = [_there(params, where, sound, before) for params in wanted]
    question = next((text for _, text in out if text), None)
    return (None, question) if question else (",".join(request for request, _ in out), None)


def _there(params, where, sound, before):
    """``(the request for one change, None)`` or ``(None, question)``."""
    segment = params.get("segment") or {}
    clips = segment.get("index") is not None or "places" in segment
    # without a track of its own, a voice is heard in the sound that was just changed
    inside = sound in ("原声", "旁白") and segment.get("track") in (None, "voice")
    if inside and not (where and clips):
        same = answers.aim({"whole": True, "track": "voice", "own": segment.get("own")}, sound) == f"整条{sound}"
        return None, WHOLE.format(sound, sound, sound) if same else DONE.format(sound)
    aim = None
    if where:
        aim = _still_to_change(where, _had_it(params, before) if clips and (inside or not sound) else ([], False))
        if aim is None:
            return None, WHICH
        if not aim:
            return None, DONE.format(f"{where}" if places.groups(where) else "每一段")
        aim = places.segment({**aim, "noun": "段"}, None)
        if clips and not sound:  # "第2段原声降3dB": the same sound of the next clip
            aim |= {k: segment[k] for k in ("track", "own") if k in segment}
    elif sound:
        aim = segment if clips else {"whole": True}
        if answers.aim(aim, sound) == answers.aim(segment):
            return None, DONE.format(sound)
    return answers.aim(aim, sound) + answers.amount(params), None
