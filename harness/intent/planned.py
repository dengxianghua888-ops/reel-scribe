"""A change that is said while a plan waits for a yes joins the plan: "第1段降1dB", "第3段再降3dB".

"先给方案" asks to see it first, so nothing is done before the user agrees, and nothing of the plan is let go of
because another change is told.
"""

import re

from harness.intent import agreement, answers, places, rules, take_back
from harness.plan import candidates

_MORE = re.compile(r"再|继续|(?i:\b(?:more|further|again)\b)")
_FURTHER = re.compile(r"(?:再|还要?)?多(?=[降升减加])|又(?=[降升减加])")  # "多降1dB"
_LESS = re.compile(r"再?少([降减升加])")  # "少降1dB"
_BACK = {"降": "升", "减": "升", "升": "降", "加": "降"}
_TO = re.compile(r"[到成为至]")  # "再加速到1.5倍" is the speed there is to be, "再加速1.2倍" may be on top of the other
_IN_ALL = re.compile(r"[1一总]共|最[后终](?!\d*[段个])|就?是|就")
_LEVELS = ("gain_db", "gain_to_db")


def joined(query, said):
    """The plan with what is said next in it, ``""`` when that leaves nothing, ``None`` when it is no plain change."""
    parts = take_back.clauses(said)
    if off := [clause for clause in parts if _takes_back(query, clause)]:
        rest = [clause for clause in parts if clause not in off]  # "第2段不改了,第3段再降3dB"
        left = take_back.without(query, ",".join(off)) if rest else None
        fixes = [clause for clause in off if candidates.only_fixes(clause)] + take_back.left_alone(off, ",".join(rest))
        return joined(left, ",".join([*rest, *fixes])) if left else None
    request, delivery = agreement.apart(query)
    more, now = agreement.apart(said)
    found = rules.apply(request or query, work_exists=True)
    if not more or not answers.plain_changes(found) or None in answers.said_again(found["explicit_ops"]):
        return None
    ops, kept, told = found["explicit_ops"], [], []
    for clause in take_back.clauses(more):
        if agreement.agrees(clause):
            now = now or ("直接出片" if agreement.goes_ahead(clause) else "")  # "第3段再降3dB,直接改"
        elif candidates.only_fixes(clause):
            kept.append(clause)
        else:
            told.append(_LESS.sub(lambda m: "再" + _BACK[m[1]], _FURTHER.sub("再", clause)))
    for clause in told:
        new = rules.apply(clause, work_exists=True)
        if not answers.plain_changes(new) or any(op["rule"] == "op.level" for op in new["explicit_ops"]):
            return None  # "再小声一点" goes on from the values of the plan elsewhere
        for op in new["explicit_ops"]:
            ops = _with_one(ops, op, clause, alone=len(told) == 1)
            if ops is None:
                return None
    words = answers.said_again(ops)
    if not told or None in words or not take_back.read_alike([*words, *kept]):
        return None
    return ",".join([*words, *kept, *filter(None, [now or delivery])]) if words else ""


def _takes_back(query, clause):
    """Whether a clause takes something out of the plan; "第3段别动" does when the plan changes clip 3."""
    fixes = candidates.only_fixes(clause)
    return take_back.says(clause) and not (fixes and take_back.without(query, clause) is None)


def unsure(query, said):
    """``(question, the words it is about)`` where "再加速1.2倍" is of a clip that the plan has at another speed, or
    ``None``."""
    if not (found := _two_speeds(query, said)):
        return None
    new, clause, rows, rest = found
    now, this = new["params"]["speed"], answers.aim(new["params"]["segment"])
    if len(rows) == 1 and not rest:
        was = rows[0][1]
        both = round(was * now, 2)
        return (
            f"方案里{this}已经是 {was:g} 倍速。“{clause}”是一共 {now:g} 倍速，还是在这个基础上再乘，也就是 {both:g} 倍速？"
            f"请说“{this}{now:g}倍速”或“{this}{both:g}倍速”。{take_back.not_yet(said, clause)}",
            clause,
        )
    has = "，".join(f"{_called(clips)}已经是 {was:g} 倍速" for clips, was in rows)
    each = [f"{_called(clips)}{round(was * now, 2):g}倍速" for clips, was in rows]
    each += [f"{_called(rest)}{now:g}倍速"] if rest else []
    return (
        f"方案里{has}。“{clause}”是一共 {now:g} 倍速，还是在原来的基础上再乘？一共的话，请说“{this}{now:g}倍速”；"
        f"再乘的话，请说“{'，'.join(each)}”。{take_back.not_yet(said, clause)}",
        clause,
    )


def answered(query, before, said):
    """The plan with "1.8倍速" in it, said to the question that ``unsure`` had about the words ``before``.

    It is for the clips those words were about, and for no other clip that the plan has at the same speed.
    """
    if not (found := _two_speeds(query, before)):
        return None
    new, _, rows, rest = found
    parts = take_back.clauses(said)
    for n, value in enumerate(_IN_ALL.sub("", part) for part in parts):
        placed = places.groups(value) or places._counted(value)
        told = rules.apply(value if placed else "第1段" + value, work_exists=True)["explicit_ops"]
        if len(told) != 1 or "speed" not in told[0]["params"]:
            continue  # "1.8倍速，第3段降3dB"
        if not placed and (len(rows) > 1 or rest) and told[0]["params"]["speed"] != new["params"]["speed"]:
            return None  # "1.8倍速" of clips that are not at one speed: which of them?
        parts[n] = value if placed else answers.aim(new["params"]["segment"]) + value
    words = ",".join(parts)
    return left if (left := joined(query, words)) and settled(query, before, words, left) else None


def settled(query, before, said, left):
    """Whether what is said clears up the question about the words ``before``, with ``left`` as the plan after it.

    Another change of the same clip does not: "第2段降3dB" tells no speed.
    """
    told = [
        op for clause in take_back.clauses(said) if not _on_top(clause) for op in _changes(clause) if op["complete"]
    ]
    if found := _two_speeds(query, before):
        new, _, rows, _ = found
        fast = [op for op in told if not _level(op)]
        if left is None or any(answers.same_aim(op, new["params"]["segment"]) for op in fast):
            return left is not None
        still = [op for op in _changes(agreement.apart(left)[0] or left) if not _level(op) and _overlap(op, new)]
        if any(clips is True for clips, _ in rows):
            return not still
        return not (_clips(still) & set().union(*(clips for clips, _ in rows))) - _clips(fast)
    if left is None or not take_back.about_the_same(before, said):
        return take_back.about_the_same(before, said)
    if take_back.says(said) or any(map(candidates.only_fixes, take_back.clauses(said))):
        return True
    clips, after = take_back.named(before), _changes(agreement.apart(left)[0] or left)
    there = [op for op in _changes(agreement.apart(query)[0] or query) if _clips([op]) & clips]
    if not there:  # it was about what the work has, which can only be a level
        return any(_level(op) and _clips([op]) & clips for op in after)
    was, now = _of_each(there, clips), _of_each(after, clips)
    if any(now.get(which) != value for which, value in was.items()):
        return True
    return any(_level(op) == _level(new) and _overlap(op, new) for op in there for new in told)


def _changes(words):
    return rules.apply(words, work_exists=True)["explicit_ops"]


def _of_each(ops, clips):
    """``{(clip, "speed" or its sound): value}`` for the clips."""
    return {
        (n, answers.whose(op["params"]["segment"]) if _level(op) else "speed"): answers.amount(op["params"])
        for op in ops
        for n in _clips([op]) & clips
    }


def _clips(ops):
    return set().union(*(take_back.numbers(op["params"].get("segment") or {}) or () for op in ops))


def _called(clips):
    return places.words({"places": [[n, n] for n in sorted(clips)], "but": False})


def beside(query, said):
    """The plan with "第3段别动" in it, or ``None`` for words that ask for more than that."""
    request, delivery = agreement.apart(query)
    kept = [clause for clause in take_back.clauses(said) if not agreement.agrees(clause)]
    if not request or not kept or not all(map(candidates.only_fixes, kept)):
        return None
    return ",".join([request, *kept, *filter(None, [delivery])])


def _two_speeds(query, said):
    """``(the change, its clause, [(clips, their speed in the plan)], its other clips)`` where the speed that is said
    may be on top of the one in the plan."""
    found = rules.apply(agreement.apart(query)[0] or query, work_exists=True)
    ops = found["explicit_ops"] if answers.plain_changes(found) else []  # nothing joins a plan that is no plain change
    for clause in filter(_on_top, take_back.clauses(said)):
        for new in rules.apply(clause, work_exists=True)["explicit_ops"]:
            fast = [op for op in ops if all(row["complete"] and "speed" in row["params"] for row in (op, new))]
            rows = [(shared, op["params"]["speed"]) for op in fast if (shared := _overlap(op, new))]
            if rows:
                return new, clause, *_by_speed(rows, take_back.numbers(new["params"].get("segment") or {}))
    return None


def _by_speed(rows, mine):
    """``([(clips, speed)], the clips of ``mine`` at none)`` with every speed and every clip once: a plan may name one twice."""
    if mine is None:  # "每段" and "每段"
        return rows[:1], set()
    left, out = set(mine), {}
    for shared, speed in rows:
        here = left & (mine if shared is True else shared)
        left -= here
        out[speed] = out.get(speed, set()) | here
    return [(clips, speed) for speed, clips in out.items() if clips], left


def _on_top(clause):
    return bool(_MORE.search(clause)) and not _TO.search(clause)


def _with_one(ops, new, clause, *, alone):
    """The changes with one more: on top of the same one for "再降3dB", in its place for "降5dB", or beside them."""
    aim, step = new["params"].get("segment") or {}, bool(_MORE.search(clause)) and "gain_db" in new["params"]
    if aim.get("unread") and step and alone and not answers.NAMED.search(clause):  # "再降3dB": all levels of the plan
        rows = [_summed(op, new) if _level(op) else op for op in ops]
        return [op for op in rows if op] if any(map(_level, ops)) else None
    if not new["complete"] or not (answers.has_a_place(aim) or aim.get("whole")):
        return None
    if not _level(new) and _on_top(clause):
        return None if any(not _level(op) and _overlap(op, new) for op in ops) else [*ops, new]
    out, left = [], take_back.numbers(aim)
    for op in ops:
        shared = _overlap(op, new) if _level(op) == _level(new) else None
        if not shared:
            out.append(op)
            continue
        if shared is True:  # the very same place, whether or not it is told by numbers
            if step:
                return [row for row in [*out, _summed(op, new), *ops[ops.index(op) + 1 :]] if row]
            continue
        if rest := take_back.numbers(op["params"]["segment"]) - shared:
            out.append(take_back.narrowed(op, rest))
        if step:
            out += filter(None, [_summed(take_back.narrowed(op, shared), new)])
            left -= shared
    if left is None or left == take_back.numbers(aim):
        return [*out, new]
    return [*out, take_back.narrowed(new, left)] if left else out


def _level(op):
    return any(key in op["params"] for key in _LEVELS)


def _overlap(op, other):
    """The clips two changes of one sound share, ``True`` for all of both, or ``None`` when they share none for sure."""
    mine, aim = op["params"].get("segment") or {}, other["params"].get("segment") or {}
    alike = answers.whose(mine) == answers.whose(aim)
    if answers.same_aim(op, aim) or (alike and places.where(mine) == places.where(aim)):
        return True
    if _level(op) and not alike:
        return None  # two sounds; a clip has one speed for all of it
    return ((take_back.numbers(mine) or set()) & (take_back.numbers(aim) or set())) or None


def _summed(op, step):
    """A change with another on top of it, or ``None`` when they cancel out."""
    key = next(key for key in _LEVELS if key in op["params"])
    value = round(op["params"][key] + step["params"]["gain_db"], 3)
    return dict(op, params={**op["params"], key: value}) if value or key == "gain_to_db" else None
