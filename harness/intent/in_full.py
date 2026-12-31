"""One request that leaves words out, said in full: "旁白和音乐都降3dB", "第2段降3dB，第3段也一样".

Two sounds that share a change get a clause each, "也一样" gets the change it stands for, and "原声降3dB，第1段别动" the
clips it is about, so that the rules read nothing but plain changes. Words that cannot be put so stay as they are, for the rules to ask about.
"""

import re

from harness.intent import normalize as nz
from harness.intent import answers, parts, places, rules, same_again, take_back
from harness.plan import candidates

_ONE = rf"(?:{rules.TRACK_WORDS['music']}|人声|原声|口播|对白|旁白|解说|配音)"
_BESIDE = r"\s*(?:和|跟|与|及|以及|还有|、|\+)\s*"
_SOUNDS = re.compile(
    rf"(?P<sounds>{_ONE}(?:的?(?:声音|音量))?(?:{_BESIDE}{_ONE}(?:的?(?:声音|音量))?)+)(?:[1一]起|两[条个]|都|全)*"
)
_ITEM = rf"(?:@(?:的?{_ONE})?|{_ONE})(?:的?(?:声音|音量))?"
_ITEMS = re.compile(rf"(?P<items>{_ITEM}(?:{_BESIDE}{_ITEM})+)(?:[1一]起|两[条个处]|都|全)*")  # "音乐和第2段都"
_MORE_OR_LESS = re.compile(r"(?:稍微|略微|再|也)*(?:调|关|压|放|开|弄|改|降|拉|提|加|升|减)?[小低轻弱大高]")
_LEFT_OUT = re.compile(r"[除比像](?:了|如)?[^,]*$|不|别")


def _ops(text):
    """The changes of sound or speed the words ask for when that is all they do, or ``None``."""
    found = rules.apply(text, work_exists=True)
    ops = found["explicit_ops"]
    plain = ops and all(op["complete"] and op["rule"] in rules._OVER_CLIPS for op in ops)
    return ops if plain and all(rules.only_delivery(clause) for clause in found["free_clauses"]) else None


def _changes(text):
    return [op["params"] for op in rules.apply(text, work_exists=True)["explicit_ops"]]


def apart(clause):
    """The clauses of "音乐和旁白都再降1dB" or "音乐和第2段都再降1dB", one for each, and any other as it is."""
    return take_back.clauses(_one_each(clause, [], []))


def _one_each(clause, before, after):
    """The clause once for every sound or clip that it joins."""
    aims = _each_aim(clause, before, after)
    return aims if aims != clause else _each_sound(clause, before, after)


def _each_aim(clause, before, after):
    """``_each_sound`` for a sound beside clips: "音乐再降1dB,第2段再降1dB" for "音乐和第2段都再降1dB". The sounds of
    "第2段的旁白和音乐" may both be of the clip."""
    here, core = places.groups(clause), clause
    for place in reversed(here):
        core = core[: place["span"][0]] + "@" + core[place["span"][1] :]
    said = _ITEMS.search(core)
    if "@" in clause or not said or said["items"].count("@") != len(here) or _LEFT_OUT.search(core[: said.start()]):
        return clause
    items = re.split(_BESIDE, said["items"])
    of_a_clip = next((n for n, item in enumerate(items) if item.startswith("@") and item != "@"), len(items))
    if not here or any("@" not in item for item in items[of_a_clip:]):
        return clause
    aims = iter(clause[slice(*place["span"])] for place in here)
    items = [(item.replace("@", next(aims)), 1) if "@" in item else (item, 0) for item in items]
    items = [item for item, _ in sorted(items, key=lambda item: item[1])]  # "第2段降1dB,音乐降1dB" is all of that clip
    return _one_by_one(clause, [core[: said.start()] + item + core[said.end() :] for item in items], before, after)


def _each_sound(clause, before, after):
    """The clause once for every sound it joins: "第3段旁白降3dB,第3段音乐降3dB".

    What is said around it has to mean the same for each as when it is named alone: the end of "旁白和音乐都降3dB,
    第1段除外" would only reach the music, so that one stays as it is.
    """
    said = _SOUNDS.search(clause)
    if not said or _SOUNDS.search(clause, said.end()) or _LEFT_OUT.search(clause[: said.start()]):
        return clause
    sounds = re.split(_BESIDE, said.group("sounds"))
    return _one_by_one(
        clause, [clause[: said.start()] + sound + clause[said.end() :] for sound in sounds], before, after
    )


def _one_by_one(clause, each, before, after):
    """The clauses of ``each`` instead of ``clause`` where every one is one change of level, whatever is said beside."""
    ops = [_ops(one) for one in each]
    if not all(row and len(row) == 1 and row[0]["rule"] in rules._LEVELS for row in ops):
        return clause
    alone, joined = [_changes(",".join([*before, one, *after])) for one in each], ",".join(each)
    together = _changes(",".join([*before, joined, *after]))
    same = all(params in together for row in alone for params in row)
    return joined if same and len(together) == len(alone[0]) + len(each) - 1 else clause


def _before(text):
    """The changes of the words so far as ``same_again.asked`` takes them: those of the last place, then the others."""
    rows = [{"target": op["atomic"], "candidates": [], "params": op["params"]} for op in _ops(text) or ()]
    where = [places.where(row["params"].get("segment")) for row in rows]
    first = next((n for n in range(len(rows), 0, -1) if where[n - 1] != where[-1]), 0)
    return [rows[first:], *([row] for row in reversed(rows[:first]))] if rows else []


def _as_heard(clauses):
    """ "第2段降6dB,第3段小一点" with the sound the last words leave out: "第3段声音小一点".

    That is what they mean beside changes of level alone; without one, "第3段小一点" may be about the picture.
    """
    left_out = [n for n, c in enumerate(clauses) if _MORE_OR_LESS.search(c) and _step_of_a_clip(c)]
    others = _ops(",".join(c for n, c in enumerate(clauses) if n not in left_out)) if left_out else None
    if not others or any(op["rule"] not in rules._LEVELS or _one_sound(op["params"]) for op in others):
        return clauses
    behind = min(left_out) > max((n for n, c in enumerate(clauses) if n not in left_out and _ops(c)), default=-1)
    if not all(
        rules.of_another_clip(clauses[n], others) or (behind and rules.of_a_part(clauses[n], others)) for n in left_out
    ):
        return clauses  # "第2段调小一点,降3dB" is one change
    out = [aloud(c) if n in left_out else c for n, c in enumerate(clauses)]
    return out if _ops(",".join(out)) else clauses


def aloud(clause):
    return _MORE_OR_LESS.sub(lambda m: "声音" + m.group(0).replace("再", "", 1), clause, count=1)


def as_heard(clause, ops):
    """ "第3段再小一点" as "第3段声音小一点" beside the changes of a plan, when those are all changes of level."""
    levels = all({"gain_db", "gain_to_db"} & set(op["params"]) and not _one_sound(op["params"]) for op in ops)
    return aloud(clause) if ops and levels and _MORE_OR_LESS.search(clause) and _step_of_a_clip(clause) else clause


def _step_of_a_clip(clause):
    unheard = not rules._SOUND.search(clause) and "放大" not in clause and places.names_a_clip(clause)
    return (
        unheard
        and "unread" not in (places.read(clause) or {"unread": clause})
        and rules.level_step(clause.replace("再", "", 1))
    )


def _one_sound(params):
    """Whether a change is for one of the sounds of a clip: "第2段旁白降6dB" leaves open which "第3段小一点" is for."""
    segment = params.get("segment") or {}
    return "own" in segment or "audio_id" in segment or segment.get("track") == "music"


def _but_their_sound(clauses):
    """ "整体降3dB,第2段原声别动" with the change in parts, as in a plan: the music goes on under clip 2 and is changed."""
    kept = {
        n: read for n, c in enumerate(clauses) if (read := take_back.read(c)) and _THEIR_SOUND.fullmatch(read[2] or "")
    }
    changing = [n for n, c in enumerate(clauses) if n not in kept and not _leaves_as_it_is(c)]
    ops = _ops(clauses[changing[0]]) if kept and len(changing) == 1 else None
    segment = ops[0]["params"].get("segment") or {} if ops and len(ops) == 1 else {}
    if not (segment.get("whole") or segment.get("places") == [[1, -1]]) or segment.get("track") == "music":
        return clauses
    left = ops
    for row in kept.values():
        left = left and take_back.taken_from(left, *row)
    words = answers.said_again(left) if left else [None]
    if None in words:
        return clauses
    rest = [[",".join(words)] if n == changing[0] else [c] for n, c in enumerate(clauses) if n not in kept]
    return [c for row in rest for c in row]


_THEIR_SOUND = re.compile("原声|旁白|声音|音量")


def _leaves_as_it_is(clause):
    return rules.only_delivery(clause) or candidates.only_fixes(clause)


def _but_those_kept(clauses):
    """ "原声降3dB,第1段别动" is about every clip but the 1st: ``clauses`` with "除了第1段" before the change.

    Music and narration are tracks of their own, which one clip cannot be taken out of; and "第1段别换" keeps the
    picture, which says nothing about its sound.
    """
    kept = [c for c in clauses if rules.PLACE_KEPT.fullmatch(c) and not re.search("除|外", c)]
    spared = [c for c in clauses if c not in kept and candidates.only_fixes(c)]  # "音乐别动"
    changing = [n for n, c in enumerate(clauses) if c not in (*kept, *spared) and not rules.only_delivery(c)]
    if len(changing) == 2 and changing[1] - changing[0] == 1 and rules.names_what_is_left_out(clauses[changing[0]]):
        both = ",".join(clauses[changing[0] : changing[1] + 1])  # "除了音乐,其他声音降3dB"
        clauses, changing = [*clauses[: changing[0]], both, *clauses[changing[1] + 1 :]], changing[:1]
    ops = _ops(clauses[changing[0]]) if kept and len(changing) == 1 else None
    segment = ops[0]["params"].get("segment") or {} if ops and len(ops) == 1 else {}
    but_music = segment.get("without") == parts.MUSIC  # "除了音乐整体降3dB,第2段别动"
    stay = {"places": [place for c in kept for group in places.groups(c) for place in group["places"]]}
    each = segment.get("places") == [[1, -1]] and not segment.get("but") and not any("换" in c for c in kept)
    if each and any(n < 0 for row in stay["places"] for n in row):
        change = answers.request(dict(ops[0]["params"], segment={**segment, **stay, "but": True}))  # "最后1段别动"
        return [c if n != changing[0] or not change else change for n, c in enumerate(clauses)]
    if (
        any("换" in clause for clause in kept)
        or not segment.get("whole")
        or (segment.get("without") and not but_music)
        or not (segment.get("own") or segment["track"] == "audio")
    ):
        return clauses
    change = [f"除了{places.words(stay)}", clauses[changing[0]]]
    if but_music:
        aim = {**places.segment({**stay, "but": True, "noun": "段"}, "voice"), "own": True}
        change = [answers.request(dict(ops[0]["params"], segment=aim))]
    return [*clauses[: changing[0]], *change, *clauses[changing[0] + 1 :]]


_BOTH_KEPT = re.compile(
    r"(?P<one>[^和与跟、]+)(?:和|与|跟|、|以及)(?P<other>[^和与跟、]+?)(?P<kept>(?:都|也|就|先|请)*(?:别|不要|不用|不能|不许|不)再?[动改变碰]了?)"
)


def _each_kept(clause):
    """ "音乐和第2段别动" as "音乐别动" and "第2段别动"; ``[clause]`` for any other."""
    if not (both := _BOTH_KEPT.fullmatch(clause)):
        return [clause]
    out = [both["one"] + both["kept"], both["other"] + both["kept"]]
    clips = [bool(rules.PLACE_KEPT.fullmatch(c)) for c in out]
    return out if sorted(clips) == [False, True] and all(map(candidates.only_fixes, out)) else [clause]


def said(utterance):
    """``utterance`` with what it leaves out, or as it is when nothing is left out or it quotes a text."""
    return read(utterance)[0]


def read(utterance):
    """``(what is said in full, its changes)``, where the changes are told only when one is to go a ``way`` that the
    words in full do not tell: "第2段改成1.5倍速,第3段也加速". ``same_again.spare`` takes them."""
    text, told = nz.normalize(utterance), []
    if nz.spoken(utterance) != text:
        return utterance, []
    said, out = [clause for clause, _ in rules.clauses(text)], []
    clauses = [places.one_by_one(c) if len(said) > 1 and candidates.only_fixes(c) else c for c in said]
    for n, clause in enumerate(clauses):
        clause, after, again = _one_each(clause, out, clauses[n + 1 :]), clauses[n + 1 :], None
        taken_out = any(places.takes_out(later) for later in after)  # from both, or from the last one?
        if out and not taken_out and same_again.heard(clause) and (before := _before(",".join(out))):
            again = same_again.asked(clause, before)
            told += [same_again.only_the_way(params) for params in again[2]] if again and again[0] else []
        out.append(again[0] if again and again[0] else clause)
    out = _but_those_kept(_but_their_sound([one for clause in _as_heard(out) for one in _each_kept(clause)]))
    if not any(same_again.beyond_words(params) for params in told):
        return ",".join(out) if out != said else utterance, []
    others = [row["params"] for rows in _before(",".join(out)) for row in rows]
    return ",".join(out), told + [one for one in others if not any(_same_aim(one, params) for params in told)]


def _same_aim(change, other):
    """Whether two changes do the same to one place and one sound; "第3段设为-10dB" and "第3段音量设为-10dB" do."""
    mine, theirs = change.get("segment") or {}, other["segment"]
    same = all(mine.get(k) == theirs.get(k) for k in ("own", "audio_id", "whole"))
    same = same and (mine.get("track") or "audio") == (theirs.get("track") or "audio")
    return same and same_again.same_change(change, other) and places.where(mine) == places.where(theirs)
