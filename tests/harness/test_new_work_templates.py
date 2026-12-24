"""Batch 6: talk cleanup, highlights and captions compile from templates (no media needed here).

The end-to-end runs are in test_acceptance_tasks.py; these check routing, the questions a template
asks instead of guessing, the static checks, and that A5 gets its rule from a mechanical node and
never from the judgment it checks.
"""

import copy

import pytest

from harness import runtime_bridge
from harness.intent import material_brief, session, task_spec
from harness.intent import normalize as nz
from harness.plan import compile as plan_compile

bridge = runtime_bridge.load()
CLEANUP = "把这段口播精剪一下：去掉口误、语气词和长停顿，同一句说了几遍的只留最后一次完整的。"
CAPTIONS = "给这个视频按逐字稿加字幕，不要挡住顶部标题。"
HIGHLIGHT = "从这段比赛录像里剪一条 12 秒的高光，欢呼声和闪光的地方都要有。"


def spec_for(utterance, scenario):
    spec = copy.deepcopy(task_spec.compile_spec(utterance, work=None, brief=None))
    spec.update(scenario=scenario, ask=None)
    spec["intents"] = [{"id": "i1", "kind": "scenario", "target": scenario, "params": {}, "complete": True}]
    spec["routing"]["decision"] = "route"
    return spec


def material(name, *, video=False, attachment=False):
    entry = {"name": name, "ref": {"path": "/material/" + name, "sha256": "0" * 64}, "probe": None, "receipts": []}
    if video:
        entry["probe"] = {
            "duration": 30.0,
            "streams": [
                {"codec_type": "video", "width": 320, "height": 180, "avg_frame_rate": "25/1", "r_frame_rate": "25/1"},
                {"codec_type": "audio"},
            ],
        }
    if attachment:
        entry["attachment"] = True
    return entry


TALK = [material("talk.mkv", video=True), material("transcript.json")]
FONT = material("NotoSansCJK-Regular.ttc", attachment=True)


def compiled(utterance, scenario, materials, tmp_path):
    profile = bridge.acceptance.load_profile("produce")
    return plan_compile.compile_plan(
        spec_for(utterance, scenario), trace_id="t", materials=materials, profile=profile, store=tmp_path / "w.sqlite"
    )


def nodes(plan):
    return {n["id"]: n for n in plan["nodes"]}


def test_routing_picks_the_template_from_scenario_and_request():
    assert plan_compile.template_for(spec_for(CLEANUP, "raven-speech-edit"), None) == "speech-cleanup"
    assert plan_compile.template_for(spec_for(CAPTIONS, "raven-speech-edit"), None) == "captions"
    assert plan_compile.template_for(spec_for(HIGHLIGHT, "raven-event-highlights"), None) == "highlights"
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.template_for(spec_for("精剪一下再加字幕", "raven-speech-edit"), None)
    assert asked.value.code == "PLAN_TEMPLATE_AMBIGUOUS" and asked.value.question
    for template in ("speech-cleanup", "highlights", "captions"):
        assert plan_compile.profile_for(template) == "produce"


@pytest.mark.parametrize(
    ("utterance", "scenario", "materials", "code"),
    [
        (CLEANUP, "raven-speech-edit", TALK[:1], "PLAN_TRANSCRIPT_REQUIRED"),
        ("把这段口播精剪一下，只保留最后一句", "raven-speech-edit", TALK, "PLAN_SPEECH_RULE_ONLY"),
        ("把这段口播精剪一下，把讲价格的那段删掉", "raven-speech-edit", TALK, "PLAN_SPEECH_RULE_ONLY"),
        ("把这段口播精剪一下，剪到30秒", "raven-speech-edit", TALK, "PLAN_SPEECH_RULE_ONLY"),
        ("口播精剪，去掉语气词，保留停顿", "raven-speech-edit", TALK, "PLAN_SPEECH_RULE_ONLY"),
        ("口播精剪，口头禅留一点", "raven-speech-edit", TALK, "PLAN_SPEECH_RULE_ONLY"),
        (CAPTIONS, "raven-speech-edit", TALK, "PLAN_FONT_REQUIRED"),
        ("从这段比赛录像里剪一条高光", "raven-event-highlights", TALK[:1], "PLAN_DURATION_REQUIRED"),
        ("从这段比赛录像里剪0秒高光", "raven-event-highlights", TALK[:1], "PLAN_DURATION_REQUIRED"),
        ("剪一条 90 秒的高光", "raven-event-highlights", TALK[:1], "PLAN_DURATION_TOO_LONG"),
        (CLEANUP, "raven-speech-edit", [TALK[1]], "PLAN_MATERIAL_REQUIRED"),
    ],
)
def test_a_template_asks_instead_of_guessing(utterance, scenario, materials, code, tmp_path):
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled(utterance, scenario, materials, tmp_path)
    assert asked.value.code == code and asked.value.question


def test_the_question_does_not_offer_to_cut_what_is_to_stay(tmp_path):
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled("口播精剪，停顿和语气词都保留", "raven-speech-edit", TALK, tmp_path)
    assert "还不能保留停顿" in asked.value.question and "语气词" not in asked.value.question
    assert compiled("口播精剪，去掉长停顿，语气词都保留", "raven-speech-edit", TALK, tmp_path)["nodes"]


def recording(hours, rate="30/1"):
    entry = material("match.mkv", video=True)
    entry["probe"]["duration"] = hours * 3600.0
    entry["probe"]["streams"][0]["avg_frame_rate"] = rate
    return [entry]


@pytest.mark.parametrize("hours, rate, frames", [(0.01, "30/1", 0), (2, "30/1", 216_000), (4, "30000/1001", 431_569)])
def test_the_scan_of_a_long_recording_has_room_for_all_its_frames(hours, rate, frames, tmp_path):
    scan = nodes(compiled(HIGHLIGHT, "raven-event-highlights", recording(hours, rate), tmp_path))["scan"]["params"]
    assert scan["end"] == hours * 3600 and scan["max_rows"] >= max(200_000, frames)


@pytest.mark.parametrize("hours, rate, said", [(5, "30/1", "4.6 小时"), (2.5, "60/1", "2.3 小时")])
def test_a_recording_too_long_for_one_scan_is_asked_about(hours, rate, said, tmp_path):
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled(HIGHLIGHT, "raven-event-highlights", recording(hours, rate), tmp_path)
    assert asked.value.code == "PLAN_MATERIAL_TOO_LONG" and said in asked.value.question


def test_a_new_work_template_needs_a_place_for_the_work():
    with pytest.raises(plan_compile.CompileError) as asked:
        plan_compile.compile_plan(spec_for(CLEANUP, "raven-speech-edit"), trace_id="t", materials=TALK)
    assert asked.value.code == "PLAN_WORK_LOCATION_REQUIRED"


@pytest.mark.parametrize(
    ("utterance", "scenario", "materials", "judgment"),
    [
        (CLEANUP, "raven-speech-edit", TALK, "takes"),
        (HIGHLIGHT, "raven-event-highlights", TALK[:1], "pick"),
        (CAPTIONS, "raven-speech-edit", TALK + [FONT], "placement"),
    ],
)
def test_each_plan_passes_the_static_checks_with_one_pick_between_two_mechanical_steps(
    utterance, scenario, materials, judgment, tmp_path
):
    plan = compiled(utterance, scenario, materials, tmp_path)
    assert bridge.plan_check.check(plan) == []
    by_id = nodes(plan)
    judgments = [n for n in plan["nodes"] if n["kind"] == "judgment"]
    assert [n["id"] for n in judgments] == [judgment] and judgments[0]["op"] == "select"
    # the Work is written once, from the assembled document, and every gate runs on what was written
    assert [n["id"] for n in plan["nodes"] if n["kind"] == "commit"] == ["init"]
    assert by_id["init"]["inputs"]["document"]["ref"] == "assemble.document"
    assert by_id["init"]["params"]["store"] == str(tmp_path / "w.sqlite")
    assert {n["gate"] for n in plan["nodes"] if n["kind"] == "gate"} == {"A2", "A3", "A4", "A5"}
    assert by_id["gate_readback"]["inputs"]["candidate_document"]["ref"] == "assemble.document"
    # no gate reads the judgment: what A5 checks against comes from material and the template
    for gate in (n for n in plan["nodes"] if n["kind"] == "gate"):
        assert not any(b["ref"].startswith(judgment + ".") for b in gate["inputs"].values())
    assert plan["assumptions"] and plan["template"] == plan_compile.template_for(spec_for(utterance, scenario), None)


def test_talk_cleanup_hands_a5_the_rule_from_the_phrase_node(tmp_path):
    by_id = nodes(compiled(CLEANUP, "raven-speech-edit", TALK, tmp_path))
    inputs = by_id["gate_content"]["inputs"]
    assert inputs["must_keep"]["ref"] == "phrases.must_keep"
    assert inputs["expected_text"]["ref"] == "phrases.expected_text"
    assert by_id["takes"]["inputs"]["options"]["ref"] == "phrases.options"
    assert by_id["compile"]["params"]["allow_reorder"] is False
    assert by_id["cut"]["params"]["fps"] == "25"


@pytest.mark.parametrize(
    "utterance, seconds",
    [
        ("把这段比赛录像剪成十二秒高光，欢呼的地方都要", 12.0),
        ("把20秒的比赛剪成12秒高光", 12.0),  # the length of the material is no target
        ("剪个0.2分钟的高光", 12.0),
        ("20秒的比赛，要12秒高光", 12.0),
        ("20秒的比赛剪个高光，12秒", None),
    ],
)
def test_the_length_of_a_highlight_is_read_however_it_is_written(tmp_path, utterance, seconds):
    if seconds is None:
        with pytest.raises(plan_compile.CompileError, match="PLAN_DURATION_REQUIRED"):
            compiled(utterance, "raven-event-highlights", TALK[:1], tmp_path)
    else:
        by_id = nodes(compiled(utterance, "raven-event-highlights", TALK[:1], tmp_path))
        assert by_id["cut"]["params"]["target_seconds"] == seconds


def test_a_highlight_is_told_which_moments_are_wanted_and_asks_when_a_no_cannot_be_read(tmp_path):
    utterance = "从这段比赛录像里剪4秒高光，欢呼的地方都要，闪光的不要"
    by_id = nodes(compiled(utterance, "raven-event-highlights", TALK[:1], tmp_path))
    told = {k: by_id["moments"]["params"].get(k) for k in ("wanted", "unwanted", "every")}
    assert told == {"wanted": ["loud"], "unwanted": ["flash"], "every": ["loud"]}
    assert by_id["cut"]["inputs"]["required"]["ref"] == "moments.required"
    with pytest.raises(plan_compile.CompileError, match="PLAN_MOMENTS_UNCLEAR") as info:
        compiled("剪一条4秒的高光，不要只剪闪光的", "raven-event-highlights", TALK[:1], tmp_path)
    assert "不要只剪闪光的" in info.value.question


def test_highlights_take_the_target_from_the_request_and_captions_protect_a_named_title(tmp_path):
    by_id = nodes(compiled(HIGHLIGHT, "raven-event-highlights", TALK[:1], tmp_path))
    assert by_id["cut"]["params"]["target_seconds"] == 12.0
    assert by_id["gate_content"]["params"]["checks"][0] == {"kind": "highlight-coverage", "target_seconds": 12.0}
    by_id = nodes(compiled(CAPTIONS, "raven-speech-edit", TALK + [FONT], tmp_path))
    layout = by_id["gate_content"]["params"]["checks"][0]
    assert layout["protected_regions"] == [{"id": "title", "rect": {"x": 0, "y": 0, "width": 320, "height": 40}}]
    assert [p["id"] for p in by_id["cues"]["params"]["placements"]] == ["bottom", "top"]
    assert by_id["placement"]["params"]["max"] == 1
    plain = nodes(compiled("给这个视频按逐字稿加字幕", "raven-speech-edit", TALK + [FONT], tmp_path))
    assert plain["gate_content"]["params"]["checks"][0]["protected_regions"] == []


@pytest.mark.parametrize(
    ("size", "font_size"),
    [
        ((1280, 720), 72),
        ((1920, 1080), 108),
        ((7680, 4320), 300),  # a work accepts 8 to 300
        ((64, 36), 8),
        ((128, 72), 8),
        ((1080, 1920), 61),  # sixteen characters fit across an upright picture
        ((1080, 1080), 61),
    ],
)
def test_captions_get_a_size_a_work_accepts_and_the_picture_has_room_for(tmp_path, size, font_size):
    talk = copy.deepcopy(TALK)
    talk[0]["probe"]["streams"][0].update(width=size[0], height=size[1])
    by_id = nodes(compiled(CAPTIONS, "raven-speech-edit", [*talk, FONT], tmp_path))
    assert by_id["cues"]["params"]["font_size"] == font_size


CUT, SHORT = ("raven-speech-edit", "口播去掉长停顿"), ("raven-event-highlights", "剪一条12秒的高光")
TITLED = ("raven-speech-edit", "给这个视频按逐字稿加字幕")


@pytest.mark.parametrize(
    ("job", "limit", "says"),
    [
        (CUT, "但画面别动", "回我“画面可以动了”"),
        (CUT, "画面保持不变", "回我“画面可以动了”"),
        (CUT, "画面和人声别动", "回我“画面和人声可以动了”"),
        (CUT, "声音别动", "回我“声音可以动了”"),
        (CUT, "除了声音以外都别动", "回我“画面可以动了”"),
        (CUT, "除了音乐以外都别动", "回我“画面和声音可以动了”"),
        (CUT, "画面不要剪", "还不能只剪声音"),
        (CUT, "只剪声音", "还不能只剪声音"),
        (CUT, "结尾别动", "还不能留着某一处不动"),
        (CUT, "第二段别动", "还不能留着某一处不动"),
        (CUT, "除了开头以外都别动", "还不能留着某一处不动"),
        (SHORT, "除了声音以外都别动", "回我“画面可以动了”"),
        (SHORT, "前半段别动", "还不能留着某一处不动"),
        (TITLED, "字幕别动", "回我“字幕可以动了”"),
        (TITLED, "除了声音以外都别动", "回我“字幕可以动了”"),
        (TITLED, "开头别动", "还不能留着某一处不动"),
    ],
)
def test_a_new_work_never_changes_what_the_words_hold(tmp_path, job, limit, says):
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled(f"{job[1]}，{limit}", job[0], TALK[: 1 if job is SHORT else 2] + [FONT] * (job is TITLED), tmp_path)
    assert asked.value.code == "PLAN_CONTRADICTS_FREEZE" and says in asked.value.question


@pytest.mark.parametrize(
    ("job", "limit", "noted"),
    [
        (CUT, "音量别动", []),
        (CUT, "保留原声", []),
        (CUT, "其他别动", []),
        (CUT, "音乐别动", ["音乐"]),
        (SHORT, "画面和声音别动", ["画面", "声音"]),
        (SHORT, "除了画面和声音以外都别动", []),
        (TITLED, "画面别动", []),
        (TITLED, "除了字幕以外都别动", []),
    ],
)
def test_limits_a_new_work_keeps_ask_nothing(tmp_path, job, limit, noted):
    files = TALK[: 1 if job is SHORT else 2] + [FONT] * (job is TITLED)
    plan = compiled(f"{job[1]}，{limit}", job[0], files, tmp_path)
    assert [row["value"] for row in plan["assumptions"] if row["field"] == "frozen"] == noted


def test_a_limit_that_held_up_a_new_work_can_be_lifted_in_the_next_turn(tmp_path):
    brief = material_brief.build([{"name": f["name"], "probe": f["probe"]} for f in TALK])
    for limit, answers in (
        ("画面别动", ["画面可以动了"]),
        ("画面别动", ["可以动了"]),
        ("画面和人声别动", ["画面可以动了", "人声可以动了"]),
        ("除了声音以外都别动", ["画面可以动了"]),
    ):
        stack = session.Session()
        spec = stack.compile(f"口播去掉长停顿，{limit}", brief=brief)
        for said in answers:
            with pytest.raises(plan_compile.CompileError, match="PLAN_CONTRADICTS_FREEZE"):
                plan_compile.compile_plan(spec, trace_id="t", materials=TALK, store=tmp_path / "w.sqlite")
            spec = stack.compile(said)
        plan = plan_compile.compile_plan(spec, trace_id="t", materials=TALK, store=tmp_path / "w.sqlite")
        assert plan["template"] == "speech-cleanup"


def files_for(job):
    return TALK[: 1 if job is SHORT else 2] + [FONT] * (job is TITLED)


@pytest.mark.parametrize(
    ("job", "more"),
    [
        (SHORT, "只要10秒到20秒之间的"),
        (SHORT, "只要0:10-0:20的"),
        (SHORT, "从10秒开始"),
        (SHORT, "前10秒里选"),
        (SHORT, "不要10秒到20秒的"),
        (SHORT, "只要后半场的"),
        (SHORT, "开头不要"),
        (SHORT, "剪3条"),
        (SHORT, "每段2秒"),
        (SHORT, "竖屏"),
        (SHORT, "9:16"),
        (SHORT, "1080p"),
        (SHORT, "配上音乐"),
        (SHORT, "加转场"),
        (SHORT, "进球要配回放"),
        (SHORT, "去掉声音"),
        (SHORT, "只保留人声"),
        (CUT, "只处理前10秒"),
        (CUT, "停顿超过1秒才剪"),
        (CUT, "总长20秒"),
        (CUT, "降噪"),
        (CUT, "规格表换成红黑风格"),
        (CUT, "人声大一点"),
        (CUT, "前面的不要动"),
        (SHORT, "第一节里面找"),
        (TITLED, "只给前10秒加"),
        (TITLED, "只加主持人的"),
        (TITLED, "前一半加"),
        (TITLED, "字号改大"),
        (TITLED, "顺便导出srt"),
        (TITLED, "加黑色背景"),
        (TITLED, "加粗"),
        (TITLED, "放在画面中间"),
        (TITLED, "每行不超过10个字"),
        (TITLED, "字大一点"),
        (TITLED, "字体用思源黑体"),
        (TITLED, "红色或者黄色"),
        (TITLED, "淡黄字"),
        (TITLED, "不要白色"),
        (TITLED, "白色描边"),
        (TITLED, "字号从18改成30"),
        (TITLED, "离底部40像素"),
        (TITLED, "不要挡住红色衣服的人"),
    ],
)
def test_nothing_a_template_does_not_do_is_left_out_without_asking(tmp_path, job, more):
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled(f"{job[1]}，{more}", job[0], files_for(job), tmp_path)
    assert asked.value.code == "PLAN_BEYOND_TEMPLATE"
    if len(more) > 3 and "思源" not in more:  # it quotes the words, with their numbers as digits
        assert nz.normalize(more)[-4:].strip("的") in asked.value.question


def test_the_question_quotes_only_the_part_of_a_long_sentence_it_is_about(tmp_path):
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled("从这段比赛录像里剪一条12秒带转场的高光", SHORT[0], TALK[:1], tmp_path)
    assert "“转场”" in asked.value.question


@pytest.mark.parametrize(
    ("job", "said", "noted"),
    [
        (SHORT, "从这段竖屏录像里剪12秒高光", []),
        (SHORT, "把20分钟的比赛剪成12秒高光，欢呼的地方都要，谢谢", []),
        (SHORT, "把2024年决赛的精彩三分球剪成12秒集锦", []),
        (SHORT, "十分精彩的地方剪成12秒高光", []),
        (SHORT, "剪一条12秒的高光，不要配乐和字幕，转场就不用了", []),
        (SHORT, "剪一条12秒的高光，最后的绝杀要有", ["最后的绝杀要有"]),
        (SHORT, "剪一条12秒的高光，节奏紧一点", ["节奏紧一点"]),
        (CUT, "把这段口播精剪一下：去掉口误、语气词和长停顿，同一句说了几遍的只留最后一次完整的。", []),
        (CUT, "口播里废话太多了，剪得干脆些但别改我的意思", []),
        (TITLED, "给这段10分钟的英文视频按逐字稿加字幕，不要挡住顶部标题", []),
        (TITLED, "给这个视频按逐字稿加字幕，不要挡住红色标题，不要背景", []),
        (TITLED, "给这个视频按逐字稿加字幕，放在底部居中", []),
        (TITLED, "这个视频10秒，按逐字稿加字幕，字体用我给的，谢谢啦", []),
        (TITLED, "给这个视频按逐字稿加字幕，每个字跟着蹦", ["每个字跟着蹦"]),
        (CUT, "这段口播3分钟，精剪一下，去掉嗯啊", []),
    ],
)
def test_words_that_ask_for_nothing_more_hold_nothing_up(tmp_path, job, said, noted):
    plan = compiled(said, job[0], files_for(job), tmp_path)
    assert [row["value"] for row in plan["assumptions"] if row["field"] == "unread"] == noted


@pytest.mark.parametrize(
    ("said", "size", "colour", "outline"),
    [
        ("", 18, "FFFFFF", None),
        ("不要挡住顶部标题，字号改成30，字幕用红色", 30, "FF0000", None),
        ("30号白字", 30, "FFFFFF", None),
        ("用 28 号、黄色（FFD400）", 28, "FFD400", None),
        ("颜色#00ff7f", 18, "00FF7F", None),
        ("不要白色，要黄色", 18, "FFFF00", None),
        ("不要描边和阴影", 18, "FFFFFF", 0),
        ("字号36，描边3像素", 36, "FFFFFF", 3),
        ("白字黑边", 18, "FFFFFF", 1),
        ("字号36，加描边", 36, "FFFFFF", 2),
        ("不是30号，是40号", 40, "FFFFFF", None),
        ("不要用30号字，用40号字", 40, "FFFFFF", None),
        ("描边2px，字幕40px", 40, "FFFFFF", 2),
    ],
)
def test_captions_look_the_way_the_words_say(tmp_path, said, size, colour, outline):
    params = nodes(compiled(f"{TITLED[1]}，{said}", TITLED[0], files_for(TITLED), tmp_path))["cues"]["params"]
    assert (params["font_size"], params["color_rgb"], params.get("outline_px")) == (size, colour, outline)
    assert params["max_chars"] == min(16, 288 // size)  # a line stays inside a picture 320 wide


@pytest.mark.parametrize(
    "said", ["不要用30号字", "描边不要2px", "描边不要2px，要4px", "字号1e2", "字号1/2", "字号30.5"]
)
def test_a_caption_value_turned_down_or_half_read_is_asked_about(tmp_path, said):
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled(f"{TITLED[1]}，{said}", TITLED[0], files_for(TITLED), tmp_path)
    assert asked.value.code == "PLAN_BEYOND_TEMPLATE" and said.split("，")[0] in asked.value.question


@pytest.mark.parametrize(("said", "limits"), [("字号300", "8 到 72"), ("字号5", "8 到 72"), ("描边30像素", "0 到 20")])
def test_a_caption_value_that_cannot_be_used_is_asked_about(tmp_path, said, limits):
    with pytest.raises(plan_compile.CompileError) as asked:
        compiled(f"{TITLED[1]}，{said}", TITLED[0], files_for(TITLED), tmp_path)
    assert asked.value.code == "PLAN_VALUE_OUT_OF_RANGE" and limits in asked.value.question


def test_select_answers_are_checked_against_what_was_offered():
    judgments = runtime_bridge.load().judgments
    limits, options = {"min": 1, "max": 2}, [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    assert judgments.validate("select", options, {"ids": ["c", "a"]}, limits) == {
        "ids": ["a", "c"],
        "chosen": [{"id": "a"}, {"id": "c"}],
    }
    for bad in ({"ids": []}, {"ids": ["a", "b", "c"]}, {"ids": ["a", "a"]}, {"ids": ["z"]}, ["a"], None):
        with pytest.raises(judgments.JudgmentError):
            judgments.validate("select", options, bad, limits)
