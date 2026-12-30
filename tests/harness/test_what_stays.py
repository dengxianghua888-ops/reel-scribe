"""What was told to stay, in one sentence and from then on, and how far a permission lets it change again."""

import pytest
from test_going_on import question, talk
from test_planned import ASKS, EACH_SOUND, WAITS, levels

STAYS = "PLAN_CONTRADICTS_FREEZE"
AROUND = levels(-3.0, -5.0, -5.0)


def around(**clips):
    return {name: level for name, level in {**AROUND, **clips}.items() if level is not None}


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("整体降3dB，第二段原声别动", around(b=None)),
        ("整体降3dB，第二段旁白别动", around(**{"voice-b": None})),
        ("整体降3dB，第二段音乐别动", around(music=None)),  # it goes on under the other clips
        ("整体降3dB，第二段画面别动", around()),
        ("整体降3dB，第二段字幕别动", around()),
        ("第三段降3dB，第二段原声别动", {"c": -3.0}),
        ("第三段降3dB，第二段声音别动", {"c": -3.0}),
        ("第三段降3dB，第二段旁白别动", {"c": -3.0}),
        ("第三段降3dB，第二段音乐别动", {"c": -3.0}),
        ("第三段原声降3dB，第二段原声别动", {"c": -3.0}),
        ("第二段降3dB，第二段原声别动", STAYS),
    ],
)
def test_one_sound_of_a_clip_stays_beside_the_other_changes(words, done):
    assert talk([words], EACH_SOUND)[0] == [done]
    if done != STAYS and not words.endswith("降3dB"):
        first, stays = words.split("，")
        assert talk([f"{first}，先给方案", stays, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, done]


OWN, OVER = {"a": -3.0, "b": -3.0, "c": -3.0}, {"voice-a": -5.0, "voice-b": -5.0, "voice-c": -5.0}
OTHERS = {"原声": OWN, "旁白": OVER, "音乐": {"music": -5.0}}


@pytest.mark.parametrize("changed", OTHERS)
@pytest.mark.parametrize("stays", ["原声", "旁白", "音乐", "画面", "字幕"])
def test_a_clip_whose_other_sound_stays_is_not_the_place_of_the_change(changed, stays):
    """ "旁白降3dB，第二段原声别动" once changed the narration of the 2nd clip alone, and did not say so."""
    if changed == stays:
        return
    assert talk([f"{changed}降3dB，第二段{stays}别动"], EACH_SOUND)[0] == [OTHERS[changed]]
    assert talk([f"{changed}降3dB，先给方案", f"第二段{stays}别动", "可以"], EACH_SOUND)[0][-1] == OTHERS[changed]


def test_a_clip_named_first_is_the_place_of_what_follows():
    assert talk(["第二段原声别动，旁白降3dB"], EACH_SOUND)[0] == [{"voice-b": -5.0}]
    assert talk(["第二段画面别动，原声降3dB"], EACH_SOUND)[0] == [{"b": -3.0}]
    assert talk(["第二段原声别动，每段旁白降3dB"], EACH_SOUND)[0] == [OVER]


@pytest.mark.parametrize("before", ["第三段降3dB，{}", "整体降3dB，{}", "{}"])
@pytest.mark.parametrize(
    ("stays", "asks", "goes"),
    [
        ("第二段原声别动", "每段原声降1dB", "第二段旁白降1dB"),
        ("第二段原声别动", "第二段降1dB", "第三段降1dB"),
        ("第二段旁白别动", "每段旁白降1dB", "第二段原声降1dB"),
        ("第二段音乐别动", "音乐降1dB", "第二段降1dB"),
    ],
)
def test_it_stays_from_then_on(before, stays, asks, goes):
    first = before.format(stays)
    assert talk([first, asks], EACH_SOUND)[0][-1] == STAYS
    assert isinstance(talk([first, goes], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize(
    ("stays", "free", "change", "done"),
    [
        ("第二段原声别动", "第二段原声可以动了", "第二段降1dB", {"b": -1.0}),
        ("第二段原声别动", "原声可以动了", "第二段降1dB", {"b": -1.0}),
        ("第二段原声别动", "第二段旁白可以动了", "第二段降1dB", STAYS),
        ("第二段音乐别动", "第二段音乐可以动了", "音乐降1dB", {"music": -3.0}),
        # a clip that is to stay altogether is let go of only as far as the words go
        ("第二段别动", "第二段旁白可以动了", "第二段旁白降1dB", {"voice-b": -3.0}),
        ("第二段别动", "第二段旁白可以动了", "第二段降1dB", STAYS),
        ("第二段别动", "第二段旁白可以动了", "第二段改成0.8倍速", STAYS),
        ("第二段别动", "第二段旁白可以动了", "第二段换素材", STAYS),
        ("第二段别动", "第二段声音可以动了", "第二段降1dB", {"b": -1.0}),
        ("第二段别动", "第二段画面可以动了", "第二段降1dB", STAYS),
        ("第二段别动", "第二段画面可以动了", "第二段换素材", None),
        ("第二段别动", "第二段可以动了", "第二段降1dB", {"b": -1.0}),
        ("第二段别动", "都可以动了", "第二段降1dB", {"b": -1.0}),
    ],
)
def test_a_permission_goes_as_far_as_its_words(stays, free, change, done):
    assert talk([f"第三段降3dB，{stays}", free, change], EACH_SOUND)[0][-1] == done


def test_going_back_reaches_only_what_may_change_again():
    turns = ["第二段降3dB", "第二段别动", "第二段旁白可以动了", "撤销"]
    out, state = talk(turns, EACH_SOUND)
    assert out[-1] == ASKS and "第2段" in question(state)
    assert talk(["第二段旁白降3dB", *turns[1:]], EACH_SOUND)[0][-1] != ASKS
