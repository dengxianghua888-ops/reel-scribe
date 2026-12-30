"""One sound changed all through the piece: "背景音乐降3dB", "声音小一点", "除了音乐，其他声音降3dB"."""

import copy

import pytest

from harness.intent import normalize as nz
from harness.intent import rules, session
from harness.plan import compile as plan_compile
from test_places import changed
from test_vertical_slice import sounding, work

THROUGH = {"music": ("a", 0, 6), "voice": ("a", 0, 6)}


def at(gain_db, names):
    return {name: {"gain_db": gain_db} for name in names}


def muted(**tracks):
    held = copy.deepcopy(sounding(**tracks))
    for clip in held["state"]["document"]["plan"]["clips"]:
        clip["mute"] = True
    return held


@pytest.mark.parametrize(
    ("said", "clips", "tracks"),
    [
        ("背景音乐降3dB", "", ["music"]),
        ("把背景音乐的音量降低3dB", "", ["music"]),
        ("整首音乐降3dB", "", ["music"]),
        ("旁白降3dB", "", ["voice"]),
        ("配音小一点", "", ["voice"]),
        ("原声降3dB", "abc", []),
        ("整体降3dB", "abc", ["music", "voice"]),
        ("视频声音降低3dB", "abc", ["music", "voice"]),
        ("背景音乐小一点", "", ["music"]),
        ("把音乐关小一点", "", ["music"]),
        ("音乐太吵了，小一点", "", ["music"]),
        ("声音调低一点，降3dB", "abc", ["music", "voice"]),
        ("音乐太吵了，调低一点，降3dB", "", ["music"]),
        ("小声一点", "abc", ["music", "voice"]),
        ("音乐别动，整体降3dB", "abc", ["voice"]),
        ("旁白别动，整体降3dB", "abc", ["music"]),
        ("原声别动，整体降3dB", "", ["music", "voice"]),
        ("旁白和音乐别动，原声降3dB", "abc", []),
        ("原声别动，旁白降3dB", "", ["voice"]),
        ("除了音乐，其他声音降3dB", "abc", ["voice"]),
        ("除了音乐都降3dB", "abc", ["voice"]),
        ("除了旁白以外的声音都降3dB", "abc", ["music"]),
        ("除了原声，其他声音小一点", "", ["music", "voice"]),
        ("除了人声，其他都降3dB", "", ["music"]),
        ("音乐别动，其他声音降3dB", "abc", ["voice"]),
        ("其他声音降3dB，音乐别动", "abc", ["voice"]),
        # what one part is like says why, not where
        ("整体降3dB，第三段太吵了", "abc", ["music", "voice"]),
        ("第三段太吵了，整体降3dB", "abc", ["music", "voice"]),
        ("整体降3dB，音乐太吵了", "abc", ["music", "voice"]),
        ("第三段音乐太吵了，全部降3dB", "abc", ["music", "voice"]),
        ("第三段太吵了，然后整体声音再小一点", "abc", ["music", "voice"]),
        ("第三段太吵了，每段都降3dB", "abc", []),
        ("每段小一点，第三段太吵了", "abc", []),
        ("整体降大概3dB", "abc", ["music", "voice"]),
        ("背景音乐降低大约3dB", "", ["music"]),
    ],
)
def test_one_sound_is_changed_all_through_the_piece(said, clips, tracks):
    assert changed(said, sounding(**THROUGH)) == at(-3.0, clips) | at(-5.0, tracks)  # the tracks start at -2 dB


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("背景音乐大声一点", at(1.0, ["music"])),
        ("音乐小一点，设为-20dB", at(-20.0, ["music"])),
        ("背景音乐降3dB，旁白升3dB", at(-5.0, ["music"]) | at(1.0, ["voice"])),
        ("除了音乐，其他声音降3dB，音乐升2dB", at(-3.0, "abc") | at(-5.0, ["voice"]) | at(0.0, ["music"])),
        ("第一段降3dB，整条音乐设为-20dB", at(-3.0, "a") | at(-20.0, ["music"])),
        ("第 2 段声音小一点", at(-3.0, "b")),
        ("前两段声音小一点", at(-3.0, "ab")),
        ("原声降3dB，旁白降6dB", at(-3.0, "abc") | at(-8.0, ["voice"])),
        ("旁白大一点，原声小一点", at(-3.0, "abc") | at(1.0, ["voice"])),
        ("原声小一点，旁白降6dB", at(-3.0, "abc") | at(-8.0, ["voice"])),  # the first is no lead-in to the second
        ("人声小一点，原声降6dB", at(-6.0, "abc")),
        ("音轨 music 小一点，音轨 voice 降6dB", at(-5.0, ["music"]) | at(-8.0, ["voice"])),
        ("音轨 voice 降6dB，音轨 music 小一点", at(-5.0, ["music"]) | at(-8.0, ["voice"])),
    ],
)
def test_several_sounds_and_places_in_one_request(said, expected):
    assert changed(said, sounding(**THROUGH)) == expected


@pytest.mark.parametrize(
    ("said", "tracks", "code", "told"),
    [
        ("人声降3dB", THROUGH, "PLAN_VOICE_AMBIGUOUS", "原声还是音轨"),
        ("旁白降3dB", {"rain": ("a", 0, 1)}, "PLAN_VOICE_AMBIGUOUS", "rain"),
        (
            "旁白降3dB",
            {"music": ("a", 0, 6)},
            "PLAN_VOICE_AMBIGUOUS",
            "没有单独的旁白",
        ),  # the clips' own is another sound
        ("旁白降3dB", {}, "PLAN_VOICE_AMBIGUOUS", "要改原声吗"),
        ("第二段旁白降3dB", {"music": ("a", 0, 6)}, "PLAN_VOICE_AMBIGUOUS", "没有单独的旁白"),
        ("旁白降3dB，原声别动", {}, "PLAN_CONTRADICTS_FREEZE", "哪一条声音"),
        ("背景音乐降3dB", {"rain": ("a", 0, 1)}, "PLAN_MUSIC_NOT_SEPARATE", "没有单独的音乐轨"),
        ("前两段旁白降3dB", THROUGH, "PLAN_VOICE_REACHES_FURTHER", "要整条旁白一起改吗"),
        ("第一段旁白降3dB", {"voice": ("c", 0, 1)}, "PLAN_VOICE_AMBIGUOUS", "没有单独的旁白"),
        ("音乐别动，背景音乐降3dB", THROUGH, "PLAN_CONTRADICTS_FREEZE", "哪一条声音"),
        ("旁白别动，旁白降3dB", THROUGH, "PLAN_CONTRADICTS_FREEZE", "要改哪里"),
        ("除了原声以外都别动，旁白降3dB", THROUGH, "PLAN_CONTRADICTS_FREEZE", "要改哪里"),
        ("除了旁白以外都别动，原声降3dB", THROUGH, "PLAN_CONTRADICTS_FREEZE", "哪一条声音"),
        ("旁白别动，原声降3dB", {}, "PLAN_CONTRADICTS_FREEZE", "哪一条声音"),  # it can only be heard in the clips
        ("整体降3dB，音乐降6dB", THROUGH, "PLAN_TWO_VALUES", "说了两次"),
        ("第一段降3dB，音乐设为-20dB", THROUGH, "PLAN_MUSIC_REACHES_FURTHER", "第 1 段"),
        ("声音设为-6dB", THROUGH, "PLAN_LEVELS_DIFFER", "整体降3dB"),
        ("除了音乐，其他声音设为-6dB", THROUGH, "PLAN_LEVELS_DIFFER", "整体降3dB"),  # the narration is at -2 dB
        ("声音小一点，音轨 music 降6dB", THROUGH, "PLAN_TWO_VALUES", "说了两次"),
        ("其他声音降3dB", THROUGH, "PLAN_SEGMENT_UNCLEAR", "其他声音"),
        ("除了音乐的副歌，其他声音降3dB", THROUGH, "PLAN_SEGMENT_UNCLEAR", "副歌"),
    ],
)
def test_what_cannot_be_told_is_asked(said, tracks, code, told):
    found, question = changed(said, sounding(**tracks))
    assert found == code and told in question


@pytest.mark.parametrize("said", ["除了音乐，其他声音设为-6dB", "音乐别动，声音设为-6dB"])
def test_the_level_of_a_sound_that_stays_is_no_reason_to_ask(said):
    assert changed(said, sounding(music=("a", 0, 6))) == at(-6.0, "abc")  # the music is at -2 dB, the clips at 0


def test_a_piece_without_the_sound_says_what_there_is():
    code, question = changed("原声降3dB", muted(music=("a", 0, 6)))
    assert code == "PLAN_NOTHING_TO_HEAR" and "音乐 music" in question
    assert changed("人声降3dB", muted(voice=("a", 0, 6))) == at(-5.0, ["voice"])
    assert changed("整体降3dB", muted(music=("a", 0, 6))) == at(-5.0, ["music"])


@pytest.mark.parametrize(
    "said",
    [
        "第二段放大一点",
        "字幕小一点",
        "字幕声音都小一点",
        "音乐比人声小一点",
        "声音有点小",
        "音乐小了一点",
        "画面亮一点",
    ],
)
def test_words_that_are_no_change_of_level(said):
    found = rules.explicit_ops(rules.default_rules(), nz.analyze(said), materials=0, work_exists=True)
    assert not [op for op in found if op["rule"] == "op.level"]


def test_a_step_without_a_work_is_no_change_of_one():
    assert not rules.apply("背景音乐小一点")["explicit_ops"]


def notes(said, held):
    spec = session.Session(work_exists=True).compile(said)
    return [row["why"] for row in plan_compile.compile_plan(spec, trace_id="t", work=held)["assumptions"]]


def test_the_plan_tells_the_step_it_took_and_what_it_left_alone():
    assert any("先按 3 dB 算" in why for why in notes("背景音乐小一点", sounding(**THROUGH)))
    assert not any("先按 3 dB 算" in why for why in notes("背景音乐降3dB", sounding(**THROUGH)))
    told = notes("原声别动，整体降3dB", sounding(**THROUGH))
    assert "按原话没有动：画面自带的原声" in told
    assert not any("没有一起改" in why for why in told)


@pytest.mark.parametrize(
    ("turns", "expected"),
    [
        (["背景音乐小一点", "音乐再小一点"], at(-8.0, ["music"])),  # nothing written yet: both steps
        (["背景音乐降3dB✓", "原声再小一点"], at(-3.0, "abc")),
        (["除了音乐，其他声音降3dB✓", "音乐也小一点"], at(-5.0, ["music"])),
        (["音乐别动✓", "整体降3dB"], at(-3.0, "abc") | at(-5.0, ["voice"])),
        (["整体降3dB", "不对，是第二段"], at(-3.0, "b")),
    ],
)
def test_a_conversation_goes_on_from_a_whole_sound(turns, expected):
    stack = session.Session(work_exists=True)
    for said in turns[:-1]:
        stack.compile(said.rstrip("✓"))
        if said.endswith("✓"):
            stack.delivered()
    assert changed(turns[-1], sounding(**THROUGH), stack=stack) == expected


@pytest.mark.parametrize(
    ("said", "same"),
    [
        ("第 3 段别动", "第3段别动"),
        ("前 2 段别动", "前2段别动"),
        ("第 二 段降 3 dB", "第2段降3dB"),
        ("截 0:10、0:30 三张图", "截0:10、0:30 3张图"),  # the space keeps two numbers apart
        ("my film 2.mp4 截图", "my film 2.mp4截图"),
    ],
)
def test_a_space_around_a_number_changes_nothing(said, same):
    assert nz.normalize(said).replace("第二 段", "第2段") == same


def test_a_limit_typed_with_spaces_holds():
    for said, places in (("第 3 段别动", "c"), ("最后 2 段别动", "bc"), ("第 1、2 段别动", "ab")):
        for clip, name in zip("abc", ("第一段", "第二段", "第三段"), strict=True):
            stack = session.Session(work_exists=True)
            stack.compile(said)
            stack.delivered()
            result = changed(f"{name}降3dB", work(), stack=stack)
            assert (result[0] if isinstance(result, tuple) else None) == (
                "PLAN_CONTRADICTS_FREEZE" if clip in places else None
            )


@pytest.mark.parametrize("said", ["第三段降3dB，整体1.2倍速", "第三段太慢了，整体1.2倍速", "第三段降3dB，全部1.2倍速"])
def test_a_speed_for_all_of_it_is_no_speed_of_the_clip_named_before(said):
    ops = rules.apply(said, work_exists=True)["explicit_ops"]
    (segment,) = [op["params"]["segment"] for op in ops if "speed" in op["params"]]
    assert (segment["places"], segment["but"]) == ([[1, -1]], False)


@pytest.mark.parametrize("said", ["降大约3dB", "降低大概3dB", "降个3dB", "降差不多三个分贝", "降约3dB"])
def test_a_rough_level_is_the_level(said):
    assert nz.parse_gain_db(nz.normalize("第二段" + said))[0][0] == -3.0


@pytest.mark.parametrize(
    ("said", "music"),
    [
        ("整体降3dB，音乐再降3dB", -8.0),
        ("整体降3dB，音乐改成降6dB", -8.0),
        ("除了音乐整体降3dB，除了原声整体再降1dB", -3.0),
    ],
)
def test_one_sound_goes_further_than_the_rest_in_one_sentence(said, music):
    voice = -6.0 if "除了" in said else -5.0  # the music and the narration are at -2 dB
    assert changed(said, sounding(**THROUGH)) == at(-3.0, "abc") | at(voice, ["voice"]) | at(music, ["music"])


@pytest.mark.parametrize("how", ["", "，直接改", "，马上改", "，直接改，马上改"])
def test_each_step_counts_however_it_is_told_to_go(how):
    from test_going_on import talk

    assert talk([f"第二段降3dB，第二段再降1dB，第二段再降1dB{how}"])[0] == [{"b": -5.0}]


@pytest.mark.parametrize(
    "words", ["整个视频调整倍速", "整个视频变速", "整体降3dB，整个视频调整倍速", "整体变速，第二段降3dB"]
)
def test_a_speed_for_all_of_it_without_a_number_is_asked_about(words):
    spec = session.Session(work_exists=True).compile(words)
    assert not any("speed" in row["params"] for row in spec["intents"])
