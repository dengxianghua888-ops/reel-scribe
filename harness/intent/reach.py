"""Which clips a place holds, as far as its words tell: "每段", "除了第1段", "第2段到最后1段", "最后1段".

A reach is ``(but, clips)``: these clips, or with ``but`` all the others, so that "每段" is all but none. A clip told
from the end is a negative number, and whether the 3rd clip is the last one takes the Work to tell (``untold``).
"""


def of(segment):
    """The reach of a segment, ``None`` where the words do not tell which clips it is about."""
    segment = segment or {}
    index = segment.get("index")
    rows = [[index, index]] if index is not None else segment.get("places") or []
    but, told = bool(segment.get("but")), [n for row in rows for n in row]
    if not told or not all(isinstance(n, int) and 0 < abs(n) < 1000 for n in told):
        return None
    if len(rows) == 1 and rows[0][0] > 0 > rows[0][1]:  # "第3段之后的" are all but the first three
        first, last = rows[0]
        return not but, frozenset([*range(1, first), *range(last + 1, 0)])
    if any(first * last < 0 for first, last in rows):
        return None
    return but, frozenset(n for first, last in rows for n in range(first, last + 1))


def others(reach):
    return not reach[0], reach[1]


def both(one, other):
    """The clips that two reaches share."""
    (but, clips), (also_but, more) = one, other
    if but and also_but:
        return True, clips | more
    return False, more - clips if but else clips - more if also_but else clips & more


def untold(one, other):
    """Whether only the Work tells what two reaches share: the 3rd clip may be the last one, the 1st is not."""
    return any(a * b < 0 and {a, b} != {1, -1} for a in one[1] for b in other[1])


def less(one, more):
    """A reach without the clips of the others; ``None`` where only the Work tells which these are."""
    for other in more:
        if one is None or untold(one, other):
            return None
        one = both(one, others(other))
    return one


def apart(one, other):
    """Whether two reaches share no clip for sure."""
    return not untold(one, other) and not any(both(one, other))


def may_share(one, other):
    """Whether two segments may hold one clip, as far as their words tell. All of a sound holds every clip."""
    if not one or not other or one.get("whole") or other.get("whole"):
        return True
    mine, aim = of(one), of(other)
    return mine is None or aim is None or not apart(mine, aim)


def surely_in(one, rows):
    """Whether every clip of a reach is in one of ``rows`` for sure: the 2nd clip is in "除了最后1段" or in "最后1段"."""
    but, clips = one
    if any(not untold(one, row) and not any(both(one, others(row))) for row in rows):
        return True
    if not but and len(clips) > 1:
        return all(surely_in((False, frozenset({n})), rows) for n in clips)
    for n, (all_but, left_out) in enumerate(rows):
        if all_but and (but or not clips & left_out):
            rest = [*rows[:n], *rows[n + 1 :]]
            perhaps = left_out - clips if but else {e for e in left_out if untold(one, (False, {e}))}
            if all(surely_in((False, frozenset({e})), rest) for e in perhaps):
                return True
    return False
