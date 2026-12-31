"""Which voice the words of a conversation leave alone, or let change.

A task spec lists them all as ``voice``. Its ``voices`` says, for each of those lists, whether that is ``own``, the
sound the clips were recorded with ("原声"), ``over``, a track laid over it ("旁白"), or ``any`` of the two ("人声").
"""

import re

from harness.intent import further, held_back, kept_only, rules
from harness.intent import normalize as nz

FIELDS = ("frozen", "protected", "frozen_all_except")
CALLED = {"own": "原声", "over": "旁白", "any": "人声"}
_NARRATION = re.compile("配音|画外音|解说")
# "给第2段加个配音", "换成女声配音", "解说词": something is to be made, or is not the sound
_MADE = re.compile(
    "加(?![大高强重\\d])|配(?!音)|做|生成|录|换|找|补|添|写|删|去掉|去除|(?i:AI)|[词稿员]|字幕|[男女]声|视频|风格"
)
# "除了旁白", "旁白改回去", "旁白也一样", "旁白就不改了", "旁白静音"
_SAID_OF = re.compile("除了?|[以之]外|[改调变]回|恢复|撤[回销]|一样|旁白[就都也先]*不[用改]|只改|静音|关[掉了闭]")


def named(spec, field):
    """The voices one list of a spec names; a spec that does not tell means either."""
    return [*(spec.get("voices") or {}).get(field, ["any"])] if "voice" in spec[field] else []


def names(kinds, whose):
    """The words for kinds of things that a list of a spec names, with ``whose`` for the voices: ``["字幕", "旁白"]``."""
    objects = rules.default_rules()["freeze"]["objects"]
    out = [objects[kind].split("|")[0] for kind in sorted(kinds) if kind != "voice"]
    return out + [CALLED[one] for one in (whose or ["any"] if "voice" in kinds else ())]


def _less(kinds, freed):
    """What is still left alone once ``freed`` may change: of "人声", freeing the narration leaves the clips' own."""
    if "any" in freed or {"own", "over"} <= freed:
        return []
    rest = [("over" if "own" in freed else "own") if kind == "any" and freed else kind for kind in kinds]
    return [kind for kind in dict.fromkeys(rest) if kind not in freed]


def _both(before, mine):
    """What two exceptions let change together: "人声" and "旁白" have the narration in common."""
    wide = [k for k in mine if k in before or "any" in before] + [k for k in before if "any" in mine]
    return [*dict.fromkeys(wide)]


def carried(last, own, spec, freed, everything):
    """``{list: voices}`` for a turn: ``last`` is the spec before it, ``own`` what its words fix themselves
    (``rules.extract_freeze``) and ``spec`` the turn with the lists already merged, bar the voices still held.

    ``freed`` are the voices its words let change again, ``everything`` whether they let all of it change.
    """
    out = {}
    for field in ("frozen", "protected"):
        before = [] if everything else named(last, field)
        kinds = _less([*dict.fromkeys([*before, *own["voices"][field]])], freed)
        if kinds or "voice" in spec[field]:
            out[field] = kinds or ["any"]
    if "voice" in spec["frozen_all_except"]:
        before = [] if everything else named(last, "frozen_all_except")
        before += [kind for kind in sorted(freed) if kind not in before] if last["frozen_all_except"] else []
        mine = own["voices"]["frozen_all_except"]
        kinds = _both(before, mine) if before and mine else before or mine
        if before and mine and not kinds:  # only "旁白", then only "原声": asked about before it is touched
            kinds, out["frozen"] = mine, [*dict.fromkeys([*out.get("frozen", []), *mine])]
        out["frozen_all_except"] = kinds or ["any"]
    return out


def in_one_word(words):
    """The words with "旁白" for "配音", "画外音" and "解说" where that sound is to be louder or quieter, is to stay as it is,
    or is told how it is: "配音别动,第2段再降1dB". What is to be made keeps its name, and so does a track or a file."""
    text = nz.normalize(words)
    if not _NARRATION.search(text) or nz.spoken(words) != text or rules.TRACK_ID.search(text):
        return words
    if any(nz.is_in_a_file_name(text, m.end()) for m in _NARRATION.finditer(text)):
        return words

    def is_heard(clause):
        r1 = rules.apply(clause, work_exists=True)
        if r1["frozen"] or r1["protected"] or r1["frozen_all_except"] or _SAID_OF.search(clause):
            return True
        if any({"gain_db", "gain_to_db"} & {*op["params"]} for op in r1["explicit_ops"]):
            return True
        if held_back.which_way(clause) or further.complains(clause) or further.stays(clause):
            return True
        return bool(kept_only.praises(clause) or rules.DROWNED.search(clause))

    out = []
    for clause, _ in rules.clauses(text):
        now = _NARRATION.sub("旁白", clause)
        out.append(now if now != clause and not _MADE.search(clause) and is_heard(now) else clause)
    now = ",".join(out)
    return (
        now
        if any("旁白" in clause for clause in out) and out != [clause for clause, _ in rules.clauses(text)]
        else words
    )
