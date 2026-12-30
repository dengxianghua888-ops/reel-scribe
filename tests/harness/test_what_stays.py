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


def test_going_back_is_no_matter_of_a_sound_that_was_not_changed():
    """ "第二段原声别动" says nothing of the narration that was changed, so "撤销" goes back at once."""
    stays = ["第一段降1dB，先给方案", "第二段原声别动", "算了", "撤销"]
    assert talk(["第二段旁白降3dB", *stays], EACH_SOUND)[0][-1] == "PLAN_TEMPLATE_UNAVAILABLE"
    out, state = talk(["第二段降3dB", *stays], EACH_SOUND)
    assert out[-1] == ASKS and "第2段的原声" in question(state)


@pytest.mark.parametrize("words", ["第二段原声别动，第三段别动", "第三段别动，第二段原声别动"])
def test_a_sound_and_a_clip_stay_beside_a_plan_for_another(words):
    plan = "第一段降1dB，先给方案"
    assert talk([plan, words, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, {"a": -1.0}]
    for change in ("第二段降1dB", "第三段降1dB", "每段降1dB"):
        assert talk([plan, words, "可以", change], EACH_SOUND)[0][-1] == STAYS
    assert talk(["整体降1dB，先给方案", words, "可以"], EACH_SOUND)[0][-1] == {"a": -1.0}


@pytest.mark.parametrize("beside", ["音乐别动", "第三段别动", "第二段画面别动", "先不要渲染"])
def test_nothing_waits_once_a_plan_with_more_beside_it_is_called_off(beside):
    before = ["第二段降3dB", "第一段降1dB，先给方案", beside, "算了"]
    assert talk([*before, "撤销"], EACH_SOUND)[0][-1] == "PLAN_TEMPLATE_UNAVAILABLE"
    assert talk([*before, "第二段改回去"], EACH_SOUND)[0][-1] == {"b": 3.0}
    assert not isinstance(talk([*before, "可以"], EACH_SOUND)[0][-1], dict)


@pytest.mark.parametrize(
    "stays", ["第三段原声别动", "第三段旁白别动", "第三段画面别动", "第三段原声别动，第一段画面别动"]
)
def test_what_stays_of_a_clip_is_noted_and_the_talk_goes_on_from_the_last_change(stays):
    """It is no request of its own: "第2段改回去" and "第1段也一样" are still about the change before it."""
    out, state = talk(["第二段降3dB", stays], EACH_SOUND)
    assert out[1] == ASKS and question(state) == "好，记下了。要做什么改动？"
    assert talk(["第二段降3dB", stays, "第二段改回去"], EACH_SOUND)[0][2] == {"b": 3.0}
    assert talk(["第二段降3dB", stays, "第一段也一样"], EACH_SOUND)[0][2] == {"a": -3.0}
    own = "第三段原声别动" in stays
    assert talk(["第二段降3dB", stays, "第三段也一样"], EACH_SOUND)[0][2] == (STAYS if own else {"c": -3.0})


@pytest.mark.parametrize("stays", ["第三段别动", "第三段原声别动", "音乐别动"])
def test_what_stays_goes_with_a_request_that_the_agent_has(stays):
    state = talk(["第二段提亮一点", stays])[1]
    assert state.turns[-1]["spec"]["query"] == f"第二段提亮一点，{stays}"
    assert state.turns[-1]["spec"]["scenario"] == "raven-local-revision"
    later = "音乐降1dB" if stays.startswith("音乐") else "第三段降1dB"
    assert talk(["第二段提亮一点", stays, later], EACH_SOUND)[0][-1] == STAYS


EVERY = levels(-1.0, -3.0, -3.0)


@pytest.mark.parametrize(
    ("kept", "words", "done"),
    [
        ("音乐", "音乐可以动了，降3dB", {"music": -5.0}),
        ("音乐", "音乐可以动了，那就降3dB", {"music": -5.0}),
        ("音乐", "音乐可以动了，第二段降3dB", {"b": -3.0}),
        ("音乐", "音乐可以动了，整体降1dB", EVERY),
        ("音乐", "音乐可以动了，声音降1dB", EVERY),
        ("旁白", "现在旁白可以动了，降3dB，直接改", OVER),
        ("原声", "原声可以动了，降3dB", OWN),
        ("第二段原声", "第二段原声可以动了，降1dB", {"b": -1.0}),
        ("第二段原声", "第二段原声可以动了，再降1dB", {"b": -1.0}),
        ("第二段原声", "第二段旁白可以动了，降1dB", {"voice-b": -3.0}),
        ("第二段", "第二段可以动了，降1dB", {"b": -1.0}),
        ("第二段", "第二段可以动了，声音降1dB", {"b": -1.0}),  # of the clip that was just freed
        ("第二段", "第二段可以动了，音乐降1dB", {"music": -3.0}),
        ("第二段", "第二段可以动了，整体降1dB", EVERY),
        ("第二段", "第二段可以动了，每段降1dB", {"a": -1.0, "b": -1.0, "c": -1.0}),
    ],
)
def test_a_permission_and_the_change_that_it_is_for(kept, words, done):
    assert talk([f"{kept}别动", words], EACH_SOUND)[0][-1] == done
    held = talk([f"{kept}别动", words, f"{kept}降1dB"], EACH_SOUND)[0][-1]
    assert (held == STAYS) == (words.startswith("第二段旁白")), "what was freed stays free"


@pytest.mark.parametrize(
    ("plan", "words", "done"),
    [
        ("音乐别动，整体降3dB", "音乐可以动了，降1dB", {**AROUND, "music": -3.0}),
        ("第二段别动，每段降3dB", "第二段可以动了，降1dB", {"a": -3.0, "b": -1.0, "c": -3.0}),
        ("每段降3dB，第二段原声别动", "第二段原声可以动了，降1dB", {"a": -3.0, "b": -1.0, "c": -3.0}),
        ("第一段降3dB，第二段别动", "第二段可以动了，降1dB", {"a": -3.0, "b": -1.0}),
        ("第一段降3dB，第二段别动", "第二段可以动了，整体再降1dB", {**EVERY, "a": -4.0}),
        ("第一段降3dB，第二段别动", "第二段可以动了", {"a": -3.0}),
        ("第一段降3dB", "音乐可以动了，谢谢", {"a": -3.0}),
    ],
)
def test_a_permission_beside_a_plan_leaves_the_plan_waiting(plan, words, done):
    turns = [f"{plan}，先给方案", words]
    assert talk([*turns, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, done]
    assert talk(["第三段降2dB", *turns, "算了", "撤销"], EACH_SOUND)[0][-1] == "PLAN_TEMPLATE_UNAVAILABLE"
    assert talk(["第三段降2dB", *turns, "算了", "第三段改回去"], EACH_SOUND)[0][-1] == {"c": 2.0}


@pytest.mark.parametrize("words", ["可以，第二段可以动了", "第二段可以动了，可以", "第二段可以动了，直接改"])
def test_a_yes_beside_a_permission_is_a_yes(words):
    turns = ["第一段降3dB，先给方案", "第二段别动", words]
    assert talk([*turns, "第二段降1dB"], EACH_SOUND)[0] == [WAITS, WAITS, {"a": -3.0}, {"b": -1.0}]


@pytest.mark.parametrize("what", ["音乐", "第三段", "第三段原声"])
def test_thanks_beside_a_permission_ask_for_nothing(what):
    out, state = talk([f"{what}别动", f"{what}可以动了，谢谢"], EACH_SOUND)
    assert out[1] == ASKS and question(state) == "好，记下了。要做什么改动？"


KEPT = "第二段音乐别动"


@pytest.mark.parametrize(
    ("turns", "free"),
    [
        ([KEPT, "第二段可以动了"], True),
        ([KEPT, "第二段声音可以动了"], True),
        ([KEPT, "都可以动了"], True),
        ([f"{KEPT}，第三段音乐别动", "第二段可以动了", "第三段可以动了"], True),
        ([f"第一段降1dB，{KEPT}", "第二段可以动了"], True),
        ([KEPT, "第二段原声可以动了"], False),
        ([KEPT, "第二段画面可以动了"], False),
        ([KEPT, "第三段可以动了"], False),
        ([f"{KEPT}，第三段音乐别动", "第二段可以动了"], False),
        ([KEPT, "音乐别动", "第二段可以动了"], False),  # all of it was to stay, whatever the clip may do
        ([KEPT, "第二段可以动了，音乐别动"], False),
        ([KEPT, "第二段可以动了", "音乐别动"], False),
        ([KEPT, "第二段可以动了", KEPT], False),
    ],
)
def test_music_that_was_kept_for_a_clip_is_free_with_that_clip(turns, free):
    assert talk([*turns, "音乐降1dB"], EACH_SOUND)[0][-1] == ({"music": -3.0} if free else STAYS)
    around = {k: v for k, v in EVERY.items() if free or k != "music"}
    assert talk([*turns, "整体降1dB"], EACH_SOUND)[0][-1] == around


@pytest.mark.parametrize(
    ("free", "words", "does"),
    [
        ("第二段旁白可以动了", "第二段旁白降1dB，第三段降1dB", {"voice-b": -3.0, "c": -1.0}),
        ("第二段原声可以动了", "第二段原声降1dB，第三段旁白降1dB", {"b": -1.0, "voice-c": -3.0}),
        ("第二段旁白可以动了", "第二段降1dB，第三段降1dB", STAYS),
        ("第二段原声可以动了", "整条旁白降1dB", STAYS),  # that goes on over the 2nd clip
        ("第二段旁白可以动了", "整体降1dB", STAYS),
    ],
)
def test_a_permission_is_held_against_the_changes_of_its_own_clip(free, words, does):
    assert talk(["第二段别动", free, words], EACH_SOUND)[0][-1] == does


def test_a_permission_for_one_track_does_not_free_what_goes_on_over_the_clip():
    over_both = {"voice": ("b", 0, 2)}  # one narration through the 2nd and the 3rd clip
    assert talk(["第二段别动", "第二段原声可以动了", "第三段旁白降1dB"], over_both)[0][-1] != {"voice": -3.0}


def test_going_back_asks_only_about_what_the_clip_had():
    turns = ["第二段旁白降1dB，第三段降1dB", "第二段别动"]
    assert (
        talk([*turns, "第二段旁白可以动了", "撤销"], EACH_SOUND)[0][-1] == "PLAN_TEMPLATE_UNAVAILABLE"
    )  # it goes back
    assert talk([*turns, "第二段原声可以动了", "撤销"], EACH_SOUND)[0][-1] == ASKS
