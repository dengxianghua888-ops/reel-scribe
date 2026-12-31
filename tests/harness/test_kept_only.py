"""All but what is named is let go of: "除了音乐都改回去" after a change, "除了音乐都不改了" and "只改音乐" of a plan."""

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "tests/harness")]

from test_going_on import talk  # noqa: E402
from test_planned import ASKS, EACH_SOUND, WAITS, levels  # noqa: E402
from test_what_stays import STAYS  # noqa: E402

from harness.intent import kept_only  # noqa: E402

THREE = "音乐降3dB，第二段降2dB，第三段降1dB"
OUT = "PLAN_TEMPLATE_UNAVAILABLE"  # the version before, which the agent restores


def question(state):
    return (state.turns[-1]["spec"]["ask"] or {}).get("question")


@pytest.mark.parametrize(
    ("words", "back"),
    [
        ("除了音乐都改回去", {"b": 2.0, "c": 1.0}),
        ("除了音乐，其他都改回去", {"b": 2.0, "c": 1.0}),
        ("除了音乐以外，其他的全都恢复原样", {"b": 2.0, "c": 1.0}),
        ("音乐以外都撤回", {"b": 2.0, "c": 1.0}),
        ("除了音乐和第二段都改回去", {"c": 1.0}),
        ("除了第二段和音乐都改回去", {"c": 1.0}),
        ("除了第二段都改回去", {"c": 1.0, "music": 1.0}),
        ("除了第二段和第三段都改回去", {"music": 1.0}),
        ("除了旁白都改回去", {"b": 2.0, "c": 1.0, "music": 1.0}),
    ],
)
def test_all_but_what_is_named_goes_back(words, back):
    assert talk([THREE, words], EACH_SOUND)[0][-1] == back
    assert talk([THREE, words, "撤销"], EACH_SOUND)[0][-1] == OUT
    assert talk([THREE, f"{words}，先给方案", "可以"], EACH_SOUND)[0][1:] == [WAITS, back]


@pytest.mark.parametrize(
    ("words", "back"),
    [
        ("除了音乐都改回去", levels(3.0, 1.0, None)),
        ("除了原声都改回去", levels(None, 1.0, 1.0)),
        ("除了旁白都改回去", levels(3.0, None, 1.0)),
        ("除了音乐和旁白都改回去", levels(3.0, None, None)),
    ],
)
def test_one_sound_of_a_change_of_all_of_them_stays(words, back):
    assert talk(["整体降3dB", words], EACH_SOUND)[0][-1] == back


@pytest.mark.parametrize(
    ("turns", "words", "says"),
    [
        (["整体降3dB"], "除了音乐和第二段都改回去", "分不清"),  # the narration over clip 2: does it stay too?
        (["第二段降1dB", "第三段降1dB"], "除了音乐都改回去", "分不清"),  # both of these, or the last one?
        (["音乐降3dB"], "除了音乐都改回去", "没有改过别的"),
        ([THREE], "除了音乐都不改了", "还是把别的改动撤回来"),
    ],
)
def test_what_may_be_meant_otherwise_is_asked(turns, words, says):
    out, state = talk([*turns, words], EACH_SOUND)
    assert out[-1] == ASKS and says in question(state)


def test_the_answer_to_that_question():
    assert talk(["第二段降1dB", "第三段降1dB", "除了音乐都改回去", "第三段改回去"], EACH_SOUND)[0][-1] == {"c": 1.0}
    out, state = talk([THREE, "除了音乐都不改了", "除了音乐都改回去"], EACH_SOUND)
    assert out[-1] == {"b": 2.0, "c": 1.0}, question(state)


@pytest.mark.parametrize(
    ("words", "left"),
    [
        ("除了音乐都不改了", {"music": -5.0}),
        ("除了音乐，其他都不改了", {"music": -5.0}),
        ("除了音乐都改回去", {"music": -5.0}),  # of what nobody has done
        ("只改音乐", {"music": -5.0}),
        ("只改音乐和第二段", {"b": -2.0, "music": -5.0}),
        ("除了音乐和第二段都不改了", {"b": -2.0, "music": -5.0}),
        ("除了第二段都不改了", {"b": -2.0}),
        ("除了第二段和第三段都不改了", {"b": -2.0, "c": -1.0}),
    ],
)
def test_all_but_what_is_named_leaves_a_plan(words, left):
    plan = f"{THREE}，先给方案"
    assert talk([plan, words, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, left]
    assert talk([plan, f"{words}，直接改"], EACH_SOUND)[0] == [WAITS, left]
    assert talk([plan, words, "第一段降1dB", "可以"], EACH_SOUND)[0][-1] == {**left, "a": -1.0}


@pytest.mark.parametrize(("words", "left"), [("除了音乐都不改了", "music"), ("只改原声", "own"), ("只改旁白", "over")])
def test_one_sound_of_a_plan_for_all_of_them(words, left):
    done = {"music": levels(None, None, -5.0), "own": levels(-3.0, None, None), "over": levels(None, -5.0, None)}
    assert talk(["整体降3dB，先给方案", words, "可以"], EACH_SOUND)[0] == [WAITS, WAITS, done[left]]


@pytest.mark.parametrize("words", ["音乐取消", "音乐撤销", "取消音乐", "音乐的改动撤回"])
def test_a_sound_is_called_off(words):
    assert talk(["音乐降3dB", words], EACH_SOUND)[0][-1] == OUT
    assert talk([THREE, words], EACH_SOUND)[0][-1] == {"music": 1.0}
    assert talk([f"{THREE}，先给方案", words, "可以"], EACH_SOUND)[0][-1] == {"b": -2.0, "c": -1.0}


@pytest.mark.parametrize("words", ["除了音乐都别动", "除了音乐以外都不用动"])
def test_what_is_fixed_beside_a_plan_is_let_go_of_and_stays_fixed(words):
    out = talk([f"{THREE}，先给方案", words, "可以", "第二段降1dB"], EACH_SOUND)[0]
    assert out == [WAITS, WAITS, {"music": -5.0}, STAYS]


@pytest.mark.parametrize(
    ("words", "planned", "done"),
    [
        ("第二段可以，第三段再降1dB", {"b": -2.0, "c": -2.0}, {"c": -1.0}),
        ("第二段没问题，第三段再降1dB", {"b": -2.0, "c": -2.0}, {"c": -1.0}),
        ("其他的都可以了，第三段再降1dB", {"b": -2.0, "c": -2.0}, {"c": -1.0}),
        ("第三段再降1dB，其他的都很好", {"b": -2.0, "c": -2.0}, {"c": -1.0}),
        ("可以，不过第三段再降1dB", {"b": -2.0, "c": -2.0}, {"c": -1.0}),
        ("可以了，只不过第三段再降1dB", {"b": -2.0, "c": -2.0}, {"c": -1.0}),
        ("第二段可以，第三段改回去", {"b": -2.0}, {"c": 1.0}),
        ("第二段的声音可以，第一段也降1dB", {"a": -1.0, "b": -2.0, "c": -1.0}, {"a": -1.0}),
    ],
)
def test_what_is_fine_as_it_is_asks_for_nothing(words, planned, done):
    two = "第二段降2dB，第三段降1dB"
    assert talk([two, words], EACH_SOUND)[0][-1] == done
    assert talk([f"{two}，先给方案", words, "可以"], EACH_SOUND)[0][1:] == [WAITS, planned]


def test_a_clip_that_is_fine_to_change_is_no_praise():
    out, state = talk(["第二段降2dB，第三段降1dB", "第二段可以，再降1dB"], EACH_SOUND)  # of the 2nd clip, or of both?
    assert out[-1] != {"a": -1.0, "b": -1.0, "c": -1.0} and state.turns[-1]["spec"]["query"] == "第二段可以，再降1dB"


def test_the_sound_alone_is_no_speed_of_the_picture():
    plan = "第三段0.8倍速，第三段降3dB，先给方案"
    for words in ("只改原声", "除了原声都不改了"):
        _, state = talk([plan, words, "可以"], EACH_SOUND)
        (change,) = [row["params"] for row in state.turns[-1]["spec"]["intents"]]
        assert change["gain_db"] == -3 and "speed" not in change, words
    assert talk([plan, "除了第三段都不改了", "可以"], EACH_SOUND)[0][-1] == {"c": "4/5"}  # and its 3 dB
    assert talk(["第三段0.8倍速，第三段降3dB", "除了原声都改回去"], {})[0][-1] == ASKS


def test_a_clip_that_needs_no_change_is_no_praise():
    """ "第二段不用改" beside a wish keeps that clip as it is, now and later."""
    out, _ = talk(["第三段降3dB", "第二段不用改，原声降1dB", "每段降1dB"], EACH_SOUND)
    assert out[1:] == [{"a": -1.0, "c": -1.0}, STAYS]


def test_a_clip_that_is_fine_and_a_change_of_all_is_asked_about():
    out, state = talk(["第三段降3dB", "第二段可以，原声降1dB"], EACH_SOUND)
    question = state.turns[-1]["spec"]["ask"]["question"]
    assert out[-1] == ASKS and "请说“第2段别动，原声降1dB”" in question and "请只说“原声降1dB”" in question
    more = ["第三段降3dB", "第二段可以，原声降1dB"]
    assert talk([*more, "第2段别动，原声降1dB"], EACH_SOUND)[0][-1] == {"a": -1.0, "c": -1.0}
    assert talk([*more, "原声降1dB"], EACH_SOUND)[0][-1] == {"a": -1.0, "b": -1.0, "c": -1.0}
    assert talk(["第三段降3dB", "其他段都可以，旁白大一点"], EACH_SOUND)[0][-1] == ASKS
    for words, does in {
        "第二段可以，第三段再降1dB": {"c": -1.0},
        "第二段可以，不过第二段再降1dB": {"b": -1.0},
        "第二段可以，音乐降1dB": {"music": -3.0},
        "好多了，旁白大一点": {"voice-a": 1.0, "voice-b": 1.0, "voice-c": 1.0},
    }.items():
        assert talk(["第三段降3dB", words], EACH_SOUND)[0][-1] == does, words


@pytest.mark.parametrize(
    ("before", "words"),
    [
        ("整体降3dB", "第二段可以，还是太大声"),
        ("整体降3dB", "第二段可以，再降1dB"),
        ("整体降3dB", "音乐可以，还是太大声"),
        ("第二段降3dB，第三段降3dB", "第二段可以，还是太大声"),
        ("每段降3dB", "其他段都可以，有点小"),
    ],
)
def test_a_wish_without_a_place_is_not_of_what_was_just_praised(before, words):
    out, state = talk([before, words], EACH_SOUND)
    assert out[-1] == ASKS and "请连段号或声音一起说" in state.turns[-1]["spec"]["ask"]["question"]
    assert talk([before, words, "第3段再降1dB"], EACH_SOUND)[0][-1] == {"c": -1.0}


@pytest.mark.parametrize(
    ("before", "words", "does"),
    [
        ("整体降3dB", "第二段可以，不过有点小", {"b": 1.5}),  # "but" goes on about that clip
        ("第二段降3dB", "第二段可以，再降1dB", {"b": -1.0}),  # nothing else was changed
        ("音乐降3dB", "音乐可以，再降1dB", {"music": -3.0}),
        ("第二段降3dB", "其他段都可以，再降1dB", {"b": -1.0}),
    ],
)
def test_a_wish_after_praise_goes_on_where_only_one_place_is_left(before, words, does):
    assert talk([before, words], EACH_SOUND)[0][-1] == does


@pytest.mark.parametrize("deed", ["只保留", "复制", "导出", "单独留下", "替换", "选", "重做", "突出"])
def test_a_request_about_a_described_clip_is_no_praise(deed):
    """ "复制说话的那段可以" asks for a copy; before it was put down as praise and dropped."""
    assert not kept_only.only_praise(f"{deed}说话的那段可以")


@pytest.mark.parametrize("which", ["说话", "唱歌", "有人", "采访", "海边", "配音"])
def test_a_described_clip_can_be_praised(which):
    assert kept_only.only_praise(f"{which}的那段可以")
