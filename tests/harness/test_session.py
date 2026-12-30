"""Session intent stack (roadmap batch 1.3): answers, corrections, relative changes, references."""

import pytest

from harness import entry, runtime_bridge
from harness.evals.materials import archetype
from harness.intent import normalize as nz
from harness.intent import route, session, task_spec


@pytest.fixture(scope="module")
def retriever():
    return route.default_retriever()


@pytest.fixture
def stack(retriever):
    return session.Session(work_exists=True, retriever=retriever)


def say(stack, utterance, deliver=False, material=None):
    spec = stack.compile(utterance, brief=archetype(material) if material else None)
    if deliver:
        stack.delivered()
    return spec


@pytest.mark.parametrize(
    "text, corrected, rest, mention",
    [
        ("不对,是第3段", True, "第3段", None),
        ("不是第2段,是第4段", True, "第4段", "第2段"),
        ("不对,不是访谈,是单人口播", True, "单人口播", "访谈"),
        ("我要的是加英文字幕", True, "加英文字幕", None),
        ("no, the third clip", True, "the third clip", None),
        ("not faster", False, "not faster", None),
        ("now make it louder", False, "now make it louder", None),
        ("第2段调大3dB", False, "第2段调大3dB", None),
        ("不要配乐", False, "不要配乐", None),
    ],
)
def test_split_correction(text, corrected, rest, mention):
    assert session.split_correction(text) == (corrected, rest, mention)


def test_choose_option_by_ordinal_and_label():
    options = [{"label": "单人口播精剪", "go_to": "a"}, {"label": "课程或会议精华", "go_to": "b"}]
    assert session.choose_option("第2个", options)["go_to"] == "b"
    assert session.choose_option("就第1个吧", options)["go_to"] == "a"
    assert session.choose_option("课程或会议精华", options)["go_to"] == "b"
    assert session.choose_option("单人口播", options)["go_to"] == "a"
    assert session.choose_option("第3个", options) is None
    places = [{"label": "整体节奏与时长", "go_to": "a"}, {"label": "只改某一处", "go_to": "b"}]
    assert session.choose_option("只改这1处", places)["go_to"] == "b"
    assert session.choose_option("再短一点", options) is None


THREE = [
    {"label": "音乐混剪", "go_to": "a"},
    {"label": "Vlog 叙事", "go_to": "b"},
    {"label": "字幕本地化", "go_to": "c"},
]


@pytest.mark.parametrize(
    ("said", "left", "settled"),
    [
        ("不要音乐混剪和字幕本地化", "b", True),
        ("音乐混剪和字幕本地化都不要", "b", True),
        ("不是vlog叙事，不是音乐混剪", "c", True),
        ("字幕本地化而不是音乐混剪", "c", True),
        ("不要第一个和第二个", "c", True),
        ("要不第二个吧", "b", True),
        ("不要第一个", "bc", False),
        ("除了字幕本地化", "ab", False),
        ("音乐混剪和字幕本地化都要", "ac", False),
        ("第一个或者第三个", "ac", False),
        ("都不要", "", False),
    ],
)
def test_an_answer_turns_options_down_as_well_as_naming_them(said, left, settled):
    answer = session.read_answer(said, THREE)
    assert ("".join(o["go_to"] for o in answer["open"]), answer["settled"], answer["more"]) == (left, settled, [])


@pytest.mark.parametrize(
    "said",
    [
        "把片尾字幕换掉，不要动音乐",  # a limit, not a word on "音乐混剪"
        "音乐别动",
        "第一，把音乐调小，第二，加字幕",
        "是不是第一个",
        "第二段降3dB",
    ],
)
def test_a_new_request_is_no_answer(said):
    assert session.read_answer(said, THREE) is None


@pytest.mark.parametrize(
    ("said", "left"),
    [
        ("在第二版的基础上把第一句字幕改成第二段好看，欢迎！", "把第一句字幕改成第二段好看，欢迎！"),
        ("第1版的第一句字幕改成“第2版，来了！”", "第一句字幕改成“第2版，来了！”"),
        ("把第三版改短一点", "改短一点"),
        ("再短一点", "再短一点"),
    ],
)
def test_the_version_to_start_from_is_taken_out_and_the_rest_stays_as_said(said, left):
    assert session._without_version(said) == left


WHOLE, PLACE = "raven-pacing-restructure", "raven-local-revision"


@pytest.mark.parametrize(
    ("said", "scenario", "more"),
    [
        ("不要整体节奏与时长，只改这一处", PLACE, ""),
        ("只改某一处，不要整体节奏与时长", PLACE, ""),
        ("不是整体节奏与时长", PLACE, ""),
        ("别动整体，只改某一处", PLACE, ""),
        ("第一个不要", PLACE, ""),
        ("不对，第二个", PLACE, ""),
        ("不是只改某一处，整体节奏都要", WHOLE, ""),
        ("不要第二个", WHOLE, ""),
        ("只改第一句", PLACE, "，只改第一句"),
        ("只改某一处，第三段降3dB", PLACE, "，第三段降3dB"),
        ("不要整体节奏与时长，就改第一句那里", PLACE, "，就改第一句那里"),
        # what is asked for along with the answer stays as said: it may be the new text of a caption
        ("只改这一处，把第一句字幕改成“第二段，欢迎！”", PLACE, "，把第一句字幕改成“第二段，欢迎！”"),
        ("只改这一处，把第一句字幕改成第二段，欢迎！", PLACE, "，把第一句字幕改成第二段，欢迎！"),
        ("把第一句字幕改成ＡＢ「三，四」。只改这一处。", PLACE, "，把第一句字幕改成ＡＢ「三，四」"),
        ("只改这一处，第一句字幕，改成“不要整体节奏”", PLACE, "，第一句字幕，改成“不要整体节奏”"),
        ("第一句字幕，改成“整体节奏都要”，只改这一处", PLACE, "，第一句字幕，改成“整体节奏都要”"),
    ],
)
def test_the_option_turned_down_is_never_the_one_taken(said, scenario, more):
    stack, words = session.Session(work_exists=True), "第一句字幕太赶了"
    assert [o["go_to"] for o in say(stack, words)["ask"]["options"]] == [WHOLE, PLACE]
    spec = say(stack, said)
    assert (spec["scenario"], spec["ask"], spec["query"]) == (scenario, None, words + more)


def test_answers_that_leave_the_question_open():
    stack = session.Session(work_exists=True)
    asked = say(stack, "第一句字幕太赶了")
    for _ in range(2):
        both = say(stack, "两个都要")
        assert both["ask"]["options"] == asked["ask"]["options"] and both["scenario"] is None
        assert both["ask"]["question"] == session.ONE_FIRST + asked["ask"]["question"]
    kept = say(stack, "第二个，音乐别动")
    assert kept["scenario"] == PLACE and kept["frozen"] == ["music"] and kept["query"] == asked["query"]
    stack = session.Session(work_exists=True)
    say(stack, "第一句字幕太赶了")
    neither = say(stack, "都不要")
    assert neither["ask"]["blocking"] and neither["intents"] == []
    for said in ("都不要，做成旅行 vlog", "不要第一个，做成旅行 vlog"):  # neither: something else
        stack = session.Session(work_exists=True)
        say(stack, "第一句字幕太赶了")
        assert say(stack, said)["scenario"] == "raven-vlog-journey"


def test_relative_change_is_absolute_against_the_same_base(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    spec = say(stack, "再大声一点", deliver=True)
    assert spec["intents"][0]["params"]["gain_db"] == 6.0 and spec["session"]["base_turn"] is None
    assert spec["routing"]["resolved_by"] == "session" and spec["complexity"] == "fast"
    assert any(a["field"] == "intents.gain_db" and a["value"] == 6.0 for a in spec["assumptions"])
    spec = say(stack, "再大声一点")
    assert spec["intents"][0]["params"]["gain_db"] == 9.0  # 3 + 3 + 3 on the original, never compounding


@pytest.mark.parametrize("deliver", [False, True])
def test_a_volume_that_was_set_goes_on_from_there(stack, deliver):
    say(stack, "第一段音量设为-4dB", deliver=deliver)
    for said, level in (("再小声一点", -7.0), ("声音再大一点", -4.0), ("第一段再大声一点", -1.0)):
        spec = say(stack, said, deliver=deliver)
        assert [i["params"] for i in spec["intents"]] == [
            {"gain_to_db": level, "segment": {"index": 1, "noun": "段", "track": "audio"}}
        ]
        assert spec["ask"] is None and spec["session"]["applied"] == {} and not spec["session"]["base_is_older"]
    assert {
        "field": "intents.gain_to_db",
        "value": -1.0,
        "why": "上一轮把音量设为 -4 dB，按默认步长调到 -1 dB",
    } in spec["assumptions"]


def test_a_volume_that_was_set_and_one_that_was_changed_both_go_on(stack):
    say(stack, "第一段音量设为-4dB，第二段降3dB")
    spec = say(stack, "再小声一点")
    values = [{k: v for k, v in i["params"].items() if k != "segment"} for i in spec["intents"]]
    assert values == [{"gain_to_db": -7.0}, {"gain_db": -6.0}]
    assert [(r["param"], r["from"], r["to"]) for r in spec["session"]["relative"]] == [
        ("gain_db", -3.0, -6.0),
        ("gain_to_db", -4.0, -7.0),
    ]


@pytest.mark.parametrize(
    "said, rows",
    [
        ("再小声一点，第三段降2dB", [(1, {"gain_to_db": -7.0}), (3, {"gain_db": -2.0})]),
        ("再小声一点，第一段设为-10dB", [(1, {"gain_to_db": -10.0})]),
        ("音乐再小声一点", [(None, {"gain_db": -3.0})]),  # another sound than the one that was set
        ("第三段再小声一点", [(3, {"gain_db": -3.0})]),
    ],
)
def test_what_a_step_after_a_set_volume_is_about(stack, said, rows):
    say(stack, "第一段音量设为-4dB", deliver=True)
    spec = say(stack, said)
    found = [(i["params"]["segment"]["index"], i["params"]) for i in spec["intents"]]
    assert [(n, {k: v for k, v in p.items() if k != "segment"}) for n, p in found] == rows


def test_the_words_of_a_caption_leave_no_limit_behind(stack):
    words = "把第一句字幕改成“字幕别动”，再紧凑一点"
    assert say(stack, words)["ask"]
    spec = say(stack, "只改这一处")
    assert spec["frozen"] == [] and spec["query"] == words
    assert say(stack, "第一段降3dB")["frozen"] == []


def test_the_words_of_a_caption_are_no_follow_up(stack):
    say(stack, "第一段改成1.5倍速，音乐别动", deliver=True)
    for words in (
        "把第一句字幕改成“再快一点”",
        "把第一句字幕改成“音乐可以动了”",
        "不对，把第一句字幕改成“恢复到第1版”",
    ):
        spec = say(stack, words)
        assert spec["frozen"] == ["music"] and not spec["session"]["relative"] and spec["query"] == words
        assert not any(i["kind"] == "atomic" for i in spec["intents"])


def test_duration_steps_and_floor(stack):
    say(stack, "这版太拖了，压缩到一分钟", deliver=True)
    assert say(stack, "再短一点", deliver=True)["intents"][0]["params"]["target_duration_s"] == 48.0
    assert say(stack, "还是太长")["intents"][0]["params"]["target_duration_s"] == 38.0
    assert session.Session._step("target_duration_s", 1.0, -1) == 1.0
    assert session.Session._step("speed", 0.75, -1) == 0.5 == session.Session._step("speed", 0.5, -1)


def test_a_speed_steps_no_further_than_the_runtime_can_render(stack):
    assert session.SPEEDS == tuple(float(v) for v in runtime_bridge.load().judgments.SPEED_RANGE)
    say(stack, "第一段改成1.9倍速", deliver=True)
    assert say(stack, "再快一点", deliver=True)["intents"][0]["params"]["speed"] == 2.0
    spec = say(stack, "再快一点，第二段降3dB")
    assert not spec["intents"] and spec["ask"]["blocking"] and spec["session"]["relative"] == []
    assert "已经是 2 倍速" in spec["ask"]["question"] and "“第1段改成1.5倍速”" in spec["ask"]["question"]
    assert say(stack, "第1段改成1.5倍速")["intents"][0]["params"]["speed"] == 1.5  # the answer it suggests
    say(stack, "第一段降3dB，再改成2倍速", deliver=True)
    spec = say(stack, "再大声一点，再快一点")
    assert not spec["intents"] and spec["session"]["relative"] == []
    say(stack, "最后一段改成0.5倍速", deliver=True)
    assert "“最后一段改成1.5倍速”" in say(stack, "再慢一点")["ask"]["question"]
    assert say(stack, "再快一点")["intents"][0]["params"]["speed"] == 0.75  # nothing was taken on in between


@pytest.mark.parametrize(
    "first, then, allowed, fixed",
    [
        ("音乐", "画面", ["video"], ["video"]),  # nothing is left that both let change
        ("音乐和字幕", "画面和字幕", ["captions"], []),
        ("声音", "音乐", ["music"], []),
        ("音乐", "声音", ["music"], []),
        ("声音", "声音", ["sound"], []),
    ],
)
def test_exceptions_of_two_turns_never_add_up(stack, first, then, allowed, fixed):
    say(stack, f"第一段降3dB，除了{first}以外都别动")
    spec = say(stack, f"第一段降3dB，除了{then}以外都别动")
    assert (spec["frozen_all_except"], spec["frozen"]) == (allowed, fixed)
    spec = say(stack, f"都可以动了，第一段降3dB，除了{then}以外都别动")
    assert spec["frozen"] == [] and len(spec["frozen_all_except"]) == then.count("和") + 1


def test_freeing_a_kind_adds_no_limit_to_words_about_a_place(stack):
    say(stack, "最后一段降3dB，除了结尾以外都别动", deliver=True)
    say(stack, "音乐可以动了")
    assert say(stack, "最后一段降3dB")["frozen_all_except"] == ["range:end"]


def test_stated_value_beats_relative_words(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    spec = say(stack, "第二段再大声一点，调大6dB")
    assert spec["intents"][0]["params"]["gain_db"] == 6.0 and spec["session"]["relative"] == []
    assert spec["routing"]["decision"] == "fast_path"


@pytest.mark.parametrize(
    "first, said, rows",
    [
        ("第一段音乐降3dB", "再小声一点，第一段人声升2dB", [(-6.0, "music"), (2.0, "voice")]),
        ("第一段音乐降3dB", "再小声一点，第一段升2dB", [(-6.0, "music"), (2.0, None)]),
        ("第一段音乐降3dB", "音乐再小声一点，第一段人声升2dB", [(-6.0, "music"), (2.0, "voice")]),
        ("第一段降3dB", "再小声一点，第一段音乐升2dB", [(-6.0, None), (2.0, "music")]),
        ("第一段音乐降3dB，人声升2dB", "再小声一点，第一段人声降4dB", [(-6.0, "music"), (-4.0, "voice")]),
        ("第一段音乐降3dB", "再小声一点，第一段音乐降8dB", [(-8.0, "music")]),
        ("第一段音量降3dB", "再小声一点，第一段降8dB", [(-8.0, None)]),
    ],
)
def test_a_value_for_one_sound_does_not_replace_a_change_to_another(stack, first, said, rows):
    say(stack, first)
    params = [i["params"] for i in say(stack, said)["intents"]]
    assert [(p["gain_db"], p["segment"]["track"]) for p in params] == rows


def test_a_value_without_a_place_still_names_its_sound(stack):
    say(stack, "第一段音乐降3dB")
    spec = say(stack, "再小声一点，人声升2dB")
    assert [i["params"].get("gain_db") for i in spec["intents"] if i["kind"] == "atomic"] == [-6.0, 2.0]


@pytest.mark.parametrize("said", ["第一段人声升2dB，再小声一点", "再小声一点，第一段音乐升2dB"])
def test_a_value_against_the_words_is_asked_about(stack, said):
    say(stack, "第一段音乐降3dB", deliver=True)
    spec = say(stack, said)
    assert not spec["intents"] and spec["ask"]["blocking"] and "+2 dB" in spec["ask"]["question"]
    example = spec["ask"]["question"].split("“")[-1].split("”")[0]
    (row,) = say(stack, example)["intents"]
    assert row["params"]["gain_db"] == -3.0 and row["params"]["segment"]["index"] == 1


def test_segment_correction_keeps_the_operation_and_base(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    spec = say(stack, "不对，是第三段")
    row = spec["intents"][0]
    assert row["params"]["segment"]["index"] == 3 and row["params"]["gain_db"] == 3.0
    assert spec["session"]["correction"]["kind"] == "segment" and spec["session"]["base_turn"] is None
    assert stack.turns[0]["rejected"] and stack.corrections[0]["replaced_by"]["intents"] == ["timeline-patch"]


def test_scenario_correction_never_returns_the_rejected_scenario(stack):
    say(stack, "帮我把这段访谈剪一下", deliver=True, material="multicam")
    spec = say(stack, "不是访谈，是单人口播")
    assert spec["scenario"] == "raven-speech-edit"
    assert all(c["id"] != "raven-interview-multicam" for c in spec["routing"]["candidates"])
    assert spec["session"]["correction"]["rejected"]["scenario"] == "raven-interview-multicam"


def test_mode_correction_keeps_scenario(retriever):
    stack = session.Session(retriever=retriever)
    say(stack, "分析一下这段口播哪里可以删", material="talking")
    spec = say(stack, "不对，我要的是直接剪好", material="talking")
    assert spec["delivery_mode"] == "PRODUCE" and spec["scenario"] == "raven-speech-edit"
    assert spec["session"]["correction"] == {"kind": "mode", "rejected": {"delivery_mode": "ANALYZE"}}


def test_bare_correction_asks_then_takes_the_answer(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    spec = say(stack, "不对")
    assert spec["ask"]["reason"] == "correction" and spec["ask"]["blocking"]
    spec = say(stack, "是第三段")
    assert spec["ask"] is None and spec["intents"][0]["params"]["segment"]["index"] == 3


def test_answer_picks_the_option_and_clears_the_question(stack):
    first = say(stack, "照着这条视频的色调和字幕样式来")
    options = first["ask"]["options"]
    spec = say(stack, "第二个")
    assert spec["scenario"] == options[1]["go_to"] and spec["routing"]["resolved_by"] == "user"
    assert spec["ask"] is None and spec["session"]["answered"] == options[1]["label"]


CAPTION = "第一句字幕太赶了"  # does not say what to change, so the user is asked


@pytest.mark.parametrize(
    "answer, mode",
    [
        ("只改某一处，只给方案，不要渲染", "PLAN"),
        ("第二个，只给方案", "PLAN"),  # once a new request without anything to do
        ("第二个，先不要渲染", "PLAN"),
        ("第二个，给我剪映草稿", "EDITABLE"),
        ("只改某一处，先分析一下", "ANALYZE"),
        ("第二个，直接出片", "REVISION"),
        ("第二个", "REVISION"),
    ],
)
def test_an_answer_may_also_say_how_to_deliver(stack, answer, mode):
    say(stack, CAPTION)
    spec = say(stack, answer)
    assert spec["delivery_mode"] == mode and spec["degrade_policy"][0] == mode
    assert spec["query"].startswith(CAPTION) and spec["scenario"] == session.LOCAL_REVISION and spec["ask"] is None
    assert (spec["production_route"] == "PLAN") == (mode in ("PLAN", "ANALYZE"))
    if mode != "REVISION":
        assert spec["provenance"]["delivery_mode"] == "session" and "delivery_mode" in spec["locked_fields"]


def test_an_answer_may_also_rule_things_out_or_need_a_go_ahead(stack):
    say(stack, CAPTION)
    assert [n["object"] for n in say(stack, "只改某一处，不要加音效")["negations"]] == ["音效"]
    say(stack, CAPTION)
    spec = say(stack, "只改某一处，用AI生成一段配音")
    assert spec["requires_confirmation"] == ["cf.paid-generation"] and spec["production_route"] == "HYBRID"
    assert "requires_confirmation" in spec["locked_fields"]


def test_how_to_deliver_said_afterwards_is_about_the_request_that_waits(stack):
    say(stack, "第二段降3dB")
    spec = say(stack, "先不要渲染")
    assert (spec["delivery_mode"], told(spec), spec["ask"]) == ("PLAN", [(PATCH, -3.0, 2)], None)
    spec = say(stack, "再小声一点")  # still a plan, until they ask for more than that
    assert (spec["delivery_mode"], told(spec)[1:]) == ("PLAN", [(PATCH, -6.0, 2)])
    spec = say(stack, "可以，出片吧", deliver=True)
    assert (spec["delivery_mode"], told(spec)) == ("REVISION", [(PATCH, -6.0, 2)])
    assert say(stack, "再小声一点")["delivery_mode"] == "REVISION"


@pytest.mark.parametrize("again", ["不对，做成影视解说", "我要的是影视解说"])
def test_a_plan_for_something_else_is_a_plan_as_well(retriever, again):
    for more, mode in ((again, "PLAN"), (f"{again}，直接出片", "PRODUCE")):
        talk = session.Session(retriever=retriever)
        assert say(talk, "做个旅行vlog，先给方案")["delivery_mode"] == "PLAN"
        spec = say(talk, more)
        assert (spec["delivery_mode"], spec["session"]["correction"]["kind"]) == (mode, "scenario")


def test_the_delivery_said_afterwards_keeps_the_materials_in_mind(retriever):
    talk = session.Session(retriever=retriever)
    say(talk, "用AI生成三个空镜补进这段口播，只给方案", material="talking")
    spec = say(talk, "可以，出片吧")
    assert (spec["delivery_mode"], spec["production_route"]) == ("PRODUCE", "HYBRID")


def test_a_delivery_that_names_what_to_make_is_a_request_of_its_own(retriever):
    talk = session.Session(retriever=retriever)
    say(talk, "剪个旅行vlog")
    spec = say(talk, "写个搞笑的口播稿")
    assert (spec["query"], spec["delivery_mode"]) == ("写个搞笑的口播稿", "PLAN")


def test_a_question_stays_open_when_only_the_delivery_is_settled(stack):
    options = say(stack, CAPTION)["ask"]["options"]
    spec = say(stack, "只给方案")
    assert spec["delivery_mode"] == "PLAN" and spec["ask"]["options"] == options
    assert say(stack, "第二个")["delivery_mode"] == "PLAN"


@pytest.mark.parametrize("answer, mode", [("第一个", "ANALYZE"), ("第二个", "PRODUCE"), ("直接出成片", "PRODUCE")])
def test_answering_the_delivery_question_settles_it_and_moves_on(retriever, answer, mode):
    stack = session.Session(retriever=retriever)
    words = "只要分析这段口播，直接出成片"
    asked = say(stack, words, material="talking")
    assert asked["ask"]["reason"] == "delivery-conflict"
    spec = say(stack, answer)  # the materials are not supplied again
    assert (spec["delivery_mode"], spec["query"]) == (mode, words)
    assert "delivery-conflict" not in spec["missing"] and "materials" not in spec["missing"]
    assert spec["provenance"]["delivery_mode"] == "session"
    assert spec["ask"] is None and spec["scenario"] and entry.next_step(spec) == "read"


@pytest.mark.parametrize("answer", ["第一个", "第二个", "最新一版", "指定版本"])
def test_answering_which_version_asks_for_that_version(retriever, answer):
    stack = session.Session(retriever=retriever)
    asked = say(stack, "再短一点", material="generic-video")
    assert asked["ask"]["reason"] == "previous-version" and len(asked["ask"]["options"]) == 2
    spec = say(stack, answer)
    assert spec["ask"]["reason"] == "previous-version" and spec["ask"]["blocking"]
    assert "作品" in spec["ask"]["question"] and not spec["ask"]["options"]
    assert spec["query"] == "再短一点" and spec["session"]["answered"] in ("最新一版", "指定版本")


def test_what_the_conflict_hid_is_still_asked_for(retriever):
    stack = session.Session(retriever=retriever)
    assert say(stack, "只要分析这段口播，直接出成片")["ask"]["reason"] == "delivery-conflict"
    assert say(stack, "第二个")["ask"]["reason"] == "materials"
    stack = session.Session(retriever=retriever)
    words = "只要分析这段口播，直接出成片"
    assert say(stack, words, material="generic-video")["ask"]["reason"] == "delivery-conflict"
    spec = say(stack, "第二个")
    assert spec["ask"]["reason"] == "disambiguation" and entry.next_step(spec) == "ask"
    done = say(stack, "第一个")
    assert done["ask"] is None and done["scenario"] and done["query"] == words
    assert entry.next_step(done) == "read" and done["production_route"] == "EDIT"


def test_follow_up_without_scenario_inherits(retriever):
    stack = session.Session(retriever=retriever)
    say(stack, "旅行素材剪个vlog", deliver=True, material="generic-video")
    spec = say(stack, "再来一版")
    assert spec["scenario"] == "raven-vlog-journey" and "scenario" in spec["session"]["inherited"]
    assert spec["delivery_mode"] == "REVISION"


def test_constraints_stay_in_force(stack):
    say(stack, "背景音乐别动，压缩到一分钟")
    spec = say(stack, "再加个英文字幕")
    assert "music" in spec["frozen"] and spec["provenance"]["frozen"] == "session"


def test_version_references(stack):
    say(stack, "第二段音量调大3dB", deliver=True)
    say(stack, "第三段倍速改成1.5倍", deliver=True)
    assert say(stack, "刚才那版第一段降3分贝")["session"]["base_turn"] == 1
    spec = say(stack, "在第1版基础上把第一段降3分贝")
    assert spec["session"]["base_turn"] == 0 and spec["intents"][0]["params"]["segment"] == {
        "index": 1,
        "noun": "段",
        "track": None,
    }


FROM_1 = "在第1版基础上把第一段降3dB"


@pytest.mark.parametrize(
    ("said", "number"),
    [
        (FROM_1, 1),
        ("在第一个版本的基础上把第一段降3dB", 1),
        ("version 2, 第一段降3dB", 2),
        ("第2版比第1版好，在第2版的基础上把第一段降3dB", 2),
        ("用v2.mp4换掉第二段", None),  # a file
        ("第2版式的字幕，第一段降3dB", None),
        ("做两版，第1版短一点", None),  # still to be made
        ("出第4版，第一段降3dB", None),
        ("第一段降3dB", None),
    ],
)
def test_the_version_the_words_start_from(said, number):
    named = say(session.Session(work_exists=True), said)["session"].get("base_version")
    assert named == (None if number is None else {"number": number, "known": False})
    assert "base_version" not in say(session.Session(), said)["session"]  # no work: no version of it


def test_two_versions_are_asked_about():
    spec = say(session.Session(work_exists=True), "第2版比第1版好，把第一段降3dB")
    assert spec["ask"]["blocking"] and "第 2 版和第 1 版" in spec["ask"]["question"] and spec["intents"] == []


@pytest.mark.parametrize("answer", ["先恢复到那一版", "恢复吧", "第一个", "恢复到第1版", "把作品恢复到第一个版本"])
def test_going_back_is_a_turn_of_its_own_and_the_change_waits(answer):
    stack = session.Session(work_exists=True)
    say(stack, FROM_1)
    spec = say(stack, answer)
    assert [(i["target"], i["params"]) for i in spec["intents"]] == [("work-version", {"version": 1})]
    assert FROM_1 in [a["value"] for a in spec["assumptions"]] and spec["ask"] is None


@pytest.mark.parametrize(
    ("answer", "changes"),
    [
        ("不要恢复", [1]),
        ("不恢复，直接改", [1]),
        ("直接在现在这一版上改，不要恢复", [1]),
        ("直接在现在这一版上改，第三段降3dB", [1, 3]),  # and the change that waited
        ("都不要", []),
    ],
)
def test_the_answer_not_to_go_back(answer, changes):
    stack = session.Session(work_exists=True)
    say(stack, FROM_1)
    spec = say(stack, answer)
    assert [i["params"]["segment"]["index"] for i in spec["intents"]] == changes
    assert "base_version" not in spec["session"] and bool(spec["ask"]) == (not changes)


def test_going_back_needs_no_question_before_it():
    spec = say(session.Session(work_exists=True), "恢复到第2版")
    assert [(i["target"], i["params"]) for i in spec["intents"]] == [("work-version", {"version": 2})]
    assert "query" not in [a["field"] for a in spec["assumptions"]]
    spec = say(session.Session(work_exists=True), "第一段恢复到第2版的音量")  # one clip, not the whole piece
    assert "work-version" not in [i["target"] for i in spec["intents"]]


def test_taking_back_the_last_change_depends_on_whether_it_was_made():
    stack = session.Session(work_exists=True)
    say(stack, "第二段降3dB")
    spec = say(stack, "撤回刚才的修改")  # nobody has done it yet
    assert spec["intents"] == [] and spec["ask"]["question"] == session.DROPPED_QUESTION
    say(stack, "第二段降3dB", deliver=True)
    spec = say(stack, "撤回刚才的修改", deliver=True)
    assert [(i["target"], i["params"]) for i in spec["intents"]] == [("work-version", {"version": "previous"})]


def test_a_word_of_thanks_between_does_not_hide_the_change_to_take_back():
    stack = session.Session(work_exists=True)
    say(stack, "第二段降3dB", deliver=True)
    assert say(stack, "好的谢谢")["intents"] == []
    spec = say(stack, "撤回刚才的修改")
    assert [i["target"] for i in spec["intents"]] == ["work-version"]


def test_relative_without_history_still_asks(stack):
    spec = say(stack, "再短一点")
    assert spec["ask"]["reason"] == "scenario" and spec["session"]["relative"] == []


def test_every_session_spec_validates(stack):
    for utterance in ("第二段音量调大3dB", "再大声一点", "不对", "是第三段", "再来一版"):
        task_spec.validate(say(stack, utterance, deliver=True))


@pytest.mark.parametrize(
    "said",
    [
        *("Don't make it faster", "别再快一点", "不要再快了", "先别再快一点，谢谢", "再快一点就不用了", "not faster"),
        *("不是让你再快一点", "不要再来一版了", "别剪了", "先别动", "不用了", "算了", "停一下", "never mind"),
    ],
)
@pytest.mark.parametrize("first", ["第一段改成1.5倍速", "旅行素材剪个vlog"])
def test_words_that_only_forbid_change_nothing(stack, first, said):
    say(stack, first, deliver=True)
    spec = say(stack, said)
    assert spec["intents"] == [] and spec["session"]["relative"] == [] and spec["scenario"] is None
    assert spec["ask"]["reason"] == "change" and spec["ask"]["blocking"]
    # what was active stays so
    after = say(stack, "再快一点")
    assert after["session"]["relative"] and after["session"]["base_turn"] == stack.turns[0]["base_turn"]


@pytest.mark.parametrize(
    "said, changes",
    [
        ("能不能再快一点", [("speed", 1)]),
        ("要不要再快一点", [("speed", 1)]),
        ("不够快，再快一点", [("speed", 1)]),
        ("再快一点，别太快", [("speed", 1)]),
        ("不要再快一点，再慢一点", [("speed", -1)]),
        ("再短一点，别动字幕", [("target_duration_s", -1)]),
        ("It's not loud enough, make it louder", [("gain_db", 1)]),
        ("别再大声一点", []),
    ],
)
def test_a_negation_reaches_only_its_own_clause(said, changes):
    text = nz.normalize(said)
    assert session.relative_changes(text) == changes and session.calls_off(text) is (not changes)


@pytest.mark.parametrize(
    "said, place",
    [
        *[
            (w, None)
            for w in ("再短一点", "老板说整体还能再短一点吗", "那段再大声一点", "make it a bit faster", "声音再大一点")
        ],
        *[
            (w, None)
            for w in (
                "音乐挺好，再短一点",
                "再短一点，音乐挺好",
                "再短一点，第二段加个字幕",
                "最后再短一点",
                "口播再短一点",
            )
        ],
        ("再快一点，第二段别动", None),
        ("第二段再快一点", (2, None)),
        ("第二段，再快一点", (2, None)),
        ("再快一点，第二段", (2, None)),
        ("最后一段再快一点", (-1, None)),
        ("开头再短一点", (1, None)),
        ("make the second clip faster", (2, None)),
        ("音乐太吵了，再小声一点", (None, "music")),
        ("再小声一点，音乐太吵了", (None, "music")),
        ("音乐，再小声一点", (None, "music")),
        ("第二段人声再大声一点", (2, "voice")),
        ("第三段可以动了，再小声一点", (3, None)),
        ("第一段再快一点，第二段再慢一点", False),
        ("那个大叔说话的地方再快一点", False),
    ],
)
def test_what_a_relative_change_is_aimed_at(said, place):
    assert session.named_place(nz.normalize(said)) == place


@pytest.mark.parametrize(
    "first, said",
    [
        ("第一段改成1.5倍速", "第二段再快一点"),
        ("第一段改成1.5倍速", "make the second clip faster"),
        ("压缩到一分钟", "第二段再短一点"),
    ],
)
def test_a_follow_up_on_another_place_is_a_revision_of_its_own(stack, first, said):
    say(stack, first, deliver=True)
    spec = say(stack, said)
    assert spec["scenario"] == "raven-local-revision" and [i["params"] for i in spec["intents"]] == [{}]
    assert spec["ask"] is None and spec["routing"]["decision"] == "route" and spec["query"] == said
    assert spec["session"]["relative"] == [] and spec["session"]["base_turn"] == 0


@pytest.mark.parametrize(
    "first, said, segment",
    [
        ("第二段降3dB", "音乐再小声一点", {"index": None, "whole": True, "track": "music"}),
        ("第二段降3dB", "第三段也再小声一点", {"index": 3, "track": None}),
        ("旅行素材剪个vlog", "音乐再小声一点", {"index": None, "whole": True, "track": "music"}),
        ("旅行素材剪个vlog", "声音再大一点", {"index": None, "whole": True, "track": "audio"}),
    ],
)
def test_a_step_of_a_sound_nobody_changed_yet_starts_from_the_work(stack, first, said, segment):
    say(stack, first, deliver=True)
    spec = say(stack, said)
    (row,) = spec["intents"]
    assert row["target"] == "timeline-patch" and abs(row["params"]["gain_db"]) == 3.0 and spec["query"] == said
    assert {k: v for k, v in row["params"]["segment"].items() if k != "noun"} == segment
    assert spec["routing"]["decision"] == "fast_path" and spec["session"]["relative"] == []


def test_the_same_place_named_again_keeps_its_value(stack):
    say(stack, "第二段音乐降3dB", deliver=True)
    for said, total in (("第二段再小声一点", -6.0), ("音乐再小声一点", -9.0), ("第二段音乐再大声一点", -6.0)):
        params = say(stack, said, deliver=True)["intents"][0]["params"]
        assert params == {"gain_db": total, "segment": {"index": 2, "noun": "段", "track": "music"}}


def test_what_was_fixed_stays_so_until_it_is_freed(stack):
    say(stack, "音乐和字幕都别动，第三段降3dB", deliver=True)
    assert say(stack, "第一段降3dB", deliver=True)["frozen"] == ["music", "captions"]
    assert say(stack, "音乐不能动")["frozen"] == ["music", "captions"]
    freed = say(stack, "音乐可以动了，第一段降3dB", deliver=True)
    assert freed["frozen"] == ["captions"] and freed["intents"][0]["params"]["segment"]["track"] is None
    assert say(stack, "第二段降3dB", deliver=True)["frozen"] == ["captions"]
    noted = say(stack, "都可以动了")
    assert noted["frozen"] == [] and noted["ask"]["reason"] == "change" and noted["intents"] == []


def test_words_that_only_fix_something_are_noted_not_carried_out(stack):
    say(stack, "旅行素材剪个vlog", deliver=True)
    spec = say(stack, "字幕和音乐别动")
    assert spec["intents"] == [] and spec["ask"]["reason"] == "change" and spec["frozen"] == ["captions", "music"]
    assert say(stack, "再来一版")["frozen"] == ["captions", "music"]


def told(spec):
    """``(target, value, segment)`` of each intent."""
    rows = []
    for i in spec["intents"]:
        values = {k: v for k, v in i["params"].items() if k != "segment"}
        rows.append((i["target"], *values.values(), (i["params"].get("segment") or {}).get("index")))
    return rows


PATCH = "timeline-patch"


@pytest.mark.parametrize(
    ("said", "intents", "scenario"),
    [
        ("再快一点，第一段音量降低3dB", [(PATCH, 1.75, 1), (PATCH, -3.0, 1)], None),
        ("第一段音量降低3dB，再快一点", [(PATCH, 1.75, 1), (PATCH, -3.0, 1)], None),
        ("第一段再快一点，第二段改成2倍速", [(PATCH, 1.75, 1), (PATCH, 2.0, 2)], None),
        ("再快一点，提取音频", [("audio-extract", None), (PATCH, 1.75, 1)], None),
        (
            "再快一点，再出一个竖版",
            [(PATCH, 1.75, 1), ("raven-multiplatform-batch", None)],
            "raven-multiplatform-batch",
        ),
        ("再快一点然后加上字幕", [(PATCH, 1.75, 1), ("raven-localization", None)], "raven-localization"),
        ("再快一点，还是加上字幕吧", [(PATCH, 1.75, 1), ("raven-localization", None)], "raven-localization"),
        ("再快一点，第二段换个镜头", [(PATCH, 1.75, 1), ("raven-local-revision", None)], "raven-local-revision"),
    ],
)
def test_what_else_a_follow_up_asks_for_is_kept(stack, said, intents, scenario):
    say(stack, "第一段改成1.5倍速", deliver=True)
    spec = say(stack, said)
    assert told(spec) == intents and spec["scenario"] == scenario and spec["ask"] is None
    # Both halves are told from the version the Work is in now.
    assert spec["session"]["base_turn"] == 0 and spec["session"]["base_is_older"] is False


@pytest.mark.parametrize(
    ("said", "noted"),
    [
        *((w, []) for w in ("再快一点，音乐挺好", "再快一点，剪得不错", "再快一点，谢谢", "再快一点，现在有点拖")),
        *(
            (w, [])
            for w in ("再快一点，其他别动", "再快一点，然后导出成片", "再快一点，我再看看", "再快一点，不用渲染")
        ),
        ("再快一点，观众没耐心", ["观众没耐心"]),
        ("再快一点，这一段要突出重点", ["这1段要突出重点"]),
    ],
)
def test_a_remark_beside_a_follow_up_is_no_job(stack, said, noted):
    say(stack, "第一段改成1.5倍速", deliver=True)
    spec = say(stack, said)
    assert told(spec) == [(PATCH, 1.75, 1)] and spec["ask"] is None and spec["session"]["base_turn"] is None
    assert [a["value"] for a in spec["assumptions"] if a["field"] == "query"] == noted


def test_an_unclear_job_is_asked_about_and_the_rest_waits_with_it(stack):
    say(stack, "第一段改成1.5倍速", deliver=True)
    asked = say(stack, "再快一点，配上轻快的音乐")
    assert asked["ask"]["reason"] == "disambiguation" and told(asked)[0] == (PATCH, 1.75, 1)
    answered = say(stack, "第一个")
    assert answered["scenario"] == asked["ask"]["options"][0]["go_to"] and (PATCH, 1.75, 1) in told(answered)
    assert answered["ask"] is None and len(answered["intents"]) == 2


def test_words_nobody_can_place_are_asked_about_and_nothing_steps_twice(stack):
    say(stack, "第一段改成1.5倍速", deliver=True)
    asked = say(stack, "再快一点，加个贴纸")
    assert asked["ask"]["reason"] == "change" and "加个贴纸" in asked["ask"]["question"] and asked["intents"] == []
    assert told(say(stack, "再快一点，提取音频")) == [("audio-extract", None), (PATCH, 1.75, 1)]


def test_gains_beside_another_job_are_told_from_the_version_the_work_is_in(stack):
    say(stack, "第一段改成1.5倍速，第二段音量降低3dB", deliver=True)
    assert told(say(stack, "再快一点")) == [(PATCH, 1.75, 1), (PATCH, -3.0, 2)]  # against the original
    spec = say(stack, "再快一点，第二段音量降低6dB")  # the Work already holds -3
    assert told(spec) == [(PATCH, 2.0, 1), (PATCH, -6.0, 2)] and spec["session"]["base_turn"] == 0


@pytest.mark.parametrize(("deliver", "louder", "base"), [(True, 3.0, 0), (False, 6.0, None)])
def test_a_louder_step_beside_another_job(stack, deliver, louder, base):
    say(stack, "第二段音量调大3dB", deliver=deliver)
    spec = say(stack, "再大声一点，第一段降3dB")
    assert told(spec) == [(PATCH, louder, 2), (PATCH, -3.0, 1)] and spec["session"]["base_turn"] == base


@pytest.mark.parametrize(
    ("said", "seconds"),
    [("再短一点，压到30秒", 30.0), ("再短一点，30秒就行", 30.0), ("再短一点，前3秒剪掉", 48.0), ("再短一点", 48.0)],
)
def test_a_stated_length_beats_the_default_step(stack, said, seconds):
    say(stack, "压缩到一分钟", deliver=True)
    assert told(say(stack, said)) == [("raven-pacing-restructure", seconds, None)]
