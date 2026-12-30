"""A track that is named by its id is taken back, or let go of in a plan: "音轨 bed 改回去", "音轨 bed 不改了"."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests/harness")]

from harness.intent import rules  # noqa: E402
from test_going_on import talk  # noqa: E402
from test_planned import ASKS, EACH_SOUND, WAITS  # noqa: E402
from test_vertical_slice import bridge  # noqa: E402

TWO = "音轨 music 降3dB，第二段降1dB"


@pytest.mark.parametrize(
    "words", ["音轨 music 改回去", "把音轨 music 恢复原样", "取消音轨 music 的改动", "音轨 music 的音量还原吧"]
)
def test_the_track_goes_back_and_the_rest_stays(words):
    assert talk([TWO, words], EACH_SOUND)[0][-1] == {"music": 1.0}
    assert talk([TWO, f"{words}，先给方案", "可以"], EACH_SOUND)[0][1:] == [WAITS, {"music": 1.0}]
    assert talk([f"{TWO}，先给方案", words, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, {"b": -1.0}]


@pytest.mark.parametrize(
    ("turns", "words", "says"),
    [
        (["音乐降3dB"], "音轨 music 改回去", "跟别的声音一起改过"),
        (["整体降3dB"], "音轨 music 改回去", "跟别的声音一起改过"),
        (["音轨 music 降3dB", "音轨 music 降1dB"], "音轨 music 改回去", "改过不止一次"),
        ([TWO], "音轨 voice-a 改回去", "没有改过“音轨 voice-a”"),
        ([TWO], "音轨 music 不改了", "还是把刚才的改动撤回来"),
    ],
)
def test_what_only_the_work_tells_is_asked(turns, words, says):
    out, state = talk([*turns, words], EACH_SOUND)
    assert out[-1] == ASKS and says in state.turns[-1]["spec"]["ask"]["question"]


@pytest.mark.parametrize("words", ["音轨 music 不改了", "音轨 music 不降了", "音轨 music 取消"])
def test_the_track_is_let_go_of_in_a_plan(words):
    assert talk([f"{TWO}，先给方案", words, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, {"b": -1.0}]
    assert talk([f"{TWO}，先给方案", f"{words}，直接改"], EACH_SOUND)[0] == [WAITS, {"b": -1.0}]
    out, _ = talk(["音轨 music 降3dB，先给方案", words, "可以"], EACH_SOUND)
    assert out == [WAITS, ASKS, ASKS], "nothing is left to do"


def test_a_track_that_the_plan_leaves_alone():
    plan = "第二段降1dB，先给方案"
    assert talk([plan, "音轨 voice-a 不改了", "可以"], EACH_SOUND)[0] == [WAITS, WAITS, {"b": -1.0}]
    out = talk(["音轨 voice-a 降3dB", plan, "音轨 voice-a 改回去", "可以"], EACH_SOUND)[0]
    assert out[1:] == [WAITS, WAITS, {"b": -1.0, "voice-a": 1.0}]
    out = talk(["整体降1dB，先给方案", "音轨 music 不改了", "可以"], EACH_SOUND)[0]
    assert out[-1] is None, "whether the music goes its own way is for the agent to tell"


@pytest.mark.parametrize(
    ("words", "does"),
    [
        ("音轨 music 不改了，音轨 voice-a 降1dB", {"b": -1.0, "voice-a": -3.0}),
        ("音轨 music 不改了，第二段再降1dB", {"b": -2.0}),
        ("音轨 music 改回去，第三段降2dB", {"b": -1.0, "c": -2.0}),
        ("音轨 music 不改了，第三段别动", {"b": -1.0}),
        ("音轨 music 不改了，第二段不改了", ASKS),  # nothing is left to do
        ("音轨 music 不改了，第二段别动", ASKS),
    ],
)
def test_other_wishes_beside_it(words, does):
    assert talk([f"{TWO}，先给方案", words, "可以"], EACH_SOUND)[0][-1] == does


def test_it_goes_back_beside_another_change():
    out, _ = talk([TWO, "音轨 music 改回去，第三段降1dB"], EACH_SOUND)
    assert out[-1] == {"c": -1.0, "music": 1.0}
    out, _ = talk([TWO, "音轨 music 改回去，第二段改回去"], EACH_SOUND)
    assert out[-1] == {"b": 1.0, "music": 1.0}


@pytest.mark.parametrize("words", ["音轨旁白改回去", "旁白音轨改回去", "旁白轨改回去"])
def test_the_track_may_be_a_word_for_a_sound(words):
    _, state = talk(["旁白降3dB", words], EACH_SOUND)
    assert state.turns[-1]["spec"]["query"] == "撤回刚才的修改"
    assert talk(["旁白降3dB，第二段降1dB，先给方案", words.replace("改回去", "不改了"), "可以"], EACH_SOUND)[0][-1] == {
        "b": -1.0
    }
    by_id = talk(["音轨 旁白 降3dB", "音轨 旁白 改回去"], EACH_SOUND)[0][-1]
    assert by_id == {"voice-a": 1.0, "voice-b": 1.0, "voice-c": 1.0}


@pytest.mark.parametrize("plan", ["第二段旁白降1dB", "第二段人声降1dB", "第二段旁白降1dB，第三段降1dB"])
def test_a_track_that_a_change_of_a_clip_may_be_of_is_not_changed_all_the_same(plan):
    out, _ = talk([f"{plan}，先给方案", "音轨 voice-b 不改了", "可以"], EACH_SOUND)
    assert out[-1] is None  # the agent sees to it
    done = {"voice-b": -3.0}
    assert talk(["第二段旁白降1dB，先给方案", "音轨 music 不改了", "可以"], EACH_SOUND)[0][-1] == done
    out, state = talk(["第二段旁白降1dB", "音轨 voice-b 改回去"], EACH_SOUND)
    assert out[-1] == ASKS and "没有改过" not in state.turns[-1]["spec"]["ask"]["question"]


@pytest.mark.parametrize(
    ("plan", "words", "does"),
    [
        ("音轨 voice-b 降3dB，第三段降1dB", "旁白不改了", {"c": -1.0}),
        ("音轨 music 降3dB，第二段降1dB", "音乐不改了", {"b": -1.0}),
        ("音轨 music 降3dB，第二段降1dB", "只改音乐", {"music": -5.0}),
        ("音轨 music 降3dB，第二段降1dB", "除了音乐都不改了", {"music": -5.0}),
        ("音轨 voice-b 降3dB", "旁白不改了", ASKS),  # nothing is left to do
    ],
)
def test_an_id_that_says_what_the_track_is_goes_by_that_word_too(plan, words, does):
    assert talk([f"{plan}，先给方案", words, "可以"], EACH_SOUND)[0][-1] == does


def test_such_a_track_goes_back_by_the_word_for_it():
    assert talk(["音轨 music 降3dB，第二段降1dB", "音乐改回去"], EACH_SOUND)[0][-1] == {"music": 1.0}
    assert talk(["音轨 voice-b 降3dB，第二段降1dB", "旁白改回去"], EACH_SOUND)[0][-1] == {"voice-b": 1.0}
    assert talk(["音轨 music 降3dB，第二段降1dB", "除了音乐都改回去"], EACH_SOUND)[0][-1] == {"b": 1.0}
    bed = {"bed": ("a", 0, 3)}  # what that is only the Work tells
    assert not isinstance(talk(["音轨 bed 降3dB，第二段降1dB", "音乐改回去"], bed)[0][-1], dict)


@pytest.mark.parametrize("words", ["只改音乐", "只改旁白", "旁白不改了", "音乐不改了"])
@pytest.mark.parametrize("track", ["music-narration", "bgm-speech", "music-voice", "bed"])
def test_an_id_that_says_both_sounds_or_none_is_asked_about(track, words):
    out, _ = talk([f"音轨 {track} 降3dB，第二段降1dB，先给方案", words, "可以"], {track: ("a", 0, 6)})
    assert not isinstance(out[-1], dict)


@pytest.mark.parametrize("track", ["narration", "speech-1", "Dialog-a", "voiceover", "vocals"])
def test_an_id_says_a_voice_in_every_word_that_the_work_knows(track):
    plan, tracks = f"音轨 {track} 降3dB，第二段降1dB，先给方案", {track: ("a", 0, 6)}
    assert talk([plan, "旁白不改了", "可以"], tracks)[0][-1] == {"b": -1.0}
    assert talk([plan, "只改旁白", "可以"], tracks)[0][-1] == {track: -5.0}
    assert not isinstance(talk([plan, "只改音乐", "可以"], tracks)[0][-1], dict)


def test_the_words_of_an_id_are_those_of_the_work():
    """``runtime/judgments.py`` is what tells the music of a Work from its voices."""
    for kind, names in (("music", bridge.judgments.MUSIC_NAME), ("voice", bridge.judgments.VOICE_NAME)):
        for word in names.pattern.removeprefix("(?i)").split("|"):
            assert rules.sounds_said(f"{word}-1") == rules.sounds_said(word.upper()) == [kind], word
