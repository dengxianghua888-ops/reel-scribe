"""Requests that leave words out: "旁白和音乐都降3dB", "第二段降3dB，第三段也一样"."""

import pytest

from harness.intent import in_full, task_spec
from test_going_on import NARRATED, PLANNED, talk
from test_short_answers import MUSIC_OVER_ALL, VOICE_IN_C

IN_C = {"voice": ("c", 0, 1), "music": ("c", 0, 1)}
NOT_PLAIN = "PLAN_TEMPLATE_UNAVAILABLE"  # the words ask for more than changes of level or speed
THROUGH = {"voice": ("a", 0, 6), "music": ("a", 0, 6)}


@pytest.mark.parametrize(
    ("words", "tracks", "done"),
    [
        ("第三段旁白和音乐都降3dB", IN_C, {"voice": -5.0, "music": -5.0}),
        ("第三段的原声和旁白都降3dB", IN_C, {"c": -3.0, "voice": -5.0}),
        ("第三段原声、旁白和音乐都降3dB", IN_C, {"c": -3.0, "voice": -5.0, "music": -5.0}),
        ("把旁白跟背景音乐一起降3dB", THROUGH, {"voice": -5.0, "music": -5.0}),
        ("旁白的音量和音乐的音量都设为-10dB", THROUGH, {"voice": -10.0, "music": -10.0}),
        ("旁白和音乐都小一点", THROUGH, {"voice": -5.0, "music": -5.0}),
        ("旁白和音乐都降3dB，第一段原声升3dB", THROUGH, {"voice": -5.0, "music": -5.0, "a": 3.0}),
        ("人声和音乐都降3dB", THROUGH, "PLAN_VOICE_AMBIGUOUS"),
        ("除了旁白和音乐，其他声音降3dB", THROUGH, {"a": -3.0, "b": -3.0, "c": -3.0}),
        ("除了原声和音乐，其他声音降3dB", THROUGH, {"voice": -5.0}),
        ("除了原声、旁白以外的整体声音降3dB", THROUGH, {"music": -5.0}),
        ("第三段旁白和第一段原声都降3dB", IN_C, {"a": -3.0, "voice": -5.0}),
        ("除了第二段，原声和旁白都降3dB", IN_C, "PLAN_VOICE_AMBIGUOUS"),  # the 1st clip has no narration of its own
        ("第一段和第三段的旁白和音乐都降3dB", IN_C, "PLAN_VOICE_AMBIGUOUS"),
    ],
)
def test_two_sounds_that_share_a_change_both_get_it(words, tracks, done):
    assert talk([words], tracks)[0] == [done]


@pytest.mark.parametrize(
    ("words", "done"),
    [
        *dict.fromkeys(["第二段降3dB，第三段也一样", "第二段降3dB，第三段也降"], {"b": -3.0, "c": -3.0}).items(),
        *dict.fromkeys(["第二段降3dB，还有第三段", "第二段和第三段降3dB"], {"b": -3.0, "c": -3.0}).items(),
        ("第二段降3dB，其他段也一样", dict.fromkeys("abc", -3.0)),
        ("第一段降3dB，第二段也一样，第三段升3dB", {"a": -3.0, "b": -3.0, "c": 3.0}),
        ("第一段降3dB，第二段升3dB，第三段也一样", {"a": -3.0, "b": 3.0, "c": 3.0}),
        ("第二段改成1.5倍速，第三段也一样", {"b": "3/2", "c": "3/2"}),
        ("第二段降3dB，第三段也一样，第一段别动", {"b": -3.0, "c": -3.0}),
        ("第二段降3dB，第三段也一样，先给方案", PLANNED),
        ("最后一段降3dB，第三段也一样", "PLAN_TWO_VALUES"),  # one clip, twice
    ],
)
def test_the_same_again_is_heard_within_one_request(words, done):
    assert talk([words])[0] == [done]


def test_the_same_again_goes_to_another_sound_within_one_request():
    done = dict.fromkeys("abc", -3.0) | {"narration": -5.0}
    assert talk(["旁白降3dB，原声也一样"], NARRATED)[0] == [done]


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("原声降3dB，但第一段别动", {"b": -3.0, "c": -3.0}),
        ("第一段别动，原声降3dB", {"b": -3.0, "c": -3.0}),
        ("声音小一点，第一段别动", {"b": -3.0, "c": -3.0}),
        ("整体降3dB，最后一段别动", {"a": -3.0, "b": -3.0}),
        ("原声降3dB，第一段别动，第三段也别动", {"b": -3.0}),
        ("第二段降3dB，第一段别动", {"b": -3.0}),
        ("原声降3dB，第一段别动，先给方案", PLANNED),
        ("原声降3dB，第一段、第二段和第三段都别动", "PLAN_SEGMENT_NOT_FOUND"),
        # the narration and the music run through the clips: neither can leave one of them alone
        ("旁白降3dB，第一段别动", "PLAN_VOICE_REACHES_FURTHER"),
        ("背景音乐降3dB，第一段别动", "PLAN_MUSIC_REACHES_FURTHER"),
    ],
)
def test_a_clip_left_alone_is_taken_out_of_a_change_all_through(words, done):
    assert talk([words], THROUGH)[0] == [done]


@pytest.mark.parametrize(
    ("turns", "tracks", "last"),
    [
        (["人声和音乐都降3dB", "原声"], THROUGH, dict.fromkeys("abc", -3.0) | {"music": -5.0}),
        (["旁白和音乐都降3dB，先给方案", "可以"], THROUGH, {"voice": -5.0, "music": -5.0}),
        (["旁白和音乐都降3dB", "原声也一样"], THROUGH, dict.fromkeys("abc", -3.0)),
        (["第二段降3dB", "第三段也一样，第一段也一样"], None, {"a": -3.0, "c": -3.0}),
        (["第三段旁白降3dB", "第三段旁白和原声也一样"], VOICE_IN_C, "PLAN_BLOCKED_BY_QUESTION"),
    ],
)
def test_a_conversation_goes_on_from_what_was_said_in_full(turns, tracks, last):
    assert talk(turns, tracks)[0][-1] == last


@pytest.mark.parametrize(
    ("words", "done"),
    [
        *dict.fromkeys(["第二段降6dB，第三段小一点", "第三段也小一点，第二段降6dB"], {"b": -6.0, "c": -3.0}).items(),
        *dict.fromkeys(["第二段降6dB，把第三段调小一点", "第二段降6dB，最后一段调小"], {"b": -6.0, "c": -3.0}).items(),
        *dict.fromkeys(["第二段降6dB，第三段再小一点", "第二段降6dB，第三段再小点"], {"b": -6.0, "c": -3.0}).items(),
        ("第二段降6dB，第三段再小一点，第一段再大一点", {"a": 3.0, "b": -6.0, "c": -3.0}),
        ("第一段小一点，第二段降6dB，第三段大一点", {"a": -3.0, "b": -6.0, "c": 3.0}),
        ("第二段声音小一点，第三段也小一点", {"b": -3.0, "c": -3.0}),
        ("第一段和第三段小一点，第二段降6dB", {"a": -3.0, "b": -6.0, "c": -3.0}),
        # one change, said twice
        ("第二段调小一点，降3dB", {"b": -3.0}),
        ("第二段声音太小，第二段升3dB", {"b": 3.0}),
        # the sound or the picture, or which of the sounds? The agent gets all of it, with the step that is plain
        *dict.fromkeys(["第二段改成1.5倍速，第三段小一点", "第二段降6dB，第三段快一点"]).items(),
        *dict.fromkeys(["第二段旁白降6dB，第三段小一点", "第二段音乐降6dB，第三段小一点"]).items(),
        ("第二段降6dB，第三段画面小一点", None),
        ("第二段降6dB，第三段放大一点", None),  # a wish for the picture
        ("第二段改成2倍速，第三段慢放", NOT_PLAIN),
        ("音乐降3dB，第二段小一点", None),
        ("第二段降6dB，第三段声音太吵了", {"b": -6.0}),  # how it is, and no word of what to do
    ],
)
def test_a_wish_without_a_value_is_not_lost_beside_a_change(words, done):
    tracks = {"voice": ("b", 0, 1), "music": ("b", 0, 1)} if "旁白" in words or "音乐" in words else None
    assert talk([words], tracks)[0] == [done]


@pytest.mark.parametrize(
    ("words", "clips", "last"),
    [
        ("第二段改成1.5倍速，第三段也加速", {}, {"b": "3/2", "c": "3/2"}),
        ("第二段改成1.5倍速，第三段也加速", {"c": {"speed": "1.6"}}, "PLAN_OTHER_WAY"),
        ("第二段改成1.5倍速，第三段也减速", {"c": {"speed": "2"}}, {"b": "3/2", "c": "3/2"}),
        ("第二段改成1.5倍速，第三段也一样", {"c": {"speed": "2"}}, {"b": "3/2", "c": "3/2"}),
        ("第二段设为-10dB，第三段也降", {"c": {"gain_db": -20}}, "PLAN_OTHER_WAY"),
        # the way said for the 3rd clip is none of the 2nd one's, which has a change of speed told the same way
        (
            "第一段改成1.5倍速，第二段也加速，第二段音量设为-10dB，第三段也降",
            {"b": {"gain_db": -20}},
            {"a": "3/2", "b": "3/2", "c": -10.0},
        ),
        ("第一段改成1.5倍速，第二段也加速，第二段音量设为-10dB，第三段也降", {"c": {"gain_db": -20}}, "PLAN_OTHER_WAY"),
    ],
)
def test_the_way_told_for_the_second_place_holds(words, clips, last):
    assert talk([words], **clips)[0] == [last]


@pytest.mark.parametrize(
    ("reply", "done"),
    [
        ("可以", {"b": "3/2", "c": "3/2"}),
        ("1.8倍速", {"b": "3/2", "c": "9/5"}),
        ("第三段改成2倍速", {"b": "3/2", "c": "2"}),
    ],
)
def test_an_answer_about_the_way_keeps_the_first_place(reply, done):
    turns = ["第二段改成1.5倍速，第三段也加速", reply]
    assert talk(turns, c={"speed": "1.6"})[0] == ["PLAN_OTHER_WAY", done]


@pytest.mark.parametrize(
    "words",
    [
        "第二段降3dB，第三段加个字幕",
        "第一句字幕改成“旁白和音乐都降3dB”",
        "旁白和音乐的比例调一下",
        "旁白升3dB和音乐降3dB",
        "音乐盖住旁白了，音乐降3dB",
        "旁白和音乐都别动",
        "旁白和音乐都降3dB，第一段除外",
        "第二段别换，原声降3dB",  # its picture stays; nothing is said about its sound
        "第二段的画面别动，声音小一点",
        "旁白降3dB，原声也一样，第一段除外",
        "旁白或音乐降3dB",
        "做一个旅行vlog，第二段也一样",
        "第三段也一样",
        "从film5.mp4截图，旁白和音乐都降3dB",
    ],
)
def test_other_words_stay_as_they_are(words):
    assert in_full.said(words) == words


@pytest.mark.parametrize(
    ("answers", "done", "left"),
    [
        (["原声"], {"a": -3.0}, ["第3段太小声了"]),
        (["都改"], {"a": -3.0, "voice": -5.0}, ["第3段太小声了"]),
        (["嗯嗯嗯", "原声"], {"a": -3.0}, ["第3段太小声了"]),
        (["第三段"], {"c": -3.0}, []),  # now something is done about it
        (["原声", "第三段升3dB"], {"c": 3.0}, []),
    ],
)
def test_what_was_left_open_is_told_after_the_question_is_answered(answers, done, left):
    """The question is all that was shown at first: said again with the answer in it, the request lost the rest."""
    out, state = talk(["第一段人声降3dB，第三段太小声了", *answers], {"voice": ("a", 0, 2)})
    assert (out[0], out[-1]) == ("PLAN_VOICE_AMBIGUOUS", done)
    told = [a["value"] for a in state.turns[-1]["spec"]["assumptions"] if a["field"] == task_spec.LEFT_OPEN]
    assert told == left


@pytest.mark.parametrize("words", ["第三段再小一点", "第三段再快一点"])
def test_the_place_of_another_wish_is_not_taken_for_that_of_the_music(words):
    out, state = talk([f"背景音乐降3dB，{words}"], THROUGH)
    assert out == [None]  # of the picture, or of which sound? The agent gets all of it
    assert state.turns[0]["spec"]["query"] == f"背景音乐降3dB，{words}"
    (music,) = [i["params"] for i in state.turns[0]["spec"]["intents"] if i["target"] == "timeline-patch"]
    assert music["segment"].get("whole") and music["segment"]["index"] is None


def test_more_of_it_after_the_value_is_not_dropped():
    out, state = talk(["第二段降6dB，再小一点"])
    assert out == [None] and len(state.turns[0]["spec"]["intents"]) == 2  # left to the agent, with the 6 dB
    assert talk(["第二段再小一点，降3dB"])[0] == [{"b": -3.0}]  # the number tells how much


@pytest.mark.parametrize("tracks", [{"music": ("c", 0, 1)}, {"music": ("a", 0, 12)}])
@pytest.mark.parametrize("wish", ["再小一点", "小一点", "再大一点", "再快一点"])
@pytest.mark.parametrize("change", ["背景音乐降3dB", "整体降3dB", "全部降3dB"])
def test_a_wish_for_a_clip_does_not_narrow_the_change_after_it(change, wish, tracks):
    out, state = talk([f"第三段{wish}，{change}"], tracks)
    assert not isinstance(out[0], dict)  # neither the music of the 3rd clip alone nor the 3rd clip alone
    changes = [i["params"]["segment"] for i in state.turns[-1]["spec"]["intents"] if i["target"] == "timeline-patch"]
    assert all(segment.get("whole") and segment["index"] is None for segment in changes)


def test_the_place_still_goes_on_to_a_change_that_names_no_sound_of_its_own():
    assert talk(["第三段小一点，降5dB"])[0] == [{"c": -5.0}]
    assert talk(["第三段声音小一点，背景音乐降3dB"], {"music": ("c", 0, 1)})[0] == [{"c": -3.0, "music": -5.0}]


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("整体降3dB，第二段画面别动", {"a": -3.0, "b": -3.0, "c": -3.0, "music": -5.0}),
        ("整体降3dB，第二段画面不要动", {"a": -3.0, "b": -3.0, "c": -3.0, "music": -5.0}),
        ("整体降3dB，第二段字幕别动", {"a": -3.0, "b": -3.0, "c": -3.0, "music": -5.0}),
        ("第二段画面别动，整体降3dB", {"a": -3.0, "b": -3.0, "c": -3.0, "music": -5.0}),
        ("原声降3dB，第二段画面别动", {"a": -3.0, "b": -3.0, "c": -3.0}),
        ("每段降3dB，第二段画面别动", {"a": -3.0, "b": -3.0, "c": -3.0}),
        ("背景音乐降3dB，第二段画面别动", {"music": -5.0}),
        ("整体降3dB，第二段音乐别动", {"a": -3.0, "b": -3.0, "c": -3.0}),
        ("整体降3dB，第二段原声别动", {"a": -3.0, "c": -3.0, "music": -5.0}),
        ("整体降3dB，第二段的声音别动", {"a": -3.0, "c": -3.0, "music": -5.0}),
        ("第二段降3dB，第二段画面别动", {"b": -3.0}),
    ],
)
def test_a_part_of_a_clip_that_stays_is_not_the_clip_to_change(words, done):
    assert talk([words], MUSIC_OVER_ALL)[0] == [done]


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("每段降3dB，前两段别动", {"c": -3.0}),
        ("整体降3dB，前两段别动", {"c": -3.0}),
        ("前两段别动，整体降3dB", {"c": -3.0}),
        ("每段降3dB，第二段到第三段别动", {"a": -3.0}),
        ("第三段降3dB，前两段别动", {"c": -3.0}),
        ("每段降3dB，前两段画面别动", {"a": -3.0, "b": -3.0, "c": -3.0}),
    ],
)
def test_a_few_clips_that_stay_are_told_by_their_number(words, done):
    assert talk([words], MUSIC_OVER_ALL)[0] == [done]
