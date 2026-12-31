"""Which voice stays as it is through a conversation: "原声别动", "旁白别动", "除了旁白以外都别动"."""

import pytest

from harness.intent import rules, session, voices
from test_going_on import talk

THROUGH = {"voice": ("a", 0, 6), "music": ("a", 0, 6)}
CLIPS = dict.fromkeys("abc", -3.0)
STOPS = "PLAN_CONTRADICTS_FREEZE"


@pytest.mark.parametrize(
    ("fixed", "words", "done"),
    [
        # "旁白" in a later turn does not lift what was said about the clips' own sound
        ("原声别动", "旁白别动，第二段降3dB", STOPS),
        ("原声别动", "旁白可以动了，第二段降3dB", STOPS),
        ("原声别动", "人声别动，第二段降3dB", STOPS),
        ("旁白别动，原声也别动", "第二段降3dB", STOPS),
        ("旁白别动，原声也别动", "旁白可以动了，第二段降3dB", STOPS),
        ("旁白别动，原声也别动", "原声可以动了，第二段降3dB", {"b": -3.0}),
        ("旁白别动，原声也别动", "人声可以动了，第二段降3dB", {"b": -3.0}),
        ("旁白别动，原声也别动", "都可以动了，旁白降3dB", {"voice": -5.0}),
        ("原声别动", "旁白降3dB", {"voice": -5.0}),
        ("原声别动", "整体降3dB", {"voice": -5.0, "music": -5.0}),
        ("旁白别动", "第二段降3dB", {"b": -3.0}),
        ("旁白别动", "原声降3dB", CLIPS),
        ("旁白别动", "旁白降3dB", STOPS),
        ("旁白别动", "整体降3dB", CLIPS | {"music": -5.0}),
        # "人声" may be either, so a later turn asks about both
        ("人声别动", "第二段降3dB", STOPS),
        ("人声别动", "旁白降3dB", STOPS),
        ("人声别动", "旁白可以动了，旁白降3dB", {"voice": -5.0}),
        ("人声别动", "旁白可以动了，第二段降3dB", STOPS),
        # only what is named may change
        ("除了旁白以外都别动", "第二段降3dB", STOPS),
        ("除了旁白以外都别动", "原声降3dB", STOPS),
        ("除了旁白以外都别动", "旁白降3dB", {"voice": -5.0}),
        ("除了旁白以外都别动", "原声可以动了，第二段降3dB", {"b": -3.0}),
        ("除了原声以外都别动", "旁白降3dB", STOPS),
        ("除了原声以外都别动", "第二段降3dB", {"b": -3.0}),
        ("除了音乐以外都别动", "旁白可以动了，第二段降3dB", STOPS),
        ("除了音乐以外都别动", "旁白可以动了，旁白降3dB", {"voice": -5.0}),
    ],
)
def test_the_voice_that_was_named_stays_as_it_is(fixed, words, done):
    assert talk([fixed, words], THROUGH)[0][-1] == done


@pytest.mark.parametrize(
    ("answer", "done", "later", "asks"),
    [
        ("原声不动，改音轨", {"voice": -5.0}, "第三段原声降6dB", STOPS),
        ("不动原声，改音轨", {"voice": -5.0}, "第三段原声降6dB", STOPS),
        ("改音轨，原声别动", {"voice": -5.0}, "第三段原声降6dB", STOPS),
        ("音轨，原声先不动", {"voice": -5.0}, "第三段原声降6dB", STOPS),
        ("原声不动，音轨降6dB", {"voice": -8.0}, "第三段原声降6dB", STOPS),
        ("旁白不动，改原声", {"c": -3.0}, "第三段旁白降3dB", STOPS),
        ("音乐不动，改音轨", {"voice": -5.0}, "音乐降3dB", STOPS),
        ("字幕别动，改音轨", {"voice": -5.0}, "第三段原声降6dB", {"c": -6.0}),
        ("两条都改，音乐别动", {"c": -3.0, "voice": -5.0}, "音乐降3dB", STOPS),
        # what does not name a sound to leave alone fixes nothing
        ("不是原声，是音轨", {"voice": -5.0}, "第三段原声降6dB", {"c": -6.0}),
        ("音轨", {"voice": -5.0}, "第三段原声降6dB", {"c": -6.0}),
    ],
)
def test_what_an_answer_leaves_alone_stays_so(answer, done, later, asks):
    tracks = {"voice": ("c", 0, 1), "music": ("a", 0, 6)}
    assert talk(["第三段人声降3dB", answer, later], tracks)[0] == ["PLAN_VOICE_AMBIGUOUS", done, asks]
    assert talk(["第三段人声降3dB", answer, "再小声一点", later], tracks)[0][-1] == asks


@pytest.mark.parametrize(
    ("answer", "done", "later", "then"),
    [
        ("可以，音乐别动", {"b": -3.0}, "音乐降3dB", STOPS),
        ("音乐不动，原声可以动了", {"b": -3.0}, "音乐降3dB", STOPS),
        ("好的，旁白别动", {"b": -3.0}, "旁白降3dB", STOPS),
        ("可以，第三段别动", {"b": -3.0}, "第三段原声降3dB", STOPS),
        ("可以，字幕别动", {"b": -3.0}, "音乐降3dB", {"music": -5.0}),
        # it lets change what it leaves alone: asked once more
        ("原声不动，好的", "PLAN_BLOCKED_BY_QUESTION", "可以", {"b": -3.0}),
        ("可以，人声别动", "PLAN_BLOCKED_BY_QUESTION", "第三段原声降3dB", STOPS),
    ],
)
def test_an_answer_that_lets_one_thing_change_may_fix_another(answer, done, later, then):
    out = talk(["原声别动", "第二段原声降3dB", answer, later], THROUGH)[0]
    assert out[1:] == [STOPS, done, then]


def test_a_yes_counts_beside_what_it_leaves_alone():
    asked = ["第三段音乐降3dB"]
    assert talk([*asked, "好的，原声别动"], {"music": ("a", 0, 6)})[0][-1] == {"music": -5.0}
    assert talk([*asked, "音乐不动，好的"], {"music": ("a", 0, 6)})[0][-1] == STOPS


@pytest.mark.parametrize(
    ("turns", "done"),
    [
        (["原声别动，整体降3dB"], {"music": -5.0}),
        (["原声别动", "整体降3dB"], {"music": -5.0}),
        (["原声别动", "音轨 原声 降3dB"], STOPS),
        (["旁白别动，整体降3dB"], {"music": -5.0}),  # no narration in this Work: the one voice there is
        (["除了原声以外都别动", "音轨 原声 降3dB"], {"原声": -5.0}),
        (["除了原声以外都别动", "音乐降3dB"], STOPS),
    ],
)
def test_a_track_called_original_sound_is_that_sound_too(turns, done):
    """The clips' sound laid out as a track of its own keeps its name: "原声别动" holds both."""
    assert talk(turns, {"原声": ("a", 0, 6), "music": ("a", 0, 6)})[0][-1] == done


@pytest.mark.parametrize("last", ["第二段降3dB", "旁白降3dB"])
def test_two_exceptions_that_share_no_voice_leave_both_alone(last):
    assert talk(["除了旁白以外都别动", "除了原声以外都别动", last], THROUGH)[0][-1] == STOPS


@pytest.mark.parametrize(
    ("fixed", "words", "called"),
    [
        ("原声别动", "第二段降3dB", "原声"),
        ("旁白别动", "旁白降3dB", "旁白"),
        ("人声别动", "第二段降3dB", "人声"),
        ("旁白别动，原声也别动", "第二段降3dB", "旁白和原声"),
        ("除了旁白以外都别动", "第二段降3dB", "原声"),
        ("除了原声以外都别动", "旁白降3dB", "旁白"),
        ("除了声音以外都别动", "第二段改成2倍速", "画面"),
    ],
)
def test_the_question_names_the_voice_and_the_answer_frees_it(fixed, words, called):
    state = talk([fixed, words], THROUGH)[1]
    assert f"回我“{called}可以动了”" in state.turns[-1]["question"]["text"]
    assert talk([fixed, words, f"{called}可以动了"], THROUGH)[0][-1] not in (STOPS, None)


def test_a_spec_tells_which_voices_it_means():
    state = session.Session(work_exists=True)
    first = state.compile("原声别动，第一段音乐降3dB")
    assert (first["frozen"], first["voices"]) == (["voice"], {"frozen": ["own"]})
    then = state.compile("旁白别动，第二段降3dB")
    assert (then["frozen"], then["voices"]) == (["voice"], {"frozen": ["own", "over"]})
    assert "voices" not in session.Session(work_exists=True).compile("音乐别动，第二段降3dB")
    assert voices.named({"frozen": ["voice"]}, "frozen") == ["any"]  # one that does not tell
    assert voices.named({"frozen": ["music"], "voices": {"frozen": ["own"]}}, "frozen") == []


def test_every_word_for_a_voice_has_an_owner():
    named = {w: rules.voice_named(w) for w, key in rules.default_rules()["_object_lookup"] if key == "voice"}
    assert {w for w, kind in named.items() if kind == "own"} == {"原声"}
    assert {w for w, kind in named.items() if kind == "over"} == {"旁白", "解说", "配音", "画外音"}


DETACHED = {"原声": ("a", 0, 6), "voice": ("a", 0, 6), "music": ("a", 0, 6)}
SILENT = {clip: {"mute": True} for clip in "abc"}


@pytest.mark.parametrize("clips", [{}, SILENT])
@pytest.mark.parametrize(
    ("words", "ids"),
    [
        ("除了原声，其他声音降3dB", ["voice", "music"]),
        ("除了原声以外的声音都降3dB", ["voice", "music"]),
        ("原声别动，整体降3dB", ["voice", "music"]),
        ("除了旁白，其他声音降3dB", ["原声", "music"]),
        ("除了人声，其他声音降3dB", ["music"]),
        ("除了音乐，其他声音降3dB", ["原声", "voice"]),
    ],
)
def test_the_sound_that_is_left_out_may_be_a_track(words, ids, clips):
    own = {} if clips or not words.startswith(("除了旁白", "除了音乐")) else dict.fromkeys("abc", -3.0)
    assert talk([words], DETACHED, **clips)[0] == [dict.fromkeys(ids, -5.0) | own]
