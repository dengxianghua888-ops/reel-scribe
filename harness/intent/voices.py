"""Which voice the words of a conversation leave alone, or let change.

A task spec lists them all as ``voice``. Its ``voices`` says, for each of those lists, whether that is ``own``, the
sound the clips were recorded with ("原声"), ``over``, a track laid over it ("旁白"), or ``any`` of the two ("人声").
"""

from harness.intent import rules

FIELDS = ("frozen", "protected", "frozen_all_except")
CALLED = {"own": "原声", "over": "旁白", "any": "人声"}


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
