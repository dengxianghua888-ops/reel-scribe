"""Requests that do not hold together: "第3段降3dB，算了" takes itself back, and "第3段有点小，再降2dB" wants it louder by how it
sounds and quieter by what is asked. Nothing is done of either before the user has said which it is.

"整体再小声一点" is of the whole piece, whatever was changed before.
"""

import re

from harness.intent import agreement, further, held_back, places, rules, take_back
from harness.intent import normalize as nz

CALLED_OFF = "这句里既说了怎么改，又说了先不改，作品没有动。要改的话，请只说怎么改；不改就不用管。"
CALLED_OFF_IN_PLAN = (
    "这句里既说了怎么改，又说了不改，方案先不变。要接着改，请直接说改哪里、改多少；"
    "照原来的方案做，请说“按方案做”；整个方案都不要了，请只说“算了”。"
)
AGAINST_ITSELF = "“{}”里说的感觉和要改的方向是反的，我分不清是要大一点还是小一点，{}先不变。请直接说改哪里、改多少，比如“第3段升2dB”。"
_OF_ALL = re.compile(r"整[体个片]|全[部片]|所有的?声音")
_EACH = re.compile("都|全|[统通][统通]|一律|[1一]起")
_AGAIN = re.compile(r"(?:还要?|还得|要)?再(?=(?:调|开|关)?(?:小声|大声|响|轻|[小大低])(?:[1一]?[点些]))")
_LOUDNESS = re.compile("声|响|轻|音量|dB", re.IGNORECASE)
_TOO_FAR = re.compile("[多少]了")  # "降多了1dB"
_BY_A_BIT = re.compile("(?:[往向][上下])?(?:调|[升降加减提压])[高低]?(?=[1一]?[点些])")
_HAS_CHANGED = re.compile("变[小大轻响]")  # "变小了,再小一点"
_SO_MUCH = re.compile(r"(?:[升降加减提调改][高低大小到为成]?|再)\s*[+\-]?\d+(?:\.\d+)?\s*(?:dB|倍)", re.IGNORECASE)
_A_VALUE = re.compile("[改换变调]成|改为|[升降调]到|就[行好够可]|只")  # "太小了,改成降1dB" after "降3dB" is louder
_BY = re.compile("(?=[升降加减提调小大轻响低高])")
_OTHERWISE = re.compile(r"[快慢长短亮暗]|颜色|字幕|画面")  # a wish that is not about how loud it is


def _clauses(words):
    """What was said, a clause each, without courtesy; ``None`` with a quoted text, which may be what a caption says."""
    text = nz.normalize(words)
    if nz.spoken(words) != text:
        return None
    said = [clause for clause, _ in rules.clauses(text) if clause.strip()]
    return [clause for clause in said if not rules.COURTESY.fullmatch(clause) and not agreement.thanks(clause)]


def is_called_off(words, plans=False):
    """Whether the last of the words takes back a change that is told before it: "第3段降3dB,算了".

    ``plans``: a plan is all there is to come of them, so that "先别改" does not go against the change."""
    said = _clauses(words) or []
    if agreement.only_waits(said):  # "第3段降3dB,先给方案,先别执行"
        return False
    if len(said) < 2 or not held_back.takes_back(said[-1], for_now=not plans):
        return False
    said = [places.OPENING.sub("", clause, count=1) for clause in said]  # "接着第3段再小一点,算了"

    def changes(clause):
        return bool(rules.apply(clause, work_exists=True)["explicit_ops"] or further.is_one(clause) or _way(clause))

    return any(map(changes, said[:-1]))


def _is_every(place):
    return isinstance(place, dict) and further.is_every(place)


def _reaches(wide, place):
    """Whether a change of one place is a change of the other as well: "整体" and "音乐", "每段" and "第3段"."""
    if not isinstance(place, dict) or not isinstance(wide, dict):
        return False
    here, there = (set(places.positions(one, 100) or ()) for one in (place, wide))
    same = wide.get("track") in (None, place.get("track")) and (place.get("own") or not place.get("track"))
    return _is_every(wide) or bool(same and here & there)


def _is_faint(clause):
    """Whether a clause says of one sound that it cannot be heard: "音乐听不清", and not "音乐太大听不清旁白"."""
    return bool(rules.DROWNED.search(clause)) and "听" in clause and isinstance(further.place_in(clause), dict)


def _is_reason(clause):  # "旁白听不清" may want more of it or less of the music
    said = further.complains(clause) or bool(_TOO_FAR.search(clause))
    return said and not rules.DROWNED.search(clause) and not _HAS_CHANGED.search(clause)


def _says_how_much(clause):
    return any(op["params"].get("gain_db") for op in rules.apply(clause, work_exists=True)["explicit_ops"])


def _way(clause):
    return 0 if _OTHERWISE.search(clause) else held_back.which_way(clause)


def is_against_itself(words, drowned=True):
    """Whether a wish goes the other way than a complaint about the same: "第3段有点小,再降2dB", "旁白听不清,降2dB".

    Without ``drowned`` the last is left out: after "音乐降3dB" it wants less of the music, as "音乐盖住人声了" does."""
    said, wanted, where, goes = _clauses(words) or [], 0, None, (0, None)
    drowned = drowned and not any(
        re.search(rules.TRACK_WORDS["music"], clause) for clause in said if not _is_faint(clause)
    )
    for clause in said:
        faint = rules.DROWNED.search(clause)
        hears = not _HAS_CHANGED.search(clause) and (not faint or (drowned and "听" in faint.group()))
        leans = further.leans(clause) if hears else 0
        way = 0 if leans or _A_VALUE.search(clause) else _way(clause)
        here = further.place_in(clause)
        if leans and goes[0] == -leans and (here in (None, goes[1]) or _reaches(goes[1], here)):
            return True  # "第3段再降2dB,太小了", "整体降1dB,第3段太小声了"
        if here and here != where and not leans and not _is_every(here) and not _reaches(here, where):
            wanted = 0  # "旁白听不清,音乐再降2dB"
        elif way and way == -wanted:
            return True
        wanted, where = (leans, here) if leans else (wanted, where)
        goes = (way, here) if way else goes
    return False


def reason_and_wish(words, told):
    """``(the words without the reason, whether the two go against each other)`` for "太小了,再升1dB" after a change.

    ``told`` is what ``further.in_words`` made of the words, where "太小了" alone is a step back by half: beside a wish that
    says how much it is only the reason, and beside "再降1dB" nobody can tell which is meant. ``None`` for the words when
    there is nothing to leave out."""
    clauses = [clause for clause, _ in rules.clauses(nz.normalize(words)) if clause.strip()]
    became = {said: rules.clauses(now)[0][0] for said, now, _ in told if now and _is_reason(said)}
    reasons = [clause for clause in clauses if _way(became.get(clause, ""))]
    if len(reasons) != 1:
        return None, False
    reason, place = reasons[0], further.place_in(reasons[0])
    others = [clause for clause in clauses if clause != reason and not _is_reason(clause) and _way(clause)]
    wishes = [clause for clause in others if further.place_in(clause) in (None, place)]
    if any(_A_VALUE.search(clause) for clause in wishes):
        return None, False
    if any(_way(clause) != _way(became[reason]) for clause in wishes):
        return None, True
    if len(wishes) != 1 or not _says_how_much(wishes[0]):  # "降多了,再大声一点" is for the size of a step to tell
        return None, False
    wish = wishes[0].strip()
    if not further.names_a_place(wish):
        where = further.place_words(reason) if place else ""
        if where is None:
            return None, False
        wish = f"{where}{wish if '再' in wish else '再' + wish}"  # "降多了,升1dB"
    return ",".join(wish if clause == wishes[0] else clause for clause in clauses if clause != reason), False


def _without_drowned(said):
    """The one wish of "旁白听不清,音乐降1dB" as "音乐再降1dB": less of the music, or more of what cannot be heard."""
    left = [clause for clause in said if not rules.DROWNED.search(clause) or _SO_MUCH.search(clause)]
    if len(left) != 1 or len(said) != 2 or not further.names_a_place(left[0]):
        return None
    faint, wish = next(clause for clause in said if clause not in left), left[0].strip()
    music = re.search(rules.TRACK_WORDS["music"], wish) and not places.names_a_clip(wish)
    fits = _way(wish) == (-1 if music else 1) and (music or further.place_in(faint) in (None, further.place_in(wish)))
    if music and places.names_a_clip(faint):  # "第3段旁白听不清" is of the music there
        where = places.read(faint)
        fits, wish = fits and "unread" not in (where or {"unread": faint}), f"{places.words(where or {})}{wish}"
    return [wish if "再" in wish or _A_VALUE.search(wish) else _BY.sub("再", wish, count=1)] if fits else None


def takes_from_the_faint(words, changes):
    """Whether "旁白听不清,再降2dB" would turn down what cannot be heard, for ``changes`` that reach it: all of "整体降3dB"."""
    said = _clauses(words) or []
    if not any(_way(clause) < 0 and not further.names_a_place(clause) for clause in said):
        return False
    heard = [m.group() for clause in said if "听" in clause for m in [rules.DROWNED.search(clause)] if m]
    names = [m.group() for text in heard for m in [re.search(rules.SOUND_NAMES, text)] if m]
    return any(take_back.of_that_sound({"params": params}, name) is not False for name in names for params in changes)


def without_reason(words):
    """The words without "太吵了" beside one wish that goes the same way: "第3段再降1dB" for "太吵了,第3段降1dB", and "音乐再小一点"
    for "音乐太吵了,小一点". It is more of what was planned there: less would not do."""
    said = _clauses(words) or []
    said = _without_drowned(said) or said
    reasons = [clause for clause in said if further.leans(clause) and _is_reason(clause)]
    wishes = [clause for clause in said if clause not in reasons and _way(clause)]
    if not reasons and len(said) == 1 != len(_clauses(words) or []):
        return said[0]
    if len(reasons) != 1 or len(wishes) != 1:
        return words
    why, where, wish = further.place_in(reasons[0]), further.place_in(wishes[0]), wishes[0].strip()
    if (
        not (further.leans(reasons[0]) == _way(wish) or _A_VALUE.search(wish))
        or (not where and not why)
        or (where and why not in (None, where))
        or (not where and _EACH.search(wish))  # "第3段太吵了,都再降1dB"
    ):
        return words
    there = "" if where else further.place_words(reasons[0])
    if there is None:
        return words
    as_it_is = _A_VALUE.search(wish) or "再" in wish or (_OF_ALL.search(wish) and not _SO_MUCH.search(wish))
    wish = there + (wish if as_it_is else _BY.sub("再", wish, count=1))  # "整体再小声一点" is of what was changed
    return ",".join(wish if clause == wishes[0] else clause for clause in said if clause != reasons[0])


def is_about_changes(words, praises):
    """Whether the words are of nothing but how loud or fast something is to be: "第2段可以,整体再降1dB", "第3段太吵了,还不够"."""
    said, wished = _clauses(words) or [], 0
    for clause in said:
        wish = _SO_MUCH.search(clause) or further.is_one(clause) or further.complains(clause)
        if not wish and not praises(clause) and not further.stays(clause) and not further.is_a_place(clause):
            return False
        wished += bool(wish)
    return wished > 0


def instead(said, now):
    """``[(what was said, what it is read as, None)]`` for the words as one and for each of their clauses."""
    before, after = rules.clauses(nz.normalize(said)), rules.clauses(now)
    pairs = [(a, b) for (a, _), (b, _) in zip(before, after, strict=True)] if len(before) == len(after) else []
    return [(a.strip(" ,.!，。！"), b.strip(" ,.!，。！"), None) for a, b in [(said, now), *pairs] if a != b]


def _of_all_there_is(clause):
    named = _OF_ALL.search(clause) and not places.names_a_clip(clause)
    return bool(named) and rules.named_sound(clause)["track"] in (None, "audio")


def _with_its_place(said, goes_on, levels):
    """The clauses with "整体太吵了,再小一点" as one that is of the whole: "整体声音再小一点". Alone, "再小一点" goes on from
    what was changed before. ``levels``: nothing but levels was changed, so that "整体太小了" is of the level too."""
    out, why = [], ""
    for clause in said:
        wish, lean = clause.strip(), further.leans(why) if _is_reason(why) else 0
        of_level = levels or _LOUDNESS.search(why + wish) or "吵" in why
        if not lean or not of_level or lean != _way(wish) or further.names_a_place(wish) or _A_VALUE.search(wish):
            out.append(clause)
            why = _OF_ALL.sub("", clause).strip().removeprefix("都") if _of_all_there_is(clause) else ""
            continue
        wish = _BY.sub("再", wish, count=1) if goes_on and "再" not in wish else wish
        if not _LOUDNESS.search(wish):  # "再降一点", "往下压点"
            wish = _BY_A_BIT.sub("大声" if lean > 0 else "小声", wish, count=1)
        if not _LOUDNESS.search(wish):  # "再小一点"
            wish = re.sub("[大高]", "大声", re.sub("[小低]", "小声", wish, count=1), count=1)
        out[-1], why = "整体" + wish, ""
    return out


def _is_the_same_wish(clause, ways):
    """Whether "还不够" beside a wish for the whole is only the reason for it: not "第3段不够响", nor "不够响" or "不够快" beside
    "整体降1dB"."""
    if "够" not in clause or not further.complains(clause) or further.names_a_place(clause):
        return False
    if re.search("[快慢速]", clause):  # "还不够快", "速度还不够"
        return False
    lean = further.leans(clause) or (1 if re.search("声音|音量", clause) else 0)  # "声音不够"
    return not lean or {lean} == ways


def of_it_all(words, goes_on=True, levels=False):
    """The words with "整体再小声一点" as "整体小声一点": as much for all there is to hear, and not only for what was
    changed before. "还不够" beside it is only the reason."""
    text = nz.normalize(words)
    if nz.spoken(words) != text or any(nz.is_in_a_file_name(text, m.end()) for m in _OF_ALL.finditer(text)):
        return words  # "整体再小声一点.mp3"
    clauses = [clause for clause, _ in rules.clauses(text)]
    said, ways = _with_its_place(clauses, goes_on, levels), set()
    for i, clause in enumerate(said):
        if _of_all_there_is(clause) and _LOUDNESS.search(clause):
            said[i], way = _AGAIN.sub("", clause, count=1), held_back.which_way(clause)
            ways |= {way} if way else set()
    if ways:
        said = [clause for clause in said if not _is_the_same_wish(clause, ways)]
    return words if said == clauses else ",".join(said)
