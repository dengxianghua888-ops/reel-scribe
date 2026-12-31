"""A change that is said while a plan waits for a yes joins the plan: "第1段降1dB", "第3段再降3dB".

"先给方案" asks to see it first, so nothing is done before the user agrees, and nothing of the plan is let go of
because another change is told.
"""

import re

from harness.intent import (
    agreement,
    answers,
    further,
    in_full,
    parts,
    places,
    reach,
    rules,
    same_again,
    take_back,
    undone,
)
from harness.plan import candidates

_MORE = re.compile(r"再|继续|(?i:\b(?:more|further|again)\b)")
_FURTHER = re.compile(r"(?:再|还要?)?多(?=[降升减加])|又(?=[降升减加])")  # "多降1dB"
_LESS = re.compile(r"再?少([降减升加])")  # "少降1dB"
_BACK = {"降": "升", "减": "升", "升": "降", "加": "降"}
_TO = re.compile(r"[到成为至]")  # "再加速到1.5倍" is the speed there is to be, "再加速1.2倍" may be on top of the other
_IN_ALL = re.compile(r"[1一总]共|最[后终](?!\d*[段个])|就?是|就")
_LEVELS = ("gain_db", "gain_to_db")
_OTHERS_STAY = re.compile(rules.AND_YET + rules.REST_KEPT.pattern)
OTHERS_AS_PLANNED = "方案里{}原来的改动照旧，没有拿掉；要是这些也不改，请说“只改{}”"


def joined(query, said, changes=()):
    """The plan with what is said next in it, ``""`` when that leaves nothing, ``None`` when it is no plain change.

    ``changes`` are those of the plan where they tell more than its words: which clips had one before.
    """
    return _joined(query, said, changes)[0]


def known(query, said, changes):
    """``changes`` as ``joined`` leaves them."""
    ops = _joined(query, said, changes)[1]
    return None if ops is None else [op["params"] for op in ops]


def put_right(query, said, changes=()):
    """The plan with "不对，第1段原声降5dB" in it, or ``None`` where that is about no clip that the plan changes.

    "不对，第1段改成1.5倍速" is instead of what the plan does with clip 1, unless it has a speed for it already.
    """
    if any(_takes_back(query, clause) for clause in take_back.clauses(said)):
        return joined(query, said, changes) or take_back.without(query, said) or None  # "第2段不改了，第3段降3dB"
    plan, told = _changes_of(query), _changes_of(said)
    if not (clips := _among(plan, told)):
        return None
    alike = [(op, new) for op in plan for new in told if _level(op) == _level(new)]
    if not any(_overlap(op, new) or _perhaps_of_one(op, new) for op, new in alike):
        if min(clips) < 0:
            return None
        gone = f"{_called(clips)}不改了"
        query, changes = take_back.without(query, gone), take_back.changes_left(changes, gone)
    return (query and joined(query, said, changes)) or None


def as_many(query, said):
    """Whether words tell what becomes of as many clips as the plan changes, so that they may be all there is to be."""
    return 0 < len(_clips(_changes_of(query))) <= len(_clips(_changes_of(said)))


def _joined(query, said, changes, held=()):
    """``(the plan in words, its changes)``, see ``joined`` and ``known``; ``(None, None)`` when it is no plain change.

    ``held`` are the clauses that the plan goes without already."""
    each = [one for clause in take_back.clauses(said) for one in in_full.apart(clause)]  # "音乐和旁白都再降1dB"
    told = [_around_the_music(query, one) for clause in each for one in undone.each_kind(clause)]
    more = [clause for clause in told if not take_back.staying_in_part(clause) or _takes_back(query, clause)]
    if more and more != told:  # "第2段原声别动" is kept beside the plan, see ``beside_a_kept_sound``
        return _joined(query, ",".join(more), changes, held)
    said = ",".join(told)
    if kinds := [clause for clause in told if undone.a_kind(clause)]:
        rest = [clause for clause in told if clause not in kinds and not take_back.as_before(clause)]
        left = _without_kinds(query, kinds, rest)
        if left == "" and rest and (left := instead(query, agreement.told_to_go(",".join(rest)))):
            return left, _changes_of(left)
        if not rest or not left:  # "音乐不改了,原声不改了"
            return left, None if left is None else _changes_of(left)
        joined_up = _joined(left, ",".join(rest), changes)
        gone = take_back.without(left, ",".join(rest)) if joined_up[0] is None else None  # "音乐不改了,第3段不改了"
        return joined_up if gone is None else (gone, _changes_of(gone))
    if off := [clause for clause in told if clause not in held and _takes_back(query, clause)]:
        rest = [clause for clause in told if clause not in off]  # "第2段不改了,第3段再降3dB"
        left = take_back.without(query, ",".join(off)) if rest else None
        fixes = [clause for clause in off if candidates.only_fixes(clause)] + take_back.left_alone(off, ",".join(rest))
        changes = take_back.changes_left(changes, ",".join(off))
        return _joined(left, ",".join([*rest, *fixes]), changes, (*held, *fixes)) if left else (None, None)
    request, delivery = agreement.apart(query)
    more, now = agreement.apart(agreement.told_to_go(said))
    fixed = [c for c in take_back.clauses(more or "") if candidates.only_fixes(c) and candidates.fixes_places(c)]
    found = rules.apply(request or query, work_exists=True)
    if not more or not answers.plain_changes(found) or None in answers.said_again(found["explicit_ops"]):
        return None, None
    ops, kept, told, just_now = _with_what_is_known(found["explicit_ops"], changes), [], [], []
    ops = take_back.beside_fixed(ops, fixed)  # "第3段再降1dB,第2段别动" of "整体降3dB"
    for clause in take_back.clauses(more):
        if agreement.agrees(clause):
            now = now or ("直接出片" if agreement.goes_ahead(clause) else "")  # "第3段再降3dB,直接改"
        elif candidates.only_fixes(clause):
            kept.append(clause)
        else:
            told.append(_LESS.sub(lambda m: "再" + _BACK[m[1]], _FURTHER.sub("再", clause)))
    for clause in _with_exceptions(told):
        bits, new = _bits(in_full.as_heard(clause, ops)), rules.apply(clause, work_exists=True)
        if (not bits and not answers.plain_changes(new)) or any(perhaps_one(op, bit) for bit in bits for op in ops):
            return None, None  # "音乐再小一点" of a plan for "音轨 music" is asked about (``Session._perhaps_planned``)
        unread = any("unread" in (op["params"].get("segment") or {}) for op in bits or new["explicit_ops"])
        if unread and further.names_a_place(clause):  # "选中的两段再降1dB" is not for all that the plan changes
            return None, None
        for op in bits or take_back.beside_fixed(new["explicit_ops"], fixed):
            # "最后1段降3dB,第3段降6dB" in one breath are two clips to the user: asked about if they are one
            at_once = any(not _MORE.search(clause) and _perhaps_of_one(row, op) for row in just_now)
            ops = _with_one(ops, op, "再" if bits else clause, alone=len(told) == 1)
            if ops is None:
                return None, None
            ops, just_now = [*ops[:-1], _over(ops[-1], None)] if at_once and ops else ops, [*just_now, op]
    ops = parts.beside_a_fixed_clip(ops) if fixed else ops
    words = answers.said_again(ops)
    if told and None not in words and not take_back.read_alike([*words, *kept]):
        ops = sorted(ops, key=_names_a_sound)  # after "每段旁白降5dB", "每段降2dB" is heard as of the narration too
        words = answers.said_again(ops)
    if not told or None in words or not take_back.read_alike([*words, *kept]) or not _in_order_still(words, ops):
        return None, None
    return ",".join([*words, *kept, *filter(None, [now or delivery])]) if words else "", ops


def beside_the_others(query, said, changes=()):
    """``(the words without "其他别动", what to tell of it)`` for "第2段再降1dB,其他别动" said of a plan, ``(None, None)``
    for other words.

    "其他别动" asks for nothing (``rules.REST_KEPT``), so the plan keeps what it has for others. That may be meant to stay
    out of it: it is told, and not done by "直接改" before the user has seen it.
    """
    clauses = take_back.clauses(said)
    left = [bare for clause in clauses if (bare := _OTHERS_STAY.sub("", clause)).strip()]
    if not left or left == clauses or any(map(places.takes_out, clauses)) or re.search("除[了开去]?", said):
        return None, None
    words, was = ",".join(left), _changes_of(query)
    left = take_back.clauses(candidates.without_lifts(words))  # "前2段可以动了,前2段再降1dB"
    plan, ops = _joined(query, ",".join(left), changes)
    if plan is None:  # "第2段不改了,其他别动"
        return (None if take_back.without(query, words) is None else words), None
    named = [op for clause in left for op in _bits(in_full.as_heard(clause, was)) or _changes(clause)]
    others = [op for op in ops if not any(_is_in(op, new) for new in named)]
    if not others or not any(map(further.names_a_place, left)):
        return words, None
    there, here = (
        "、".join(dict.fromkeys(answers.aim(op["params"].get("segment") or {}) for op in rows))
        for rows in (others, named)
    )
    note = {"field": "scope", "value": "as planned", "why": OTHERS_AS_PLANNED.format(there, here.replace("整条", ""))}
    return agreement.apart(agreement.told_to_go(words))[0], note


def _is_in(op, new):
    """Whether a change is of nothing but what ``new`` is of."""
    shared = _overlap(op, new)
    return shared is True or bool(shared and shared == reach.of(op["params"].get("segment")))


def is_unplaced(said):
    """Whether a change is of a place that is named and that the rules can not tell: "选中的两段再降1dB"."""
    each = [one for clause in take_back.clauses(said) for one in in_full.apart(clause) if further.names_a_place(one)]
    if any(places.describes_a_clip(one) and further.what_is_wanted(one) for one in each):  # "说话的那段再小一点"
        return True
    found = [op for clause in each for op in _bits(clause) or rules.apply(clause, work_exists=True)["explicit_ops"]]
    return any("unread" in (op["params"].get("segment") or {}) for op in found)


def _names_a_sound(op):
    return (op["params"].get("segment") or {}).get("track") not in (None, "audio")


def _without_kinds(query, kinds, rest):
    """The plan without what "音乐不改了" lets go of; ``None`` where one of the changes beside it is of the same."""
    new = _changes_of(",".join(rest)) if rest else []
    for clause in kinds:
        kind, sound = undone.a_kind(clause)
        alike = [_level(op) == (kind == "level") and take_back.of_that_sound(op, sound) for op in new]
        if any(same is not False for same in alike):
            return None
        query = query and undone.without_a_kind(clause, query)
    return query


def _with_exceptions(clauses):
    """The clauses with "除了第1段" as a part of the change it is said before or after: "都再降1dB,除了第1段"."""
    if len(clauses) > 1 and places.takes_out(clauses[0]):
        return [clauses[0] + clauses[1], *clauses[2:]]
    if len(clauses) > 1 and places.takes_out(clauses[-1]):
        return [*clauses[:-2], ",".join(clauses[-2:])]
    return clauses


def _bits(clause):
    """The changes of "第3段再小声一点", each a step of 3 dB; none for any other clause.

    "再小声一点" is for no sound of its own, but for all levels of the plan like "再降3dB".
    """
    found = rules.apply(clause.replace("再", "", 1), work_exists=True)
    ops = found["explicit_ops"] if answers.plain_changes(found) else []
    if any(op["rule"] != "op.level" for op in ops):
        return []
    rows = [answers.amount(op["params"]) if "再" in clause and _all_of_it(op) else None for op in ops]
    ops = [_changes(f"再{all_}")[0] if all_ else op for op, all_ in zip(ops, rows, strict=True)]
    return [dict(op, rule="op.gain") for op in ops]


def perhaps_one(op, other):
    """Whether only the Work tells if two changes are of one sound: "音轨 music" and "音乐"."""
    sounds = [row["params"].get("segment") or {} for row in (op, other)]
    mine, aim = ({k: row[k] for k in answers.OF_A_PLACE if k in row} for row in sounds)
    both = ((mine, aim), (aim, mine))
    return any("audio_id" in a and "audio_id" not in b and rules.may_be(a["audio_id"], b) for a, b in both)


def _all_of_it(op):
    segment = op["params"].get("segment") or {}
    named = segment.get("without") or segment.get("audio_id")
    return bool(segment.get("whole")) and segment.get("track") == "audio" and not named


def back_to_none(params):
    """What a plan tells beside itself of changes that come to nothing where a clip had them before: "再升3dB" for the
    clips that are to have the 3 dB less that one of them has."""
    return [
        {
            "field": "gain_db",
            "value": 0,
            "why": f"{answers.aim(row['segment'])}一共不升不降；其中前面已经改过的，会调回改之前的音量",
        }
        for row in params
        if row.get("gain_db") == 0 and _may_have_had(row["segment"])
    ]


def assumed(said):
    """What a plan tells beside itself where what joined it says no number: "第3段小声一点"."""
    clauses = take_back.clauses(agreement.apart(said)[0] or "")
    unsaid = "，".join(clause for clause in clauses if _bits(clause) or _bits(in_full.aloud(clause)))
    why = f"“{unsaid}”没说多少，先按 {rules.LEVEL_STEP:g} dB 算；要多少可以直接说数字"
    return [{"field": "gain_db", "value": rules.LEVEL_STEP, "why": why}] if unsaid else []


def _with_what_is_known(ops, changes):
    """The changes that words were read as, with what the words cannot tell of them."""
    rows = [{"kind": "atomic", "params": op["params"]} for op in ops]
    rows = same_again.spare({"intents": rows}, changes)["intents"]
    return [dict(op, params=row["params"]) for op, row in zip(ops, rows, strict=True)]


def instead(query, said):
    """The plan that takes the place of the one before, ``None`` when what is said is no plain change."""
    more, now = agreement.apart(said)
    found = rules.apply(more or "", work_exists=True)
    if not more or not answers.plain_changes(found) or None in answers.said_again(found["explicit_ops"]):
        return None
    return ",".join([more, now or agreement.apart(query)[1]])


def _takes_back(query, clause):
    """Whether a clause takes something out of the plan; "第3段别动" does when the plan changes clip 3."""
    fixes = candidates.only_fixes(clause) or take_back.staying_in_part(clause)
    return take_back.says(clause) and not (fixes and take_back.without(query, clause) is None)


def unsure(query, said):
    """``(question, the words it is about)`` where "再加速1.2倍" is of a clip that the plan has at another speed, or
    ``None``."""
    if some := _some_at_a_speed(query, said):
        new, clause, rows, rest = some
        now, this = new["params"]["speed"], answers.aim(new["params"]["segment"])
        has = "，".join(f"{_named(these)}已经是 {was:g} 倍速" for these, was in rows)
        each = [f"{_named(these)}{round(was * now, 2):g}倍速" for these, was in rows]
        each += [f"{_named(rest)}{now:g}倍速"] if any(rest) else []
        return _total_or_on_top(has, clause, this, now, each) + take_back.not_yet(said, clause), clause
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
    return _total_or_on_top(has, clause, this, now, each) + take_back.not_yet(said, clause), clause


def _total_or_on_top(has, clause, this, now, each):
    return (
        f"方案里{has}。“{clause}”是一共 {now:g} 倍速，还是在原来的基础上再乘？一共的话，请说“{this}{now:g}倍速”；"
        f"再乘的话，请说“{'，'.join(each)}”。"
    )


def answered(query, before, said, changes=()):
    """The plan with "1.8倍速" in it, said to the question that ``unsure`` had about the words ``before``.

    It is for the clips those words were about, and for no other clip that the plan has at the same speed. Those of
    them that the plan has at no speed get the one that was asked for, unless they are not to change after all.
    """
    if not (found := _two_speeds(query, before)):
        return _answered_for_all(query, before, said, changes)
    new, _, rows, rest = found
    now, parts = new["params"]["speed"], take_back.clauses(said)
    left_out = rest & _let_go(parts, rest)
    rest = rest - left_out
    beside = left_out.union(*(read[1] for read in map(take_back.read, parts) if read))  # "第1段和第3段不改了"
    said = [part for part in parts if _of_no_use(query, part, beside)]  # "第3段不改了" of what is in no plan
    parts = [part for part in parts if part not in said]
    for n, value in enumerate(_IN_ALL.sub("", part) for part in parts):
        if (speed := _a_speed(value)) is None:
            continue  # "1.8倍速，第3段降3dB"
        if places.groups(value) or places._counted(value):
            parts[n] = value
            continue
        if speed != now and (len(rows) > 1 or rest):
            return None  # "1.8倍速" of clips that are not at one speed: which of them?
        these = _called(_at_a_speed(rows) | rest) if left_out else answers.aim(new["params"]["segment"])
        parts[n] = these + value
    if to_go := rest - _clips([op for part in parts if not _on_top(part) for op in _changes(part) if not _level(op)]):
        parts.append(f"{_called(to_go)}{now:g}倍速")
    words = ",".join(parts)
    left = joined(query, words, changes) or take_back.without(query, words)
    return left if left and settled(query, before, ",".join([*parts, *said]), left) else None


def _answered_for_all(query, before, said, changes):
    """``answered`` where the words ``before`` are of every clip: "第2段1.8倍速,第3段不改了" to "每段再加速1.2倍"."""
    if not (found := _some_at_a_speed(query, before)):
        return None
    new, _, rows, rest = found
    parts = take_back.clauses(said)
    gone = _let_go_of(parts)
    if reach.less(rest, gone) and not any(reach.less(rest, gone)) and len(rows) == 1:  # "只改第2段,1.8倍速"
        bare = [_IN_ALL.sub("", part) for part in parts]
        parts = [
            _named(rows[0][0]) + one if tells_a_speed(one) else part for one, part in zip(bare, parts, strict=True)
        ]
    told = [op for part in parts if not _on_top(part) for op in _changes(part) if op["complete"] and not _level(op)]
    aims = [reach.of(op["params"].get("segment") or {}) for op in told]
    if None in aims or any(reach.less(mine, [*aims, *gone]) != (False, frozenset()) for mine, _ in rows):
        return None  # nothing is told of a clip that has a speed already
    if (rest := reach.less(rest, [*aims, *gone])) is None:
        return None
    fixes = [part for part in parts if candidates.only_fixes(part) and take_back.read(part)]
    parts = [f"{_called(take_back.read(part)[1])}不改了" if part in fixes else part for part in parts]
    said = [part for part in parts if take_back.read(part) and take_back.without(query, part) is None]
    parts = [part for part in parts if part not in said]
    parts += [f"{_named(rest)}{new['params']['speed']:g}倍速"] if any(rest) else []
    words = ",".join(parts)
    left = joined(query, words, changes) or take_back.without(query, words)
    if not left or not settled(query, before, ",".join([*parts, *said]), left):
        return None
    return beside(left, ",".join(fixes)) if fixes else left  # "第3段别动" is to hold from now on


def without_some(query, before, said):
    """``(what is to be told of it, the words ``before`` without these clips)`` where what is said takes clips out of
    the question that the plan does not change at all: "第3段不改了"."""
    if not (found := _two_speeds(query, before)):
        return _without_some_of_all(query, before, said)
    new, _, rows, rest = found
    aims = [take_back.numbers(op["params"].get("segment") or {}) for op in _changes_of(query)]
    if None in aims:  # "最后一段" of the plan may be that clip
        return None
    if not (gone := rest & _let_go(take_back.clauses(said), rest) - set().union(*aims)):
        return None
    now, clips = new["params"]["speed"], _at_a_speed(rows) | (rest - gone)
    parts = [part for part in take_back.clauses(said) if not _of_no_use(query, part, gone)]
    told = f"好，{_called(gone)}不改。{take_back.NOT_YET if take_back.not_yet(','.join(parts), None) else ''}"
    return told, f"{_called(clips)}再{'加速' if now > 1 else '放慢'}{now:g}倍"


def _without_some_of_all(query, before, said):
    """``without_some`` where the words ``before`` are of every clip."""
    if not (found := _some_at_a_speed(query, before)):
        return None
    new, _, _, rest = found
    parts = take_back.clauses(said)
    aims = [reach.of(op["params"].get("segment") or {}) for op in _changes_of(query)]
    left = None if None in aims else reach.less(rest, _let_go_of(parts))
    gone = left and reach.less(reach.both(rest, reach.others(left)), aims)  # not what the plan changes otherwise
    if not gone or gone[0] or not gone[1]:
        return None
    now, every = new["params"]["speed"], reach.less(reach.of(new["params"]["segment"]), [gone])
    parts = [part for part in parts if not (_let_go_of([part]) and take_back.without(query, part) is None)]
    told = f"好，{_named(gone)}不改。{take_back.NOT_YET if take_back.not_yet(','.join(parts), None) else ''}"
    return told, f"{_named(every)}再{'加速' if now > 1 else '放慢'}{now:g}倍"


def settled(query, before, said, left):
    """Whether what is said clears up the question about the words ``before``, with ``left`` as the plan after it.

    Another change of the same clip does not: "第2段降3dB" tells no speed. Nor does an answer for some of the clips.
    """
    parts = take_back.clauses(said)
    told = [op for clause in parts if not _on_top(clause) for op in _changes(clause) if op["complete"]]
    if some := _some_at_a_speed(query, before):
        return left is not None and _all_told(some[0], told, parts)
    if found := _two_speeds(query, before):
        new, _, rows, rest = found
        fast = [op for op in told if not _level(op)]
        if left is None or any(answers.same_aim(op, new["params"]["segment"]) for op in fast):
            return left is not None
        after = [op for op in _changes_of(left) if not _level(op)]
        still = [op for op in after if _overlap(op, new)]
        if rest - _let_go(parts, rest) - _clips(after):
            return False
        if any(clips is True for clips, _ in rows):
            return not still
        return not (_clips(still) & _at_a_speed(rows)) - _clips(fast)
    clips = take_back.named(before)
    if not take_back.about_the_same(before, said):
        return False
    # a question about more than one clause may be about a clip of one of them
    each = all if len(take_back.clauses(before)) == 1 else any
    if left is None:
        return each(n in take_back.named(said) for n in clips)
    plan, after = _changes_of(query), _changes_of(left)
    kept = _let_go(parts, clips, any_kind=True)
    return each(n in kept or _cleared(n, plan, after, told) for n in clips)


def beside_a_doubt(said):
    """Whether words only tell what is not to change, and changes beside that: "第1段别动,第2段不改了" that could not be
    counted in is still about the plan, not a request of its own."""
    parts = [part for part in take_back.clauses(said) if not agreement.agrees(part) and not agreement.thanks(part)]
    kept = [part for part in parts if take_back.read(part)]
    return bool(kept) and all(part in kept or _changes(part) for part in parts)


def to_the_point(query, before, said):
    """What is said to the question about the words ``before``, without "第3段不改了" of a clip that is in no plan."""
    clips, parts = take_back.named(before), take_back.clauses(said)
    left = [part for part in parts if not _of_no_use(query, part, clips)]
    return ",".join(left) if left else said


def _at_a_speed(rows):
    """The clips that ``_two_speeds`` found at a speed already."""
    return set().union(*(clips for clips, _ in rows))


def _cleared(clip, plan, after, told):
    """Whether an answer says what is to become of a clip that a question was about."""
    there = [op for op in plan if clip in _clips([op])]
    if not there:  # it was about what the work has, which can only be a level
        return any(_level(op) and clip in _clips([op]) for op in after)
    now = _of_each(after, {clip})
    if any(now.get(which) != value for which, value in _of_each(there, {clip}).items()):
        return True
    return any(_level(op) == _level(new) and _overlap(op, new) for op in there for new in told if clip in _clips([new]))


def _let_go(clauses, clips, *, any_kind=False):
    """The ``clips`` that the clauses leave as they are: "第3段不改了", "第3段别动", all but clip 2 for "只改第2段"."""
    out = set()
    for only, named, sound, kind in filter(None, (take_back.read(clause) for clause in clauses)):
        if any_kind or (sound is None and kind in (None, "speed")):
            out |= clips if only and any_kind else clips - named if only else clips & named
    return out


def _of_no_use(query, clause, clips):
    """Whether a clause takes nothing out of the plan but leaves these clips as they are, or all but those it changes."""
    found = None if candidates.only_fixes(clause) else take_back.read(clause)
    return bool(found and (found[0] or found[1] <= clips) and take_back.without(query, clause) is None)


def _a_speed(value):
    """The one speed that a clause tells, of any clip or of none, or ``None``."""
    placed = places.groups(value) or places._counted(value)
    told = _changes(value if placed else "第1段" + value)
    return told[0]["params"].get("speed") if len(told) == 1 else None


def tells_a_speed(said):
    """Whether words are a speed for no clip they name: "1.8倍速" that fits no answer has to be asked about again."""
    parts = [_IN_ALL.sub("", part) for part in take_back.clauses(said)]
    return any(_a_speed(part) and not (places.groups(part) or places._counted(part)) for part in parts)


def _changes(words):
    return rules.apply(words, work_exists=True)["explicit_ops"]


def _changes_of(query):
    """The changes of a request that may say how to deliver them: "第2段降3dB,先给方案"."""
    return _changes(agreement.apart(query)[0] or query)


def _of_each(ops, clips):
    """``{(clip, "speed" or its sound): value}`` for the clips."""
    return {
        (n, answers.whose(op["params"]["segment"]) if _level(op) else "speed"): answers.amount(op["params"])
        for op in ops
        for n in _clips([op]) & clips
    }


def _among(plan, told):
    """The clips that are told by their numbers and that the plan changes for sure, also as "每段"."""
    mine = [row for op in plan if (row := reach.of(op["params"].get("segment")))]
    aims = [row for new in told if (row := reach.of(new["params"].get("segment")))]
    each = [frozenset({n}) for but, clips in aims if not but for n in clips]
    return {n for one in each if reach.surely_in((False, one), mine) for n in one}


def _clips(ops):
    return set().union(*(take_back.numbers(op["params"].get("segment") or {}) or () for op in ops))


def _called(clips):
    return places.words({"places": [[n, n] for n in sorted(clips)], "but": False})


def beside(query, said):
    """The plan with "第3段别动" in it, or what is to be done now for "第3段别动,直接改"; ``None`` for words that ask for
    more than that."""
    request, delivery = agreement.apart(query)
    delivery = "直接出片" if any(map(agreement.goes_ahead, take_back.clauses(said))) else delivery
    kept = [clause for clause in take_back.clauses(said) if not agreement.agrees(clause)]
    if not request or not kept or not all(map(take_back.only_stays, kept)):
        return None
    return ",".join([request, *kept, *filter(None, [delivery])])


def with_the_rest(query, left, rest, changes=()):
    """What is left of a plan ("" for nothing) with the other things that were said beside what it lost, or ``None``
    where they are no plain change: "第2段降1dB", "第2段不改了" or "第3段别动"."""
    if not rest:
        return left
    if not left:
        return "" if take_back.only_stays(rest) else instead(query, rest)
    if (more := joined(left, rest, changes)) is None and (more := take_back.without(left, rest)) is None:
        return beside(left, rest)
    return more


def beside_a_kept_sound(query, said):
    """The plan beside words that only tell that one sound of a clip is to stay ("第2段原声别动", kept in the session), or
    ``None`` for other words."""
    clauses = [part for part in take_back.clauses(said) if not agreement.agrees(part) and not agreement.thanks(part)]
    fixes = [part for part in clauses if not take_back.staying_in_part(part)]  # and "第3段别动" beside it
    if fixes == clauses or any(not candidates.only_fixes(c) or _takes_back(query, c) for c in fixes):
        return None
    if fixes:
        sounds = [clause for clause in clauses if clause not in fixes]
        off = any(_takes_back(query, clause) for clause in sounds)  # "第3段别动,第2段原声别动" beside "整体降3dB"
        return take_back.without(query, ",".join([*sounds, *fixes])) if off else beside(query, ",".join(fixes))
    around = [told for part in clauses if (told := _around_the_music(query, part)) != part]
    return (beside(query, around[0]) if around else None) or query


def _around_the_music(query, clause):
    """ "第2段音乐别动" as "音乐别动" beside "整体降3dB": it goes on under the other clips."""
    kept = take_back.staying_in_part(clause)
    aims = [op["params"].get("segment") or {} for op in _changes_of(query) if _level(op)]
    whole = any(aim.get("whole") and aim.get("track") == "audio" and aim.get("without") != parts.MUSIC for aim in aims)
    whole = whole and kept and kept[0]["only"] == ["music"]
    return "音乐别动" if whole else clause


def _two_speeds(query, said):
    """``(the change, its clause, [(clips, their speed in the plan)], its other clips)`` where the speed that is said
    may be on top of the one in the plan."""
    found = rules.apply(agreement.apart(query)[0] or query, work_exists=True)
    ops = found["explicit_ops"] if answers.plain_changes(found) else []  # nothing joins a plan that is no plain change
    for clause in filter(_on_top, take_back.clauses(said)):
        for new in rules.apply(clause, work_exists=True)["explicit_ops"]:
            fast = [op for op in ops if all(row["complete"] and "speed" in row["params"] for row in (op, new))]
            rows = [(shared, op["params"]["speed"]) for op in fast if (shared := _shared(op, new))]
            if rows:
                return new, clause, *_by_speed(rows, take_back.numbers(new["params"].get("segment") or {}))
    return None


def _shared(op, new):
    """``_overlap`` as numbers, ``True`` for all that ``new`` is for, or ``None`` where numbers do not tell it."""
    shared, aim = _overlap(op, new), new["params"]["segment"]
    if shared is True or not shared:
        return shared
    return True if shared == reach.of(aim) else set(shared[1]) if take_back.numbers(aim) else None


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
    """Whether a value may be on top of the one before; "第2段到第3段再加速1.2倍" names clips with its "到", no value."""
    for place in reversed(places.groups(clause)):
        clause = clause[: place["span"][0]] + "@" + clause[place["span"][1] :]
    return bool(_MORE.search(clause)) and not _TO.search(clause)


def _with_one(ops, new, clause, *, alone):
    """The changes with one more: on top of the same one for "再降3dB", in its place for "降5dB", or beside them."""
    aim, step = new["params"].get("segment") or {}, bool(_MORE.search(clause)) and "gain_db" in new["params"]
    nowhere = aim.get("unread") and not (answers.NAMED.search(clause) or places.groups(clause))
    if nowhere and step and alone:  # "再降3dB": all levels of the plan
        return _all_further(ops, new)
    if not new["complete"] or not (answers.has_a_place(aim) or aim.get("whole")):
        return None
    if not _level(new) and _on_top(clause):
        speeds = [op for op in ops if not _level(op)]
        return None if any(_shared(op, new) for op in speeds) or _in_part(speeds, new) else [*ops, new]
    if parts.every_sound(new) and not step:  # "整体降5dB" is instead of every level
        news = _of_what_they_had(new, [op["params"] for op in ops])
        for op in filter(_level, ops):
            news = [dict(row, params=same_again.anew(row["params"], op["params"])) for row in news]
        return [*(op for op in ops if not _level(op)), *news]
    ops, news = _in_parts(ops, new)
    for part in news:
        ops = _merged(ops, part, step)
    return _some(ops)


def _of_what_they_had(new, changes):
    """ "整体降5dB" with each sound by itself, clip by clip, that some clips had a part of already: what they are to get is
    told of that sound alone."""
    return parts.told_by_clip(new, [change["segment"] for change in changes if same_again.had_it(change)])


def in_parts(words, changes):
    """The words of a request that comes instead of these changes, with "整体降5dB" as ``_of_what_they_had`` has it."""
    request, delivery = agreement.apart(words)
    ops = _changes(request or words)
    news = [row for op in ops for row in (_of_what_they_had(op, changes) if parts.every_sound(op) else [op])]
    told = answers.said_again(news) if len(news) > len(ops) else [None]
    return words if None in told else ",".join([*told, *filter(None, [delivery])])


def _merged(ops, new, step):
    """The changes with one more that is of a sound and of clips by itself, see ``_in_parts``."""
    if any(_perhaps_of_one(op, new) for op in ops):
        return _in_order(ops, new, step)
    aim = reach.of(new["params"].get("segment"))
    out, left = [], aim
    for op in ops:
        shared = _overlap(op, new) if _level(op) == _level(new) else None
        if shared is True and step:  # the very same place, whether or not it is told by numbers
            return [*out, _summed(op, new), *ops[ops.index(op) + 1 :]]
        if not step and not _apart(op, new):
            new = dict(new, params=same_again.anew(new["params"], op["params"]))
        if not shared:
            out.append(op)
        elif shared is not True:
            out += _at(op, reach.both(reach.of(op["params"]["segment"]), reach.others(shared)))
            if step:
                out += [_summed(row, new) for row in _at(op, shared)]
                left = reach.both(left, reach.others(shared))
    return [*out, *([new] if left == aim else _at(new, left))]


def _all_further(ops, step):
    """Every level of the plan with a step on top, ``None`` where it has none. One that goes on from another has it from
    that one; where only the Work tells whether it does, it is not told which clips are to have the step."""
    levels = [op for op in ops if _level(op)]
    on_top = [op for op in levels if op["params"]["segment"].get("over") == "more"]
    first = [op["params"]["segment"] for op in levels if op not in on_top]
    rows = [row for row in map(reach.of, first) if row]
    for op in on_top:
        mine = reach.of(op["params"]["segment"])
        if not any(row.get("whole") for row in first) and not (mine and reach.surely_in(mine, rows)):
            return None
    return _some([_summed(op, step) if op in levels and op not in on_top else op for op in ops]) if levels else None


def _perhaps_of_one(op, new):
    """Whether a change may be of a clip that ``op`` changes as well, where only the Work tells: "最后1段", "第3段"."""
    kind, aims = "level" if _level(new) else "speed", [row["params"].get("segment") or {} for row in (op, new)]
    alike = _level(op) == _level(new) and rules.may_be_one(*aims, kind)
    return alike and ("over" in aims[0] or not _overlap(op, new))


def _in_order(ops, new, step):
    """The changes with one more that is told to go on from those before it or to stand in their place, clip by clip.

    A step joins one that is told for the very same place, unless another may stand in the place of that since.
    """
    if step:
        for n, op in reversed([*enumerate(ops)]):
            if _level(op) and _overlap(op, new) is True:
                return [*ops[:n], _summed(op, new), *ops[n + 1 :]]
            if _level(op) and op["params"]["segment"].get("over") != "more" and _perhaps_of_one(op, new):
                break
        return [*ops, _over(new, "more")]
    out = []
    for op in ops:
        shared = _overlap(op, new) if _level(op) == _level(new) else None
        if not _apart(op, new):
            new = dict(new, params=same_again.anew(new["params"], op["params"]))
        if not shared:
            out.append(op)
        elif shared is not True:
            out += _at(op, reach.both(reach.of(op["params"]["segment"]), reach.others(shared)))
    beside = any(_perhaps_of_one(op, new) for op in out)
    return [*out, _over(new, "instead") if beside else new]


def _in_order_still(words, ops):
    """Whether the words tell which changes go on from the ones before them, or stand in their place, like ``ops``."""

    def over(rows):
        return [(row["params"].get("segment") or {}).get("over") for row in rows]

    return not any(over(ops)) or over(ops) == over(_changes(",".join(words)))


def _in_parts(ops, new):
    """The changes and the new one, with "整体降3dB" in parts where others are of one sound or of a clip (``parts.apart``)."""
    rows = [op["params"].get("segment") or {} for op in (*ops, new) if _level(op)]
    named = [row for row in rows if answers.has_a_place(row)]  # "第2段降1dB" is of its own sound
    clips = [parts.OWN if answers.whose(row)[0] == "own" else parts.of_a_clip(row) for row in named]
    sounds = [sound for n, sound in enumerate(clips) if sound and sound not in clips[:n]]
    for one in (sound for row in rows for sound in parts.sounds(row)):
        sounds += [one] if one not in sounds else []
    news = [new]
    if any((row.get("without") or {}).get("track") == "voice" for row in rows):
        sounds = parts.apart_from_one_another(sounds)
    for sound in sounds:
        ops, news = (parts.apart(row, sound, clip_by_clip=sound in clips) for row in (ops, news))
    return ops, news


def _some_at_a_speed(query, said):
    """``(the change, its clause, [(reach, speed in the plan)], the reach of its other clips)``, see ``_in_part``."""
    ops = [op for op in _changes_of(query) if op["complete"] and not _level(op)]
    for clause in filter(_on_top, take_back.clauses(said)) if ops else ():
        for new in _changes(clause):
            if new["complete"] and not _level(new) and (found := _in_part(ops, new)):
                return new, clause, *found
    return None


def _all_told(new, told, parts=()):
    """Whether speeds are told for every clip that ``new`` is of, but for the clips that the clauses let go of."""
    aims = [reach.of(op["params"].get("segment") or {}) for op in told if not _level(op)]
    left = reach.less(reach.of(new["params"]["segment"]), [aim for aim in aims if aim])
    left = left and reach.less(left, _let_go_of(parts))
    return left is not None and not any(left)


def _let_go_of(clauses):
    """The reaches that the clauses leave as they are, see ``_let_go``."""
    reads = [read for read in map(take_back.read, clauses) if read and read[2] is None and read[3] in (None, "speed")]
    return [(bool(only), frozenset(clips)) for only, clips, *_ in reads]


def _named(these):
    return places.words({"places": [[n, n] for n in sorted(these[1], key=lambda n: (n < 0, n))], "but": these[0]})


def _in_part(speeds, new):
    """``([(reach, speed)], the reach of the others)`` where a speed for every clip, or for a range up to the last one,
    is of clips that the plan has at a speed and of others; ``None`` when it is not."""
    aim = new["params"].get("segment") or {}
    left, rows = reach.of(aim), []
    if left is None or take_back.numbers(aim):
        return None
    for op in speeds:
        shared = _overlap(op, new)
        if shared is True or (shared and shared == reach.of(aim)):
            return None  # one speed for all of them, see ``_shared``
        if shared:
            rows.append((shared, op["params"]["speed"]))
            left = reach.both(left, reach.others(shared))
    return (rows, left) if rows else None


def _over(op, how):
    segment = {k: v for k, v in op["params"]["segment"].items() if k != "over"}
    return dict(op, params=dict(op["params"], segment=dict(segment, over=how) if how else segment))


def _at(op, these):
    """A change for these clips alone, ``[]`` when there are none."""
    but, clips = these
    return [take_back.narrowed(op, clips, but=but)] if clips else [op] if but else []


def _level(op):
    return any(key in op["params"] for key in _LEVELS)


def _overlap(op, other):
    """The clips two changes of one sound share (``_reach``), ``True`` for all of both, or ``None`` for none for sure."""
    mine, aim = op["params"].get("segment") or {}, other["params"].get("segment") or {}
    alike = answers.whose(mine) == answers.whose(aim)
    if answers.same_aim(op, aim) or (alike and places.where(mine) == places.where(aim)):
        return True
    if _level(op) and not alike:
        return None  # two sounds; a clip has one speed for all of it
    mine, aim = reach.of(mine), reach.of(aim)
    if not mine or not aim or reach.untold(mine, aim):
        return None
    shared = reach.both(mine, aim)
    return shared if any(shared) else None


def _apart(op, other):
    """Whether a change is of other clips for sure than those that ``op`` was asked for; "最后一段" may be any of them."""
    segment = op["params"].get("segment") or {}
    clips = [take_back.numbers(row) for row in (segment.get("named", segment), other["params"]["segment"])]
    return None not in clips and not clips[0] & clips[1]


def _summed(op, step):
    """A change with another on top of it."""
    key = next(key for key in _LEVELS if key in op["params"])
    value = round(op["params"][key] + step["params"]["gain_db"], 3)
    return dict(op, params=same_again.with_value(op["params"], key, value))


def _some(ops):
    """The changes without those that come to nothing, unless a clip had that one already or may be told another level
    beside it: "第3段降0dB,最后1段降5dB"."""

    def beside(op, other):
        mine, aim = (row["params"].get("segment") or {} for row in (op, other))
        one, two = reach.of(mine), reach.of(aim)
        alike = op is not other and _level(other) and answers.whose(mine) == answers.whose(aim)
        return bool(alike and one and two and reach.untold(one, two))

    return [
        op
        for op in ops
        if op["params"].get("gain_db") != 0
        or op["params"]["segment"].get("over") == "instead"
        or _may_have_had(op["params"].get("segment") or {})
        or any(beside(op, other) for other in ops)
    ]


def _may_have_had(segment):
    """Whether a clip of a change may have had it before, so that none of it in the end is a change of that clip."""
    clips = take_back.numbers(segment)
    rows = [take_back.numbers(place) for key in ("had", "had_own") for place in segment.get(key, ())]
    return any(None in (clips, row) or clips & row for row in rows)
