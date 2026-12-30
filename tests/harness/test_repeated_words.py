"""A word said over and over is read at once: no pattern of the rules may try every way there is to split it."""

import importlib
import pkgutil
import re
import subprocess
import sys
import time

import pytest

import harness.intent
from test_going_on import talk
from test_planned import EACH_SOUND

SIZE = 64  # characters of one word again and again
LIMIT = 60  # seconds for all patterns of a module, or for a message; each takes less than one


def patterns(module):
    """The compiled patterns of a module, those in its tables as well."""

    def within(value):
        if isinstance(value, re.Pattern):
            yield value
        elif isinstance(value, dict):
            yield from within(list(value.values()))
        elif isinstance(value, (tuple, list)):
            for part in value:
                yield from within(part)

    return {found.pattern: found for value in vars(module).values() for found in within(value)}.values()


def words_of(pattern):
    """The words a pattern is made of: "全都?" has "全都" and "全"."""
    text = re.sub(r"\\[a-zA-Z]", " ", pattern)
    words = set(re.findall(r"[\u4e00-\u9fff]{1,4}|[a-z']{2,}", text))
    for word in re.findall(r"([\u4e00-\u9fff]{2,4})\?", text):
        words.add(word[:-1])
    return sorted(words)


def read_all(name):
    module = importlib.import_module(name)
    for pattern in patterns(module):
        for word in words_of(pattern.pattern):
            for end in ("吗", "嚯"):
                said = word * (SIZE // len(word)) + end
                pattern.fullmatch(said)
                pattern.search(said)


MODULES = [f"harness.intent.{found.name}" for found in pkgutil.iter_modules(harness.intent.__path__)]


@pytest.mark.parametrize("name", MODULES)
def test_no_pattern_of_the_rules_splits_a_repeated_word_in_every_way(name):
    """In a process of its own: a match that takes for ever can not be stopped from within."""
    code = f"import sys; sys.path[:0] = {sys.path!r}; import test_repeated_words as t; t.read_all({name!r})"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=LIMIT)


@pytest.mark.parametrize(
    "said",
    [
        "再降一点，停" + "好了" * 26 + "吗",
        "我觉得" * 26 + "先别改嚯",
        "再降一点，" + "我觉得" * 26 + "可以嚯",
        "再降一点，" + "拜托你" * 26 + "嚯",
        "刚刚" * 26 + "说错了嚯",
        "再降一点，" + "给我" * 26 + "嚯",
        "全都" * 26 + "撤销嚯",
        "但是" * 26 + "再降一点",
        "再降一点，" + "都" * 60 + "改回去嚯",
    ],
)
def test_a_message_of_repeated_words_is_answered_at_once(said):
    began = time.perf_counter()
    done, _ = talk(["第二段降3dB", said], EACH_SOUND)
    assert time.perf_counter() - began < LIMIT
    assert done[0] == {"b": -3.0}
