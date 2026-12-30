"""Which repetitions of a pattern can read the same words in two ways, and words that show it.

"(?:好|了|好了)*" reads "好了" as one part or as two. Each repeat of it doubles the ways to split a message, and a match
that fails tries them all. Here the pattern becomes a graph: its characters, and which may follow which. Two readings of
the same words are two walks from a character back to itself over the same words.
"""

import functools
import re
from collections import Counter, defaultdict, deque
from re import _constants as sre
from re import _parser as parser

REPEATS = (sre.MAX_REPEAT, sre.MIN_REPEAT, sre.POSSESSIVE_REPEAT)
MANY = 8  # "{1,6}" is so many copies, more than this counts as a repetition without an end


def _letters(tree):
    """The characters a pattern names."""
    for op, given in tree:
        if op in (sre.LITERAL, sre.NOT_LITERAL):
            yield chr(given)
        elif op is sre.IN:
            for kind, what in given:
                yield from (chr(n) for n in ([what] if kind is sre.LITERAL else what if kind is sre.RANGE else ()))
        elif op is sre.BRANCH:
            for branch in given[1]:
                yield from _letters(branch)
        elif op is sre.SUBPATTERN:
            yield from _letters(given[3])
        elif op in REPEATS:
            yield from _letters(given[2])
        elif op is sre.ATOMIC_GROUP:
            yield from _letters(given)


def _is_in(char, rows):
    def fits(kind, what):
        if kind is sre.CATEGORY:
            name = str(what)
            digit, space = char.isdigit(), char.isspace()
            is_it = digit if "DIGIT" in name else space if "SPACE" in name else char.isalnum() or char == "_"
            return is_it != ("NOT" in name)
        return chr(what) == char if kind is sre.LITERAL else kind is sre.RANGE and what[0] <= ord(char) <= what[1]

    return any(fits(*row) for row in rows) != (rows[0][0] is sre.NEGATE)


class _Graph:
    """The characters of a pattern by number: ``fits`` says which each may be, ``then`` counts the ways to the next."""

    def __init__(self, tree):
        self.letters = sorted({*_letters(tree), *" 0x,嚯"})
        self.fits, self.then, self.loops = [], Counter(), []
        _, self.first, _ = self._row(tree)
        self.next = defaultdict(list)
        for one, other in self.then:
            self.next[one].append(other)

    def _one(self, fits):
        self.fits.append(frozenset(filter(fits, self.letters)))
        here = Counter([len(self.fits) - 1])
        return False, here, here

    def _join(self, last, first):
        for one, n in last.items():
            for other, m in first.items():
                self.then[one, other] += n * m

    def _row(self, tree):
        """``(may be empty, how it may begin, how it may end)``"""
        parts = (part for op, given in tree for part in self._parts(op, given))
        empty, first, last = True, Counter(), Counter()
        for may, begins, ends in parts:
            self._join(last, begins)
            first = first + begins if empty else first
            last = last + ends if may else ends
            empty = empty and may
        return empty, first, last

    def _parts(self, op, given):
        if op is sre.LITERAL:
            yield self._one(lambda char: char == chr(given))
        elif op is sre.NOT_LITERAL:
            yield self._one(lambda char: char != chr(given))
        elif op is sre.ANY:
            yield self._one(lambda char: char != "\n")
        elif op is sre.IN:
            yield self._one(lambda char: _is_in(char, given))
        elif op is sre.BRANCH:
            ways = [self._row(branch) for branch in given[1]]
            begins, ends = (sum((way[n] for way in ways), Counter()) for n in (1, 2))
            yield any(way[0] for way in ways), begins, ends
        elif op in (sre.SUBPATTERN, sre.ATOMIC_GROUP):
            yield self._row(given[3] if op is sre.SUBPATTERN else given)
        elif op in REPEATS:
            yield from self._repeated(op, *given)

    def _repeated(self, op, least, most, tree):
        if most > MANY:
            start = len(self.fits)
            empty, first, last = self._row(tree)
            self._join(last, first)
            if op is not sre.POSSESSIVE_REPEAT:  # which never tries another way
                self.loops.append(range(start, len(self.fits)))
            yield empty or least == 0, first, last
            return
        for n in range(most):
            empty, first, last = self._row(tree)
            yield empty or n >= least, first, last

    def walk(self, start, goal, steps):
        """The characters on the shortest way from ``start`` to ``goal``, with ``goal`` and at least one step."""
        came, todo = {}, deque([start])
        while todo and goal not in came:
            here = todo.popleft()
            for step in steps(here):
                if step not in came:
                    came[step] = here
                    todo.append(step)
        if goal not in came:
            return None
        way = [goal]
        while came[way[-1]] != start:
            way.append(came[way[-1]])
        return way[::-1]


def _word(sets):
    return "".join(min(some, key=lambda char: (not "\u4e00" <= char <= "\u9fff", char)) for some in sets)


def two_ways(pattern):
    """``[(what comes before, words that are read in two ways when they are repeated)]`` of a compiled pattern."""
    graph, found = _Graph(parser.parse(pattern.pattern, pattern.flags)), []

    def before(char):
        ways = [[start, *(graph.walk(start, char, graph.next.__getitem__) or [])] for start in graph.first]
        ways = [way for way in ways if way[-1] == char]
        return _word(graph.fits[n] for n in min(ways, key=len)) if ways else ""

    for loop in graph.loops:

        @functools.cache
        def both(pair, loop=loop):  # two walks over the same words, a step of each
            rows = [(one, other) for one in graph.next[pair[0]] if one in loop for other in graph.next[pair[1]]]
            return [(one, other) for one, other in rows if other in loop and graph.fits[one] & graph.fits[other]]

        def round_trip(char, by, both=both):
            there = graph.walk((char, char), by, both)
            back = there and graph.walk(by, (char, char), both)
            return there + back if back else None

        for char in loop:  # not only the first: what a lookahead rules out must not hide another
            apart = [pair for one in graph.next[char] for pair in both((char, char)) if pair[0] == one != pair[1]]
            twice = [(n, n) for n in graph.next[char] if n in loop and graph.then[char, n] > 1]
            ways = filter(None, (round_trip(char, by) for by in dict.fromkeys([*apart, *twice])))
            if way := next(ways, None):
                found.append((before(char), _word(graph.fits[one] & graph.fits[other] for one, other in way)))
    return [*dict.fromkeys(found)]


def compiled(value):
    """The compiled patterns in a value of a module, those in its tables as well."""
    if isinstance(value, re.Pattern):
        yield value
    elif isinstance(value, dict):
        yield from compiled(list(value.values()))
    elif isinstance(value, (tuple, list)):
        for part in value:
            yield from compiled(part)
