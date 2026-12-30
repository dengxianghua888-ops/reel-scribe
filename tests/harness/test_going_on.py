"""What goes on from a change or a plan without saying it again: "第三段也一样", "可以", "没问题", "导出吧"."""

import copy

import pytest

from harness.intent import agreement, session
from harness.plan import compile as plan_compile
from test_short_answers import MUSIC_OVER_ALL, VOICE_IN_C, told
from test_vertical_slice import sounding

KEPT = session.KEPT_QUESTION
PLANNED = "PLAN_NOTHING_TO_RENDER"
NARRATED = {"narration": ("a", 0, 6)}


def talk(turns, tracks=None, **clips):
    """What each turn does, where every change is carried out before the next turn is said."""
    state, out = session.Session(work_exists=True), []
    for words in turns:
        done, code = told(state, words, tracks or {}, clips=clips)
        if done:
            state.delivered()
        out.append(done or code)
    return out, state


def question(state):
    return state.turns[-1]["spec"]["ask"]["question"]


@pytest.mark.parametrize(
    ("words", "clips"),
    [
        *dict.fromkeys(["第三段也一样", "第三段也降", "第三段也这样改", "还有第三段", "第三段同样处理"], "c").items(),
        *dict.fromkeys(["那第三段也要", "最后一段也一样", "第二段和第三段也一样", "clip 3 too"], "c").items(),
        *dict.fromkeys(["第一段和第三段也是", "其他段也一样", "剩下的也这样处理", "所有片段都这样"], "ac").items(),
        *dict.fromkeys(["好的，第三段也一样", "第三段也一样，谢谢", "第三段也要，其他别动"], "c").items(),
        ("除了第一段，其他段也一样", "c"),
        ("do the same to the others", "ac"),
    ],
)
def test_the_change_just_made_is_made_in_another_place(words, clips):
    assert talk(["第二段降3dB", words])[0][1] == dict.fromkeys(clips, -3.0)


@pytest.mark.parametrize(
    ("turns", "last"),
    [
        (["第二段改成1.5倍速", "第三段也加速"], {"c": "3/2"}),
        (["第二段降3dB，第二段改成1.5倍速", "第三段也加速"], {"c": "3/2"}),
        (["第二段降3dB", "再小声一点", "第三段也一样"], {"c": -6.0}),
        (["第二段降3dB", "好的", "第三段也一样"], {"c": -3.0}),
        (["第二段音量设为-6dB", "第三段也一样"], {"c": -6.0}),
        (["除了第二段，其他都降3dB", "第二段也一样"], {"b": -3.0}),
        (["第二段到第三段降3dB", "其他段也一样"], {"a": -3.0}),
    ],
)
def test_the_value_and_the_kind_of_change_are_those_of_the_last_one(turns, last):
    assert talk(turns)[0][-1] == last


OTHER_WAY = "PLAN_OTHER_WAY"


@pytest.mark.parametrize(
    ("first", "words", "done"),
    [
        ("第二段音量设为-6dB", "第三段也降", {"c": -6.0}),  # it is at 0 dB
        ("第二段音量设为-6dB", "第三段也调低", {"c": -6.0}),
        ("第二段音量设为-6dB", "第三段也升", OTHER_WAY),
        ("第二段降到-6dB", "第三段也调大", OTHER_WAY),
        ("第二段降到-6dB", "其他段也调高", OTHER_WAY),
        ("第二段音量设为+6dB", "第三段也降", OTHER_WAY),
        ("第二段音量设为+6dB", "第三段也升", {"c": 6.0}),
        ("第二段音量设为0dB", "第三段也降", OTHER_WAY),  # as loud as it is
        ("第二段音量设为-6dB", "第三段也一样", {"c": -6.0}),
        ("背景音乐设为-6dB", "原声也降", dict.fromkeys("abc", -6.0)),
        ("背景音乐设为-6dB", "原声也升", OTHER_WAY),
        ("第二段原声设为-1dB", "音轨 music 降到-6dB", {"music": -6.0}),
    ],
)
def test_a_level_that_was_set_goes_the_way_that_is_said_now(first, words, done):
    assert talk([first, words], MUSIC_OVER_ALL)[0][-1] == done


@pytest.mark.parametrize(
    ("answer", "done"),
    [
        ("可以", {"c": -6.0}),
        ("好的，就这样", {"c": -6.0}),
        ("升3dB", {"c": 3.0}),
        ("3dB", {"c": 3.0}),  # the way that was said, not the way of the change before
        ("第3段升3dB", {"c": 3.0}),
        ("设成2dB", {"c": 2.0}),
        ("第三段", "PLAN_BLOCKED_BY_QUESTION"),
        ("原声", "PLAN_BLOCKED_BY_QUESTION"),
        ("不对，是第一段", OTHER_WAY),
    ],
)
def test_a_level_that_would_go_the_other_way_is_set_only_after_a_yes(answer, done):
    out, state = talk(["第二段音量设为-6dB", "第三段也升", answer])
    assert out[1:] == [OTHER_WAY, done]
    asked = state.turns[1]["question"]["text"]
    assert "第3段现在是 0 dB" in asked and "仍然要设成 -6 dB 吗？" in asked and "第3段升3dB" in asked


def test_the_way_is_checked_for_what_an_answer_puts_in_its_place():
    turns = ["第二段音量设为-6dB", "音乐也升", "可以", "可以"]
    assert talk(turns, MUSIC_OVER_ALL)[0][1:] == ["PLAN_MUSIC_REACHES_FURTHER", OTHER_WAY, {"music": -6.0}]
    assert talk(["第二段音量设为-6dB", "音乐也降", "可以"], MUSIC_OVER_ALL)[0][-1] == {"music": -6.0}
    assert talk(["第二段音量设为-6dB", "第三段也升，先给方案", "可以"])[0][1:] == [PLANNED, OTHER_WAY]


FAST, SLOW = {"c": {"speed": "2"}}, {"c": {"speed": "1/2"}}


@pytest.mark.parametrize(
    ("first", "words", "clips", "done"),
    [
        ("第二段改成1.5倍速", "第三段也加速", {}, {"c": "3/2"}),
        ("第二段改成1.5倍速", "第三段也加速", FAST, OTHER_WAY),
        ("第二段改成1.5倍速", "第三段也减速", FAST, {"c": "3/2"}),
        ("第二段改成1.5倍速", "第三段也减速", {}, OTHER_WAY),
        ("第二段改成0.8倍速", "第三段也放慢", {}, {"c": "4/5"}),
        ("第二段改成0.8倍速", "第三段也放慢", SLOW, OTHER_WAY),
        ("第二段改成0.8倍速", "第三段也加快", SLOW, {"c": "4/5"}),
        ("第二段改成1.5倍速", "其他段也加速", FAST, OTHER_WAY),
        ("第二段改成1.5倍速", "第三段也一样", FAST, {"c": "3/2"}),  # no way is said: as it was done there
    ],
)
def test_a_speed_goes_the_way_that_is_said_now(first, words, clips, done):
    assert talk([first, words], **clips)[0][-1] == done


@pytest.mark.parametrize(
    ("answer", "done"),
    [
        ("可以", {"c": "3/2"}),
        ("1.8倍速", {"c": "9/5"}),
        ("第3段改成2倍速", {"c": "2"}),
        ("第三段", "PLAN_BLOCKED_BY_QUESTION"),
        ("再快一点", {"c": "7/4"}),
        ("再慢一点", {"c": "5/4"}),
    ],
)
def test_a_speed_that_would_go_the_other_way_is_set_only_after_a_yes(answer, done):
    out, state = talk(["第二段改成1.5倍速", "第三段也加速", answer], c={"speed": "8/5"})
    assert out[1:] == [OTHER_WAY, done]
    asked = state.turns[1]["question"]["text"]
    assert "第3段现在是 1.6 倍速" in asked and "仍然要改成 1.5 倍速吗？" in asked and "第3段改成2倍速" in asked


def test_a_step_before_anything_was_done_goes_on_from_what_is_there():
    for turns in (
        ["第二段改成1.5倍速", "第三段也加速", "再快一点"],
        ["第二段改成1.5倍速", "第三段也加速", "再快一点", "再快一点"],
    ):
        out, state = talk(turns, **FAST)
        assert out[2] == OTHER_WAY and "比如" not in state.turns[1]["question"]["text"]  # as fast as can be
    assert talk(["第二段音量设为-6dB", "第三段也升", "再大声一点"])[0][1:] == [OTHER_WAY, OTHER_WAY]


def test_the_way_was_said_about_one_level_only():
    assert talk(["第二段音量设为-6dB", "第三段也降", "再大声一点"])[0][-1] == {"c": -3.0}
    assert talk(["第二段音量设为-6dB", "第三段也降", "第一段也一样"])[0][-1] == {"a": -6.0}


def test_a_clip_that_had_the_change_is_not_changed_twice():
    assert talk(["第二段降3dB", "第三段也一样", "其他段也一样"])[0][-1] == {"a": -3.0}
    assert talk(["第一段降3dB", "第二段降3dB", "其他段也一样"])[0][-1] == {"c": -3.0}
    for turns in (["第二段降3dB", "第二段也一样"], ["每段降3dB", "第三段也一样"], ["每段降3dB", "其他段也一样"]):
        out, state = talk(turns)
        assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and "已经这样改过了" in question(state)
        assert "要再改一次，请连同数值再说一遍" in question(state)


@pytest.mark.parametrize(
    ("turns", "last"),
    [
        (["最后一段降3dB", "第三段也一样"], "PLAN_ALREADY_CHANGED"),
        (["第三段降3dB", "最后一段也一样"], "PLAN_ALREADY_CHANGED"),
        (["第二段到最后一段降3dB", "第三段也一样"], "PLAN_ALREADY_CHANGED"),
        (["最后一段降3dB", "第二段和第三段也一样"], {"b": -3.0}),
        (["除了最后一段，其他都降3dB", "第三段也一样"], {"c": -3.0}),  # the one that had not changed yet
        (["最后一段降3dB", "第二段降3dB", "其他段也一样"], {"a": -3.0}),
        (["最后一段降3dB", "第二段和第三段也一样", "再小声一点"], {"b": -3.0, "c": -3.0}),  # both were named
        (["最后一段降3dB", "第二段和第三段也一样", "再小声一点，第一段降2dB"], {"a": -2.0, "b": -3.0, "c": -3.0}),
        (["最后一段改成1.5倍速", "第二段和第三段也一样", "再快一点"], {"b": "7/4", "c": "7/4"}),
        (["最后一段降3dB", "第二段和第三段也一样", "第一段和第三段也一样"], {"a": -3.0}),
    ],
)
def test_the_third_clip_of_three_is_also_the_last(turns, last):
    assert talk(turns)[0][-1] == last


@pytest.mark.parametrize("last", ["最后一段", "第三段"])
@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("每段都这样，第一段别动", {"b": -3.0}),
        ("其他段也一样，第一段别动", {"b": -3.0}),
        ("所有片段都这样，第二段别动", {"a": -3.0}),
        ("除了第一段，其他段也一样", {"b": -3.0}),
        ("第二段和第三段也一样，第一段别动", {"b": -3.0}),
    ],
)
def test_a_clip_that_is_to_stay_lets_no_other_be_changed_twice(last, words, done):
    assert talk([f"{last}降3dB", words])[0][-1] == done
    assert talk([f"{last}降3dB", words + "，先给方案", "可以"])[0][-2:] == [PLANNED, done]


def test_nothing_is_left_when_the_others_are_to_stay():
    for words in ("其他段也一样，第一段和第二段别动", "除了第一段都这样，第二段别动"):
        out, state = talk(["最后一段降3dB", words])
        assert out[-1] == "PLAN_ALREADY_CHANGED"
        assert state.turns[-1]["question"]["text"].startswith("第3段刚才已经这样改过了")


def test_what_was_changed_before_is_told_beside_what_is_left_to_do():
    for words in ("第三段也一样，第一段也一样", "第一段也一样，第三段也一样"):
        out, state = talk(["最后一段降3dB", words])
        assert out[-1] == {"a": -3.0}, words
        plan = plan_compile.compile_plan(state.turns[-1]["spec"], trace_id="t", work=sounding())
        told = [row["why"] for row in plan["assumptions"] if row["field"] == "already_changed"]
        assert told == ["第3段刚才已经这样改过了"]
        assert next(n["intent"] for n in plan["nodes"] if n["id"] == "commit") == ["i1", "i2"]


def test_a_clip_that_had_the_change_stays_out_once_a_question_is_answered():
    out, _ = talk(["最后一段人声降3dB", "第二段和第三段也一样", "原声"], {"voice": ("b", 0, 1)})
    assert out == [{"c": -3.0}, "PLAN_VOICE_AMBIGUOUS", {"b": -3.0}]


@pytest.mark.parametrize("words", ["第三段降3dB", "第三段", "第三段再降3dB"])
def test_a_clip_that_had_the_change_is_changed_once_more_when_it_is_said_again(words):
    assert talk(["最后一段降3dB", "第三段也一样", words])[0][1:] == ["PLAN_ALREADY_CHANGED", {"c": -3.0}]


def test_the_same_sound_of_a_clip_is_not_changed_twice():
    tracks = {"music": ("c", 0, 1)}
    out, state = talk(["第三段音乐降3dB", "第三段音乐也一样"], tracks)
    assert out[1] == "PLAN_BLOCKED_BY_QUESTION" and "已经这样改过" in question(state)
    assert talk(["第三段音乐降3dB", "第三段原声也一样"], tracks)[0][1] == {"c": -3.0}


def test_the_narration_and_the_original_sound_each_get_the_change():
    assert talk(["第三段旁白降3dB", "第二段和第三段原声也一样"], VOICE_IN_C)[0][1] == {"b": -3.0, "c": -3.0}
    assert talk(["旁白降3dB", "原声也一样"], NARRATED)[0][1] == dict.fromkeys("abc", -3.0)
    out, state = talk(["旁白降3dB", "旁白也一样"], NARRATED)
    assert out[1] == "PLAN_BLOCKED_BY_QUESTION" and "已经这样改过" in question(state)


@pytest.mark.parametrize("words", ["第二段也一样", "旁白也一样", "其他段也一样"])
def test_a_track_called_by_its_id_is_no_sound_of_another_place(words):
    out, state = talk(["音轨 voice 降3dB", words], VOICE_IN_C)
    assert out == [{"voice": -5.0}, "PLAN_BLOCKED_BY_QUESTION"] and "音轨 voice" in question(state)
    assert talk(["音轨 voice 降3dB", "原声也一样"], VOICE_IN_C)[0][1] == dict.fromkeys("abc", -3.0)


@pytest.mark.parametrize(
    ("words", "then", "code"),
    [
        ("第三段也一样，音乐别动", "音乐降3dB", "PLAN_CONTRADICTS_FREEZE"),
        ("第三段也一样，但音乐别动", "音乐降3dB", "PLAN_CONTRADICTS_FREEZE"),
        ("第三段也一样，第一段别动", "第一段降3dB", "PLAN_CONTRADICTS_FREEZE"),
        ("其他段也一样，第一段别动", "第一段降3dB", "PLAN_CONTRADICTS_FREEZE"),
        ("第三段也一样，其他别动", "第一段降3dB", {"a": -3.0}),  # "其他别动" is about this one change, as ever
        ("第三段降3dB，其他别动", "第一段降3dB", {"a": -3.0}),
    ],
)
def test_what_is_to_be_left_alone_is_heard_beside_the_same_again(words, then, code):
    assert talk(["第二段降3dB", words, then], MUSIC_OVER_ALL)[0][1:] == [{"c": -3.0}, code]


@pytest.mark.parametrize(
    ("turns", "tracks", "last"),
    [
        (["旁白降3dB", "原声再小一点"], NARRATED, dict.fromkeys("abc", -3.0)),
        (["原声降3dB", "旁白再小一点"], NARRATED, {"narration": -5.0}),
        (["第一段原声降3dB", "旁白再小一点"], NARRATED, {"narration": -5.0}),
        (["第三段原声降3dB", "第三段旁白再小一点"], VOICE_IN_C, {"voice": -5.0}),
        (["第三段旁白降3dB", "第三段原声再小一点"], VOICE_IN_C, {"c": -3.0}),
        (["第三段旁白降3dB", "人声太大了，原声再小一点"], VOICE_IN_C, dict.fromkeys("abc", -3.0)),
        (["第二段原声降3dB", "原声再小声一点"], None, {"b": -3.0}),  # the same sound, 3 dB more
        (["第二段原声降3dB", "人声再小声一点"], None, {"b": -3.0}),
        (["第二段原声降3dB", "再小声一点，第二段人声降6dB"], None, {"b": -6.0}),
    ],
)
def test_the_original_sound_and_the_narration_are_two_sounds(turns, tracks, last):
    assert talk(turns, tracks)[0][-1] == last


def test_another_sound_gets_the_same_change_only_when_it_is_another():
    both = {**VOICE_IN_C, **MUSIC_OVER_ALL}
    assert talk(["背景音乐降3dB", "旁白也一样"], both)[0][-1] == {"voice": -5.0}
    out, state = talk(["第二段降3dB", "旁白也一样"])  # it is heard in the clip that was just turned down
    assert out[-1] == "PLAN_ALREADY_CHANGED" and "没有单独的旁白" in state.turns[-1]["question"]["text"]


@pytest.mark.parametrize(
    ("first", "words", "reply"),
    [
        *[(first, "第三段也一样", "第3段降3dB") for first in ("原声降3dB", "整体降3dB", "声音小一点", "人声降3dB")],
        ("除了音乐，其他声音降3dB", "第三段也一样", "第3段降3dB"),
        ("原声降3dB", "其他段也一样", "每段降3dB"),
        ("整体降3dB", "音乐也一样", "音乐降3dB"),
        ("整体降3dB", "第三段的原声也一样", "第3段的原声降3dB"),
        ("背景音乐降3dB", "第三段音乐也一样", "第3段的音乐降3dB"),
    ],
)
def test_a_sound_changed_all_through_is_not_changed_again_in_one_clip(first, words, reply):
    out, state = talk([first, words], {} if first == "人声降3dB" else MUSIC_OVER_ALL)
    assert out[0] and out[1] == "PLAN_BLOCKED_BY_QUESTION"
    assert "已经一起改了" in question(state) and f"“{reply}”" in question(state)


@pytest.mark.parametrize("first", ["背景音乐降3dB", "旁白降3dB", "除了原声，其他声音降3dB"])
@pytest.mark.parametrize(
    ("words", "reply", "clips"),
    [
        ("第三段也一样", "第3段的原声也一样", "c"),
        ("其他段也一样", "每段的原声也一样", "abc"),
        ("除了第三段，其他段也一样", "除了第3段,其他段的原声也一样", "ab"),
    ],
)
def test_after_music_or_narration_the_sound_of_a_clip_is_changed_only_when_it_is_named(first, words, reply, clips):
    both = {**NARRATED, **MUSIC_OVER_ALL}
    out, state = talk([first, words], both)
    assert out[1] == "PLAN_BLOCKED_BY_QUESTION" and f"“{reply}”" in question(state)
    assert talk([first, words, reply], both)[0][2] == dict.fromkeys(clips, -3.0)
    assert talk([first, reply], both)[0][1] == dict.fromkeys(clips, -3.0)


def test_only_the_last_change_tells_what_is_to_be_the_same():
    assert talk(["整体降3dB", "第二段降2dB", "第三段也一样"])[0][-1] == {"c": -2.0}  # as much more as the 2nd got
    assert talk(["音轨 music 降3dB", "第三段的原声也一样"], MUSIC_OVER_ALL)[0][-1] == {"c": -3.0}


VOICE_IN_B = {"voice": ("b", 0, 1)}


@pytest.mark.parametrize(
    ("first", "between", "words", "tracks", "last"),
    [
        ("第二段原声降3dB", "第二段旁白降3dB", "第二段原声也一样", VOICE_IN_B, "已经这样改过"),
        ("第二段降3dB", "背景音乐降3dB", "第二段原声也一样", MUSIC_OVER_ALL, "已经这样改过"),
        ("原声降3dB", "旁白降3dB", "原声也一样", NARRATED, "已经这样改过"),
        ("背景音乐降3dB", "原声降3dB", "音乐也一样", MUSIC_OVER_ALL, "已经这样改过"),
        ("原声降3dB", "背景音乐降3dB", "第三段原声也一样", MUSIC_OVER_ALL, "已经一起改了"),
        (
            "第三段旁白降3dB",
            "背景音乐降3dB",
            "旁白也一样",
            VOICE_IN_C | MUSIC_OVER_ALL,
            "旁白降3dB",
        ),  # not once more in the 3rd
        ("旁白降3dB", "第三段降3dB", "第二段的旁白也一样", VOICE_IN_B, "已经一起改了"),
        ("音轨 voice 降3dB", "第二段原声降3dB", "第二段旁白也一样", VOICE_IN_B, "音轨 voice"),
        ("最后一段原声降3dB", "背景音乐降3dB", "第三段原声也一样", MUSIC_OVER_ALL, "PLAN_ALREADY_CHANGED"),
        ("第二段原声降3dB", "第二段旁白降3dB", "第三段原声也一样", VOICE_IN_B, {"c": -3.0}),
        ("第二段原声降3dB", "背景音乐降3dB", "其他段的原声也一样", MUSIC_OVER_ALL, {"a": -3.0, "c": -3.0}),
        ("第二段原声降3dB", "背景音乐降3dB", "原声也一样", MUSIC_OVER_ALL, {"a": -3.0, "c": -3.0}),
        ("第二段原声降3dB", "背景音乐降6dB", "第二段原声也一样", MUSIC_OVER_ALL, {"b": -6.0}),  # another value
        ("整体降3dB", "第二段旁白降3dB", "第二段原声也一样", VOICE_IN_B, {"b": -3.0}),  # as often as the narration
        ("音轨 music 降3dB", "原声降3dB", "旁白也一样", NARRATED | MUSIC_OVER_ALL, {"narration": -5.0}),
    ],
)
def test_a_sound_that_had_the_change_before_the_last_one_is_not_changed_again(first, between, words, tracks, last):
    out, state = talk([first, between, words], tracks)
    assert isinstance(out[0], dict) and isinstance(out[1], dict)
    if isinstance(last, dict) or last.startswith("PLAN_"):
        assert out[2] == last
    else:
        assert out[2] == "PLAN_BLOCKED_BY_QUESTION" and last in question(state)


CHANGED = ["旁白", "原声", "音乐", "第二段", "第三段", "第二段旁白", "最后一段音乐"]


@pytest.mark.parametrize("first", CHANGED)
def test_whatever_two_changes_came_before_no_sound_is_changed_twice(first):
    tracks = VOICE_IN_B | {"music": ("c", 0, 1)}
    level = {"voice": -2.0, "music": -2.0}
    for second in CHANGED:
        out, state = talk([f"{first}降3dB", f"{second}降3dB"], tracks)
        assert all(isinstance(done, dict) for done in out)
        had = [name for done in out for name in done]
        if len(had) != len(set(had)):
            continue  # said twice in so many words
        for where in ("原声", "旁白", "音乐", "第二段", "第二段的旁白", "第三段的原声", "第三段的音乐", "其他段的原声"):
            done, _ = told(copy.deepcopy(state), f"{where}也一样", tracks)
            assert not set(done or {}) & set(had), (first, second, where)
            assert all(value == level.get(name, 0) - 3 for name, value in (done or {}).items())


@pytest.mark.parametrize(
    ("turns", "says"),
    [
        (["第一段降3dB，第二段降6dB", "第三段也一样"], "不止一处"),
        (["第二段降3dB", "第三段也加速"], "没有可以照着用的数值"),
        (["第二段降3dB", "选中的片段也一样"], "哪几段"),
        (["第二段降3dB", "第三段后半段也一样"], "哪几段"),
        (["第二段降3dB", "第三段和旁白也一样"], "不止一处"),
    ],
)
def test_what_cannot_be_repeated_plainly_is_asked(turns, says):
    out, state = talk(turns)
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and says in question(state)


@pytest.mark.parametrize(
    "words",
    ["第三段也太吵了", "第三段也别动", "第三段也加字幕", "第三段也可以动了", "第三段的字幕也一样", "第三段也一样吗"],
)
def test_words_about_something_else_repeat_nothing(words):
    assert not isinstance(talk(["第二段降3dB", words])[0][-1], dict)


GO = [
    "可以",
    "好的",
    "没问题",
    "就这么改",
    "按这个方案做",
    "执行吧",
    "直接做吧",
    "可以，渲染吧",
    "方案可以",
    "go ahead",
]


@pytest.mark.parametrize("words", GO)
def test_agreeing_to_a_plan_carries_it_out(words):
    out, state = talk(["第二段降3dB，先只给方案", words])
    assert out == [PLANNED, {"b": -3.0}]
    assert state.turns[-1]["spec"]["delivery_mode"] == "REVISION"


@pytest.mark.parametrize(
    ("turns", "last"),
    [
        (["第二段降3dB，先只给方案", "再小声一点", "可以"], {"b": -6.0}),
        (["第二段降3dB，先只给方案", "不对，降5dB", "可以"], {"b": -5.0}),
        (["第二段降3dB，先只给方案", "不对，是第三段", "可以"], {"c": -3.0}),
        (["第二段降3dB，先只给方案", "降5dB吧", "可以"], {"b": -5.0}),
        (["第二段降3dB，先只给方案", "第三段也一样", "可以"], {"b": -3.0, "c": -3.0}),
        (["第二段降3dB，先只给方案", "第三段别动", "可以"], {"b": -3.0}),
        (["每段降3dB，但第二段别动，先给方案", "可以"], {"a": -3.0, "c": -3.0}),
        (["先别动手，第二段降3dB怎么样", "可以"], {"b": -3.0}),
    ],
)
def test_a_plan_stays_a_plan_until_it_is_agreed_to(turns, last):
    out = talk(turns)[0]
    assert out[:-1] == [PLANNED] * (len(turns) - 1) and out[-1] == last


def test_a_plan_with_more_than_one_step_keeps_its_scenario():
    _, state = talk(["做一个旅行vlog，先出方案", "没问题"])
    first, last = (turn["spec"] for turn in state.turns)
    assert (first["scenario"], last["scenario"]) == ("raven-vlog-journey", "raven-vlog-journey")
    assert (first["delivery_mode"], last["delivery_mode"]) == ("PLAN", "REVISION")


@pytest.mark.parametrize("words", ["好的", "没问题", "行，就用这一版", "很好，谢谢", "就这样，导出吧", "looks good"])
def test_agreeing_to_what_was_made_changes_nothing(words):
    out, state = talk(["第二段降3dB", words])
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and question(state) == KEPT
    assert told(state, "再小声一点", {}) == ({"b": -3.0}, None)  # and the talk goes on from the last change


@pytest.mark.parametrize(
    ("first", "words", "mode"),
    [
        ("只分析一下这条视频的节奏，不要改", "好的", None),
        ("只分析一下这条视频的节奏，不要改", "可以，就这么改", "REVISION"),
        ("把这条做成竖版，先给方案", "好的", "REVISION"),
        ("把这条做成竖版，给我剪映草稿", "好的", "EDITABLE"),
        ("第二段降3dB，给我剪映草稿", "没问题", "EDITABLE"),
    ],
)
def test_agreeing_changes_how_it_is_delivered_only_after_a_plan(first, words, mode):
    state = session.Session(work_exists=True)
    before = state.compile(first)
    spec = state.compile(words)
    if mode is None:
        assert before["delivery_mode"] == "ANALYZE" and spec["intents"] == [] and question(state) == KEPT
    else:
        assert (spec["delivery_mode"], spec["scenario"]) == (mode, before["scenario"])


@pytest.mark.parametrize("words", ["不好", "不行", "不太满意"])
def test_a_bare_no_to_what_was_made_asks_what_is_wrong(words):
    out, state = talk(["第二段降3dB", words])
    assert out[-1] == "PLAN_BLOCKED_BY_QUESTION" and question(state) == session.CORRECTION_QUESTION


@pytest.mark.parametrize(
    "words",
    ["可以吗", "不可以", "好了吗", "好不好", "可以动了", "这个", "对，第三段", "好的，再加个字幕", "不错，但是太吵"],
)
def test_words_that_ask_or_say_more_do_not_agree(words):
    assert not agreement.agrees(words)


def test_a_question_is_asked_again_when_a_few_words_do_not_answer_it():
    state = session.Session(work_exists=True)
    first = state.compile("第二段降3dB，画面调亮一点")["ask"]
    for words in ("后一个", "嗯？"):
        again = state.compile(words)["ask"]
        assert again["options"] == first["options"]
        assert again["question"] == f"“{words}”我没听明白。{first['question']}"
    assert state.compile("第二个")["scenario"] == "raven-local-revision"
    state = session.Session(work_exists=True)
    state.compile("把那段删了")
    assert state.compile("随便")["ask"]["question"].endswith("你说的是哪一段？可以说“第几段”，或者给出时间点。")


@pytest.mark.parametrize(
    ("turns", "last"),
    [
        (["旁白降3dB，先给方案"], PLANNED),
        (["旁白降3dB，先给方案", "旁白再小一点"], PLANNED),  # the plan gets another value, nothing is done
        (["旁白降3dB，先给方案", "旁白再小一点", "可以"], {"narration": -8.0}),
        (["旁白降3dB，先给方案", "再小声一点", "可以"], {"narration": -8.0}),
        (["旁白降3dB，先给方案", "不对，降5dB", "可以"], {"narration": -7.0}),
        (["原声降3dB，旁白降6dB，先给方案", "可以"], dict.fromkeys("abc", -3.0) | {"narration": -8.0}),
        (["声音小一点，先给方案", "可以"], dict.fromkeys("abc", -3.0) | {"narration": -5.0}),
        (["旁白降3dB，不要渲染"], PLANNED),
        (["旁白降3dB", "原声也一样，先给方案"], PLANNED),
        (["旁白降3dB", "原声也一样，先给方案", "可以"], dict.fromkeys("abc", -3.0)),
        (["最后一段降3dB", "第二段和第三段也一样，先给方案", "可以"], {"b": -3.0}),  # the 3rd is the last
    ],
)
def test_a_plan_for_one_sound_is_a_plan_for_a_change_of_the_work(turns, last):
    out, state = talk(turns, NARRATED)
    assert out[-1] == last
    if last == PLANNED:
        assert state.turns[-1]["spec"]["scenario"] == session.LOCAL_REVISION


BEDS = {"bed": ("a", 0, 6), "low": ("a", 0, 6), "旁白": ("a", 0, 6)}


@pytest.mark.parametrize("track", ["bed", "旁白"])
@pytest.mark.parametrize("more", ["音轨 {} 再小声一点", "音轨 {} 再小一点", "把音轨 {} 再调低一点", "再小声一点"])
def test_a_plan_for_one_track_by_its_id_gets_the_new_value(track, more):
    out, _ = talk([f"音轨 {track} 降3dB，先给方案", more.format(track), "可以"], BEDS)
    assert out == [PLANNED, PLANNED, {track: -8.0}]
    assert talk([f"音轨 {track} 降3dB", more.format(track)], BEDS)[0] == [{track: -5.0}] * 2


def test_one_track_by_its_id_is_no_other():
    assert talk(["音轨 bed 降3dB", "音轨 low 再小声一点"], BEDS)[0][1] == {"low": -5.0}
    assert talk(["音轨 bed 降3dB", "再小声一点，音轨 low 降6dB"], BEDS)[0][1] == {"bed": -5.0, "low": -8.0}
    assert talk(["音轨 bed 降3dB", "再小声一点，音轨 bed 降5dB"], BEDS)[0][1] == {"bed": -7.0}


@pytest.mark.parametrize(("planned", "then"), [("背景音乐", "音轨 music"), ("音轨 music", "背景音乐")])
def test_a_plan_for_a_sound_that_may_be_the_track_named_is_not_carried_out(planned, then):
    out, state = talk([f"{planned}降3dB，先给方案", f"{then}再小声一点"], MUSIC_OVER_ALL)
    assert out == [PLANNED, "PLAN_BLOCKED_BY_QUESTION"] and "方案还没执行" in question(state)
    assert told(state, f"{then}降6dB", MUSIC_OVER_ALL) == (None, PLANNED)  # nothing is done before the yes
    assert told(state, "可以", MUSIC_OVER_ALL) == ({"music": -8.0}, None)
    out, _ = talk([f"{planned}降3dB，先给方案", f"{then}再小声一点", f"{then}降6dB，直接出片"], MUSIC_OVER_ALL)
    assert out[-1] == {"music": -8.0}
    assert talk([f"{planned}降3dB", f"{then}再小声一点"], MUSIC_OVER_ALL)[0] == [{"music": -5.0}] * 2


@pytest.mark.parametrize("words", ["第二段降3dB，直接出片", "第二段降3dB，导出", "第二段降3dB，然后导出"])
def test_words_for_the_delivery_ask_for_nothing_else(words):
    assert talk([words])[0] == [{"b": -3.0}]


NARRATIONS = {f"voice-{clip}": (clip, 0, 1) for clip in "abc"}
IN_B = {"voice-b": ("b", 0, 1)}


def test_the_clips_that_had_the_change_are_told_for_each_sound():
    turns = ["最后一段原声降3dB", "倒数第二段旁白降3dB", "第一段原声降3dB，第一段旁白降3dB", "第二段和第三段也一样"]
    assert talk(turns, NARRATIONS)[0][-1] == {"b": -3.0, "voice-c": -5.0}
    turns[1] = "倒数第三段旁白降3dB"
    turns[2] = "第二段原声降3dB，第二段旁白降3dB"
    turns[3] = "第一段和第三段也一样"
    assert talk(turns, NARRATIONS)[0][-1] == {"a": -3.0, "voice-c": -5.0}


def test_one_of_two_sounds_gets_the_change_once():
    first = "第一段原声降3dB，第一段旁白降3dB"
    assert talk([first, "第二段旁白也一样"], NARRATIONS)[0][-1] == {"voice-b": -5.0}
    assert talk([first, "第二段原声也一样"], NARRATIONS)[0][-1] == {"b": -3.0}
    first = "第一段原声降3dB，第一段旁白降6dB"
    assert talk([first, "第二段旁白也一样"], NARRATIONS)[0][-1] == {"voice-b": -8.0}
    assert talk([first, "第二段原声也一样"], NARRATIONS)[0][-1] == {"b": -3.0}
    assert talk(["第三段降3dB", first, "其他段旁白也一样"], NARRATIONS)[0][-1] == {"voice-b": -8.0, "voice-c": -8.0}


@pytest.mark.parametrize("between", [[], ["背景音乐降3dB"]])
@pytest.mark.parametrize(
    ("first", "words"),
    [
        ("第二段降3dB", "第二段旁白也一样"),
        ("第二段原声降3dB", "第二段旁白也一样"),
        ("第二段降3dB", "第二段配音也这样"),
        ("第二段降3dB", "旁白也一样"),
        ("每段降3dB", "第二段旁白也一样"),
        ("倒数第二段降3dB", "第二段旁白也一样"),
    ],
)
def test_a_narration_is_not_changed_with_the_sound_of_its_clip(first, words, between):
    turns = [first, *between, words]
    assert talk(turns, {**IN_B, **MUSIC_OVER_ALL})[0][-1] == {"voice-b": -5.0}
    if between and words == "旁白也一样":
        return  # then it is about all of it, see below
    out, state = talk([*turns, "可以"], MUSIC_OVER_ALL)  # without one, it is the sound that had the change
    assert out[-2:] == ["PLAN_ALREADY_CHANGED", "PLAN_BLOCKED_BY_QUESTION"]
    assert "没有单独的旁白" in state.turns[-2]["question"]["text"]


@pytest.mark.parametrize(
    ("turns", "asked_about", "last"),
    [
        (["第二段原声降3dB", "第二段和第三段旁白也一样"], "第 3 段没有单独的旁白", {"c": -3.0}),
        (["最后一段降3dB", "第一段和第三段旁白也一样"], "第 1 段没有单独的旁白", {"a": -3.0}),
        (["第二段降3dB", "背景音乐降3dB", "旁白也一样"], "作品里没有单独的旁白", {"a": -3.0, "c": -3.0}),
    ],
)
def test_only_the_clips_that_did_not_have_it_yet_are_asked_about(turns, asked_about, last):
    out, state = talk([*turns, "可以"], MUSIC_OVER_ALL)
    assert out[-2:] == ["PLAN_VOICE_AMBIGUOUS", last]
    assert asked_about in state.turns[-2]["question"]["text"]


def test_what_one_sound_was_told_is_not_taken_on_for_the_next():
    turns = ["最后一段原声降3dB", "第二段和第三段原声也一样", "旁白也一样"]
    assert talk(turns, NARRATIONS)[0][-1] == {"voice-b": -5.0, "voice-c": -5.0}


def test_the_others_are_those_that_were_not_just_changed():
    music = {f"music-{clip}": (clip, 0, 1) for clip in "abc"}
    others = {"voice-a": -5.0, "voice-c": -5.0}
    assert talk(["第二段降3dB", "其他段旁白也一样"], NARRATIONS)[0][-1] == others
    assert talk(["第二段原声降3dB", "其他段旁白也一样"], NARRATIONS)[0][-1] == others
    assert talk(["第二段旁白降3dB", "其他段原声也一样"], NARRATIONS)[0][-1] == {"a": -3.0, "c": -3.0}
    assert talk(["第二段降3dB", "其他段音乐也一样"], music)[0][-1] == {"music-a": -5.0, "music-c": -5.0}
    assert talk(["倒数第二段降3dB", "其他段旁白也一样"], NARRATIONS)[0][-1] == others
    assert talk(["第一段降3dB", "第二段降3dB", "其他段旁白也一样"], NARRATIONS)[0][-1] == {"voice-c": -5.0}
    every = dict.fromkeys(NARRATIONS, -5.0)
    assert talk(["第二段降3dB", "每段旁白也一样"], NARRATIONS)[0][-1] == every


BOTH_WAYS = "第一段改成1.5倍速，第二段也加速，第三段降3dB"


@pytest.mark.parametrize("answer", ["第三段降6dB", "不对，第三段降6dB", "第三段再小声一点"])
def test_the_question_about_one_clip_stays_when_the_answer_is_about_another(answer):
    out, state = talk([BOTH_WAYS, answer, "可以"], b={"speed": "2"})
    assert out == ["PLAN_OTHER_WAY", "PLAN_OTHER_WAY", {"a": "3/2", "b": "3/2", "c": -6.0}]
    assert "第2段现在是 2 倍速" in state.turns[1]["question"]["text"]


@pytest.mark.parametrize(
    ("answer", "speed"),
    [
        *dict.fromkeys(["可以", "仍然要", "还是要改", "第二段改成1.5倍速", "不对，第二段改成1.5倍速"], "3/2").items(),
        ("改成1.8倍速", "9/5"),
    ],
)
def test_the_clip_that_was_asked_about_is_settled_by_its_answer(answer, speed):
    out, _ = talk([BOTH_WAYS, answer], b={"speed": "2"})
    assert out == ["PLAN_OTHER_WAY", {"a": "3/2", "b": speed, "c": -3.0}]


def test_a_yes_about_one_clip_is_none_about_the_next():
    fast = {"b": {"speed": "2"}, "c": {"speed": "2"}}
    turns = ["第一段改成1.5倍速，第二段也加速，第三段也加速", "可以", "第一段改成1.2倍速", "可以"]
    out, state = talk(turns, **fast)
    assert out == [*["PLAN_OTHER_WAY"] * 3, {"a": "6/5", "b": "3/2", "c": "3/2"}]
    assert ["第2段" in t["question"]["text"] for t in state.turns[:3]] == [True, False, False]
    assert talk([turns[0], "第三段改成2倍速", "可以"], **fast)[0][-1] == {"a": "3/2", "b": "3/2", "c": "2"}


@pytest.mark.parametrize("answer", ["可以，第三段降6dB", "第三段降6dB，可以", "ok, 第三段降6dB", "仍然要，第三段降6dB"])
def test_a_yes_beside_another_change_answers_the_question(answer):
    out, _ = talk([BOTH_WAYS, answer], b={"speed": "2"})
    assert out == ["PLAN_OTHER_WAY", {"a": "3/2", "b": "3/2", "c": -6.0}]


def test_an_answer_that_wants_a_plan_keeps_the_other_changes():
    turns = [BOTH_WAYS.replace("也加速", "降1dB"), "第三段降6dB，先给方案", "可以"]
    assert talk([turns[0] + "，先给方案", *turns[1:]])[0][-1] == {"a": "3/2", "b": -1.0, "c": -6.0}
    assert talk([BOTH_WAYS, *turns[1:], "可以"], b={"speed": "2"})[0][1:] == [
        "PLAN_NOTHING_TO_RENDER",
        "PLAN_OTHER_WAY",
        {"a": "3/2", "b": "3/2", "c": -6.0},
    ]


@pytest.mark.parametrize("first", ["第二段声音不变改成1.5倍速，先给方案", "第二段声音不变改成1.5倍速"])
def test_a_wish_left_undone_is_named_although_the_sound_that_stays_is_carried_on(first):
    out, state = talk([first, "第三段降1dB", *(["可以"] if "先给方案" in first else [])])
    assert out[-1] == "PLAN_CONTRADICTS_FREEZE"
    notes = [a for a in state.turns[1]["spec"]["assumptions"] if a["field"] == "earlier_request"]
    assert len(notes) == 1 and first in notes[0]["why"]


@pytest.mark.parametrize("polite", ["谢谢", "可以吗", "好不好", "行吗", "怎么样", "辛苦了", "你觉得怎么样", "拜托了"])
@pytest.mark.parametrize(
    "turns", [["第一段降1dB"], ["第一段降1dB", "第二段也一样"], ["第一段降1dB", "不对，降5dB"], ["第一段降1dB，导出"]]
)
def test_a_polite_clause_changes_nothing(turns, polite):
    said = talk(turns)[0][-1]
    assert isinstance(said, dict) and talk([*turns[:-1], f"{turns[-1]}，{polite}"])[0][-1] == said


def test_how_a_clip_is_remains_a_question():
    """ "第一段好不好" asks for a look at the clip; beside a change it is still not left out without a word."""
    assert talk(["第一段好不好"])[0] == [None]
    assert not isinstance(talk(["第二段降3dB，第一段好不好"])[0][-1], dict)
