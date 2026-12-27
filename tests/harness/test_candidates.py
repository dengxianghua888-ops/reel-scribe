"""Reading the user's words and offering numbered choices (roadmap batch 7, K5 and K6).

The traps matter more than the hits: a reader that is confidently wrong would push a judge away from
the right answer. When a word is left unexplained the reading must be "unknown".
"""

import copy
import json

import pytest

from harness import runtime_bridge
from harness.plan import candidates

judgments = runtime_bridge.load().judgments
CLIPS = ("a", "b", "c")


def track(path="/m/a.mp3", anchor=None, start=0, seconds=6, gain_db=-8):
    source = {"path": path, "sha256": "1" * 64}
    return dict(source=source, start=0, end=seconds, anchor_clip_id=anchor, offset=start, gain_db=gain_db)


DOCUMENT = {
    "plan": {
        "fps": "30",
        "sources": {s: {"path": s, "sha256": s * 3} for s in CLIPS},
        "clips": [{"id": c, "source_id": c, "start": 0, "end": 2, "gain_db": -2} for c in CLIPS],
    },
    "captions": {
        f"cap-{c}": {"clip_id": c, "start": 0, "end": 1, "text": t}
        for c, t in zip(CLIPS, ("开场", "中段", "收尾"), strict=True)
    },
    "audio_tracks": {"music": track()},
}
D = {"D.mkv": {"path": "D", "sha256": "d"}}
TASKS = json.loads((runtime_bridge.ROOT / "evals/tasks/vertical-slice.json").read_text(encoding="utf-8"))["tasks"]


def locate(words, document=DOCUMENT):
    return judgments.request({"id": "locate", "op": "locate", "params": {"request": words}}, {"document": document})


def choose(words, targets, materials=D, seconds=4.0, document=DOCUMENT):
    params = {
        "request": words,
        "materials": materials,
        "material_seconds": dict.fromkeys(materials, seconds),
        "policy": "same-length",
    }
    full = {"clip_ids": [], "caption_ids": [], "audio_ids": [], **targets}
    return judgments.request(
        {"id": "choose", "op": "choose", "params": params}, {"document": document, "targets": full}
    )


def gain(value, key="clip_id", target="b"):
    return {"edits": [{key: target, "set": {"gain_db": value}}]}


def swap(start, end, target="b", source="D.mkv"):
    return {"edits": [{"clip_id": target, "set": {"source": source, "start": start, "end": end}}]}


# ---------------------------------------------------------------- targets


@pytest.mark.parametrize(
    "words, ids",
    [
        ("第二段声音小一点", ["b"]),
        ("把最后一段换个镜头", ["c"]),
        ("倒数第二段小点声", ["b"]),
        ("中间那段换成D素材", ["b"]),
        ("第一个镜头换掉", ["a"]),
        ("第二段和第三段声音都小一点", ["b", "c"]),
        ("第二段换个镜头，字幕别动", ["b"]),
        ("第二段的字幕改成你好", ["cap-b"]),
        ("第三句字幕改成你好", ["cap-c"]),
        ("把“收尾”那句字幕改成“再见”", ["cap-c"]),
        ("背景音乐小一点，其他别动", ["music"]),
        ("最后一段的声音有点小", ["c"]),
    ],
)
def test_a_target_named_in_words_is_read(words, ids):
    read = candidates.read_targets(words, locate(words)["options"])
    assert [i for v in read["ids"].values() for i in v] == ids


def test_a_voice_track_is_never_taken_for_the_music():
    def read(*tracks):
        document = {**DOCUMENT, "audio_tracks": {t: track() for t in tracks}}
        words = "背景音乐小一点，其他别动"
        return candidates.read_targets(words, locate(words, document)["options"])["ids"]

    assert read("narration") is None and read("旁白") is None
    assert read("narration", "bed")["audio_ids"] == ["bed"]


@pytest.mark.parametrize(
    "track_id, path, role",
    [
        ("track1", "/media/voice.wav", "voice"),
        ("track1", "/media/summer-bgm.mp3", "music"),
        ("music", "/media/vocal mix.mp3", "music"),  # the id was given on purpose, the file name was not
        ("track1", "/projects/music-video/voice.wav", "voice"),
        ("track1", "/music/lofi/01.mp3", "music"),
        ("track1", "/media/01.mp3", None),
        ("music-or-voice", "/media/01.mp3", None),
    ],
)
def test_what_a_track_is_comes_from_its_id_then_its_file_then_its_folders(track_id, path, role):
    assert judgments.track_role(track_id, track(path)) == role


def test_a_voice_over_known_by_its_file_name_is_not_lowered_as_the_music():
    words = "背景音乐降低3dB"
    request = locate(words, {**DOCUMENT, "audio_tracks": {"track1": track("/media/voice.wav")}})
    assert candidates.program_answer(request) is None
    verdict, message = candidates.assess(request, {"audio_ids": ["track1"]})
    assert verdict == candidates.CONTRADICTS and "人声" in message
    assert [c["label"] for c in candidates.offer(request)][-1] == "音轨 track1（人声）"
    both = {"bgm": track(), "track1": track("/media/voice.wav")}
    assert candidates.program_answer(locate(words, {**DOCUMENT, "audio_tracks": both}))["audio_ids"] == ["bgm"]


def test_a_voice_that_may_be_the_clip_or_a_track_is_not_settled_by_the_words():
    over_a = {**DOCUMENT, "audio_tracks": {"track1": track("/media/voice.wav", "a", 0, 1), "bgm": track()}}
    assert candidates.program_answer(locate("第一段人声降低3dB", over_a)) is None
    assert candidates.program_answer(locate("第二段人声降低3dB", over_a))["clip_ids"] == ["b"]
    assert candidates.program_answer(locate("第一段原声降低3dB", over_a))["clip_ids"] == ["a"]
    assert candidates.program_answer(locate("音乐和人声都降低3dB", over_a)) is None


def test_captions_are_counted_as_they_are_seen_wherever_they_are_anchored():
    cues = {
        "z-first": {"clip_id": "b", "start": 0.1, "end": 0.8, "text": "早"},
        "a-second": {"clip_id": "a", "start": 3, "end": 3.5, "text": "晚"},  # over the second segment
        "third": {"clip_id": "b", "start": 1.6, "end": 2.2, "text": "跨过去"},  # mostly in the second one
        "fourth": {"clip_id": "a", "start": 4.5, "end": 5, "text": "第三段里"},
    }
    document = {**DOCUMENT, "captions": cues}
    rows = [o for o in locate("x", document)["options"] if o["kind"] == "caption"]
    assert [(o["id"], o["position"], o["from_seconds"]) for o in rows] == [
        ("z-first", 2, 2.1),
        ("a-second", 2, 3.0),
        ("third", 2, 3.6),
        ("fourth", 3, 4.5),
    ]
    for words, wanted in (
        ("把第一句字幕改成你好", ["z-first"]),
        ("把第二句字幕改成你好", ["a-second"]),
        ("第三段的字幕改成你好", ["fourth"]),
        ("第二段的字幕改成你好", None),
    ):
        answer = candidates.program_answer(locate(words, document))
        assert (answer and answer["caption_ids"]) == wanted, words


@pytest.mark.parametrize(
    "words",
    [
        "把第二段前面那个镜头换掉",
        "第二段和第三段之间加个镜头",
        "从第二段开始都小声一点",
        "除了第二段，其他都小声点",
        "第二段声音比第一段小，调大一点",
        "第二段换个镜头，第三段声音小一点",
        "第二段换个镜头，字幕改成你好",
        "第二段大声一点，字幕也改成你好",
        "第二段别换，声音小一点",
        "第2秒的字幕改成你好",
        "前两段都小声一点",
        "第五段声音小一点",
        "第二段的音乐小一点",
        "把那个绿色的镜头换掉",
        "结尾换个镜头",
        "字幕改成你好",
        "节奏再快一点",
    ],
)
def test_a_target_the_words_do_not_settle_stays_unknown(words):
    request = locate(words)
    read = candidates.read_targets(words, request["options"])
    assert read["ids"] is None and read["why"]
    assert candidates.assess(request, {"clip_ids": ["b"]})[0] == candidates.UNKNOWN


def test_a_wrong_target_is_answered_with_the_right_one():
    request = locate("第二段声音小一点")
    assert candidates.assess(request, {"clip_ids": ["b"]})[0] == candidates.AGREES
    verdict, message = candidates.assess(request, {"clip_ids": ["c"]})
    assert verdict == candidates.CONTRADICTS and "b" in message
    assert candidates.assess(request, {"clip_ids": ["b"], "audio_ids": ["music"]})[0] == candidates.CONTRADICTS


# ---------------------------------------------------------------- changes


@pytest.mark.parametrize(
    "words, answer, verdict",
    [
        ("第二段声音小一点", gain(-5), "agrees"),
        ("第二段声音小一点", gain(1), "contradicts"),  # louder
        ("第二段声音小一点", gain(-2.2), "contradicts"),  # nobody hears 0.2 dB
        ("第二段声音小一点", gain(-60), "contradicts"),  # a mute, not "a bit"
        ("第二段声音太小了", gain(4), "agrees"),
        ("第二段声音太大了，小声一点", gain(-8), "agrees"),
        ("第二段降低3dB", gain(-5), "agrees"),
        ("第二段降低3dB", gain(-3), "contradicts"),  # the change was taken for the value
        ("第二段音量降到 -6dB", gain(-6), "agrees"),
        ("第二段音量降到 -6dB", gain(-8), "contradicts"),
        ("第二段声音小一点", swap(0, 2), "contradicts"),
        ("第二段换个镜头", swap(1, 3), "agrees"),
        ("第二段换个镜头", gain(-5), "contradicts"),
        ("第二段换成D素材的1到3秒", swap(1, 3), "agrees"),
        ("第二段换成D素材的1到3秒", swap(0, 2), "contradicts"),
        ("第二段换成D素材开头的两秒", swap(0, 2), "agrees"),
        ("第二段换成D素材开头的两秒", swap(2, 4), "contradicts"),
        ("第二段换成D素材后面的部分", swap(2, 4), "agrees"),
        ("第二段换成D素材的结尾", swap(2, 4), "agrees"),
        ("第二段换成D素材的后2秒", swap(1, 3), "contradicts"),
        ("第二段换成D素材的前2秒", swap(1, 3), "contradicts"),
        ("第二段换成D素材的最后1秒", swap(2, 4), "unknown"),
        ("第二段换成D素材后面的部分", swap(1, 3), "contradicts"),
        ("第二段换成D素材开头的三秒", swap(0, 2), "unknown"),  # three seconds do not fit a two second clip
        ("第二段换个更自然的镜头", swap(0, 2), "unknown"),
        ("第一段换成第三段的画面", swap(0, 2, target="a"), "unknown"),
        ("第二段声音降6dB，再加个淡出", gain(-8), "unknown"),
        ("第二段降3dB，再大一点", gain(-5), "unknown"),
        ("第二段太小声了，降3dB", gain(-5), "agrees"),  # how it is and what to do: the wish counts
        ("第二段静音", gain(-120), "unknown"),
        ("第二段声音不够大", gain(3), "unknown"),
    ],
)
def test_a_change_is_compared_with_the_words(words, answer, verdict):
    request = choose(words, {"clip_ids": [answer["edits"][0]["clip_id"]]})
    judgments.validate("choose", request["options"], answer)
    found, message = candidates.assess(request, answer)
    assert (found, bool(message)) == (verdict, True) or (found, verdict) == ("agrees", "agrees")


@pytest.mark.parametrize(
    ("words", "clips", "steps"),
    [
        ("第二段升3dB，第三段再小一点，第一段别动", "bc", [(3, -3), (3, -6)]),
        ("第二段降6dB，第三段声音大一点，第一段别动", "bc", [(-6, 3), (-6, 6)]),
        ("第二段声音太小，第三段再小一点", "bc", [(3, -3), (6, -6)]),
        ("第二段太吵了；第三段太小声了", "bc", [(-3, 3), (-6, 6)]),
        ("第一段升3dB，最后一段再小一点", "ac", [(3, -3), (3, -6)]),
        ("中间那段升3dB，最后一段再小一点", "bc", [(3, -3), (3, -6)]),
        ("最后一段再小一点，中间那段升3dB", "bc", [(3, -3), (3, -6)]),
        ("第一段升1.5dB，第二段和第三段都再小一点", "abc", [(1.5, -3, -3), (1.5, -6, -6)]),
        ("第二段降3dB，第三段升3dB", "bc", [(-3, 3)]),
        ("第二段太吵了，降6dB，第三段太小声了", "bc", [(-6, 3), (-6, 6)]),
        # one change for all of them, however many clauses it takes
        ("第二段和第三段都降3dB", "bc", [(-3, -3)]),
        ("第二段，第三段都降3dB", "bc", [(-3, -3)]),
        ("第二段太吵，第三段太吵，都降3dB", "bc", [(-3, -3)]),
    ],
)
def test_every_clip_is_held_to_what_was_said_about_it(words, clips, steps):
    request = choose(words, {"clip_ids": list(clips)})
    now = [row["gain_db"] for row in request["options"]["target_details"]]
    offered = [[e["set"]["gain_db"] for e in c["answer"]["edits"]] for c in candidates.offer(request)]
    assert offered == [[at + step for at, step in zip(now, row, strict=True)] for row in steps]
    for choice in candidates.offer(request):
        assert candidates.assess(request, choice["answer"])[0] == candidates.AGREES
        for n, edit in enumerate(choice["answer"]["edits"]):  # one clip gone the other way is refused
            turned = json.loads(json.dumps(choice["answer"]))
            turned["edits"][n]["set"]["gain_db"] = 2 * now[n] - edit["set"]["gain_db"]
            verdict, message = candidates.assess(request, turned)
            assert verdict == candidates.CONTRADICTS and message.startswith(clips[n])


@pytest.mark.parametrize(
    "words",
    [
        "第二段升3dB，第三段太吵了，小一点就行，第一段别动",
        "第二段升3dB，第三段太吵了，都小一点",  # both, or the last one?
        "第二段升3dB，第三段也是，再小一点",
        "第二段升3dB，第二段和第三段再小一点",
        "第二段降6dB，第三段再小一点，然后加个淡出",
        # two changes for one clip
        "第二段降3dB然后升6dB，第三段声音小一点",
        "第二段升3dB，第三段降3dB然后升6dB",
        "第二段降3dB，然后大一点，第三段小一点",
        "第二段升3dB，第二段再小一点，第三段再小一点",
    ],
)
def test_no_clip_is_held_to_what_was_said_about_another(words):
    request = choose(words, {"clip_ids": ["b", "c"]})
    assert candidates.offer(request) == []
    assert {change["kind"] for change in candidates.read_changes(words, request["options"]).values()} == {None}
    both = [
        {"clip_id": row["id"], "set": {"gain_db": row["gain_db"] + 3}} for row in request["options"]["target_details"]
    ]
    assert candidates.assess(request, {"edits": both})[0] != candidates.AGREES


@pytest.mark.parametrize(
    "words, starts",
    [
        ("第二段换成D素材的最后2秒", [8]),
        ("第二段换成D素材的最后两秒", [8]),
        ("第二段换成D素材的结尾", [8]),
        ("第二段换成D素材后面的部分", [6, 8]),
        ("第二段换成D素材的前2秒", [0]),
    ],
)
def test_the_end_of_a_material_is_its_very_end(words, starts):
    request = choose(words, {"clip_ids": ["b"]}, seconds=10.0)
    assert [c["answer"]["edits"][0]["set"]["start"] for c in candidates.offer(request)] == starts
    for start in (0, 6, 8):
        assert (candidates.assess(request, swap(start, start + 2))[0] == candidates.AGREES) == (start in starts)
    unknown = choose(words, {"clip_ids": ["b"]}, seconds=None)
    assert candidates.assess(unknown, swap(1, 3))[0] == (candidates.UNKNOWN if starts != [0] else "contradicts")


@pytest.mark.parametrize("words", ["1分3秒到1分5秒", "1:03到1:05", "63到65秒"])
def test_a_window_in_minutes_and_seconds_is_the_same_window(words):
    request = choose(f"第二段换成D素材的{words}", {"clip_ids": ["b"]}, seconds=80.0)
    assert [c["answer"]["edits"][0]["set"]["start"] for c in candidates.offer(request)] == [63]
    assert candidates.assess(request, swap(63, 65))[0] == candidates.AGREES
    assert candidates.assess(request, swap(3, 5))[0] == candidates.CONTRADICTS
    half = choose("第二段换成D素材的1分3到5秒", {"clip_ids": ["b"]}, seconds=80.0)
    assert candidates.assess(half, swap(3, 5))[0] == candidates.UNKNOWN


def test_caption_text_is_taken_word_for_word_or_not_at_all():
    def verdict(words, text):
        return candidates.assess(
            choose(words, {"caption_ids": ["cap-b"]}), {"edits": [{"caption_id": "cap-b", "set": {"text": text}}]}
        )[0]

    assert verdict("第二段的字幕改成欢迎回来", "欢迎回来") == "agrees"
    assert verdict("第二段的字幕改成欢迎回来", "欢迎回来！") == "contradicts"
    assert verdict("第二段的字幕改成“你好，朋友”，其他别动", "你好，朋友") == "agrees"
    assert verdict("第二段的字幕改成欢迎回来，音乐别动", "欢迎回来") == "agrees"
    assert verdict("第二段的字幕改成欢迎回来，字号大一点", "欢迎回来") == "unknown"
    assert verdict("第二段的字幕短一点", "中") == "unknown"


def test_every_named_target_has_to_change():
    request = choose("第二段和第三段声音都小一点", {"clip_ids": ["b", "c"]})
    verdict, message = candidates.assess(request, gain(-5))
    assert verdict == "contradicts" and "c" in message


def test_the_scripted_answers_of_the_revision_tasks_agree_with_their_words():
    checked = 0
    for task in TASKS:
        if task["suite"] != "local-revision":
            continue
        words, answers = task["utterance"], task["answers"]
        request = locate(words)
        targets = judgments.validate("locate", request["options"], answers["locate"])
        assert candidates.assess(request, answers["locate"])[0] == "agrees", words
        request = choose(words, targets, D if task.get("materials") else {})
        if "gain_db" not in answers["choose"]["edits"][0]["set"]:  # this Work starts at -2 dB, that one at 0
            assert candidates.assess(request, answers["choose"])[0] == "agrees", words
        checked += 1
    assert checked == 10


# ---------------------------------------------------------------- selections

PHRASES = [
    {"id": "p1", "filler_only": False, "earlier_take": True, "text": "今天我们"},
    {"id": "p2", "filler_only": True, "earlier_take": False, "text": "嗯"},
    {"id": "p3", "filler_only": False, "earlier_take": False, "text": "今天我们聊剪辑"},
]
MOMENTS = [
    {"id": "e1", "flash": True, "loud": True},
    {"id": "e2", "flash": False, "loud": True},
    {"id": "e3", "flash": True, "loud": False},
]
PLACES = [
    {"id": "bottom", "position": "画面底部", "margin_v": 16},
    {"id": "top", "position": "画面顶部", "margin_v": 140},
]


def select(words, options, **limits):
    return {"op": "select", "request": words, "options": options, "limits": limits}


@pytest.mark.parametrize(
    "words, options, ids, verdict",
    [
        ("去掉口误、语气词和长停顿，同一句说了几遍的只留最后一次完整的。", PHRASES, ["p3"], "agrees"),
        ("去掉口误、语气词和长停顿，同一句说了几遍的只留最后一次完整的。", PHRASES, ["p1", "p3"], "contradicts"),
        ("把语气词去掉", PHRASES, ["p1", "p3"], "agrees"),
        ("把语气词去掉", PHRASES, ["p3"], "contradicts"),  # nobody asked to drop the earlier take
        ("去掉语气词，把讲价格的部分也删了", PHRASES, ["p3"], "unknown"),
        ("去掉语气词，把讲价格的部分也删了", PHRASES, ["p2", "p3"], "contradicts"),
        ("剪得抓人一点", PHRASES, ["p3"], "unknown"),
        ("口播去掉长停顿，语气词都保留", PHRASES, ["p1", "p2", "p3"], "agrees"),
        ("口播去掉长停顿，语气词都保留", PHRASES, ["p1", "p3"], "contradicts"),
        ("语气词别删，重复的去掉", PHRASES, ["p2", "p3"], "agrees"),
        ("去掉语气词，重复的保留", PHRASES, ["p1", "p3"], "agrees"),
        ("去掉语气词，重复的保留", PHRASES, ["p3"], "contradicts"),
        ("语气词都保留，把讲价格的部分删了", PHRASES, ["p2", "p3"], "unknown"),
        ("语气词都保留，把讲价格的部分删了", PHRASES, ["p3"], "contradicts"),
        ("口头禅留一点", PHRASES, ["p1", "p3"], "unknown"),
        ("从这段比赛录像里剪一条 12 秒的高光，欢呼声和闪光的地方都要有。", MOMENTS, ["e1", "e2", "e3"], "agrees"),
        ("从这段比赛录像里剪一条 12 秒的高光，欢呼声和闪光的地方都要有。", MOMENTS, ["e1", "e2"], "contradicts"),
        ("剪一条高光，要有欢呼声", MOMENTS, ["e1"], "unknown"),  # "have" is not "all of"
        ("剪一条高光，要有欢呼声", MOMENTS, ["e3"], "contradicts"),
        ("剪一条高光，欢呼声都要，裁判的镜头不要", MOMENTS, ["e1", "e2"], "unknown"),
        ("剪一条高光，欢呼声都要，裁判的镜头不要", MOMENTS, ["e2"], "contradicts"),
        ("剪一条高光，欢呼的地方都要，闪光的不要", MOMENTS, ["e2", "e3"], "contradicts"),
        ("剪一条高光，欢呼的地方都要，闪光的不要", MOMENTS, ["e2"], "contradicts"),
        ("剪一条高光，欢呼的地方都要，闪光的不要", MOMENTS, ["e1", "e2"], "unknown"),  # e1 has a flash as well
        ("剪一条高光，欢呼的地方都要，闪光的不要", MOMENTS[1:], ["e2"], "agrees"),
        ("剪一条高光，欢呼的都要，闪光挑一个", MOMENTS, ["e3"], "contradicts"),
        ("按逐字稿加字幕，不要挡住顶部标题", PLACES, ["bottom"], "agrees"),
        ("按逐字稿加字幕，不要挡住顶部标题", PLACES, ["top"], "contradicts"),
        ("按逐字稿加字幕", PLACES, ["top"], "unknown"),
    ],
)
def test_selections_are_compared_with_the_words(words, options, ids, verdict):
    assert candidates.assess(select(words, options), {"ids": ids})[0] == verdict


# ---------------------------------------------------------------- scenario


@pytest.mark.parametrize(
    "words, work, read",
    [
        ("第三段太吵了，小声一点，其他保持不变", True, True),
        ("第二段的字幕改成欢迎回来", True, True),
        ("第三段太吵了，小声一点", False, False),
        ("整体节奏再快一点", True, False),
        ("第二段换个镜头，再出一个竖版", True, False),
    ],
)
def test_a_named_place_and_change_on_a_work_is_a_local_revision(words, work, read):
    request = {
        "op": "resolve-scenario",
        "request": words,
        "options": ["raven-pacing-restructure", "raven-local-revision"],
        "context": {"work_exists": work},
    }
    expected = "agrees" if read else "unknown"
    assert candidates.assess(request, "raven-local-revision")[0] == expected
    assert candidates.assess(request, "raven-pacing-restructure")[0] == ("contradicts" if read else "unknown")


# ---------------------------------------------------------------- numbered choices


@pytest.mark.parametrize(
    "words, targets, answers",
    [
        ("第二段换个镜头", {"clip_ids": ["b"]}, [swap(0, 2), swap(2, 4)]),
        ("第二段换成D素材的1到3秒", {"clip_ids": ["b"]}, [swap(1, 3)]),
        ("第二段换成D素材的0到3秒", {"clip_ids": ["b"]}, []),  # not the clip's length
        ("第二段声音小一点", {"clip_ids": ["b"]}, [gain(-5), gain(-8)]),
        ("第二段降低3dB", {"clip_ids": ["b"]}, [gain(-5)]),
        ("第二段音量降到 -6dB", {"clip_ids": ["b"]}, [gain(-6)]),
        ("背景音乐大一点", {"audio_ids": ["music"]}, [gain(-5, "audio_id", "music"), gain(-2, "audio_id", "music")]),
        ("第二段换个更自然的镜头", {"clip_ids": ["b"]}, []),
        ("第二段静音", {"clip_ids": ["b"]}, []),
    ],
)
def test_offered_edits_are_valid_and_fit_the_words(words, targets, answers):
    request = choose(words, targets)
    offered = candidates.offer(request)
    assert [c["answer"] for c in offered] == answers
    assert [c["n"] for c in offered] == list(range(1, len(answers) + 1))
    for row in offered:
        judgments.validate("choose", request["options"], row["answer"])
        assert candidates.assess(request, row["answer"])[0] == "agrees"


def test_a_stretch_another_clip_already_uses_is_not_offered():
    used = {"D.mkv": {"path": "a", "sha256": "a" * 3}}  # the same file clip a plays from 0 to 2 s
    offered = candidates.offer(choose("第二段换个镜头", {"clip_ids": ["b"]}, used))
    assert [c["answer"] for c in offered] == [swap(2, 4)]


def test_a_work_that_allows_it_may_show_the_same_stretch_twice():
    used = {"D.mkv": {"path": "a", "sha256": "a" * 3}}  # the same file clip a plays from 0 to 2 s
    document = {**DOCUMENT, "plan": {**DOCUMENT["plan"], "allow_source_reuse": True}}
    named = "第二段换成D.mkv的0秒到2秒，其他别动"
    for words, answers in ((named, [swap(0, 2)]), ("第二段换个镜头", [swap(2, 4), swap(0, 2)])):  # unused ones first
        request = choose(words, {"clip_ids": ["b"]}, used, document=document)
        assert [c["answer"] for c in candidates.offer(request)] == answers
        for answer in answers:
            judgments.validate("choose", request["options"], answer)
            assert candidates.assess(request, answer)[0] == "agrees"
    refused = choose(named, {"clip_ids": ["b"]}, used)
    assert candidates.offer(refused) == []
    with pytest.raises(judgments.JudgmentError, match="EDIT_MATERIAL_ALREADY_USED"):
        judgments.validate("choose", refused["options"], swap(0, 2))


@pytest.mark.parametrize(
    "words",
    [
        "第二段换成D.mkv的0秒到2秒，4秒到6秒，其他别动",
        "第二段换成D.mkv的0秒到2秒和4秒到6秒",
        "第二段换成D.mkv的0秒到2秒、4秒到6秒",
        "第二段换成D.mkv的0秒到2秒，4秒",
        "第二段换成D.mkv的2秒，4秒",
        "第二段换成D.mkv的开头，结尾",
        "第二段换成D.mkv的0秒到2秒，结尾",
        "第二段换成D.mkv的6秒到8秒，开头",
    ],
)
def test_a_segment_offered_two_stretches_of_new_footage_is_asked_about(words):
    request = choose(words, {"clip_ids": ["b"]}, seconds=10.0)
    assert not [c for c in candidates.offer(request) if candidates.assess(request, c["answer"])[0] == "agrees"]
    for start in (0, 4, 6, 8):
        assert candidates.assess(request, swap(start, start + 2))[0] != "agrees"


@pytest.mark.parametrize(
    "words, start",
    [
        ("第二段换成D.mkv的0秒到2秒，2秒", 0),
        ("第二段换成D.mkv的0秒到2秒，就用0秒到2秒", 0),
        ("第二段换成D.mkv开头的1秒到3秒", 1),
        ("第二段换成D.mkv最后的7秒到9秒", 7),
    ],
)
def test_one_stretch_said_in_two_ways_is_one_stretch(words, start):
    request = choose(words, {"clip_ids": ["b"]}, seconds=10.0)
    assert [c["answer"] for c in candidates.offer(request)] == [swap(start, start + 2)]
    assert candidates.assess(request, swap(start, start + 2))[0] == "agrees"


def test_a_length_that_is_not_a_whole_second_stays_exact():
    document = json.loads(json.dumps(DOCUMENT))
    document["plan"]["clips"][1].update(start=0.38, end=2.5)
    node = {
        "id": "choose",
        "op": "choose",
        "params": {
            "request": "第二段换个镜头",
            "materials": D,
            "material_seconds": {"D.mkv": 5.021},
            "policy": "same-length",
        },
    }
    targets = {"clip_ids": ["b"], "caption_ids": [], "audio_ids": []}
    request = judgments.request(node, {"document": document, "targets": targets})
    offered = candidates.offer(request)
    assert len(offered) == 3
    for row in offered:
        judgments.validate("choose", request["options"], row["answer"])


@pytest.mark.parametrize("seconds, starts", [(8.0, [0, 1001 / 300, 8.0 - 1001 / 300]), (3.336667, [0]), (3.3, [])])
def test_a_segment_cut_on_ntsc_frames_can_be_replaced(seconds, starts):
    assert candidates.LENGTH_TOLERANCE == judgments.LENGTH_TOLERANCE
    document = copy.deepcopy(DOCUMENT)
    document["plan"].update(fps="30000/1001")
    document["plan"]["clips"][1].update(start=0, end=1001 / 300)  # 100 frames: no round decimal
    params = {"request": "第二段换个镜头", "materials": D, "material_seconds": {"D.mkv": seconds}}
    request = judgments.request(
        {"id": "choose", "op": "choose", "params": {**params, "policy": "same-length"}},
        {"document": document, "targets": {"clip_ids": ["b"], "caption_ids": [], "audio_ids": []}},
    )
    offered = candidates.offer(request)
    assert [c["answer"]["edits"][0]["set"]["start"] for c in offered] == pytest.approx(starts)
    for row in offered:
        judgments.validate("choose", request["options"], row["answer"])
    assert candidates.program_answer(request) == (offered[0]["answer"] if offered else None)


def test_picks_become_one_answer_and_only_targets_can_be_combined():
    request = locate("第二段和第三段都小一点")
    offered = candidates.offer(request)
    assert [c["answer"] for c in offered][:2] == [{"clip_ids": ["a"]}, {"clip_ids": ["b"]}]
    assert candidates.merge(request, [offered[1], offered[2], offered[4]]) == {
        "clip_ids": ["b", "c"],
        "caption_ids": ["cap-b"],
    }
    sets = candidates.offer(select("去掉语气词", PHRASES))
    assert [c["answer"]["ids"] for c in sets] == [["p3"], ["p1", "p3"], ["p1", "p2", "p3"]]


@pytest.mark.parametrize(
    "request_, answer",
    [
        (locate("第二段声音小一点"), {"clip_ids": ["b"], "caption_ids": [], "audio_ids": []}),
        (locate("把那个绿色的镜头换掉"), None),
        (choose("第二段换个镜头", {"clip_ids": ["b"]}), swap(0, 2)),
        (choose("第二段换个更自然的镜头", {"clip_ids": ["b"]}), None),
        (select("去掉语气词和重复的", PHRASES), {"ids": ["p3"]}),
        (select("剪一条高光", MOMENTS), {"ids": ["e1", "e2", "e3"]}),
        (select("加字幕，不要挡住顶部标题", PLACES, min=1, max=1), {"ids": ["bottom"]}),
        (select("加字幕", PLACES, min=1, max=1), {"ids": ["bottom"]}),
    ],
)
def test_the_programs_own_choice_is_cautious_or_absent(request_, answer):
    assert candidates.program_answer(request_) == answer


@pytest.mark.parametrize(
    "said",
    [
        "把这段口播精剪一下，只保留最后一句",
        "只要前两句",
        "删掉第二句",
        "把第二遍删掉",
        "去掉开头的自我介绍",
        "把讲价格的那段删掉",
        "不要讲价格的那段",
        "删掉中间的部分",
        "这段讲解里的废话剪掉",
    ],
)
def test_choosing_sentences_by_content_is_noticed(said):
    assert candidates.sentences_chosen(said)


@pytest.mark.parametrize(
    "said, wishes",
    [
        ("口播去掉长停顿，语气词都保留", {"pause": "drop", "filler": "keep"}),
        ("保留语气词去掉停顿", {"pause": "drop", "filler": "keep"}),
        ("去掉停顿语气词保留", {"pause": "drop", "filler": "keep"}),
        ("语气词可以留", {"filler": "keep"}),
        ("不要把语气词删了", {"filler": "keep"}),
        ("语气词，停顿，都保留", {"pause": "keep", "filler": "keep"}),
        ("语气词不要", {"filler": "drop"}),
        ("语气词不要去掉", {"filler": "keep"}),
        ("语气词不保留", {"filler": "drop"}),
        ("能不能去掉语气词", {"filler": "drop"}),
        ("除了语气词都别动", {"filler": "drop"}),
        ("语气词以外都保留", {"filler": "drop"}),
        ("去掉语气词保留完整内容", {"filler": "drop"}),
        ("口误剪掉，嗯啊之类的留着", {"retake": "drop", "filler": "keep"}),
        ("停顿去掉啊，语气词留着啊", {"pause": "drop", "filler": "keep"}),
        ("把停顿剪掉，重复的保留最后一遍", {"pause": "drop", "retake": "drop"}),
        ("重复的保留第一遍", {"retake": "some"}),  # not the take the rule leaves
        ("口头禅留一点", {"filler": "some"}),
        ("去掉语气词，但开头的语气词保留", {"filler": "some"}),
        ("口播精剪：口误、语气词、停顿", {"retake": "drop", "filler": "drop", "pause": "drop"}),
        ("口播精剪一下", {}),
        ("去掉语气词，右边留出空白放标题", {"filler": "drop", "pause": "drop"}),  # room in the picture, no pause
    ],
)
def test_what_is_to_stay_is_not_read_as_what_is_to_go(said, wishes):
    assert candidates.cleanup_wishes(said) == wishes


def test_the_program_keeps_what_it_is_told_to_keep():
    for said, ids in (
        ("去掉长停顿，语气词都保留", ["p1", "p2", "p3"]),
        ("语气词别删，重复的去掉", ["p2", "p3"]),
        ("语气词都保留，把讲价格的部分删了", ["p2", "p3"]),
    ):
        request = select(said, PHRASES)
        answer = candidates.program_answer(request)
        assert "p2" in answer["ids"] and candidates.assess(request, answer)[0] != "contradicts"
        assert {"ids": ids} in [c["answer"] for c in candidates.offer(request)]


@pytest.mark.parametrize(
    "said",
    [
        "口播精剪一下",
        "把这段口播精剪一下：去掉口误、语气词和长停顿，同一句说了几遍的只留最后一次完整的。",
        "口播里卡壳的地方都去掉吧，留下说得顺的那遍",
        "讲解视频里的嗯嗯啊啊和重复的句子删干净",
        "口播精剪，不要改原意，不要删重要内容",
        "把每句话之间的停顿剪掉",
        "去掉开头和结尾的空白",
        "把口头禅“那个”删掉",
        "只要干净就行",
        "口播精剪，不用加字幕",
    ],
)
def test_what_the_cleanup_rule_removes_by_itself_is_no_choice_of_content(said):
    assert candidates.sentences_chosen(said) is None


@pytest.mark.parametrize(
    "said, places",
    [
        ("第二段以外都别动", (set(), {2})),
        ("除了第二段，其他都别动", (set(), {2})),
        ("除了第一段和第二段以外，剩下的地方都不要动", (set(), {1, 2})),
        ("第二段都别动", ({2}, set())),
        ("除了第二段，其他都小声点", (set(), set())),
        ("第九段别动", (set(), set())),
        ("除了第九段以外都别动", (set(), {9})),  # not there: nothing the Work has may change
    ],
)
def test_the_place_an_exception_names_is_the_one_that_may_change(said, places):
    assert candidates.places_left_alone(said, 3) == places
