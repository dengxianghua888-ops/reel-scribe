"""Frames or sound asked for without their values: the question is about those, and a bare answer completes it."""

import pytest

from harness.intent import material_brief, session, task_spec
from harness.plan import compile as plan_compile
from test_plan_inputs import supplied


def film():
    row = supplied("film.mp4", "video", "audio")
    row["probe"]["duration"] = 600.0
    return row


def brief():
    return material_brief.build([{"name": "film.mp4", "probe": film()["probe"]}])


def talk(*turns, given=0, work=False):
    """The last spec of a conversation; the film comes with turn ``given``, or never when that is ``None``."""
    stack = session.Session(work_exists=work)
    for n, said in enumerate(turns):
        spec = stack.compile(said, brief=brief() if n == given else None)
    return spec


def ran(spec):
    """``(operation, its parameters)`` of the plan for a spec."""
    plan = plan_compile.compile_plan(spec, trace_id="t", materials=[film()])
    return plan["template"], spec["intents"][0]["params"]


def asked(spec):
    assert spec["routing"]["decision"] == "ask" and spec["scenario"] is None and spec["ask"]["blocking"]
    assert {i["target"] for i in spec["intents"]} <= {"frame-extract", "audio-extract"}
    with pytest.raises(plan_compile.CompileError) as stopped:
        plan_compile.compile_plan(spec, trace_id="t", materials=[film()])
    assert stopped.value.code == "PLAN_BLOCKED_BY_QUESTION" and stopped.value.question == spec["ask"]["question"]
    return spec["ask"]["question"]


@pytest.mark.parametrize(
    ("said", "words"),
    [
        ("截图", "要截第几秒的画面？"),
        ("截几张图", "要截第几秒的画面？"),
        ("能不能帮忙截个图，谢谢", "要截第几秒的画面？"),
        ("截两张图", "要截第几秒的画面？"),
        ("在主角出场时截图", "要截第几秒的画面？"),
        ("主角出场的时候，截图", "要截第几秒的画面？"),
        ("截一张竖图", "要截第几秒的画面？"),
        ("在5、10、15秒截图", "“在5、10、15秒截图”要截的是哪几个时间点"),
        ("在film.mp4的5、10秒截图，要jpg的", "“在film.mp4的5、10秒截图，要jpg的”"),
        ("截取第90帧", "“截取第90帧”"),
        ("截3帧，第5秒", "“截3帧，第5秒”"),
        ("5秒和片尾各截一张图", "“5秒和片尾各截一张图”"),
        ("0:05时刻和主角出场时截图", "“0:05时刻和主角出场时截图”"),
        ("每隔2秒截图", "“每隔2秒截图”"),
        ("在1:5和0:60截图", "“1:5”“0:60”是几分几秒，我读不准"),
        ("提取音频", "从几秒到几秒、采样率、单声道还是立体声"),
        ("提取5秒到10秒的音频", "还要知道：采样率、单声道还是立体声"),
        ("提取第5秒到高潮的音频，48k，立体声", "还要知道：从几秒到几秒。"),
        ("提取第1分到第2分的声音，48k，立体声", "“1分”“2分”是几分几秒，我读不准"),
        ("提取5秒到10秒和片尾的音频，48k，立体声", "里从哪里到哪里，我没有读全"),
        ("在第5秒截图，然后提取音频", "请连同其他的整句再说一遍"),
    ],
)
@pytest.mark.parametrize("work", [False, True])
def test_the_question_is_about_the_values_not_the_kind_of_film(said, words, work):
    assert words in asked(talk(said, work=work))


@pytest.mark.parametrize(
    "said",
    [
        "按截图的风格调色",
        "截图里的字幕太小，改大一点",
        "做成抽帧动画效果",
        "抽帧卡点的混剪",
        "口播去掉停顿，再在第5秒和片尾截图",
        "把废话的地方剪了再截图",
        "在5、10秒截图，把停顿剪了",
        "在5、10秒截图，再加字幕",
        "把音频提取出来做成播客",
        "把这张海报做成 3 秒的 1080p 静帧视频",
        "在5、10秒截图，只给方案",
        "不要截图",
    ],
)
def test_a_request_for_anything_else_is_routed_as_before(said):
    assert "step-values" not in talk(said)["missing"]


@pytest.mark.parametrize(
    ("turns", "params"),
    [
        (("截图", "5秒"), {"times": [5.0]}),
        (("截图", "那就第5秒和1分20秒吧"), {"times": [5.0, 80.0]}),
        (("在5、10、15秒截图", "5秒，10秒，15秒"), {"times": [5.0, 10.0, 15.0]}),
        (("在5、10秒截图", "5、10秒", "5秒和10秒"), {"times": [5.0, 10.0]}),
        (("在1:5截图", "1:05"), {"times": [65.0]}),
        (("截图", "片尾", "第8秒"), {"times": [8.0]}),
    ],
)
def test_a_bare_answer_completes_the_frames(turns, params):
    assert ran(talk(*turns)) == ("fast-path/frame-extract", params)


@pytest.mark.parametrize(
    ("turns", "params"),
    [
        (("提取音频", "5秒到20秒", "48k立体声"), (5.0, 20.0, 48000, 2)),
        (("提取5秒到10秒的音频", "48k，单声道"), (5.0, 10.0, 48000, 1)),
        (("提取1:5到2:00的音频，48k，立体声", "1:05到2:00"), (65.0, 120.0, 48000, 2)),
        (("提取音频，44100Hz", "从1分钟到2分钟，立体声"), (60.0, 120.0, 44100, 2)),
    ],
)
def test_a_bare_answer_completes_the_sound(turns, params):
    keys = ("start", "end", "sample_rate", "channels")
    assert ran(talk(*turns)) == ("fast-path/audio-extract", dict(zip(keys, params, strict=True)))


def test_the_answer_keeps_what_the_picture_was_to_be_like():
    for turns, word in ((("5、10秒各截一张黑白图", "5秒和10秒"), "黑白"), (("截一张竖图", "5秒"), "竖图")):
        with pytest.raises(plan_compile.CompileError) as stopped:
            ran(talk(*turns))
        assert stopped.value.code == "PLAN_BEYOND_TEMPLATE" and f"“{word}”" in stopped.value.question


@pytest.mark.parametrize(
    "said", ["算了，把口播里的停顿去掉", "把第5秒的画面删掉", "1.5倍速", "5秒，再加字幕", "换成竖屏"]
)
def test_other_words_after_the_question_are_a_request_of_their_own(said):
    after, alone = talk("截图", said), talk(said, given=None)
    assert after["query"] == said and [i["target"] for i in after["intents"]] == [i["target"] for i in alone["intents"]]


@pytest.mark.parametrize("looks", [("截图", "第5秒"), ("在第5秒截图",), ("查一下时长",), ("截图",)])
def test_a_look_at_the_piece_does_not_end_the_change_before_it(looks):
    stack = session.Session(work_exists=True)
    for said in ("第二段降3dB", *looks):
        stack.compile(said)
        if said.startswith("第二段"):
            stack.delivered()
    spec = stack.compile("再小声一点")
    [change] = spec["intents"]
    assert change["target"] == "timeline-patch" and change["params"]["gain_db"] == -6.0
    assert change["params"]["segment"]["index"] == 2 and spec["session"]["applied"] == {"gain_db": -3.0}


@pytest.mark.parametrize(
    "said",
    ["查一下时长", "看看分辨率", "这个视频多长", "帧率是多少", "查下时长和分辨率", "查一下时长，只要告诉我结果"],
)
def test_a_look_at_a_file_lacks_nothing_but_the_file(said):
    spec = talk(said, given=None, work=True)
    assert [i["target"] for i in spec["intents"]] == ["media-inspect"] and spec["scenario"] is None
    assert spec["ask"]["reason"] == "materials" and "最近导出的成片" in spec["ask"]["question"]


def test_a_look_at_a_file_that_is_there_needs_no_question():
    for said in ("查一下时长", "这个视频多长", "看看分辨率"):
        assert ran(talk(said))[0] == "fast-path/media-inspect"


@pytest.mark.parametrize(
    "said",
    [
        *("把时长改短一点", "时长太长了", "时长30秒", "时长大概1分钟", "时长短一点，帧率60", "帧率提高到60"),
        *("帮我把码率压低", "编码换成H.265", "帧率不对，帮我修一下", "给视频加个时长显示", "码率调高", "帧率调到60"),
    ],
)
def test_words_that_want_the_file_changed_are_no_look_at_it(said):
    with pytest.raises(plan_compile.CompileError):  # before, the measures were reported and that was all
        ran(talk(said))


@pytest.mark.parametrize(
    ("said", "answer", "form"),
    [
        ("截图", "5秒，要jpg", "jpg"),
        ("截图", "jpg格式，5秒", "jpg"),
        ("截图", "5秒、10秒，都要webp", "webp"),
        ("提取音频", "5秒到10秒，48k，立体声，要mp3", "mp3"),
        ("提取5秒到10秒的音频", "48k，立体声，mp3", "mp3"),
    ],
)
def test_a_file_format_given_with_the_values_is_not_dropped(said, answer, form):
    with pytest.raises(plan_compile.CompileError) as stopped:
        ran(talk(said, answer))
    assert stopped.value.code == "PLAN_BEYOND_TEMPLATE" and f"“{form}”" in stopped.value.question


def test_the_format_that_is_made_anyway_changes_nothing():
    assert ran(talk("截图", "5秒，png")) == ("fast-path/frame-extract", {"times": [5.0]})
    sound = {"start": 5.0, "end": 10.0, "sample_rate": 48000, "channels": 2}
    assert ran(talk("提取音频", "5秒到10秒，48k，立体声，wav")) == ("fast-path/audio-extract", sound)
    assert ran(talk("提取5秒到10秒的音频", "48k，立体声，wav格式")) == ("fast-path/audio-extract", sound)


def test_a_format_alone_is_kept_while_the_time_is_asked_again():
    spec = talk("截图", "jpg")
    assert "第几秒" in asked(spec) and "jpg" in spec["query"]


@pytest.mark.parametrize("said", ["改好的视频多长", "压缩后的视频码率是多少", "转码后分辨率多少", "剪完的视频时长多少"])
def test_a_file_that_was_changed_can_be_looked_at(said):
    assert ran(talk(said))[0] == "fast-path/media-inspect"


@pytest.mark.parametrize(
    "said", ["这张截图做成视频", "把这张截图做成5秒的视频", "把这几张截图拼成视频", "截图里的字太小了"]
)
def test_a_screenshot_that_is_there_is_not_to_be_taken(said):
    for work in (True, False):
        spec = talk(said, work=work)
        assert "frame-extract" not in [i["target"] for i in spec["intents"]]
        assert "第几秒" not in (spec["ask"] or {}).get("question", "")


def test_a_sound_format_that_cannot_be_written_is_not_forgotten():
    with pytest.raises(plan_compile.CompileError) as stopped:
        ran(talk("提取声音，要mp3", "5秒到20秒，48k，立体声"))
    assert stopped.value.code == "PLAN_BEYOND_TEMPLATE" and "“mp3”" in stopped.value.question


@pytest.mark.parametrize(
    "said",
    ["截 0:05、0:10 两张图", "把0:05跟0:10的画面都截出来", "在0:05、0:10两处截图", "0:05处截图并且0:10处截图"],
)
def test_two_times_said_in_everyday_words_need_no_question(said):
    assert "step-values" not in talk(said)["missing"]
    ops = [op for op in talk(said)["intents"] if op["target"] == "frame-extract"]
    assert sorted(t for op in ops for t in op["params"]["times"]) == [5.0, 10.0]


def test_the_file_and_the_values_are_asked_for_together():
    both = talk("提取音频", given=None)
    assert both["ask"]["reason"] == "materials"
    assert "请提供要处理的素材" in both["ask"]["question"] and "从几秒到几秒" in both["ask"]["question"]
    done = talk("提取音频", "这个视频，5秒到20秒，48k，立体声", given=1)
    assert ran(done)[1] == {"start": 5.0, "end": 20.0, "sample_rate": 48000, "channels": 2}
    assert "“在5、10秒截图”" in asked(talk("在5、10秒截图", "就用这个", given=1))


def test_a_work_is_no_file_to_take_a_frame_from():
    spec = talk("在第5秒截图", given=None, work=True)
    assert spec["ask"]["reason"] == "materials" and "最近导出的成片" in spec["ask"]["question"]
    assert task_spec.validate(spec)


@pytest.mark.parametrize("answer", ["5秒，片尾", "5秒，中间", "5秒，最开始", "5秒，他跳起来的时候", "片尾，5秒"])
def test_a_place_without_a_time_in_an_answer_is_not_dropped(answer):
    question = asked(talk("截图", answer))
    assert "我没有读全" in question and next(p for p in answer.split("，") if "5" not in p) in question
    assert ran(talk("截图", answer, "5秒，10秒"))[1] == {"times": [5.0, 10.0]}


def test_an_answer_about_sound_keeps_every_place_too():
    assert "“提取从5秒到10秒、片尾的音频”里从哪里到哪里，我没有读全" in asked(talk("提取音频", "从5秒到10秒，片尾"))
    assert ran(talk("截图", "然后，5秒"))[1] == {"times": [5.0]}


def by_name(names, *turns):
    """``(the request as it stands, the file the plan works on, its parameters)`` when these files come first."""
    files = [supplied(name, "video", "audio") for name in names]
    for row in files:
        row["probe"]["duration"] = 600.0
    stack, came = session.Session(), material_brief.build([{k: f[k] for k in ("name", "probe")} for f in files])
    for n, said in enumerate(turns):
        spec = stack.compile(said, brief=None if n else came)
    plan = plan_compile.compile_plan(spec, trace_id="t", materials=files)
    used = [f["name"] for f in files if f["ref"]["path"] in str(plan)]
    return spec["query"], used, spec["intents"][0]["params"]


@pytest.mark.parametrize(
    ("names", "turns", "query"),
    [
        (["film5.mp4", "film_.mp4"], ("从film5.mp4截图", "5秒"), "film5.mp4 在5秒截图"),
        (["film5.mp4", "film6.mp4"], ("截图", "用film5.mp4，5秒"), "film5.mp4 在5秒截图"),
        (["第五集.mp4", "第六集.mp4"], ("从第五集.mp4截图", "五秒"), "第五集.mp4 在5秒截图"),
        (["我的视频2.mp4", "b.mp4"], ("从我的视频2.mp4截图", "5秒"), "我的视频2.mp4 在5秒截图"),
        (["clip5s.mp4", "b.mp4"], ("从clip5s.mp4截图", "5秒"), "clip5s.mp4 在5秒截图"),
        (["旅行vlog.mp4", "b.mp4"], ("旅行vlog.mp4 截图", "5秒"), "旅行vlog.mp4 在5秒截图"),
        (["去停顿 v2.mp4", "b.mp4"], ("从去停顿 v2.mp4截图", "5秒"), "去停顿 v2.mp4 在5秒截图"),
    ],
)
def test_a_file_keeps_its_name_when_the_times_come_later(names, turns, query):
    assert by_name(names, *turns) == (query, names[:1], {"times": [5.0]})


def test_a_file_named_for_its_sound_keeps_its_name_too():
    names, sound = ["音频5.mp4", "b.mp4"], {"start": 5.0, "end": 10.0, "sample_rate": 48000, "channels": 2}
    assert by_name(names, "从音频5.mp4提取声音", "wav", "5秒到10秒，48k，立体声")[1:] == (names[:1], sound)


@pytest.mark.parametrize(
    "said",
    [
        "查看调色后的视频分辨率",
        "看看修复后的视频帧率",
        "看看加了字幕的成片多长",
        "看下降低码率后的视频帧率",
        "看下改成竖版后的视频分辨率",
        "未调色的视频分辨率",
        "压到10M后的视频码率是多少",
        "把视频压缩后的时长告诉我",
    ],
)
def test_what_was_done_to_a_file_is_no_change_to_make(said):
    assert ran(talk(said))[0] == "fast-path/media-inspect"


@pytest.mark.parametrize(
    "said",
    [
        "降低码率后导出",
        "把码率降低后给我",
        "降低码率后的视频给我",
        "调色后的视频帧率改成30",
        "剪好后的时长控制在30秒",
        "把调色后的视频时长缩短",
        "把加了字幕的视频分辨率改成4K",
    ],
)
def test_a_change_asked_for_beside_it_is_still_one(said):
    with pytest.raises(plan_compile.CompileError):  # a report of the numbers is not what was asked for
        ran(talk(said))
