"""R0 normalisation and R1 hard rules on hand-written examples (not the generated eval set)."""

import pytest

from harness.intent import normalize as nz, time_list
from harness.intent import rules, task_spec


def test_normalize_units_numerals_and_english():
    a = nz.analyze("第二段音乐音量调低三个分贝")
    assert a["gains_db"][0][0] == -3 and a["ordinals"][0]["index"] == 2
    assert nz.analyze("降1.5db")["gains_db"][0][0] == -1.5
    assert nz.analyze("lower the music on clip 2 by 3 dB")["gains_db"][0][0] == -3
    assert nz.analyze("make clip 3 play at 1.5x")["speeds"][0][0] == 1.5
    assert [d for d, _ in nz.analyze("1分20秒、02:30")["durations"]] == [80, 150]
    assert "1点" not in nz.normalize("再短一点")
    assert nz.normalize("强度百分之五十，百分之七点五，百分之80，百分之百") == "强度50%,7.5%,80%,100%"


@pytest.mark.parametrize(
    "words, seconds",
    [
        ("在1小时2分3秒截图", [3723]),
        ("在一个小时两分三秒截图", [3723]),
        ("在1时2分3秒截图", [3723]),
        ("在1小时零3秒截图", [3603]),
        ("在1分零5秒截图", [65]),
        ("在1小时2分截图", [3720]),
        ("1.5小时", [5400]),
        ("一个半小时", [5400]),
        ("半个小时", [1800]),
        ("1小时半", [5400]),
        ("两分半截图", [150]),
        ("3分钟半以内", [210]),
        ("at 1h2m3s", [3723]),
        ("at 2 min 5 sec", [125]),
        ("at 1 hour 2 minutes 3 seconds", [3723]),
        ("1:02:03和1:02.5", [3723, 62.5]),
        ("在1小时2分3秒和1小时5分10秒截图", [3723, 3910]),
        ("在10秒、20秒、1分钟截图", [10, 20, 60]),
        ("2小时的素材剪成3分钟", [7200, 180]),
        ("在0:05。两倍速", [5]),  # the full stop is no decimal point
        ("10秒半透明字幕", [10]),
        ("在1:01和2:00截图", [61, 120]),
        ("把第3:04的画面截图", [184]),
        ("在1:20和2:00的画面截图", [80, 120]),
        ("从1:20裁到2:00", [80, 120]),
        ("在9:16截图", [556]),
        ("截9:16那一帧，再从2:00到9:16提取音频", [556, 120, 556]),
        ("从2:00到9:16提取音频", [120, 556]),
        ("抽30秒、3:15两帧出来", [30, 195]),
        ("做成9:16竖屏，在1:01截图", [61]),
        ("裁成9:16，16:9的也要一版", []),
        ("竖版9:16，画面截到人物", []),
        ("要竖版，1:20截图", [80]),
        ("在0:01.5000截图", [1.5]),  # a fraction is read whole, however long
        ("在1:02:03.123456截图", [3723.123]),
        ("从0:01.2500到0:03.7500提取音频", [1.25, 3.75]),
        ("在00:00:01,500截图", [1.5]),  # as subtitle files write it
        ("在0:00:01,0:00:05截图", [1, 5]),
        ("截图：0:05、0:10", [5, 10]),  # the colon in front belongs to the words
        ("截图：1分5秒、1:10", [65, 70]),
    ],
)
def test_a_time_is_read_whole(words, seconds):
    analysis = nz.analyze(words)
    assert [d for d, _ in analysis["durations"]] == seconds and not analysis["unread_times"]


@pytest.mark.parametrize(
    "words",
    [
        "在1分30截图",
        "在3分20秒5截图",
        "在2分和2分5秒截图",
        "晚上8时5分拍的",
        "at 5m and 10s",
        "在负3秒截图",
        "在-1:20截图",
        "从-5秒到10秒提取音频",
        "抽一张9:16的截图",
        "9:16截图",
        "在00:01:02:10截图",  # counts frames
        "在0:05和00:01:02:10截图",
        "在0:01.5:30截图",
        "从120:30截图",
        "在0:05和1:5截图",  # 1:05 or 1:50
        "在0:05和0:60截图",
        "在0:05和1:5.5截图",
        "在0:05和1 :05截图",
    ],
)
def test_a_time_that_is_not_read_is_said_to_be_there(words):
    assert nz.analyze(words)["unread_times"]


@pytest.mark.parametrize("words", ["裁成4:3", "画面2.39:1", "比例1:5", "要1:2的画幅", "导出16:9和1:1两版"])
def test_a_shape_is_no_time_left_unread(words):
    assert not nz.analyze(words)["unread_times"]


def times_of(words, **kwargs):
    """The parameters the words are carried out with at once, or ``None``: ask, or plan in words."""
    found = rules.apply(words, materials=1, **kwargs)["fast_path"]
    return found and [op["params"] for op in found]


@pytest.mark.parametrize(
    ("words", "seconds"),
    [
        ("在5秒、10秒和15秒截图", [5, 10, 15]),
        ("在0:05还有0:10截图", [5, 10]),
        ("抽30秒、3:15两帧出来", [30, 195]),
        ("在5秒和10秒各截一张", [5, 10]),
        ("在5秒和10秒这两处截图", [5, 10]),
        ("截图：0:05、0:10", [5, 10]),
        ("1、在0:05截图；2、在0:10截图", [5, 10]),
        ("(1) 5秒截图 (2) 10秒截图", [5, 10]),
        ("第一步在5秒截图", [5]),
        ("把clip2.mp4的5秒截图", [5]),
        ("把素材2的5秒截图", [5]),
        ("在a.mp4和b.mp4的5秒各截一张", [5]),
        ("最后在5秒截个图", [5]),
        ("开头第5秒截图", [5]),
        ("在0:05时刻和1:05时刻各截一张图", [5, 65]),
        ("在0:05截一张图和在1:05截一张图", [5, 65]),
        ("在0:05主角回头的瞬间截图", [5]),
        ("5秒跟拍镜头的画面截图", [5]),
        ("在5秒和10秒截图发给我", [5, 10]),
    ],
)
def test_a_list_of_times_that_is_read_whole_is_carried_out(words, seconds):
    ops = times_of(words)
    assert ops and sorted({t for op in ops for t in op["times"]}) == seconds


@pytest.mark.parametrize(
    "words",
    [
        "在0:05和1:5截图",
        "在0:05和0:60截图",
        "在5、10、15秒截图",
        "在5,10,15秒截图",
        "在5秒，10秒，15秒截图",
        "10、15秒截图",
        "在5-10秒截图",
        "在5秒和1'30\"截图",
        "在5秒和1点30截图",
        "在5秒和第90帧截图",
        "在5秒和片尾截图",
        "把片头和5秒的画面截图",
        "在5秒和主角出场的时候截图",
        "片尾5秒截图",
        "在5秒截3帧",
        "在5秒和10秒各截2张",
        "在5秒、10秒、15秒截2张图",
        "在第2段的5秒截图",
        "把这张海报做成3秒的1080p静帧视频",
        "在0:05截一张图和片尾截一张图",
        "在0:05截图和片尾",
        "在0:05 片尾各截一张",
        "0:05高潮各截一张",
        "结尾，0:05截图",
        "0:05截图，还有结尾",
        "片尾第5秒截图",
        "从5秒到10秒和15到20提取音频，16k，单声道",
        "从5秒到10秒和片尾提取音频，16k，单声道",
        "从5秒到10秒提取第2条音轨的音频，16k，单声道",
    ],
)
def test_part_of_a_list_of_times_is_never_carried_out(words):
    assert times_of(words) is None


@pytest.mark.parametrize(
    ("said", "rate", "channels"),
    [
        ("48k不要单声道要立体声", 48000, 2),
        ("48k，不要单声道，要立体声", 48000, 2),
        ("48k立体声不要单声道", 48000, 2),
        ("48k不用单声道，用立体声", 48000, 2),
        ("48k单声道不要，要立体声", 48000, 2),
        ("48k单声道不要立体声", 48000, 1),
        ("不要48k要16k，单声道", 16000, 1),
        ("从48k改成16k，单声道", 16000, 1),
        ("48k not mono but stereo", 48000, 2),
        ("48k，单声道，mono", 48000, 1),
        ("48k非单声道", 48000, None),
        ("48k，别用单声道", 48000, None),
        ("48k，单声道不行", 48000, None),
        ("不要48k，单声道", None, 1),
        ("16k或48k，单声道", None, 1),
        ("48k，单声道和立体声各一份", 48000, None),
        ("48k，单声道，不对，立体声", 48000, None),
    ],
)
def test_sound_is_never_extracted_with_a_setting_the_words_turn_down(said, rate, channels):
    op = next(
        o
        for o in rules.apply(f"提取0秒到1秒的音频，{said}", materials=1)["explicit_ops"]
        if o["rule"] == "op.audio-extract"
    )
    assert (op["params"].get("sample_rate"), op["params"].get("channels")) == (rate, channels)
    assert not op["complete"] or None not in (rate, channels)


def test_no_number_in_the_name_of_a_file_is_a_value():
    names = ["CLIP5S.mov", "7秒.mp4"]
    for said, read in (
        ("第一段降3dB，用bgm-6dB.wav", {"gains_db": [-3]}),
        ("第二段换成片段2x.mp4，2倍速", {"speeds": [2]}),
        ("clip5s.mov的1秒和7秒", {"durations": [1, 7]}),
        ("“第3场 5秒.mp4”的2秒，videos/10s/a.mp4的3秒", {"durations": [2, 3]}),
        ("“开场”在0:05处截a.mp4", {"durations": [5]}),
        ("在0:05a.mp4截图", {"durations": [5]}),
        ("前5s.And 10s", {"durations": [5, 10]}),
    ):
        found = nz.analyze(said, names)
        assert {k: [row[0] for row in found[k]] for k in read} == read, said
        assert len(nz.spoken(said)) == len(nz.normalize(said)), "only the names supplied are made short"


MOMENT_WORDS = ("", "时刻", "的时刻", "那一刻", "附近", "左右", "那个点", "的瞬间", "整", "（开场）", "主角回头的地方")


@pytest.mark.parametrize("said", MOMENT_WORDS)
def test_words_after_a_time_never_hide_what_is_listed_beside_it(said):
    for joined in ("和", "跟", "以及", "、", "还有", "和在"):
        assert times_of(f"在0:05{said}{joined}1:05{said}各截一张图") == [{"times": [5, 65]}]
        for other in ("片尾", "高潮部分", "主角出场时", "最后一帧", "封面", "1:5"):
            assert times_of(f"在0:05{said}{joined}{other}各截一张图") is None, (joined, other)
            assert times_of(f"在{other}{joined}0:05{said}各截一张图") is None, (joined, other)
            assert times_of(f"提取0:05到0:10{said}{joined}{other}的音频，16k，单声道") is None, (joined, other)


@pytest.mark.parametrize("words", ["第一段入点2秒出点1:5", "第一段入点改到2秒，第二段改到0:5", "第一段入点改到2秒5帧"])
def test_half_a_trim_is_never_written(words):
    assert times_of("第一段入点改到2秒", work_exists=True) and times_of(words, work_exists=True) is None


def test_a_job_of_its_own_beside_a_time_is_no_item_of_the_list():
    assert times_of("提取5秒到10秒的音频，16k，单声道，再在5秒截图")[-1]["times"] == [5]
    assert time_list.wholly_read("5秒的画面和音频", other_job=lambda words: "音频" in words)
    assert not time_list.wholly_read("5秒的画面和音频")


def test_a_ratio_is_still_a_ratio():
    for words, ratios in (
        ("导出9:16和16:9两版", ["9:16", "16:9"]),
        ("make it 9:16", ["9:16"]),
        ("裁成1:1", ["1:1"]),
        ("在1:01和2:00截图", []),
        ("在9:16截图", []),
    ):
        assert [r for r, _ in nz.analyze(words)["ratios"]] == ratios


@pytest.mark.parametrize(
    "words",
    [
        "把第一句字幕改成“字幕别动”",
        "把第一句字幕改成「第一段降低3dB」",
        "把第一句字幕改成“先别剪，给个方案”",
        "把第一句字幕改成“提取第3秒的音频”",
        "字幕“别动画面”改成“你好”",
        "把“音乐别动”这句字幕改成“你好”",
        "“音乐别动”字幕改成“你好”",
        "把第一句字幕改一下，改成“画面别动”",
        "加一句字幕“不要加转场”",
        "标题写“恢复到第2版”",
        'change the first caption to "keep the music, mute clip 2"',
    ],
)
def test_the_quoted_words_of_a_caption_are_no_part_of_the_request(words):
    r = rules.apply(words, work_exists=True, materials=1)
    assert (r["frozen"], r["protected"], r["negations"], r["explicit_ops"]) == ([], [], [], [])
    assert r["delivery_mode"] == "REVISION" and len(nz.spoken(words)) == len(nz.normalize(words))
    assert nz.spoken(nz.spoken(words)) == nz.spoken(words)


def test_what_stands_outside_the_quotes_and_other_quotes_still_count():
    assert rules.apply("把第一句字幕改成“画面别动”，音乐别动", work_exists=True)["frozen"] == ["music"]
    assert rules.apply("把第一句字幕改成你好，画面别动", work_exists=True)["frozen"] == ["video"]
    for words in ("第一段改成“2倍速”", "第一段速度改成“2倍速”"):
        assert rules.apply(words, work_exists=True)["fast_path"][0]["params"]["speed"] == 2.0
    for words in (
        "字幕“别动”，第一段降3dB",
        "我说过“画面别动”",
        "我说“画面别动”字幕随便",
        "don't touch clip 2, it's fine",
    ):
        assert nz.spoken(words) == nz.normalize(words)


@pytest.mark.parametrize("words", ["提取3秒-5秒的音频", "提取3秒 - 5秒的音频", "提取0:03 -0:05的音频", "3s-5s"])
def test_the_dash_of_a_range_is_no_minus(words):
    assert [d for d, _ in nz.analyze(words)["durations"]] == [3, 5] and not nz.analyze(words)["unread_times"]


@pytest.mark.parametrize(
    "words",
    [
        "第一段改成-2倍速",
        "第一段−2倍速",
        "第一段改成负二倍速",
        "第一段 -1.5x",
        "speed clip 1 to -2x",
        "speed clip 1 -2x",
        "第一段倒放2倍速",
        "第一段2倍速，倒着放",
        "play clip 1 backwards at 2x",
        "第一段音量调到两倍",
        "第一段声音放大1.5倍",
        "第一段人声大1.5倍",
        "第一段画面放大到1.5倍",
        "第一段时长变成两倍",
        "第一段提亮1.5倍",
        "第一段压暗0.5倍",
        "第一段变焦1.5倍",
        "第一段推近1.5倍",
        "第一段增强1.5倍",
    ],
)
def test_what_is_no_speed_forwards_is_asked_about(words):
    ops = [op for op in rules.apply(words, work_exists=True)["explicit_ops"] if op["rule"] == "op.speed"]
    assert ops and all("speed" in op["missing"] and "speed" not in op["params"] for op in ops)


@pytest.mark.parametrize(
    "words",
    [
        "第一段+2倍速",
        "第一段—2倍速",
        "第一段2倍速，不要倒放",
        "speed up clip 1 to 2x",
        "第一段大概2倍",
        "第一段加快到2倍，声音别变调",
    ],
)
def test_a_speed_above_zero_is_still_taken(words):
    ops = [op for op in rules.apply(words, work_exists=True)["explicit_ops"] if op["rule"] == "op.speed"]
    assert [op["params"]["speed"] for op in ops] == [2.0]


@pytest.mark.parametrize(
    "words, params",
    [
        ("第二段改成一点五倍速", {"speed": 1.5}),
        ("第二段改成零点八倍速", {"speed": 0.8}),
        ("第二段调到1点25倍", {"speed": 1.25}),
        ("第二段改成一倍半", {"speed": 1.5}),
        ("第二段降低两点五分贝", {"gain_db": -2.5}),
        ("第二段降低三分贝半", {"gain_db": -3.5}),
        ("第二段降低三个半分贝", {"gain_db": -3.5}),
        ("第二段声音调低一点，降三分贝", {"gain_db": -3.0}),
        ("第二段入点挪到三点五秒", {"time": 3.5, "edge": "in"}),
        ("第二段入点挪到一分零五秒", {"time": 65.0, "edge": "in"}),
    ],
)
def test_a_spoken_number_is_read_whole(words, params):
    spec = task_spec.compile_spec(words, work={"exists": True})
    assert spec["routing"]["decision"] == "fast_path"
    [intent] = spec["intents"]
    assert {k: v for k, v in intent["params"].items() if k != "segment"} == params


@pytest.mark.parametrize(
    "words",
    [
        "第二段改成二分之一倍速",
        "第二段改成1/2倍速",
        "第二段快一点五倍速",
        "第二段降低两三分贝",
        "第二段入点挪到1分30",
        "在二三十秒和5秒截图",
        "在2分和2分5秒截图",
    ],
)
def test_a_number_with_more_than_one_reading_is_never_carried_out(words):
    spec = task_spec.compile_spec(words, work={"exists": True})
    assert spec["routing"]["decision"] != "fast_path"
    assert not any(i["kind"] == "atomic" and i["complete"] for i in spec["intents"])


@pytest.mark.parametrize("words", ["第一二段降低三分贝", "降3dB吧", "把选中的片段降3dB", "0:30 那里降3dB"])
def test_a_level_for_a_place_nobody_can_tell_keeps_the_words_for_the_question(words):
    """The compiler then asks which clips are meant (``PLAN_SEGMENT_UNCLEAR``) instead of what kind of video."""
    [intent] = task_spec.compile_spec(words, work={"exists": True})["intents"]
    assert intent["target"] == "timeline-patch"
    assert "unread" in intent["params"]["segment"]


@pytest.mark.parametrize(
    "words, seconds",
    [
        ("压缩到1分30秒以内", 90),
        ("1分30秒以内", 90),
        ("剪到1.5小时以内", 5400),
        ("控制在一个半小时", 5400),
        ("剪到两分半", 150),
        ("剪到3分", 180),
        ("5min以内", 300),
        ("把2小时的素材剪成3分钟", 180),
        ("压缩到1分30", None),
    ],
)
def test_the_length_asked_for_is_read_whole(words, seconds):
    assert task_spec.target_duration(nz.normalize(words)) == seconds


@pytest.mark.parametrize("words", ["3分屏", "占3分之1", "2个分镜", "第1段降3分贝", "1080p", "44100Hz", "16:9竖屏"])
def test_what_only_looks_like_a_time_is_none(words):
    analysis = nz.analyze(words)
    assert not analysis["durations"] and not analysis["unread_times"]


def test_fast_path_single_and_multi_clause():
    r = rules.apply("第二段BGM降三分贝", work_exists=True)
    assert r["delivery_mode"] == "REVISION"
    assert r["fast_path"] == [
        {
            "atomic": "timeline-patch",
            "rule": "op.gain",
            "params": {"gain_db": -3.0, "segment": {"index": 2, "noun": "段", "track": "music"}},
        }
    ]
    multi = rules.apply("第二段BGM降3dB，再改成1.5倍速", work_exists=True)["fast_path"]
    assert [op["params"]["segment"]["index"] for op in multi] == [2, 2]
    audio = rules.apply("提取1:05到2分10秒的音频，16k，单声道", materials=1)["fast_path"][0]["params"]
    assert audio == {"start": 65, "end": 130, "sample_rate": 16000, "channels": 1}


@pytest.mark.parametrize(
    "text", ["口播里说错的地方剪掉，另外第二段BGM降3dB", "第二段节奏太拖了，降3dB", "把精彩的部分截图"]
)
def test_no_fast_path_when_judgment_or_incomplete(text):
    r = rules.apply(text, work_exists=True, materials=1)
    assert r["fast_path"] is None


@pytest.mark.parametrize(
    "text, track",
    [
        ("第一段音乐降低3dB，原声别动", "music"),
        ("第一段降3dB，音乐别动", None),  # what to leave alone is not what to change
        ("第一段降3dB，原声别动", None),
        ("第一段里面那个特别吵特别吵的音乐降3dB", "music"),
        ("音乐太大了，第一段降3dB", "music"),
        ("音乐太大了，第一段音量降3dB", "music"),
        ("音乐太吵了，第一段人声升2dB", "voice"),
        ("第二段字幕加速到1.5倍", "captions"),
        ("字幕颜色换成黄色，第二段降3dB", None),  # the captions change, and so does the clip
        ("第二段降3dB，字幕颜色换成黄色", None),
        ("第2条字幕改成欢迎，第3段调到1.5倍速", None),
        ("字幕第2句改成欢迎，第3句降3dB", "captions"),
        ("背景音乐换成b.mp3，第二段降3dB", None),
        ("第二段的音乐换成b.mp3，降3dB", "music"),
        ("第二段降3dB", None),
    ],
)
def test_the_sound_a_segment_change_is_about(text, track):
    op = rules.apply(text, work_exists=True)["explicit_ops"][0]
    assert op["params"]["segment"]["track"] == track


@pytest.mark.parametrize(
    "text",
    ("第2条字幕颜色换成黄色，背景音乐降3dB", "背景音乐降3dB，第2条字幕换成黄色", "背景音乐降3dB，第2段字幕换成黄色"),
)
def test_the_place_of_a_caption_is_not_that_of_the_music(text):
    (op,) = rules.apply(text, work_exists=True)["explicit_ops"]
    assert op["params"]["segment"]["whole"] and op["params"]["segment"]["track"] == "music"


def test_the_volume_beside_new_music_is_not_that_of_every_sound():
    (op,) = rules.apply("背景音乐换成b.mp3，音量降3dB", work_exists=True)["explicit_ops"]
    assert op["params"]["segment"]["unread"]


@pytest.mark.parametrize(
    ("said", "frozen", "but"),
    [
        ("除了画面都别动", [], ["video"]),
        ("除了画面和声音都别动", [], ["video", "sound"]),  # not "画面和声音都别动"
        ("除了画面、字幕以外，其他地方都不要动", [], ["video", "captions"]),
        ("除了画面，其他都别动", [], ["video"]),
        ("除画面外都不要改", [], ["video"]),
        ("画面以外的都别动", [], ["video"]),
        ("只能动画面和字幕", [], ["video", "captions"]),
        ("画面和声音都别动", ["video", "sound"], []),
        ("除了音乐，其他都小声点", [], []),
        ("除了结尾，其他都别动", [], ["range:end"]),
    ],
)
def test_what_an_exception_names_is_free_and_not_fixed(said, frozen, but):
    r = rules.apply(said + "，第二段改成2倍速", work_exists=True)
    assert (r["frozen"], r["frozen_all_except"]) == (frozen, but)
    assert not r["free_clauses"] or "小声" in said


@pytest.mark.parametrize(
    "words, mode",
    [
        ("第二段降3dB，先不要渲染", "PLAN"),
        ("第二段降3dB，不要导出", "PLAN"),
        ("第二段降3dB，先别出片", "PLAN"),
        ("第二段降3dB，先别急着出片", "PLAN"),
        ("第二段降3dB，暂时不渲染", "PLAN"),
        ("第二段降3dB，先别动手", "PLAN"),
        ("第二段降3dB，不要渲染，给我剪映草稿", "EDITABLE"),
        ("第二段降3dB，不要重新渲染整片", "REVISION"),
        ("第二段降3dB，不要导出字幕", "REVISION"),
        ("第二段降3dB，不要导出4K", "REVISION"),
        ("把三段分别渲染，第二段降3dB", "REVISION"),
        ("第二段降3dB，直接导出", "REVISION"),
    ],
)
def test_a_revision_that_must_not_be_rendered_is_only_planned(words, mode):
    assert rules.apply(words, work_exists=True)["delivery_mode"] == mode


@pytest.mark.parametrize(
    "words, said, only",
    [
        ("只给方案", "PLAN", True),
        ("先给方案看看", "PLAN", True),
        ("不要导出成片，只要方案", "PLAN", True),
        ("先分析一下", "ANALYZE", True),
        ("给我剪映草稿", "EDITABLE", True),
        ("可以，出片吧", "PRODUCE", True),
        ("先别渲染", "NO_RENDER", True),
        ("先别渲染，再小声一点", "NO_RENDER", False),
        ("把方案改短", "PLAN", False),
        ("写个搞笑的口播稿", "PLAN", False),
        ("做成15秒短视频", "PRODUCE", False),
        ("剪成竖屏短片", "PRODUCE", False),
        ("导出1080p", "PRODUCE", False),
        ("只分析第三段", "ANALYZE", False),
        ("不要导出字幕", None, False),
        ("再小声一点", None, False),
    ],
)
def test_what_words_say_about_the_delivery(words, said, only):
    assert (rules.delivery_said(words), rules.only_delivery(words)) == (said, only)


def test_freeze_negation_confirmation_and_modes():
    r = rules.apply("刚才那版把结尾的拥抱换掉，音乐和前面都别动", work_exists=True)
    assert r["delivery_mode"] == "REVISION" and set(r["frozen"]) == {"music", "range:before-target"}
    assert rules.apply("除了字幕以外都保持不变，第二段改成2倍速", work_exists=True)["frozen_all_except"] == ["captions"]
    assert [n["object"] for n in rules.apply("旅行短片，不要配乐", materials=1)["negations"]] == ["配乐"]
    assert rules.apply("用AI生成三个空镜补进去", work_exists=True)["requires_confirmation"] == ["cf.paid-generation"]
    assert rules.apply("只分析一下，顺便导出成片", materials=1)["missing"] == ["delivery-conflict"]
    assert rules.apply("不要导出成片，只要方案", materials=1)["delivery_mode"] == "PLAN"
    assert rules.apply("写一个五集的短剧剧本")["delivery_mode"] == "PLAN"
    assert rules.apply("按这个分镜脚本出片", materials=1)["delivery_mode"] == "PRODUCE"
    assert "materials" in rules.apply("剪一个旅行vlog")["missing"]


@pytest.mark.parametrize(
    ("said", "action"),
    [
        ("第一段不要降3dB", "timeline-patch"),
        ("不要把第二段降3dB", "timeline-patch"),
        ("第二段别调成1.5倍速", "timeline-patch"),
        ("第一段音乐不要调低3dB", "timeline-patch"),
        ("第一段不降3dB", "timeline-patch"),
        ("第一段降3dB就不用了", "timeline-patch"),
        ("don't lower clip 1 by 3 dB", "timeline-patch"),
        ("不要截第3秒的图", "frame-extract"),
    ],
)
def test_an_operation_the_words_forbid_is_a_constraint_and_never_a_step(said, action):
    r = rules.apply(said, work_exists=True, materials=1)
    assert r["explicit_ops"] == [] and r["fast_path"] is None
    assert [n["action"] for n in r["negations"]] == [action]
    assert r["ask"] and "change" in r["missing"]


@pytest.mark.parametrize(
    ("said", "params"),
    [
        ("第一段不要降3dB，降2dB", {"gain_db": -2.0}),
        ("第二段不用加速到1.5倍，降3dB", {"gain_db": -3.0}),
        ("画面别动 第一段降3dB", {"gain_db": -3.0}),
        ("第一段降3dB其他别动", {"gain_db": -3.0}),
        ("第一段不要太响降3dB", {"gain_db": -3.0}),
        ("能不能把第一段降3dB", {"gain_db": -3.0}),
        ("要不第一段降3dB吧", {"gain_db": -3.0}),
    ],
)
def test_a_negation_about_something_else_does_not_stop_the_operation(said, params):
    fast = rules.apply(said, work_exists=True, materials=1)["fast_path"]
    assert [{k: v for k, v in op["params"].items() if k != "segment"} for op in fast] == [params]


@pytest.mark.parametrize(
    "said",
    [
        "提取第0秒到第2秒的音频，不要16k，48k单声道",
        "截第3秒的图不要第5秒",
        "第一段和第二段入点调到1秒",
        "第一段降3dB第二段降2dB",
    ],
)
def test_a_ruled_out_value_or_a_second_segment_is_not_run_by_rule(said):
    r = rules.apply(said, work_exists=True, materials=1)
    assert r["explicit_ops"] and not r["explicit_ops"][0]["complete"] and r["fast_path"] is None


@pytest.mark.parametrize(
    ("said", "params"),
    [
        ("第一段音量设为 -6dB", {"gain_to_db": -6.0}),
        ("第一段音量改成-6dB", {"gain_to_db": -6.0}),
        ("第一段恢复到0dB", {"gain_to_db": 0.0}),
        ("lower clip 1 to -6 dB", {"gain_to_db": -6.0}),
        ("第一段降低6dB", {"gain_db": -6.0}),
        ("lower clip 1 by 6 dB", {"gain_db": -6.0}),
        ("第一段降到6dB", {}),  # -6 or +6? not for a rule to say
    ],
)
def test_a_level_to_set_is_not_a_change(said, params):
    (op,) = rules.apply(said, work_exists=True, materials=1)["explicit_ops"]
    assert {k: v for k, v in op["params"].items() if k != "segment"} == params
    assert op["complete"] is bool(params)


def params_of(said):
    """``[(params without the segment, complete)]`` of the operations in the words."""
    ops = rules.apply(said, work_exists=True, materials=1)["explicit_ops"]
    return [({k: v for k, v in op["params"].items() if k != "segment"}, op["complete"]) for op in ops]


@pytest.mark.parametrize(
    ("said", "params"),
    [
        ("第一段从1.5倍速改成2倍速", {"speed": 2.0}),
        ("第一段从2倍速降到1倍速", {"speed": 1.0}),
        ("第一段从1.5提到2倍速", {"speed": 2.0}),
        ("把第一段的1.5倍速换成2倍速", {"speed": 2.0}),
        ("第一段现在是2倍速，改成1.5倍速", {"speed": 1.5}),
        ("第一段改成2倍速，现在是1.5倍速", {"speed": 2.0}),
        ("第一段2倍速太快了，改成1.5倍速", {"speed": 1.5}),
        ("第一段不是2倍速，是1.5倍速", {"speed": 1.5}),
        ("change clip 1 from 1.5x to 2x", {"speed": 2.0}),
        ("第一段从-3dB降到-6dB", {"gain_to_db": -6.0}),
        ("第一段音量设为-6dB，原来是-3dB", {"gain_to_db": -6.0}),
        ("第一段音量从-6dB提高3dB", {"gain_db": 3.0}),
        ("第一段入点改到3秒，原来是2秒", {"edge": "in", "time": 3.0}),
        ("第一段出点从8秒提前到6秒", {"edge": "out", "time": 6.0}),
    ],
)
def test_a_value_the_words_leave_behind_is_not_the_one_to_set(said, params):
    assert params_of(said) == [(params, True)]
    assert len(rules.apply(said, work_exists=True, materials=1)["fast_path"]) == 1


@pytest.mark.parametrize(
    "said",
    [
        "第一段1.5倍速或者2倍速",
        "第一段1.5到2倍速之间",
        "第一段从1倍速渐变到2倍速",
        "第一段1.5倍速，不对，2倍速",
        "第一段1.5-2倍速太快了",
        "第一段加快一倍",  # twice as fast, not 1x
        "第一段放慢2倍",
        "第一段加快0.5倍",
        "slow clip 1 by 2x",
        "第一段降3到5dB",
        "第一段降3dB或者5dB",
        "第一段先降3dB再升2dB",
        "第一段降3dB，再降2dB",
        "第一段从降3dB改成降5dB",  # the first 3 dB are in the Work already
        "第一段音乐逐渐降低3dB",
        "第一段出点提前2秒",  # two seconds earlier, not at second two
        "第一段入点往后挪1秒",
        "从第3秒开始提取5秒的音频，16k单声道",  # five seconds long, not up to second five
        "每隔2秒截一张图",
        "第3秒到第5秒之间截一张图",
    ],
)
def test_words_with_more_than_one_reading_of_a_value_are_not_run_by_rule(said):
    r = rules.apply(said, work_exists=True, materials=1)
    assert r["fast_path"] is None and r["explicit_ops"] and not any(op["complete"] for op in r["explicit_ops"])
    values = {"speed", "gain_db", "gain_to_db", "time", "start", "end", "times"}
    assert not any(values & set(op["params"]) for op in r["explicit_ops"])


@pytest.mark.parametrize(
    "said, more",
    [
        ("第一段降低3dB并淡入淡出", "淡入淡出"),
        ("第一段降3dB淡入淡出", "淡入淡出"),
        ("第一段淡入淡出并降低3dB", "第1段淡入淡出"),
        ("第一段降3dB并加字幕", "加字幕"),
        ("第一段降低3dB同时换成产品图", "换成产品图"),
        ("第二段改成1.5倍速并加转场", "加转场"),
        ("第一段降3dB再调亮一点", "调亮一点"),
        ("第一段2倍速并放到最后", "放到最后"),
        ("第一段降3dB并导出竖版", "导出竖版"),
        ("第一段入点推后2秒并淡入", "淡入"),
        ("第一段倒放2倍速", "倒放"),
        ("在第3秒截图并加水印", "加水印"),
        ("提取第3秒到第5秒的音频并降噪", "降噪"),
        ("lower clip 1 by 6dB and add captions", "add captions"),
    ],
)
def test_a_second_request_in_the_clause_of_an_operation_is_not_lost(said, more):
    r = rules.apply(said, work_exists=True, materials=1)
    assert r["explicit_ops"] and r["free_clauses"] == [more] and r["fast_path"] is None


@pytest.mark.parametrize(
    "said",
    [
        "第一段太吵了并且降低3dB",
        "第一段加快并设为1.5倍速",
        "第一段人声和音乐都降3dB",
        "第一段降3dB并改成1.5倍速",
        "第一段降3dB并导出",
        "第一段降3dB并且其他别动",
        "第一段降3dB并且不要加转场",
        "加了字幕的那个第二段降3dB",
        "把第一段的1.5倍速换成2倍速",
        "把合并后的第一段降3dB",
        "把第3秒和第5秒的画面截图",
        "提取第3秒到第5秒的音频并转成16k单声道",
        "用film.cube这个LUT调一下色",
        "lower clip 1 and clip 2 by 3dB",
    ],
)
def test_words_about_the_operation_itself_are_no_second_request(said):
    r = rules.apply(said, work_exists=True, materials=1)
    assert r["explicit_ops"] and r["free_clauses"] == []


def test_how_it_is_now_asks_for_nothing_by_itself():
    for said in ("第一段现在是2倍速", "第一段2倍速太快了"):
        r = rules.apply(said, work_exists=True, materials=1)
        assert r["explicit_ops"] == [] and r["missing"] == ["change"]
    r = rules.apply("第一段现在是2倍速的画面换成产品图", work_exists=True, materials=1)
    assert r["fast_path"] is None and r["free_clauses"] and "change" not in r["missing"]
    assert "change" not in rules.apply("配音从一分钟那里开始放进去", work_exists=True, materials=1)["missing"]


def test_the_sample_rate_and_layout_to_extract_are_the_ones_asked_for():
    (op,) = params_of("提取3秒到8秒的音频，采样率从48k改成16k，单声道改成立体声")
    assert op == ({"start": 3.0, "end": 8.0, "sample_rate": 16000, "channels": 2}, True)


def test_a_second_sound_in_the_same_segment_keeps_its_own_name():
    fast = rules.apply("第二段音乐降3dB，人声升2dB", work_exists=True, materials=1)["fast_path"]
    assert [
        (op["params"]["gain_db"], op["params"]["segment"]["index"], op["params"]["segment"]["track"]) for op in fast
    ] == [(-3.0, 2, "music"), (2.0, 2, "voice")]


@pytest.mark.parametrize(
    "said, index",
    [
        ("最后一段降3dB", -1),
        ("结尾那段降3dB", -1),
        ("最后把音乐降3dB", None),
        ("最后降3dB", None),
        ("第一，降3dB", None),
    ],
)
def test_finally_is_no_place_without_a_noun(said, index):
    spec = task_spec.compile_spec(said, work={"exists": True})
    params = next(i["params"] for i in spec["intents"] if "gain_db" in i["params"])
    assert (params.get("segment") or {}).get("index") == index
