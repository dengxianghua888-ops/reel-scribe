"""A word said over and over is read at once: no pattern of the rules may try every way there is to split it."""

import importlib
import pkgutil
import re
import subprocess
import sys
import time

import pytest

import harness.intent
import harness.plan
from test_going_on import talk
from test_planned import EACH_SOUND
from two_ways import compiled, two_ways

SIZE = 64  # characters of one word again and again
REPEATS = 26  # of words with two readings: 2 ** 26 ways to split them
LIMIT = 60  # seconds for all patterns of a module, or for a message; each takes less than one


def patterns(module):
    """The compiled patterns of a module, those in its tables as well."""
    return {found.pattern: found for value in vars(module).values() for found in compiled(value)}.values()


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


def read_twice(name):
    """Every pattern of a module over the words that it can read in two ways."""
    for pattern in patterns(importlib.import_module(name)):
        for before, word in two_ways(pattern):
            for end in ("吗", "嚯"):
                for said in (before + word * REPEATS + end, word * REPEATS + end):
                    pattern.fullmatch(said)
                    pattern.search(said)


MODULES = [
    f"{package.__name__}.{found.name}"
    for package in (harness.intent, harness.plan)
    for found in pkgutil.iter_modules(package.__path__)
]


def in_time(call):
    """In a process of its own: a match that takes for ever can not be stopped from within."""
    code = f"import sys; sys.path[:0] = {sys.path!r}; import test_repeated_words as t; t.{call}"
    subprocess.run([sys.executable, "-c", code], check=True, timeout=LIMIT)


@pytest.mark.parametrize("name", MODULES)
def test_no_pattern_of_the_rules_splits_a_repeated_word_in_every_way(name):
    in_time(f"read_all({name!r})")


@pytest.mark.parametrize("name", MODULES)
def test_words_that_a_pattern_can_read_in_two_ways_are_read_at_once(name):
    in_time(f"read_twice({name!r})")


@pytest.mark.parametrize(
    ("pattern", "word"),
    [
        (r"(?:好了?|了)*", "好了"),
        (r"(?:都|全都?)+", "全都"),
        (r"(?:还|[1一]点(?:儿|都)*|都)*", "一点都"),
        (r"(?:[1一]?个?|的)*", "一个"),
        (r"(?:嗯+)+", "嗯"),
        (r"(?:(?:不换|改)(?:字体)?|字体不换)*", "字体不换不换"),
    ],
)
def test_a_repetition_with_two_readings_is_found(pattern, word):
    found = two_ways(re.compile(pattern))
    assert any(set(words) <= set(word) for _, words in found)


@pytest.mark.parametrize(
    "pattern", [r"(?:好|了|吧)*", r"(?:全部|全|都)+", r"(?:嗯|啊)++", r"(?:ab)*(?:ab)*", r"\d+\s*段"]
)
def test_a_repetition_with_one_reading_is_not(pattern):
    assert not two_ways(re.compile(pattern))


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
        "一点都" * 26 + "吗",
        "撤销就" + "行好了就" * 26 + "嚯",
        "再" + "稍微再" * 26 + "嚯",
        "但是" * 26 + "再降一点",
        "再降一点，" + "都" * 60 + "改回去嚯",
    ],
)
def test_a_message_of_repeated_words_is_answered_at_once(said):
    began = time.perf_counter()
    done, _ = talk(["第二段降3dB", said], EACH_SOUND)
    assert time.perf_counter() - began < LIMIT
    assert done[0] == {"b": -3.0}


def letters_read(monkeypatch, module, name, said):
    """How many letters a function reads in all while ``said`` is answered after a change."""
    plain, read = getattr(module, name), []

    def counted(*args, **kw):
        text = next(arg for arg in args if isinstance(arg, str) or "text" in arg)
        read.append(len(text if isinstance(text, str) else text["text"]))
        return plain(*args, **kw)

    with monkeypatch.context() as patched:
        patched.setattr(module, name, counted)
        talk(["第二段降3dB", said], EACH_SOUND)
    return sum(read)


@pytest.mark.parametrize(
    ("reads", "said"),
    [
        *(("rules.apply", f"{named}{{嚯嚯嚯嚯嚯嚯嚯嚯}}") for named in ("音量", "音乐", "旁白", "整体")),
        *(("places.blanked", f"{{{wish}}}") for wish in ("太吵了", "再降1dB", "第二段再降1dB")),
        *(("rules.explicit_ops", f"{{{wish}，}}") for wish in ("再降1dB", "第二段再降1dB")),
        *(("places.read", f"{{{wish}，}}") for wish in ("再降1dB", "第二段再降1dB")),
    ],
)
def test_four_times_as_long_a_message_is_about_four_times_the_work(reads, said, monkeypatch):
    file, name = reads.split(".")
    module = importlib.import_module(f"harness.intent.{file}")
    before, again = said.rstrip("}").split("{")
    few, many = (letters_read(monkeypatch, module, name, before + again * n) for n in (15, 60))
    assert many < max(6 * few, 3000)  # sixteen times where each part is read once more for every other
