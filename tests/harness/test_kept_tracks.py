"""One audio track left alone by its id: "音轨 bed 别动"."""

import pytest

from harness.intent import rules
from harness.plan import candidates
from test_going_on import question, talk

TWO = {"bed": ("a", 0, 6), "voice": ("a", 0, 6)}
CLIPS = dict.fromkeys("abc", -3.0)
NOTED = "PLAN_BLOCKED_BY_QUESTION"
STOPS = "PLAN_CONTRADICTS_FREEZE"
ALL_BUT_BED = CLIPS | {"voice": -5.0}


@pytest.mark.parametrize(
    "words",
    ["音轨 bed 别动", "音轨bed不要动", "音轨“bed”先别动", "别动音轨 bed", "音轨 bed 保持不变", "不要改音轨 bed"],
)
def test_a_track_named_by_its_id_stays_as_it_is(words):
    assert rules.extract_freeze(rules.default_rules(), words)["tracks"] == ["bed"]
    assert candidates.only_fixes(words)
    assert talk([f"{words}，整体降3dB"], TWO)[0] == [ALL_BUT_BED]
    assert talk([f"整体降3dB，{words}"], TWO)[0] == [ALL_BUT_BED]
    assert talk([words, "整体降3dB"], TWO)[0] == [NOTED, ALL_BUT_BED]
    assert talk([words, "第二段降3dB", "整体降3dB"], TWO)[0][-1] == ALL_BUT_BED


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["音轨 bed 降3dB"], STOPS),
        (["音轨 bed 降3dB", "可以"], {"bed": -5.0}),
        (["音轨 bed 降3dB", "音轨 bed 可以动了"], {"bed": -5.0}),
        (["音轨 bed 可以动了", "整体降3dB"], CLIPS | {"bed": -5.0, "voice": -5.0}),
        (["都可以动了", "整体降3dB"], CLIPS | {"bed": -5.0, "voice": -5.0}),
        (["音轨 voice 可以动了", "整体降3dB"], ALL_BUT_BED),  # that one was not the one
        (["音轨 voice 也别动", "整体降3dB"], CLIPS),
        (["音轨 voice 降3dB"], {"voice": -5.0}),
    ],
)
def test_it_stays_so_until_it_is_set_free(turns, done):
    assert talk(["音轨 bed 别动", *turns], TWO)[0][-1] == done


def test_the_question_says_which_track_and_how_to_free_it():
    _, state = talk(["音轨 bed 别动", "音轨 bed 降3dB"], TWO)
    assert "音轨 bed别动" in state.turns[-1]["question"]["text"]
    assert "音轨 bed可以动了" in state.turns[-1]["question"]["text"]
    assert talk(["音轨 bed 降3dB，音轨 bed 别动"], TWO)[0] == [STOPS]


def test_two_tracks_are_left_alone_together():
    assert talk(["音轨 bed 和音轨 voice 都别动，整体降3dB"], TWO)[0] == [CLIPS]


def test_a_track_that_is_not_there_is_asked_about():
    out, state = talk(["音轨 x 别动", "整体降3dB", "可以"], TWO)
    assert out == [NOTED, "PLAN_TRACK_NOT_FOUND", CLIPS | {"bed": -5.0, "voice": -5.0}]
    assert "只有：bed、voice" in state.turns[1]["question"]["text"]


@pytest.mark.parametrize("track", ["旁白-第二段", "第二段的配乐", "a b", "环境声"])
def test_a_track_whose_id_is_spelled_in_letters_is_the_same_track(track):
    """An id that would be read as something else has a spelling of its own, which the questions give."""
    named = rules.track_named(track).strip()
    assert track not in named and rules.track_ids(f"{named}别动") == [track]
    tracks = {track: ("a", 0, 6), "bed": ("a", 0, 6)}
    rest, mine = CLIPS | {"bed": -5.0}, {track: -5.0}
    for words in (f"{named}别动，整体降3dB", f"别动{named}，整体降3dB", f"别动{named} ，整体降3dB"):
        assert talk([words], tracks)[0] == [rest]
    out, state = talk([f"{named}别动", "整体降3dB", f"{named}降3dB"], tracks)
    assert out == [NOTED, rest, STOPS] and f"{named}可以动了" in state.turns[-1]["question"]["text"]
    for reply in ("可以动了", f"{named}可以动了"):
        assert talk([f"{named}别动", f"{named}降3dB", reply], tracks)[0] == [NOTED, STOPS, mine]
    out, state = talk([f"{named}别动，整体降3dB", f"{named}可以动了"], TWO)  # not in this Work
    assert out == ["PLAN_TRACK_NOT_FOUND", CLIPS | {"bed": -5.0, "voice": -5.0}]
    assert f"{named}可以动了" in state.turns[0]["question"]["text"]


@pytest.mark.parametrize(("name", "others"), [("原声", {"music": -5.0}), ("旁白", CLIPS), ("音乐", CLIPS)])
def test_one_called_like_a_kind_of_sound_holds_that_sound_too(name, others):
    tracks = {name: ("a", 0, 6), "music" if name != "音乐" else "voice": ("a", 0, 6)}
    others = others | ({"music": -5.0} if name == "旁白" else {"voice": -5.0} if name == "音乐" else {})
    assert talk([f"音轨 {name} 别动", "整体降3dB"], tracks)[0][-1] == others
    assert talk([f"音轨 {name} 别动", f"音轨 {name} 降3dB", "可以"], tracks)[0][1:] == [STOPS, {name: -5.0}]


def test_an_answer_may_leave_a_track_alone():
    out = talk(["第三段人声降3dB", "音轨 bed 别动，改原声", "音轨 bed 降3dB"], TWO)[0]
    assert out == ["PLAN_VOICE_AMBIGUOUS", {"c": -3.0}, STOPS]


@pytest.mark.parametrize("words", ["别动音乐", "不要动音乐", "音乐保持不变", "音乐别动"])
def test_what_is_left_alone_is_not_what_is_to_change(words):
    tracks = {"music": ("a", 0, 6)}
    assert talk([f"{words}，整体降3dB"], tracks)[0] == [CLIPS]
    assert talk([f"{words}，第二段降3dB"], tracks)[0] == [{"b": -3.0}]


@pytest.mark.parametrize("words", ["音轨 music 也一样", "音轨“music”也降", "音轨 旁白 也一样"])
def test_the_same_for_a_track_by_its_id_is_asked_for_with_a_value(words):
    out, state = talk(["第二段降3dB", words], {"music": ("a", 0, 6)})
    assert out[-1] == NOTED and "连同数值" in question(state)
