"""A request that names a place in the finished work and what becomes of it is carried out, not asked about."""

import json
from pathlib import Path

import pytest

from harness import entry
from harness.intent import session, task_spec
from harness.intent.named_change import LOCAL_REVISION

ROOT = Path(__file__).resolve().parents[2]
E2 = json.loads((ROOT / "evals/tasks/e2-revision/tasks.json").read_text(encoding="utf-8"))["tasks"]
ORDINARY = [t for t in E2 if not t["id"].startswith("X")]

SAID_IN_FULL = (
    "第三段删了吧",
    "把第2个镜头和第5个镜头换一下位置",
    "第一条字幕有错字，改成“周五见”",
    "倒数第二段结尾剪掉半秒",
    "第4段提前1秒切走",
    "字幕字号改成 36",
    "第1段和第2段之间的转场去掉",
    "第五段开头删掉0.5秒，音乐不要动",
    "第3条字幕删掉",
    "第6段里“然后”这个词删掉",
    "第 3 条字幕晚半秒出现，其他不变",
    "把第3段的声音关掉",
    "第5段和第7段合并",
    "字幕加粗",
    "把有猫的那段去掉",
    "讲价格的那段字幕改成红色",
    "中间那段删掉",
    "把第 7 个镜头去掉，音乐接着放",
    "第2段删掉，音乐别断，旁白继续",
    "背景音乐从第2段才开始进",
    "bgm从最后一段才进",
    "bgm改成0.5倍音量",
    "字幕从第3段再出现",
    "delete the third clip",
    "mute clip 4",
)
SOMETHING_ELSE = (
    "把全片节奏改快一点，第2段别动",
    "按第2段的风格把整条片子重做",
    "第2段删掉，再出一个竖屏版",
    "把第2段的字幕翻译成英文",
    "第2段的字幕改成日语",
    "参考第1段的节奏，把后面都重新剪",
    "总时长压到一分钟，第3段可以删",
    "第3段缩短，片子控制在60秒以内",
    "第3段删掉，另外给片子加个片头动画",
    "第2段太拖了",
    "第3段静音，第2段太拖了",
    "第1段删掉后片子有多长",
    "第2段换成什么比较好",
    "给第2段配一段AI生成的画面",
    "音乐换成5首里最燃的那首",
    "字幕换个好看的颜色",
    "第3段不要删",
    "我说的那段删掉",
    "把最精彩的那段剪成15秒预告",
    "第2集的开头删掉重写",
    "音乐第3段才进来，太晚了",
    "第3段才出现主角，太慢了",
    "第2段才开始进入正题，前面太拖",
    "第2段删掉，音乐接着放，整体再紧凑一点",
    "从第2段开始重新剪，音乐接着放",
    "从第三段开始放一首新的歌",
    "音乐接着放",
)


def by_rule(spec):
    return spec["scenario"] == LOCAL_REVISION and spec["routing"]["resolved_by"] == "rules"


@pytest.mark.parametrize("words", ("request", "prompt"))
@pytest.mark.parametrize("task", ORDINARY, ids=lambda t: t["id"])
def test_an_ordinary_revision_is_not_asked_about(task, words):
    """With the sentence that says where the work is, as an agent may pass it on, or without."""
    step = entry.route_request(task[words], work_exists=True)
    assert step["question"] is None
    assert step["next"] == "operations" or step["read"][0]["id"] == LOCAL_REVISION


@pytest.mark.parametrize("said", SAID_IN_FULL)
def test_place_and_change_settle_the_scenario(said):
    spec = task_spec.compile_spec(said, work={"exists": True})
    assert spec["ask"] is None and by_rule(spec)
    assert [i["target"] for i in spec["intents"] if i["kind"] == "scenario"] == [LOCAL_REVISION]


@pytest.mark.parametrize("said", SOMETHING_ELSE)
def test_anything_wider_or_less_definite_is_left_to_retrieval(said):
    assert not by_rule(task_spec.compile_spec(said, work={"exists": True}))


def test_without_a_work_there_is_nothing_to_revise():
    assert not by_rule(task_spec.compile_spec("第3条字幕删掉"))


@pytest.mark.parametrize(
    "said",
    ("把那段删掉", "把那段的声音调小一点", "那段声音小一点", "那段的字幕删了", "把那句字幕改一下", "那两段的字幕去掉"),
)
def test_an_unnamed_place_is_still_asked_for(said):
    """Also when only its sound or its caption is to change: that once led to a multicam interview."""
    spec = task_spec.compile_spec(said, work={"exists": True})
    assert spec["ask"]["reason"] == "target" and spec["ask"]["blocking"]


@pytest.mark.parametrize("said", ("那段的声音再小一点", "那段再小声一点", "它再小声一点"))
def test_that_clip_is_the_one_just_changed(said):
    talk = session.Session(work_exists=True)
    talk.compile("第二段降3dB")
    spec = talk.compile(said)
    assert spec["ask"] is None and spec["missing"] == [] and spec["routing"]["decision"] == "fast_path"
    assert spec["intents"][0]["params"] == {"gain_db": -6.0, "segment": {"index": 2, "noun": "段", "track": None}}


@pytest.mark.parametrize(
    "before, said",
    (
        ("第1段降3dB，第2段降6dB", "那段再小声一点"),  # one of two
        ("第二段降3dB", "那段再小声一点，把那段删掉"),  # deleting is not a step of what was just done
    ),
)
def test_that_clip_is_asked_for_where_it_could_be_another(before, said):
    talk = session.Session(work_exists=True)
    talk.compile(before)
    assert talk.compile(said)["ask"]["reason"] == "target"


@pytest.mark.parametrize("said", ("那段音乐小一点", "这段口播剪一下", "第3段的声音小一点"))
def test_words_that_name_their_object_are_not_asked_for_a_clip(said):
    assert "target" not in task_spec.compile_spec(said, work={"exists": True})["missing"]


def test_a_plan_can_be_asked_for_next_without_answering_a_question_first():
    talk = session.Session(work_exists=True)
    assert talk.compile("把第一句字幕改成“你好”")["ask"] is None
    spec = talk.compile("只给方案，先不要渲染")
    assert (spec["delivery_mode"], spec["scenario"], spec["ask"]) == ("PLAN", LOCAL_REVISION, None)
    assert spec["query"].startswith("把第一句字幕改成“你好”")
