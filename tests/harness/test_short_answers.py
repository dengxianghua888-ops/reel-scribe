"""Short answers to what the compiler asked about a change of sound or speed: "原声", "第三段", "6dB", "可以"."""

import pytest

from harness.intent import answers, rules, session
from harness.plan import compile as plan_compile
from test_vertical_slice import bridge, sounding

VOICE_IN_C = {"voice": ("c", 0, 1)}
MUSIC_OVER_ALL = {"music": ("a", 0, 6)}
TWO_SONGS = {"music_a": ("a", 0, 1.5), "music_b": ("a", 0, 1)}


def with_clips(work, **clips):
    """The Work where some clips are set otherwise: ``{clip id: {"speed": "2"}}``."""
    document = work["state"]["document"]
    for clip in document["plan"]["clips"]:
        clip.update(clips.get(clip["id"], {}))
    work["state"]["document_sha256"] = bridge.rt.fingerprint(document)
    return work


def told(state, words, tracks, *, listens=True, clips=None):
    """One turn: ``({clip or track: value}, None)`` for a plan, or ``(None, code of the question)``."""
    spec = state.compile(words)
    try:
        plan = plan_compile.compile_plan(spec, trace_id="t", work=with_clips(sounding(**tracks), **(clips or {})))
    except plan_compile.CompileError as exc:
        if listens:
            state.asked(exc)
        return None, exc.code
    nodes = {n["id"]: n["params"] for n in plan["nodes"]}
    rows = [(r["clip_id"], r["set"]) for r in nodes.get("patch", {}).get("changes", [])]
    rows += [(r["audio_id"], r["set"]) for r in nodes.get("propose", {}).get("edits", [])]
    return {name: next(iter(new.values())) for name, new in rows}, None


def talk(turns, tracks, **kw):
    state = session.Session(work_exists=True)
    return [told(state, words, tracks, **kw) for words in turns], state


@pytest.mark.parametrize(
    ("first", "tracks", "code", "replies"),
    [
        (
            "第三段人声降3dB",
            VOICE_IN_C,
            "PLAN_VOICE_AMBIGUOUS",
            {
                **dict.fromkeys(["原声", "改原声", "是原声吧", "原声降3dB"], {"c": -3.0}),
                **dict.fromkeys(["音轨", "旁白", "旁白那条", "改音轨", "voice", "原声不动，改音轨"], {"voice": -5.0}),
                **dict.fromkeys(["两个都改", "都要"], {"c": -3.0, "voice": -5.0}),
            },
        ),
        (
            "第一段音乐降3dB",
            MUSIC_OVER_ALL,
            "PLAN_MUSIC_REACHES_FURTHER",
            {
                **dict.fromkeys(["要", "是的", "可以", "好的，整条一起改", "整条音乐都改", "OK"], {"music": -5.0}),
                **dict.fromkeys(["行吧，就这样", "不过可以"], {"music": -5.0}),
                **dict.fromkeys(["可以，降2dB", "可以，不过只降2dB"], {"music": -4.0}),
                **dict.fromkeys(["整段声音一起改", "改原声吧", "那就整段的声音"], {"a": -3.0}),
                **dict.fromkeys(["不，只改原声", "不要音乐，改原声", "音乐不动，改原声"], {"a": -3.0}),
            },
        ),
        ("旁白降3dB", {}, "PLAN_VOICE_AMBIGUOUS", dict.fromkeys(["可以", "改原声"], dict.fromkeys("abc", -3.0))),
        ("第二段旁白降3dB", {}, "PLAN_VOICE_AMBIGUOUS", dict.fromkeys(["可以", "改原声"], {"b": -3.0})),
        (
            "第一段音乐降3dB",
            {},
            "PLAN_MUSIC_NOT_SEPARATE",
            dict.fromkeys(["整段声音一起改", "那就整段一起改", "原声", "好，声音也行"], {"a": -3.0}),
        ),
        (
            "第一段音乐降3dB",
            TWO_SONGS,
            "PLAN_MUSIC_AMBIGUOUS",
            {
                "music-a": {"music-a": -5.0},
                "第一条": {"music-a": -5.0},
                "第二条": {"music-b": -5.0},
                "两条都改": {"music-a": -5.0, "music-b": -5.0},
            },
        ),
        (
            "第一段声音加速到1.5倍",
            {},
            "PLAN_SOUND_SPEED_NOT_SEPARATE",
            dict.fromkeys(["整段一起变速", "可以", "那就一起变"], {"a": "3/2"}),
        ),
        (
            "第一段只把画面改成1.5倍速",
            {},
            "PLAN_PICTURE_SPEED_NOT_SEPARATE",
            dict.fromkeys(["可以", "声音一起变也行", "那声音也一起变吧"], {"a": "3/2"}),
        ),
        (
            "第二段最后1秒降3dB",
            {},
            "PLAN_SEGMENT_UNCLEAR",
            {
                **dict.fromkeys(["整段降吧", "可以", "整个第二段"], {"b": -3.0}),
                "第二段和第三段": {"b": -3.0, "c": -3.0},
            },
        ),
        ("第三段的字幕降3dB", {}, "PLAN_TARGET_NOT_A_CLIP", dict.fromkeys(["声音", "是声音", "对"], {"c": -3.0})),
        (
            "选中的片段别动，第三段降3dB",
            {},
            "PLAN_FIXED_PLACE_UNCLEAR",
            dict.fromkeys(["第二段", "第二段别动", "是第一段和第二段"], {"c": -3.0}),
        ),
    ],
)
def test_what_an_answer_means_comes_with_the_question(first, tracks, code, replies):
    for reply, expected in replies.items():
        (asked, done), _ = talk([first, reply], tracks)
        assert asked == (None, code)
        assert done == (expected, None), reply


@pytest.mark.parametrize(
    ("first", "reply", "expected"),
    [
        ("选中的片段降3dB", "第二段和第三段", {"b": -3.0, "c": -3.0}),
        ("选中的片段降3dB", "前两段", {"a": -3.0, "b": -3.0}),
        ("选中的片段降3dB", "除了第二段", {"a": -3.0, "c": -3.0}),
        ("选中的片段降3dB", "全部", {"a": -3.0, "b": -3.0, "c": -3.0}),
        ("降3dB吧", "第二段", {"b": -3.0}),
        ("第五段降3dB", "最后一段", {"c": -3.0}),
        ("第二段降3dB，第二段降6dB", "6dB", {"b": -6.0}),
        ("第二段降3dB还是6dB", "按6dB", {"b": -6.0}),
        ("第二段升3dB还是6dB", "6dB", {"b": 6.0}),
        ("第二段改成4倍速", "那就2倍", {"b": "2"}),
        ("第二段降3dB", "第三段也降", {"b": -3.0, "c": -3.0}),
        ("第二段降3dB", "还有第三段", {"b": -3.0, "c": -3.0}),
        ("第二段声音小一点", "第三段", {"c": -3.0}),
    ],
)
def test_a_place_or_a_value_completes_the_request_without_the_question(first, reply, expected):
    (_, done), state = talk([first, reply], {}, listens=False)
    assert done == (expected, None)
    assert state.turns[0]["rejected"], "the request before was never done, so nothing goes on from it"


def test_yes_means_nothing_when_the_question_was_not_passed_on():
    (_, done), _ = talk(["第一段音乐降3dB", "可以"], MUSIC_OVER_ALL, listens=False)
    assert done[0] is None


def test_yes_to_what_was_fixed_earlier_frees_it():
    turns, _ = talk(["第三段别动", "每段降3dB", "可以", "第三段升3dB"], {})
    assert turns[1] == (None, "PLAN_CONTRADICTS_FREEZE")
    assert turns[2] == ({"a": -3.0, "b": -3.0, "c": -3.0}, None)


@pytest.mark.parametrize(
    ("first", "tracks", "mumbled", "then", "expected"),
    [
        (["第一段音乐降3dB"], MUSIC_OVER_ALL, "后一个", "可以", {"music": -5.0}),
        (["第三段人声降3dB"], VOICE_IN_C, "随便", "原声", {"c": -3.0}),
        (["第三段人声降3dB"], VOICE_IN_C, "不是原声", "音轨", {"voice": -5.0}),
        (["第一段音乐降3dB"], MUSIC_OVER_ALL, "可以？", "可以", {"music": -5.0}),
        (["第三段别动", "每段降3dB"], {}, "嗯哼", "可以", {"a": -3.0, "b": -3.0, "c": -3.0}),
        (["第二段改成4倍速"], {}, "最多多少就多少", "那就2倍", {"b": "2"}),
    ],
)
def test_words_that_are_no_answer_get_the_same_question_again(first, tracks, mumbled, then, expected):
    turns, state = talk([*first, mumbled], tracks)
    again = state.turns[-1]["spec"]["ask"]["question"]
    assert turns[-1] == (None, "PLAN_BLOCKED_BY_QUESTION")
    assert again == f"“{mumbled}”我没听明白。{state.turns[-2]['question']['text']}"
    assert told(state, then, tracks) == (expected, None)


def test_something_fixed_while_a_question_is_open_is_noted_and_the_question_stays():
    turns, state = talk(["选中的片段降3dB", "第二段别动", "全部"], {})
    assert state.turns[1]["spec"]["ask"]["question"].startswith("好，记下了。“选中的片段降3dB”")
    assert turns[2] == (None, "PLAN_CONTRADICTS_FREEZE")
    assert told(state, "第一段和第三段降3dB", {}) == ({"a": -3.0, "c": -3.0}, None)


def test_several_changes_are_all_kept_when_the_question_is_about_one():
    assert talk(["第一段音乐降3dB，第二段降6dB", "要"], MUSIC_OVER_ALL)[0][1] == ({"b": -6.0, "music": -5.0}, None)
    assert talk(["第三段人声降3dB，第一段人声降6dB", "原声"], VOICE_IN_C)[0][1] == ({"a": -6.0, "c": -3.0}, None)


def test_a_new_wish_is_no_answer_to_repeat_the_question_for():
    _, state = talk(["第三段人声降3dB", "帮我做个视频"], VOICE_IN_C)
    assert "没听明白" not in state.turns[-1]["spec"]["ask"]["question"]


@pytest.mark.parametrize("reply", ["不用了", "算了", "不要"])
def test_no_changes_nothing(reply):
    (_, done), _ = talk(["第一段音乐降3dB", reply], MUSIC_OVER_ALL)
    assert done[0] is None


@pytest.mark.parametrize(
    ("first", "reply"),
    [
        ("第三段人声降3dB，再加上字幕", "原声"),
        ("第二段降3dB，截个图", "第三段"),
        ("帮我剪成口播，第二段降3dB", "第三段"),
    ],
)
def test_a_request_with_other_jobs_is_not_said_again_without_them(first, reply):
    assert answers.completed(first, reply) is None


@pytest.mark.parametrize(
    "reply", ["第一段音乐降5dB", "音乐降5dB", "把第三段换成 b.mp4", "第三段加个字幕", "再小声一点", "为什么"]
)
def test_a_request_of_its_own_is_no_answer(reply):
    assert answers.completed("第二段降3dB", reply) is None


def test_what_was_fixed_before_stays_fixed():
    (_, done), state = talk(["第三段人声降3dB，字幕别动", "原声"], VOICE_IN_C)
    assert done == ({"c": -3.0}, None)
    assert "captions" in state.turns[-1]["spec"]["frozen"]
    (_, done), _ = talk(["第二段降3dB，第一段别动", "第一段"], {})
    assert done == (None, "PLAN_CONTRADICTS_FREEZE")


@pytest.mark.parametrize(
    ("first", "reply", "expected"),
    [
        ("第二段降3dB", "不对，降5dB", {"b": -5.0}),
        ("第二段降3dB", "不对，是6dB", {"b": -6.0}),
        ("第二段降3dB", "不对，是升3dB", {"b": 3.0}),
        ("背景音乐降3dB", "不对，降5dB", {"music": -7.0}),
        ("背景音乐降3dB", "不对，是原声", {"a": -3.0, "b": -3.0, "c": -3.0}),
        ("除了音乐，其他声音降3dB", "不对，降5dB", {"a": -5.0, "b": -5.0, "c": -5.0}),
        ("整体降3dB", "不对，是第二段", {"b": -3.0}),
    ],
)
def test_a_corrected_value_or_sound_keeps_the_rest(first, reply, expected):
    (_, done), state = talk([first, reply], MUSIC_OVER_ALL)
    assert done == (expected, None)
    assert state.turns[-1]["spec"]["session"]["correction"]["kind"] in ("value", "segment")


def test_a_corrected_value_after_delivery_takes_off_what_the_work_has():
    state = session.Session(work_exists=True)
    told(state, "第二段降3dB", {})
    state.delivered()
    # the Work of the test never changes: -5 dB in all is 2 dB less than the 3 dB written before
    assert told(state, "不对，降5dB", {}) == ({"b": -2.0}, None)


def test_a_track_is_changed_by_its_id():
    assert talk(["音轨 music 降3dB"], MUSIC_OVER_ALL)[0] == [({"music": -5.0}, None)]
    assert talk(["第三段音轨 voice 降3dB"], VOICE_IN_C)[0] == [({"voice": -5.0}, None)]
    turns, _ = talk(["第一段音轨 music 降3dB", "要"], MUSIC_OVER_ALL)
    assert turns == [(None, "PLAN_TRACK_REACHES_FURTHER"), ({"music": -5.0}, None)]
    assert talk(["音轨 drums 降3dB"], MUSIC_OVER_ALL)[0] == [(None, "PLAN_TRACK_NOT_FOUND")]


TWO_VOICES = {"旁白": ("a", 0, 6), "voice": ("a", 0, 6)}


@pytest.mark.parametrize(
    ("first", "answer", "done"),
    [
        *[("人声降3dB", said, {"旁白": -5.0}) for said in ("第一条", "旁白", "旁白那条", "音轨 旁白")],
        ("人声降3dB", "第二条", {"voice": -5.0}),
        ("人声降3dB", "两条都改", {"旁白": -5.0, "voice": -5.0}),  # not the clips' own sound as well
        ("人声降3dB", "都要", {"旁白": -5.0, "voice": -5.0, "a": -3.0, "b": -3.0, "c": -3.0}),
        ("人声小一点", "第一条", {"旁白": -5.0}),
        ("音轨 旁白 降3dB", None, {"旁白": -5.0}),
        ("音轨“旁白”小一点", None, {"旁白": -5.0}),
        ("旁白降3dB", None, {"旁白": -5.0, "voice": -5.0}),
    ],
)
def test_one_track_called_like_a_kind_of_sound_is_that_track(first, answer, done):
    rows, _ = talk([first, *([answer] if answer else [])], TWO_VOICES)
    assert rows[-1] == (done, None)


WORDS_FOR_ANSWERS = ["both", "yes", "together", "of", "places", "tracks", "anyway", "原声", "都改", "可以", "第2条"]


@pytest.mark.parametrize("name", WORDS_FOR_ANSWERS)
def test_a_track_called_like_an_answer_is_told_from_it(name):
    """An id may be any word: "both" was the track and the clip's own sound, and every "places" was left alone."""
    named = {name: ("c", 0, 1)} | VOICE_IN_C
    for said in (f"音轨 {name}", "第一条", "第1条", f"音轨 {name} 那条", f"音轨“{name}”"):
        assert talk(["第三段人声降3dB", said], named)[0][-1] == ({name: -5.0}, None), said
    assert talk(["第三段人声降3dB", "voice"], named)[0][-1] == ({"voice": -5.0}, None)
    assert talk(["第三段人声降3dB", "两条都改"], named)[0][-1] == ({name: -5.0, "voice": -5.0}, None)


@pytest.mark.parametrize(
    ("name", "answer"), [("both", "both"), ("both", "Both"), ("原声", "原声"), ("原声", "改原声"), ("第2条", "第2条")]
)
def test_an_answer_that_may_be_a_track_or_something_else_is_asked_about_again(name, answer):
    rows, state = talk(["第三段人声降3dB", answer, f"音轨 {name}"], {name: ("c", 0, 1)} | VOICE_IN_C)
    assert [code for _, code in rows] == ["PLAN_VOICE_AMBIGUOUS", "PLAN_BLOCKED_BY_QUESTION", None]
    assert "我没听明白" in state.turns[1]["spec"]["ask"]["question"]
    assert rows[-1][0] == {name: -5.0}


def test_an_answer_that_means_one_thing_is_that_whatever_the_track_is_called():
    for said, done in {"both": {"c": -3.0, "voice": -5.0}, "both of them": {"c": -3.0, "voice": -5.0}}.items():
        assert talk(["第三段人声降3dB", said], VOICE_IN_C)[0][-1] == (done, None)
    # a yes is no answer to "要改原声还是音轨？", so it can only be the track
    assert talk(["第三段人声降3dB", "ok"], {"ok": ("c", 0, 1)} | VOICE_IN_C)[0][-1] == ({"ok": -5.0}, None)


def test_a_number_of_a_track_that_is_not_there_is_no_clip():
    rows, state = talk(["第三段人声降3dB", "第2条", "第一条"], VOICE_IN_C)
    assert [code for _, code in rows] == ["PLAN_VOICE_AMBIGUOUS", "PLAN_BLOCKED_BY_QUESTION", None]
    assert "要改原声还是音轨？" in state.turns[1]["spec"]["ask"]["question"]
    assert rows[-1][0] == {"voice": -5.0}  # the only one there is


VOICE_AND_MUSIC = VOICE_IN_C | {"music": ("c", 0, 1)}


@pytest.mark.parametrize(
    ("first", "answer", "tracks", "done"),
    [
        ("第三段人声降3dB", "音乐", VOICE_AND_MUSIC, {"music": -5.0}),
        ("第三段人声降3dB", "旁白", VOICE_AND_MUSIC, {"voice": -5.0}),
        ("第三段人声降3dB", "音轨", VOICE_AND_MUSIC, {"voice": -5.0}),
        ("人声降3dB", "音乐", VOICE_AND_MUSIC, {"music": -5.0}),
        ("第三段音乐降3dB", "音轨", VOICE_IN_C, {"voice": -5.0}),
        ("第三段音乐降3dB", "音乐", VOICE_IN_C, "PLAN_MUSIC_NOT_SEPARATE"),  # the voice is not the music
        ("音轨 nope 降3dB", "旁白", MUSIC_OVER_ALL, "PLAN_VOICE_AMBIGUOUS"),
        ("第三段人声降3dB", "旁白", {"bed": ("c", 0, 1)}, {"bed": -5.0}),  # its name does not tell, nothing else is
        ("第三段音乐降3dB", "音乐", {"bed": ("c", 0, 1)}, {"bed": -5.0}),
    ],
)
def test_the_one_track_offered_is_called_by_the_sound_it_is(first, answer, tracks, done):
    state = session.Session(work_exists=True)
    assert told(state, first, tracks)[0] is None
    assert told(state, answer, tracks) == ((done, None) if isinstance(done, dict) else (None, done))


@pytest.mark.parametrize(
    ("words", "done"),
    [
        ("第二段音轨原声降3dB", {"b": -3.0}),
        ("音轨旁白降3dB", {"voice": -5.0}),
        ("第二段降3dB，音轨 旁白别动", {"b": -3.0}),
        ("整体降3dB，音轨旁白别动", {"a": -3.0, "b": -3.0, "c": -3.0, "music": -5.0}),
    ],
)
def test_a_kind_of_sound_after_the_word_for_a_track_is_that_kind_in_a_work_without_such_an_id(words, done):
    assert told(session.Session(work_exists=True), words, NARRATION_AND_MUSIC) == (done, None)


NARRATION_AND_MUSIC = {"voice": ("a", 0, 6), **MUSIC_OVER_ALL}
ODD_IDS = (
    "旁白-第二段",
    "背景音乐",
    "1",
    "第1条",
    "music 1",
    "bed-10s",
    "take-2x",
    "a，b；c",
    "“引号”",
    "-6dB",
    "别动",
    "id_cfgh",
)


@pytest.mark.parametrize("track", ["music-a", "BGM", "final-cut", "voice.", "🎵", "除了第二段", "先给方案", *ODD_IDS])
def test_an_id_is_read_back_from_the_words_for_it_whatever_it_says(track):
    named = rules.track_named(track)
    for request in ("{}降3dB", "第2段{}小一点", "除了第2段,{}音量设为-6dB", "第3段原声降2dB,{}升1dB"):
        read = rules.apply(request.format(named), work_exists=True)["fast_path"]
        assert track in [op["params"]["segment"].get("audio_id") for op in read or []]


@pytest.mark.parametrize("track", ["旁白-第二段", "bed-10s", "1", "第1条"])
def test_a_yes_to_the_whole_of_a_track_reaches_it_whatever_its_id_says(track):
    rows, _ = talk(["第二段音乐降3dB", "第一条", "可以"], {track: ("a", 0, 6)})
    assert [code for _, code in rows] == ["PLAN_MUSIC_NOT_SEPARATE", "PLAN_TRACK_REACHES_FURTHER", None]
    assert rows[-1][0] == {track: -5.0}


@pytest.mark.parametrize(
    ("first", "answer", "value"),
    [
        *[("第二段降3dB", said, 6.0) for said in ("+6dB", "是+6dB", "＋6 dB", "改成+6dB")],
        *[("第二段升3dB", said, -6.0) for said in ("-6dB", "改成-6dB")],
        ("第二段降3dB", "6dB", -6.0),
        ("第二段升3dB", "6dB", 6.0),
        ("第二段降3dB", "-6dB", -6.0),
    ],
)
def test_a_sign_in_an_answer_goes_before_the_way_the_request_went(first, answer, value):
    assert talk([first, answer], {})[0][-1] == ({"b": value}, None)


def test_a_signed_answer_to_a_level_without_a_sign_is_that_level():
    for query in ("第二段声音降到6dB", "第二段音量设为6dB"):
        assert answers.completed(query, "-6dB") == "第2段音量设为-6dB"
        assert answers.completed(query, "+6dB") == "第2段音量设为+6dB"
    assert answers.completed("第二段降3dB", "-6dB") == "第2段降6dB"


def test_a_first_turn_that_only_fixes_a_place_is_noted():
    turns, state = talk(["最后两段别动", "每段降3dB"], {})
    assert turns[0] == (None, "PLAN_BLOCKED_BY_QUESTION")
    assert state.turns[0]["spec"]["ask"]["question"] == session.NOTED_QUESTION
    assert turns[1][1] == "PLAN_CONTRADICTS_FREEZE" or set(turns[1][0]) == {"a"}


@pytest.mark.parametrize(
    ("replies", "last"),
    [
        (["6dB"], "PLAN_TRACK_REACHES_FURTHER"),  # another amount is no yes to the whole track
        (["6dB", "可以"], {"music": -8.0}),
        (["第三段"], "PLAN_TRACK_REACHES_FURTHER"),
        (["可以"], {"music": -5.0}),
    ],
)
def test_a_track_called_by_its_id_keeps_the_clip_it_was_named_with(replies, last):
    rows, _ = talk(["第一段音轨 music 降3dB", *replies], MUSIC_OVER_ALL)
    done, code = rows[-1]
    assert rows[0][1] == "PLAN_TRACK_REACHES_FURTHER" and (done or code) == last


def test_two_sounds_of_one_clip_are_two_changes():
    query = "第三段原声降3dB，第三段音轨 voice 降3dB"
    asked, segment = {"第二段": "第2段原声"}, {"index": 3, "noun": "段", "track": "voice", "own": True}
    assert answers.completed(query, "6dB") is None  # which of the two?
    assert "音轨 voice 降3dB" in answers.completed(query, "6dB", asked=asked, segment=segment)


def test_the_right_id_answers_for_a_wrong_one():
    rows, _ = talk(["第三段音轨 nope 降3dB", "voice"], VOICE_IN_C)
    assert rows == [(None, "PLAN_TRACK_NOT_FOUND"), ({"voice": -5.0}, None)]


@pytest.mark.parametrize(
    ("turns", "tracks", "last"),
    [
        (["第一段原声降3dB", "不对，是音乐", "可以"], MUSIC_OVER_ALL, {"music": -5.0}),
        (["第一段原声降3dB", "不对，是音乐，降5dB", "可以"], MUSIC_OVER_ALL, {"music": -7.0}),
        (["第一段人声降3dB", "不对，是第三段", "原声"], VOICE_IN_C, {"c": -3.0}),
        (["第三段人声降3dB", "不对，降5dB", "都改"], VOICE_IN_C, {"c": -5.0, "voice": -7.0}),
        (["第三段人声降3dB", "再小声一点", "原声"], VOICE_IN_C, {"c": -6.0}),
        (["第三段人声降3dB", "再小声一点", "再小声一点", "原声"], VOICE_IN_C, {"c": -9.0}),
        (["第二段降3dB", "第一段音乐再小一点", "可以"], MUSIC_OVER_ALL, {"music": -5.0}),
        (["第一段降3dB，第三段人声降6dB", "再小声一点", "原声"], VOICE_IN_C, {"a": -6.0, "c": -9.0}),
        (["第三段换个镜头", "不对，是第二段", "原声"], VOICE_IN_C, None),  # more than a change of sound
    ],
)
def test_a_question_about_a_request_said_again_takes_a_short_answer(turns, tracks, last):
    """The turn before is "不对，是音乐" or "再小声一点": what it asks for is in its changes, not in its words."""
    assert talk(turns, tracks)[0][-1][0] == last


def test_a_correction_of_an_older_version_is_answered_on_the_version_chosen():
    state = session.Session(work_exists=True)
    told(state, "第一段原声降3dB", MUSIC_OVER_ALL)
    state.delivered()
    assert told(state, "不对，是音乐", MUSIC_OVER_ALL)[1] == "PLAN_BASE_NOT_CURRENT"
    assert told(state, "直接在现在这一版上改", MUSIC_OVER_ALL)[1] == "PLAN_MUSIC_REACHES_FURTHER"
    assert told(state, "可以", MUSIC_OVER_ALL)[0] == {"music": -5.0}


TWO = "第一段降3dB，第二段改成3倍速"
HOW_MUCH = "PLAN_VALUE_OUT_OF_RANGE"
BOTH_DONE = {"a": -3.0, "b": "2"}


def outcomes(turns, **tracks):
    return [done or code for done, code in talk(turns, tracks)[0]]


@pytest.mark.parametrize(
    ("reply", "done"),
    [
        *dict.fromkeys(["2倍速", "改成2倍速", "那就2倍吧", "第二段改成2倍速", "第2段2倍速"], BOTH_DONE).items(),
        *dict.fromkeys(["不对，改成2倍速", "不对，第二段改成2倍速", "再慢一点"], BOTH_DONE).items(),
        ("第二段改成2倍速，第三段降3dB", BOTH_DONE | {"c": -3.0}),
        ("第二段改成4倍速", HOW_MUCH),
        ("第一段降6dB", HOW_MUCH),  # the 2nd is still to be told
        ("第二段", "PLAN_BLOCKED_BY_QUESTION"),
        ("可以", "PLAN_BLOCKED_BY_QUESTION"),
        ("第三段改成2倍速", {"c": "2"}),  # another request
    ],
)
def test_a_value_for_one_place_keeps_what_was_asked_for_another(reply, done):
    assert outcomes([TWO, reply]) == [HOW_MUCH, done]


def test_values_given_one_by_one_add_up():
    turns = [f"{TWO}，第三段降6dB", "第三段降2dB", "2倍速"]
    assert outcomes(turns) == [HOW_MUCH, HOW_MUCH, BOTH_DONE | {"c": -2.0}]


@pytest.mark.parametrize(
    ("reply", "done"),
    [
        ("第二段原声降3dB", {"a": -3.0, "b": -3.0}),
        ("第二段旁白降3dB", {"a": -3.0, "voice-b": -5.0}),
        ("第三段原声降6dB", {"c": -6.0}),
    ],
)
def test_the_sound_may_be_told_with_the_place_and_a_value(reply, done):
    tracks = {"voice-b": ("b", 0, 1)}
    assert outcomes(["第一段降3dB，第二段人声降6dB", reply], **tracks) == ["PLAN_VOICE_AMBIGUOUS", done]


@pytest.mark.parametrize("words", ["不对，第二段降5dB", "第二段降5dB"])
def test_a_plan_for_two_places_stays_a_plan_when_one_of_them_changes(words):
    plan = "第一段降3dB，第二段降6dB，先给方案"
    nothing = "PLAN_NOTHING_TO_RENDER"
    assert outcomes([plan, words, "可以"]) == [nothing, nothing, {"a": -3.0, "b": -5.0}]


UNREAD = ["第二段音乐临时降3dB", "第二段除了音乐降3dB", "第二段的人声慢一拍降3dB"]


@pytest.mark.parametrize("first", UNREAD)
@pytest.mark.parametrize("answer", ["降5dB", "不对，降5dB", "再降1dB"])
def test_a_value_for_a_place_that_was_not_read_changes_no_whole_sound(first, answer):
    from test_going_on import talk

    assert not any(isinstance(done, dict) for done in talk([first, answer], MUSIC_OVER_ALL)[0])
    assert not any(isinstance(done, dict) for done in talk([f"{first}，先给方案", answer, "可以"], MUSIC_OVER_ALL)[0])


@pytest.mark.parametrize("first", UNREAD)
def test_a_plan_whose_place_was_not_read_is_not_done_beside_another_change(first):
    from test_going_on import talk

    out, state = talk([f"{first}，先给方案", "第三段降1dB", "可以"], MUSIC_OVER_ALL)
    assert out[1:] == ["PLAN_NOTHING_TO_RENDER", {"c": -1.0}]
    assert "earlier_request" in [note["field"] for note in state.turns[1]["spec"]["assumptions"]]


def test_the_clip_that_is_named_afterwards_keeps_the_sound():
    from test_going_on import talk

    out = talk(["第二段音乐临时降3dB", "第二段"], MUSIC_OVER_ALL)[0]
    assert out[1] == "PLAN_MUSIC_REACHES_FURTHER"
    assert talk(["第二段除了音乐降3dB", "第二段"], MUSIC_OVER_ALL)[0][1] == {"b": -3.0}  # the clip's own sound
