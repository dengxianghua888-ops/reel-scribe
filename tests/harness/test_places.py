"""Which clips a change of sound or speed is about: the clip named, several, the others, or nobody can tell."""

import copy
import time

import pytest

from harness import runtime_bridge
from harness.intent import normalize as nz
from harness.intent import places, rules, session, task_spec
from harness.plan import candidates
from harness.plan import compile as plan_compile
from test_vertical_slice import sounding, work

bridge = runtime_bridge.load()


def changed(said, held=None, stack=None):
    """``{clip or track: what is set}`` in the plan for the words, or the question they lead to."""
    spec = (stack or session.Session(work_exists=True)).compile(said)
    try:
        plan = plan_compile.compile_plan(spec, trace_id="t", work=held or work())
    except plan_compile.CompileError as exc:
        return exc.code, exc.question
    assert plan["template"] == "fast-path/timeline-patch" and bridge.plan_check.check(plan) == []
    nodes = {n["id"]: n for n in plan["nodes"]}
    clips = nodes["patch"]["params"]["changes"] if "patch" in nodes else []
    tracks = nodes["propose"]["params"].get("edits", [])
    assert nodes["propose"]["writes"]["clip_ids"] == [c["clip_id"] for c in clips]
    return {row.get("clip_id") or row["audio_id"]: row["set"] for row in [*clips, *tracks]}


def by(gain_db, clips):
    return {c: {"gain_db": gain_db} for c in clips}


@pytest.mark.parametrize(
    ("said", "clips"),
    [
        ("除了第二段，其他都降3dB", "ac"),
        ("除第二段外都降3dB", "ac"),
        ("第二段以外都降3dB", "ac"),
        ("其他段都降3dB，除了第二段", "ac"),
        ("都降3dB，第二段除外", "ac"),
        ("第二段别动，其余都降3dB", "ac"),
        ("除了第一段和第二段，都降3dB", "c"),
        ("除了最后一段都降3dB", "ab"),
        ("lower everything except clip 2 by 3 dB", "ac"),
        ("lower every clip but the first by 3 dB", "bc"),
        ("第二段前面的都降3dB", "a"),
        ("第二段之后的都降3dB", "c"),
        ("第二段的下一段降3dB", "c"),
        ("第二段前一段降3dB", "a"),
        ("从第二段开始降3dB", "bc"),
        ("第二段到最后都降3dB", "bc"),
        ("从开头到第二段降3dB", "ab"),
        ("第一段和第二段都降3dB", "ab"),
        ("第一、二、三段都降3dB", "abc"),
        ("第1-2段降3dB", "ab"),
        ("前两段降3dB", "ab"),
        ("后面两段降3dB", "bc"),
        ("每段都降3dB", "abc"),
        ("所有片段都降3dB", "abc"),
        ("把片段都降3dB", "abc"),
        ("现在这个视频里所有的片段都降3dB", "abc"),
        ("把视频里每个片段的音量降低3dB", "abc"),
        ("声音太大把每段都降3dB", "abc"),
        ("每段对白都降3dB", "abc"),
        ("视频的前两段降3dB", "ab"),
        ("lower clips 1 and 3 by 3 dB", "ac"),
        # the words around the number are about the whole clip
        ("第二段降3dB以外都别动", "b"),
        ("除了第二段降3dB，其他别动", "b"),
        ("第二段降3dB，其他别动", "b"),
        ("第二段降3dB，第二段画面别动", "b"),
        ("第二段降3dB左右", "b"),
        ("第二段应该降3dB", "b"),
        ("第二段继续降3dB", "b"),
        ("第二段里我说话的声音降3dB", "b"),
        ("第一段太吵了，第二段降3dB", "b"),
        ("第二段太吵，降3dB", "b"),
        ("能不能第二段太吵了，降3dB吧", "b"),
    ],
)
def test_a_change_goes_to_the_clips_the_words_mean(said, clips):
    assert changed(said) == by(-3.0, clips)


@pytest.mark.parametrize(
    ("said", "part"),
    [
        ("第二段后半段降3dB", True),
        ("第二段前两秒降3dB", True),
        ("第二段最后1秒降3dB", True),
        ("第二段的结尾降3dB", True),
        ("第二段左声道降3dB", True),
        ("第二段狗叫的声音降3dB", True),
        ("第二段往后降3dB", False),
        ("第二段或第三段降3dB", False),
        ("第二段，第三段降3dB", False),
        ("第二段降3dB，第三段", False),
        ("和第二段一样降3dB", False),
        ("比第二段降3dB", False),
        ("前三段都降3dB，除了第二段", False),
        ("除了第二段的音乐，其他都降3dB", False),
        # some of the clips, and nothing says which: never all of them
        ("选中的片段都降3dB", False),
        ("音量太大的片段都降3dB", False),
        ("有人说话的每一段都降3dB", False),
        ("所有太吵的片段都降3dB", False),
        ("太吵的所有片段都降3dB", False),
        ("放慢的每段都降3dB", False),
        ("改过的片段都降3dB", False),
        ("这些片段都降3dB", False),
        ("前面的片段都降3dB", False),
        ("说话的前两段降3dB", False),
        ("除了选中的片段都降3dB", False),
        ("除了第二段，选中的每段都降3dB", False),
    ],
)
def test_words_that_do_not_settle_the_clips_are_asked_about(said, part):
    code, question = changed(said)
    assert code == "PLAN_SEGMENT_UNCLEAR" and ("一部分" in question) is part
    assert nz.spoken(said)[:3] in question  # the user sees which words


def test_places_the_work_does_not_have_are_asked_about():
    for said in ("第二段到第五段降3dB", "除了第五段都降3dB", "第三段之后的都降3dB", "第一段和第四段降3dB"):
        code, question = changed(said)
        assert code == "PLAN_SEGMENT_NOT_FOUND" and "作品只有 3 段" in question
    assert changed("第五段降3dB") == ("PLAN_SEGMENT_NOT_FOUND", "作品只有 3 段，要改哪一段？")


@pytest.mark.parametrize(
    ("said", "expected"),
    [
        ("第一段降3dB，第二段降6dB", {"a": {"gain_db": -3.0}, "b": {"gain_db": -6.0}}),
        ("第一段音量设为-4dB，第二段降3dB", {"a": {"gain_db": -4.0}, "b": {"gain_db": -3.0}}),
        ("第二段改成1.5倍速，音量降3dB", {"b": {"speed": "3/2", "gain_db": -3.0}}),
        ("第一段降3dB，其他的降6dB", {"a": {"gain_db": -3.0}, **by(-6.0, "bc")}),
        ("第一段降3dB，第二段升2dB，第三段改成1.5倍速", {**by(-3.0, "a"), **by(2.0, "b"), "c": {"speed": "3/2"}}),
        ("第一段降3dB，第三段别动，再改成1.5倍速", {"a": {"gain_db": -3.0, "speed": "3/2"}}),
        ("除了第二段都降3dB，第二段升2dB", {**by(-3.0, "ac"), **by(2.0, "b")}),
    ],
)
def test_one_request_may_change_several_clips_each_its_own_way(said, expected):
    assert changed(said) == expected


def test_two_values_for_one_clip_are_asked_about():
    for said in ("每段降3dB，第二段降6dB", "第一段和第二段降3dB，第二段降3dB"):
        code, question = changed(said)
        assert code == "PLAN_TWO_VALUES" and "第 2 段的音量" in question


def test_a_clip_the_words_leave_alone_is_not_changed_with_the_others():
    code, _ = changed("除了第二段都降3dB，第三段别动")
    assert code == "PLAN_CONTRADICTS_FREEZE"


def test_music_under_several_clips_is_changed_once_and_only_when_it_stays_among_them():
    held = sounding(low=("a", 0.5, 3), music=("a", 0.5, 3))
    held["state"]["document"]["audio_tracks"].pop("low")
    held["state"]["document_sha256"] = bridge.rt.fingerprint(held["state"]["document"])
    assert changed("第一段和第二段的音乐都降3dB", held) == {"music": {"gain_db": -5.0}}
    code, question = changed("第二段和第三段的音乐都降3dB", held)
    assert code in ("PLAN_MUSIC_REACHES_FURTHER", "PLAN_MUSIC_NOT_SEPARATE") and "段" in question


def test_the_user_is_told_the_value_of_each_clip_and_what_was_left():
    spec = task_spec.compile_spec("第一段降3dB，第三段降6dB", work={"exists": True})
    held = sounding(music=("a", 0, 6))
    plan = plan_compile.compile_plan(spec, trace_id="t", work=held)
    told = [(a["field"], a["value"], a["why"][:6]) for a in plan["assumptions"]]
    assert told[:2] == [("gain_db", -3.0, "第 1 段："), ("gain_db", -6.0, "第 3 段：")]
    assert ("audio_tracks", "music") in [row[:2] for row in told]


def test_a_plan_tells_of_the_clip_that_was_complained_of_and_left_as_it_is():
    spec = task_spec.compile_spec("第一段降3dB，第三段太小声了", work={"exists": True})
    plan = plan_compile.compile_plan(spec, trace_id="t", work=sounding(music=("a", 0, 6)))
    assert [a["value"] for a in plan["assumptions"] if a["field"] == task_spec.LEFT_OPEN] == ["第3段太小声了"]


def test_every_part_of_a_request_counts_as_done_by_the_one_step_that_does_them_all():
    spec = task_spec.compile_spec("第一段降3dB，第二段降6dB", work={"exists": True})
    plan = plan_compile.compile_plan(spec, trace_id="t", work=work())
    assert next(n for n in plan["nodes"] if n["id"] == "patch")["intent"] == ["i1", "i2"]
    report = bridge.acceptance.build_report(
        task_id="t", spec=spec, plan=plan, plan_errors=[], run=None, profile=bridge.acceptance.load_profile("fast-path")
    )
    assert [i["nodes"] for i in report["intents"]] == [["patch", "revise", "commit", "render_head"]] * 2
    single = task_spec.compile_spec("第一段降3dB", work={"exists": True})
    plan = plan_compile.compile_plan(single, trace_id="t", work=work())
    assert next(n for n in plan["nodes"] if n["id"] == "patch")["intent"] == "i1"


@pytest.mark.parametrize(
    "said", ["第2段", "第2段和第3段", "第2段到第4段", "第2段到最后一段", "除了第2段以外的各段", "每一段", "最后一段"]
)
def test_the_words_for_a_segment_read_back_as_the_same_one(said):
    segment = places.segment(places.read(nz.spoken(said + "降3dB")), None)
    again = places.segment(places.read(nz.spoken(places.words(segment) + "降3dB")), None)
    assert places.where(again) == places.where(segment)


@pytest.mark.parametrize(
    ("segment", "found"),
    [
        ({"index": 2}, [2]),
        ({"index": -1}, [4]),
        ({"index": 5}, None),
        ({"index": None}, None),
        ({"index": None, "places": [[2, -1]], "but": False}, [2, 3, 4]),
        ({"index": None, "places": [[0, -1]], "but": False}, None),  # after the last one
        ({"index": None, "places": [[1, 0]], "but": False}, None),  # before the first one
        ({"index": None, "places": [[3, 2]], "but": False}, None),
        ({"index": None, "places": [[1, 1], [-1, -1]], "but": True}, [2, 3]),
        ({"index": None, "places": [[1, -1]], "but": True}, None),
    ],
)
def test_positions_are_all_there_or_none(segment, found):
    assert places.positions(segment, 4) == found


def test_an_edge_to_move_still_names_one_segment():
    op = rules.apply("第一段和第二段入点往后调到1秒", work_exists=True)["explicit_ops"][0]
    assert op["rule"] == "op.trim" and "one-segment" in op["missing"]


# ---------------------------------------------------------------- over several turns


def talk(*turns):
    """The plans over a conversation; a turn that starts with "!" is delivered, one with "?" has none."""
    stack, out = session.Session(work_exists=True), []
    for said in turns:
        out.append(None if said.startswith("?") else changed(said.lstrip("!"), stack=stack))
        if said.startswith("?"):
            stack.compile(said[1:])
        if said.startswith("!"):
            stack.delivered()
    return out, stack


@pytest.mark.parametrize("said", ["第二段只降3dB", "第二段的声音只降3dB", "第二段只把声音降3dB"])
def test_only_before_the_change_leaves_nothing_unclear(said):
    assert changed(said) == by(-3.0, "b")
    assert changed("第一段和第二段只降3dB") == by(-3.0, "ab")


@pytest.mark.parametrize(
    "said", ["第二段不只降3dB", "第二段只在开头降3dB", "第二段只把狗叫声降3dB", "第二段那只猫降3dB"]
)
def test_only_a_part_of_a_clip_is_still_asked_about(said):
    assert changed(said)[0] == "PLAN_SEGMENT_UNCLEAR"


def test_a_further_step_goes_to_every_clip_or_to_the_one_named():
    (_, again, one), stack = talk("第一段降3dB，第二段降6dB", "再小声一点", "第二段再小声一点")
    assert again == {**by(-6.0, "a"), **by(-9.0, "b")} and one == {**by(-6.0, "a"), **by(-12.0, "b")}
    assert [r["to"] for r in stack.turns[-1]["spec"]["session"]["relative"]] == [-12.0]


def test_what_the_work_holds_of_several_changes_is_not_added_again():
    # the Work here never changes, so what a plan sets is what each turn adds
    (_, again, one), stack = talk("!第一段降3dB，第二段降6dB", "!再小声一点", "第二段再小声一点")
    assert again == by(-3.0, "ab") and one == {**by(0.0, "a"), **by(-3.0, "b")}
    assert stack.turns[1]["spec"]["session"]["applied"] == {"i1.gain_db": -3.0, "i2.gain_db": -6.0}
    (_, others), stack = talk("!除了第二段，其他都降3dB", "再小声一点")
    assert others == by(-3.0, "ac") and stack.turns[1]["spec"]["session"]["applied"] == {"gain_db": -3.0}


def test_another_clip_after_a_change_of_the_others_is_a_change_of_its_own():
    stack = session.Session(work_exists=True)
    stack.compile("除了第二段，其他都降3dB")
    stack.delivered()
    assert changed("第二段再小声一点", stack=stack) == by(-3.0, "b")


@pytest.mark.parametrize(
    ("first", "correction", "expected"),
    [
        ("除了第二段，其他都降3dB", "不对，是第三段", by(-3.0, "c")),
        ("第二段降3dB", "不对，是第一段和第三段", by(-3.0, "ac")),
        ("第二段降3dB", "不对，是最后一段", by(-3.0, "c")),
        ("第二段降3dB，再改成1.5倍速", "不对，是第三段", {"c": {"gain_db": -3.0, "speed": "3/2"}}),
    ],
)
def test_a_correction_names_the_clips_anew(first, correction, expected):
    assert talk(first, correction)[0][-1] == expected


def test_a_correction_after_changes_of_two_clips_asks_which():
    code, question = talk("第一段降3dB，第二段降6dB", "不对，是第三段")[0][-1]
    assert code == "PLAN_BLOCKED_BY_QUESTION" and "不止一处" in question


def test_freeing_a_clip_answers_the_question_about_all_but_one():
    for answer in ("可以动了", "第三段可以动了"):
        held, done = talk("?第三段别动", "除了第一段都降3dB", answer)[0][1:]
        assert held[0] == "PLAN_CONTRADICTS_FREEZE" and "第3段" in held[1] and done == by(-3.0, "bc")


@pytest.mark.parametrize(
    ("said", "clips"),
    [
        ("最后两段别动", "bc"),
        ("前两段别动", "ab"),
        ("别动后面两段", "bc"),
        ("倒数第二段别动", "b"),
        ("第二段之后的都别动", "c"),
        ("第二段以后别动", "c"),
        ("第二段前面都别动", "a"),
        ("从第二段开始都别动", "bc"),
        ("第二段到最后别动", "bc"),
        ("第1-2段别动", "ab"),
        ("第一段和最后两段别动", "abc"),
        ("每段都别动", "abc"),
        ("除了前两段都别动", "c"),
        ("只能动前两段", "c"),
        ("第二段后半段别动", "b"),
        ("字幕和第三段都别动", "c"),
        ("最后两段和音乐都别动", "bc"),
    ],
)
def test_clips_left_alone_stay_so_whatever_way_they_were_named(said, clips):
    for n, clip in enumerate("abc", 1):
        found = changed(f"第{n}段降3dB", stack=told(said))
        if clip in clips:
            assert found[0] == "PLAN_CONTRADICTS_FREEZE" and f"第{n}段可以动了" in found[1]
        else:
            assert found == by(-3.0, clip)
    stack = told(said)
    code, question = changed("每段降3dB", stack=stack)
    assert code == "PLAN_CONTRADICTS_FREEZE" and all(f"第{'abc'.index(c) + 1}段" in question for c in clips)
    assert changed("可以动了", stack=stack) == by(-3.0, "abc")  # what the held-up request names


def told(*turns):
    stack = session.Session(work_exists=True)
    for said in turns:
        stack.compile(said)
    return stack


def test_leaving_the_captions_and_a_clip_alone_fixes_both():
    assert told("字幕和第三段都别动").turns[-1]["spec"]["frozen"] == ["captions"]
    assert candidates.only_fixes("字幕和第三段都别动")


@pytest.mark.parametrize("said", ["选中的片段别动", "那几段别动", "有人说话的每一段都别动"])
def test_clips_to_leave_alone_that_nobody_can_tell_are_asked_about(said):
    stack = told(said)
    code, question = changed("第三段降3dB", stack=stack)
    assert code == "PLAN_FIXED_PLACE_UNCLEAR" and nz.normalize(said) in question
    assert changed("第二段别动，第三段降3dB", stack=stack) == by(-3.0, "c")
    assert changed("都可以动了，第三段降3dB", stack=told(said)) == by(-3.0, "c")


@pytest.mark.parametrize("said", ["其他片段别动", "第二段时长不变", "第二段的音乐别动", "镜头别动", "节奏别动"])
def test_what_is_no_choice_of_clips_fixes_none(said):
    assert not candidates.places_left_alone(said, 3)[0] and not candidates.unplaced(said)


def test_freeing_some_clips_answers_the_question_about_them_only():
    held = ("倒数第二段别动", "第二段降3dB")
    for said in ("可以动了", "第二段可以动了", "倒数第二段可以动了", "前两段可以动了"):
        assert changed(said, stack=told(*held)) == by(-3.0, "b")
    spec = told(*held, "第三段可以动了").turns[-1]["spec"]
    assert not spec["intents"] and spec["ask"]["reason"] == "change"


def test_each_change_of_a_request_is_read_from_its_own_words():
    def held():
        return sounding(voice=("c", 0, 1))

    code, question = changed("第一段原声降3dB，第三段人声降6dB", held())
    assert code == "PLAN_VOICE_AMBIGUOUS" and "第 3 段" in question
    both = {**by(-3.0, "a"), **by(-6.0, "c")}
    assert changed("第一段人声降3dB，第三段原声降6dB", held()) == both
    assert changed("第三段原声和旁白都降3dB", held()) == {**by(-3.0, "c"), "voice": {"gain_db": -5.0}}
    stack = session.Session(work_exists=True)
    changed("第三段原声降6dB", held(), stack)
    stack.delivered("v2")
    assert changed("再小声一点", held(), stack) == by(-3.0, "c")  # still the recorded sound; 6 dB are in the Work


def test_the_sound_of_one_clip_is_not_sped_up_on_the_words_for_another():
    said = "第三段声音加速到1.5倍，第一段画面和声音都改成2倍速"
    code, question = changed(said, sounding())
    assert code == "PLAN_SOUND_SPEED_NOT_SEPARATE" and "第 3 段" in question
    assert changed("第三段改成1.5倍速，第一段画面和声音都改成2倍速", sounding()) == {
        "a": {"speed": "2"},
        "c": {"speed": "3/2"},
    }


@pytest.mark.parametrize(
    ("said", "clips"),
    [
        ("每段降3dB，但第二段别动", "ac"),
        ("每段都降3dB，但是第二段不要动", "ac"),
        ("第二段别动，每段降3dB", "ac"),
        ("所有片段降3dB，不过第一段和第三段别动", "b"),
        ("前三段降3dB，第二段别动", "ac"),
        ("第一段到第三段降3dB，但第三段别动", "ab"),
    ],
)
def test_a_clip_that_stays_as_it_is_is_taken_out_of_a_stretch(said, clips):
    assert changed(said) == by(-3.0, clips)


@pytest.mark.parametrize(
    "said", ["第二段降3dB，但第二段别动", "第二段和第三段降3dB，第三段别动", "每段降3dB，除了第二段都别动"]
)
def test_a_clip_said_to_change_and_to_stay_is_asked_about(said):
    assert changed(said)[0] == "PLAN_CONTRADICTS_FREEZE"


def test_a_change_of_a_thousand_clips_is_planned_in_a_moment():
    w = work()
    document = w["state"]["document"]
    clip, caption = document["plan"]["clips"][0], next(iter(document["captions"].values()))
    more = [f"more-{n}" for n in range(1000)]
    document["plan"]["clips"] += [dict(copy.deepcopy(clip), id=i) for i in more]
    document["captions"].update({f"cap-{i}": dict(copy.deepcopy(caption), clip_id=i) for i in more})
    since = time.monotonic()
    assert len(changed("每段都降3dB", w)) == 1003
    assert len(changed("第一段别动，每段都降3dB", w)) == 1002
    stack = session.Session(work_exists=True)
    changed("第一段别动", w, stack)
    assert changed("每段都降3dB", w, stack)[0] == "PLAN_CONTRADICTS_FREEZE"
    assert time.monotonic() - since < 15  # it took minutes when every clip was laid out anew for each of them


@pytest.mark.parametrize(
    ("said", "clips"),
    [
        ("第二段前面都别动，前半段别动", "ab"),  # the middle of the piece is in clip 2
        ("前半段别动，第二段前面都别动", "ab"),
        ("第二段前面都别动，开头别动", "a"),
        ("第三段前面和开头都别动", "ab"),
        ("开头和第三段前面都别动", "ab"),
        ("开头和第三段都别动", "ac"),
        ("结尾和第一段别动", "ac"),
        ("除了第二段，都别动", "ac"),
        ("除了第二段以外，都不要动", "ac"),
        ("除了第二段前面，都别动", "bc"),
        ("除了开头和第三段，都别动", "b"),
    ],
)
def test_every_place_of_a_turn_is_left_alone(said, clips):
    for n, clip in enumerate("abc", 1):
        stack = session.Session(work_exists=True)
        stack.compile(said)
        found = changed(f"第{n}段降3dB", stack=stack)
        assert found[0] == "PLAN_CONTRADICTS_FREEZE" if clip in clips else found == by(-3.0, clip), clip
