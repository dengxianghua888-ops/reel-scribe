"""What is said of how loud a sound is: "听不清", "音乐盖住人声了", "太吵了", alone, beside a change and after one."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests/harness")]

from test_going_on import talk  # noqa: E402
from test_planned import ASKS, EACH_SOUND, WAITS  # noqa: E402

LOWER, LOUDER = {"music": -5.0}, dict.fromkeys(("voice-a", "voice-b", "voice-c"), 1.0)


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("人声听不清，音乐小一点", LOWER),
        ("听不清人声，音乐小一点", LOWER),
        ("音乐小一点，人声听不清", LOWER),
        ("音乐太吵了，听不清人声，小一点", LOWER),
        ("音乐太吵了，盖住人声了，小一点", LOWER),
        ("音乐盖过人声了，小一点", LOWER),
        ("音乐把人声盖住了，音乐降3dB", LOWER),
        ("人声被音乐盖住了，小一点", LOWER),
        ("音乐盖住旁白了，旁白大一点", LOUDER),
        ("听不清，旁白大一点", LOUDER),
        ("旁白听不清，大一点", LOUDER),
        ("音乐盖住了旁白，音乐小一点，旁白大一点", LOWER | LOUDER),
        ("第二段听不清楚，大声一点", {"b": 3.0}),
        ("第二段旁白听不清，大一点", {"voice-b": 1.0}),
        ("第三段降3dB，旁白听不清", {"c": -3.0}),  # no reason to turn the narration down
        ("第二段听不清，第三段降3dB", {"c": -3.0}),
    ],
)
def test_a_complaint_is_the_reason_for_the_change_beside_it(words, does):
    assert talk([words], EACH_SOUND)[0] == [does]


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        ("音乐降3dB", "还是听不清", LOWER),
        ("音乐降3dB", "还是听不见人声", LOWER),
        ("音乐降3dB", "人声还是听不清", LOWER),
        ("音乐降3dB", "音乐还是盖住人声了", LOWER),
        ("音乐降3dB", "再小一点", LOWER),
        ("第二段降3dB", "再小点", {"b": -3.0}),
        ("旁白升3dB", "还是听不清", LOUDER),
        ("第二段升3dB", "还是听不清楚", {"b": 3.0}),
        # the change went the other way, or was of another sound: which way to go now is not for a rule to tell
        ("音乐升3dB", "还是听不清", None),
        ("旁白降3dB", "还是听不清", None),
        ("第二段降3dB", "还是听不清", None),
        ("整体降3dB", "还是听不清", None),
        ("音乐降3dB", "第二段还是听不清", None),
        ("旁白升3dB", "还是被音乐盖住", None),
    ],
)
def test_still_not_heard_is_more_of_the_change_that_was_to_help(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize(
    "words",
    ["音乐太吵了", "音乐有点吵", "音乐太吵了，听不清人声", "音乐盖住人声了", "声音太小了", "旁白听不清", "整体太吵了"],
)
def test_a_complaint_alone_is_about_the_work_as_it_is(words):
    for turns in ([words], ["第二段降3dB", words]):
        out, state = talk(turns, EACH_SOUND)
        assert out[-1] is None
        spec = state.turns[-1]["spec"]
        assert [i["target"] for i in spec["intents"]] == ["raven-local-revision"]
        assert spec["session"]["base_turn"] == (0 if len(turns) > 1 else None), "the last change is not lost"


@pytest.mark.parametrize("words", ["音乐不好听", "音乐太吵了，换一首", "音乐太长了"])
def test_another_matter_than_how_loud_it_is_goes_where_it_went(words):
    _, state = talk([words], EACH_SOUND)
    assert state.turns[-1]["spec"]["intents"][0]["target"] != "raven-local-revision"


def test_a_plan_waits_beside_a_complaint():
    assert talk(["第二段降3dB，先给方案", "音乐太吵了"], EACH_SOUND)[0] == [WAITS, WAITS]


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("好多了，旁白大一点", LOUDER),
        ("不错，旁白大一点", LOUDER),
        ("好，旁白大一点", LOUDER),
        ("音乐可以了，旁白大一点", LOUDER),
        ("音乐好多了，旁白大一点", LOUDER),
        ("这样清楚多了，第二段再降1dB", {"b": -1.0}),
        ("好多了，再小一点", LOWER),
        ("好，再降一点", LOWER),
    ],
)
def test_praise_before_the_next_wish(words, does):
    assert talk(["音乐降3dB", words], EACH_SOUND)[0][-1] == does


def test_a_yes_beside_a_plan_is_no_praise():
    out, _ = talk(["第二段降3dB，先给方案", "好，旁白大一点", "可以"], EACH_SOUND)
    assert out == [WAITS, WAITS, {"b": -3.0} | LOUDER]
    assert talk(["音乐降3dB", "好多了"], EACH_SOUND)[0][-1] in (ASKS, None)


@pytest.mark.parametrize("before", ["音轨 music 升3dB", "音轨 voice-b 升3dB", "整体升3dB", "音乐升3dB"])
def test_what_may_be_the_music_is_not_turned_up_for_a_voice(before):
    for words in ("还是听不清", "人声还是听不清"):
        assert talk([before, words], EACH_SOUND)[0][-1] is None, words


@pytest.mark.parametrize(
    ("before", "words"),
    [
        ("音乐降3dB", "音乐还是听不清"),  # the music itself, which went down
        ("音乐降3dB", "还是听不清音乐"),
        ("旁白升3dB", "原声还是听不清"),  # another sound than the one that went up
        ("第二段升3dB", "旁白还是听不清"),
    ],
)
def test_more_of_a_change_that_makes_it_worse_is_not_made(before, words):
    assert not isinstance(talk([before, words], EACH_SOUND)[0][-1], dict)


def test_what_is_hard_to_hear_goes_on_from_the_change_that_helps():
    assert talk(["音乐降3dB", "音乐还是盖住人声"], EACH_SOUND)[0][-1] == {"music": -5.0}
    assert talk(["原声升3dB", "人声还是听不清"], EACH_SOUND)[0][-1] == {"a": 3.0, "b": 3.0, "c": 3.0}
