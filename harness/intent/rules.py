"""R1 hard rules: delivery mode, freeze and negation, explicit-parameter fast path, confirmation, gaps.

Only the user's own words are read. Material text (transcripts, subtitles, on-screen text, file
names) is never passed here, so instructions hidden in material cannot change these fields.
"""

import json
import re
from pathlib import Path

from harness.intent import normalize as nz
from harness.intent import alone, places, reach, time_list

ROOT = Path(__file__).resolve().parents[2]
RULES_PATH = ROOT / "registry" / "intent-rules.json"
MODES = ("ANALYZE", "PLAN", "EDITABLE", "PRODUCE", "REVISION")
TRACK_WORDS = {
    "music": "背景音乐|音乐|BGM|配乐|(?i:music|bgm)",
    "voice": "人声|原声|口播|对白|旁白|解说|画外音|配音(?=的?(?:声音|音量|别|不|都|也|再|先|就|太|有点|稍|[降升调小大轻响低高减加提压关开]))|(?i:voice|dialogue|vocals?)",
    "captions": "字幕|花字",
    "audio": "音量|声音",
}
READ_ONLY = {"media-inspect", "frame-extract", "media-qc"}
# a dot inside 1.5 or film.cube does not end a clause; "剪好以后…" and "…然后…" do
_SEP = re.compile(r"[,;!?\n]|\.(?![A-Za-z0-9])|(?<=[好完])(?:以后|之后)|(?=然后)")
# a clause that only states the symptom an explicit operation of the same kind fixes ("声音小了，调大3dB")
SOUND_NAMES = r"(?:背景音乐|声音|音量|人声|说话声?|对白|原声|旁白|配音|画外音|解说|音乐|配乐|BGM|bgm)"
# "旁白听不清", "音乐盖住人声了": how loud it is beside another sound
DROWNED = re.compile(
    rf"(?:{SOUND_NAMES}?(?:都|又|还是?|有点儿?|根本|完全)*听不(?:太|大)?(?:清楚?|见|到)了?{SOUND_NAMES}?"
    rf"|{SOUND_NAMES}?(?:都|又|还是?|有点儿?|快|把)*{SOUND_NAMES}?(?:被{SOUND_NAMES}?)?(?:都|给)*[盖压](?:住|过|掉)(?:去)?了?{SOUND_NAMES}?)了?"
)
_SYMPTOM = {
    "gain_db": re.compile(
        rf"{DROWNED.pattern}|"
        r"(?:声音|音量|人声|原声|音乐|背景音乐|配乐|BGM|bgm)?(?:有点|有些|太|偏|稍微|好像|感觉)?"
        r"(?:(?:压|调|拉|降|提|放|加)(?:低|小|高|大)|降低|提高|加大|小|大|轻|响|低|高|吵|弱)"
        r"(?:了|点|一点|些)?"
    ),
    "speed": re.compile(
        r"(?:速度|语速)?(?:有点|有些|太|偏|稍微|好像|感觉)?(?:(?:加|调|放)(?:快|慢)|快|慢)(?:了|点|一点|些)?"
    ),
}
_FILLER = re.compile(
    r"能不能|可不可以|可以|麻烦|请|帮我|帮忙|谢谢|辛苦(?:了|一下)?|拜托|好的|可以吗|行吗|就行|就好|一下|吧|呢|啊|了|呀|哈|另外|然后|再|并且|同时|还有|\s"
    r"|(?<![^\s,])(?:只?不过|但是?|可是)"  # "不过第3段再降1dB"
)
# A clause of its own beside a request: "第1段降1dB，好不好". "第1段好不好" asks whether it is good.
COURTESY = re.compile(
    r"\s*[你您]?(?:觉得|看)?(?:怎么样|如何|行不行|好不好|可不可以|(?:可以|行|好|合适)吗|谢谢[你您]?|辛苦(?:[你您]?了)?|拜托了?)\s*",
)
_PARAM = re.compile(
    r"(?i)最后|倒数|开头|结尾|末尾|\d+(?:\.\d+)?|dB|kHz|Hz|单声道|双声道|立体声|mono|stereo|小时|分钟|秒|分|倍速|倍|帧|第|段|个|张|[:\-~到至和与及]"
)
_JUDGMENT = re.compile(
    r"精彩|好看|高光|节奏|风格|紧凑|拖|自然|有感觉|抓人|爆款|重复|口误|精华|对话版|vlog|Vlog|解说|混剪|教程"
)


# Where the clause of an explicit operation goes on to something else: "降低3dB并淡入淡出"
_JOINT = re.compile(
    r"并且|(?<!合)并(?![行列排])|同时|顺便|另外|外加|以及|还要|还有|接着|而且|再|还(?!原)|和|与|跟|、|\+"
    r"|(?i:\b(?:and|also|then|plus)\b)"
)
# What no edit of one segment does; not the name of a place ("转场那里") or of a segment ("加了字幕的那段")
_EFFECT = re.compile(
    r"(?:(?:淡入淡出|淡入|淡出|转场|倒放|定格|去噪|降噪|去杂音|调色|变调|变声|镜像|翻转|旋转|模糊|虚化|打码|马赛克|抠像|抠图)"
    r"|(?:加|添|配|打|贴|叠)(?:上|入|个|1个|一个|段|1段|一段|点|些)*(?:[中英双][文语]?)?"
    r"(?:字幕|水印|台标|贴纸|标题|文字|花字|特效|滤镜|片头|片尾|封面|动画|音效|背景音乐|音乐|配乐|旁白|画中画|边框))"
    r"(?!那|处|后|前|之|时|太|过)"
    r"|(?i:\bfad(?:e|ing) (?:in|out)|\b(?:cross-?fade|transition|denoise|blur|subtitles|watermark)\b)"
)
_OTHER_EDIT = re.compile(
    r"换[成为](?!\s*[-+]?\d+(?:\.\d+)?\s*(?:倍|dB|秒|[kK]))|换掉|替换|换(?:个|1个|一个|张|段)|删掉|删除|删了|去掉|裁掉|剪掉|(?:移|挪|放|调)到(?:最|开头|结尾|第\d+段)"
)
# "有点小", "越来越大", "比人声小一点": how it is, or how it compares; "再小一点" goes on from the turn before
_SAID_FIRST = re.compile(r"(?:有点|有些|太|偏|过|好|很|挺|够|越|再|比[^,]{0,8})$")
_WHICH = re.compile(r"[^,;.!?]{1,14}?的(?:那|这)(?:1|一)?个?")
# In a part of its own, words that ask for nothing or only name what the operation is about
_NAMES = re.compile(
    "|".join(TRACK_WORDS.values())
    + r"|画面|片段|镜头|素材|视频|片子|成片|文件|作品|音频|音轨|图片|截图|照片|静帧|速度|时长|整体|整个|整[条首段]|全部|所有|里面|时候|时间|位置|左右|大概|大约|分别"
    r"|导出(?:来)?|保存|输出|渲染|存(?:下来|成)?|发给?我?|给我|转(?:换)?(?:成|为)|"
    r"[我你它那这的把将给让也都就只先在从用是为处各要想很又]"
    r"|(?i:\b(?:clips?|segments?|shots?|the|a|an|on|of|in|by|to|at|from|it|its|volume|music|audio|sound|voice|bgm|first|second|third"
    r"|please|lower|raise|reduce|increase|boost|decrease|turn|down|up|set|make|change|speed|slow|play|export|save|extract|grab"
    r"|take|frames?|screenshots?)\b)"
)

# "其他别动" asks for nothing: what the request does not name stays as it is anyway
REST_KEPT = re.compile(
    r"(?:其他|其它|其余|别的|剩下)的?(?:地方|部分|内容|[几各]?个?(?:片段|镜头|段))?(?:都|就|也)?"
    r"(?:保持(?:不变|原样)?|别动|不动|不[要用]动|不变|不要变|别改|不改|不[要用]改)"
)
# "第3段和第5段都别动", "除了第2段以外都不要动": a whole clause that fixes places by number
_PLACE = r"(?:(?:倒数)?第\d+\s*|(?:最后|开头)(?:的|那)*[1一]?)(?:个?(?:片段|镜头|画面)|段|个)"
AND_YET = r"\s*(?:但是?|不过|可是|只是|而且?|并且|同时|另外|然后|还有)?\s*"  # before a clause: "每段降3dB，但第2段别动"
PLACE_KEPT = re.compile(
    AND_YET
    + r"(?:除了?)?"
    + _PLACE
    + r"(?:\s*(?:和|跟|与|、|以及)\s*"
    + _PLACE
    + r")*(?:以外|之外|外)*的?(?:其他|其它|别的|其余|剩下)?的?(?:地方|部分|内容)?(?:都|全|也|就|先)*"
    r"(?:(?:别|不要|不许|不用|不能|先别|千万别)(?:动|改|换|碰|调)|保持不变|保持原样|不变|不动)[吧啊了]?\s*"
)
_EXCEPT = re.compile(  # "除了画面,其他…", "除了第2段,都别动"
    r"((?<![删去清移扣])除了?[^,.;!?]{1,16}),(?=\s*(?:其他|其它|别的|其余|剩下"
    r"|(?:都|全|全部|一律|统统|也|就|先)*(?:(?:别|不要|不许|不用|不能|先别|千万别)(?:动|改|换|碰|调)|保持不变|保持原样|不变|不动)"
    r"\s*[吧啊了]?\s*(?:$|[,.;!?])))"
)
# Words that forbid what follows them. "不要太吵" complains about the sound, it does not forbid an operation.
_NOT = re.compile(
    r"(?:不要|不用|不必|不许|不准|不得|不需要|不想|不希望|不应该?|不该|没必要|无需|无须|禁止|切勿|请勿|勿"
    r"|(?<!能)不能|(?<!可)不可以?|(?<![分特级类识性区辨鉴告])别(?![的人处名称致])"
    r"|(?<!要)不(?=[降提加减调升改截抽导压拉])"
    r"|(?i:\b(?:don'?t|do not|never|without|no need to)\b))"
    r"(?!\s*(?:太|那么|这么|过于))"
)
_NOT_AFTER = re.compile(r"(?:先|就|暂时|还是|也)?(?:不要|不用|不必|别)(?:了|做|弄|处理|执行)*\s*$")
# "16k, 不要48k": a value the words rule out; a place ("别动第2段") is not a value
_NOT_VALUE = re.compile(_NOT.pattern + r"[^,]{0,8}?\d+(?![\d.\s]*(?:段|个|句|条|镜))")
# "不要单声道", "非48k", "单声道不行"; in "48k不要单声道" it is what follows that is ruled out
_OUT_BEFORE = re.compile(
    r"(?i)(?:不(?:要|用|是|能|可以?|许|准|想要?|需要|必)|(?<![特区分级类])别|勿|非|除了|\b(?:not|no|never|without|instead\s+of|rather\s+than))"
    r"(?:\s|再|给我|使用|用|要|成|存|导出?|转|做|弄|选|是|的|in|as)*$"
)
_OUT_AFTER = re.compile(
    r"\s*(?:的|就|可|都|也)*(?:不(?:要|用|行|可以?|对|好)|别要?|免了|除外|以外|之外)了?(?=\s*(?:$|[,;.!?]|要|改|换|用))"
)
_NEVER_WRITES = {"media-inspect", "media-qc"}
_THE = r"(?:的|设的|用的)?(?:速度|倍速|音量|声音|采样率|声道|入点|出点)?"
_CHANGE_TO = r"(?:改|换|变|调|降|升|提|减|加|压|放|切|恢复|还原)[^\d,]{0,3}?(?:到|成|为|至|回)"
# "从1.5倍速", "原来是-3dB", "不是2倍速", "1.5倍速改成…", "2倍速太快了": a value as it was or must not be
_WAS_BEFORE = re.compile(
    r"(?i)(?:从|由|自|不是|并非|\bfrom|\bnot|(?:原来|原本|本来|原先|之前|以前)"
    + _THE
    + r"(?:是|为|在|有)?|(?:现在|目前|当前)(?:"
    + _THE
    + r"(?:是|为|在|有)|的?(?:速度|倍速|音量|采样率|声道)))\s*$"
)
_WAS_AFTER = re.compile(
    r"(?i)\s*的?\s*(?:"
    + _CHANGE_TO
    + r"|\bto\b|(?:还是|感觉|觉得|实在|好像)*(?:太|偏|过于|有点|有些)(?:快|慢|大|小|高|低|响|轻|吵))"
)
_AS_IT_IS = re.compile(
    r"(?:现在|目前|当前|原来|原本|本来|原先|之前|以前)" + _THE + r"(?:是|为|在|有)?"
    r"|(?:还是|感觉|觉得|实在|好像)*(?:太|偏|过于|有点|有些)(?:快|慢|大|小|高|低|响|轻|吵)了?|不是|并非"
)
# the number before one that has its unit: "从1.5改成2倍速", "1.5或2倍速", "降3到5dB"
_BARE = re.compile(
    r"(?<![\d.])([-+]?\d+(?:\.\d+)?)\s*(?:到|至|~|-|或者?|还是|、|\bor\b|\bto\b|" + _CHANGE_TO + r")[^\d,]{0,2}$"
)
_UNIT = {"op.gain": r"[-+]?\d+(?:\.\d+)?\s*dB", "op.speed": r"\d+(?:\.\d+)?\s*(?:倍速?|[x×](?![A-Za-z]))"}
_BY_STEPS = re.compile(r"(?i)逐渐|渐渐|慢慢|渐变|渐强|渐弱|过渡|之间|gradual|\bramp|\bfade")
_BACKWARDS = re.compile(
    r"(?<!不)(?<!不要)(?<!不用)(?<!别)(?:倒放|反放|倒带|(?:倒着|反着|反向|逆向|倒序)播?放?)"
    r"|(?<!not )(?<!don't )(?i:\breverse[ds]?\b|\bbackwards?\b)"
)
# "音量调到2倍" is twice as loud, "画面放大1.5倍" is larger, "时长变成2倍" is slower, "提亮1.5倍" is no speed at all
_TIMES_OF = re.compile(
    r"音量|声音|人声|原声|对白|旁白|音乐|配乐|(?i:bgm|volume|louder)|响|[放加变调]大|[缩变调]小|大声|小声|大到|小到"
    r"|[大小](?=\d)|时长|长度|[变拉]长|[变缩]短|[变调提加增压]?[亮暗]|变焦|[推拉]近|[推拉]远|[增加]强|减弱"
)
_SPEED_WORD = re.compile(r"速|快|慢|(?i:speed|slow|fast|quick|\dx)|[x×]")
# "加快一倍" is not 1x and "放慢2倍" is not 2x: a direction and a value that point different ways
_ABOUT = r"(?:了|个|大概|大约|约)*\s*$"
_FASTER = re.compile(
    r"(?:加快|加速|提速|变快|调快|快放|快进|提高|提升|增加|快)"
    + _ABOUT
    + r"|(?i:\b(?:speed(?:ed)? up|faster|quicker)\b(?!.*\bto\s*$).*$)"
)
_SLOWER = re.compile(
    r"(?:放慢|减速|降速|变慢|调慢|慢放|降低|慢)" + _ABOUT + r"|(?i:\bslow(?:er|ed)?\b(?!.*\bto\s*$).*$)"
)
# "出点提前2秒" moves the edge by two seconds, not to second two
_SHIFTED = re.compile(
    r"(?:提前|提早|推后|推迟|延后|延长|缩短|[往向]?[前后](?:挪|移|推|拉|调|放)?|多留|少留|早|晚)动?" + _ABOUT
)


def load(path=None):
    rules = json.loads(Path(path or RULES_PATH).read_text(encoding="utf-8"))
    if rules.get("schema") != "intent-rules/1":
        raise ValueError("INTENT_RULES_SCHEMA_INVALID")
    objects = rules["freeze"]["objects"]
    alternation = "|".join(sorted({w for v in objects.values() for w in v.split("|")}, key=len, reverse=True))
    rules["_object_lookup"] = [(w, k) for k, v in objects.items() for w in sorted(v.split("|"), key=len, reverse=True)]
    rules["_freeze"] = [
        dict(p, compiled=re.compile(p["regex"].replace("{O}", alternation))) for p in rules["freeze"]["patterns"]
    ]
    return rules


_DEFAULT = None

# The whole turn is about going back: "恢复到第2版", "退回上个版本吧", "撤销刚才的改动".
_BACK = "恢复|回到|退回|回退|还原|撤回|撤销|撤掉|用回|改回|换回"
_LEADS, _SOFT = "(?:那就|就|先|还是|请|帮我|麻烦你?)*", "(?:吧|了|[1一]下)*"
_LAST_EDIT = "(?:刚才|刚刚|上[1一]?[次步])(?:的|那|[1一]|[次步个处])*(?:修改|改动|操作|编辑)?"
GOES_BACK = re.compile(_BACK)
RESTORE_IT = re.compile(
    rf"{_LEADS}(?:把?(?:作品|成片)?)?(?:{_BACK})(?:到|成|至)?(?:第(?P<n>\d+)个?版本?|那[1一]?个?版本?|"
    rf"(?P<first>最(?:初|开始|早|原始)|[1一]开始|原始)的?(?:那[1一]?个?)?(?:版本?|样子|状态)?|"
    rf"(?P<before>(?:上|前|之前)(?:的|那)*[1一]?个?版本?))?(?:的?状态)?{_SOFT}"
)
UNDO_IT = re.compile(rf"{_LEADS}(?:把?{_LAST_EDIT}(?:撤回|撤销|撤掉)|(?:撤回|撤销|撤掉){_LAST_EDIT}){_SOFT}")
# "第三段也再小声一点" is a change to that part of the Work, never a step on the whole of it
PART_OF_WORK = re.compile(r"第\d+\s*(?:个?(?:片段|镜头|画面)|段|句|条)")
PREVIOUS = "previous"  # the version before the one the Work is at; its number is read from the Work
# A cut is a job of its own, whatever step is named beside it; "裁剪", "剪映" and "剪好的" are none.
CUTS = re.compile(r"(?<!裁)剪(?!映|好|完|过)|挑(?!战)|精选")


def goes_back_to(normalized):
    """The version a turn that only restores one names: its number, ``PREVIOUS``, or ``None``.

    How to deliver it may be said beside: "恢复到上一版，导出".
    """
    said = [clause.strip(" ,，。.!！~") for clause, _ in clauses(normalized)]
    words = ",".join(clause for clause in said if clause and not only_delivery(clause))
    said = RESTORE_IT.fullmatch(words)
    if said and (said.group("n") or said.group("first")):
        return int(said.group("n") or 1)  # "恢复到最初的版本"
    return PREVIOUS if UNDO_IT.fullmatch(words) or (said and said.group("before")) else None


def default_rules():
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = load()
    return _DEFAULT


def _object_key(rules, word):
    for w, key in rules["_object_lookup"]:
        if word == w:
            return key
    return None


def joined_exception(text):
    """``text``, just as long, with "除了画面,其他都别动" in one clause ("除了画面外其他都别动")."""
    return _EXCEPT.sub(r"\1外", text)


def reached(kinds):
    """The kinds of thing these name; "声音" takes in the music and the voice."""
    return set(kinds) | ({"music", "voice"} if "sound" in kinds else set())


def voice_named(word):
    """Whose voice a word for one is: ``own``, the clips' ("原声"), ``over``, laid over them ("旁白"), or ``any``."""
    return {True: "own", False: "over", None: "any"}[named_sound(word).get("own")]


def extract_freeze(rules, text):
    """What the words leave alone (``frozen``), keep ("保留", ``protected``) or let change alone (``all_except``).

    ``voices`` tells for each of the three, by its name in a task spec, which voices they name, ``tracks`` the ids of
    the tracks that are left alone ("音轨 bed 别动"). One called like a kind of sound leaves that alone too: only the
    Work tells whether it has such a track.
    """
    text = joined_exception(text)
    frozen, protected, all_except, fired, spans = [], [], [], [], []
    voices = {"frozen": [], "protected": [], "frozen_all_except": []}
    for pattern in rules["_freeze"]:
        for m in pattern["compiled"].finditer(text):
            if any(s <= m.start() < e for s, e in spans):
                continue
            groups = [g for g in ("obj", "obj2", "obj3") if g in pattern["compiled"].groupindex and m.group(g)]
            target = {"freeze": frozen, "protect": protected, "all-except": all_except}[pattern["kind"]]
            field = {"freeze": "frozen", "protect": "protected", "all-except": "frozen_all_except"}[pattern["kind"]]
            for word in (m.group(g) for g in groups):
                key = _object_key(rules, word)
                if key and key not in target:
                    target.append(key)
                if key == "voice" and voice_named(word) not in voices[field]:
                    voices[field].append(voice_named(word))
            fired.append(pattern["id"])
            spans.append(m.span())
    tracks = []
    for m in TRACK_KEPT.finditer(text):
        for name in track_ids(m.group(0)):
            tracks += [name] if name not in tracks else []
            key = kind_of(name)
            frozen += [key] if key and key not in frozen else []
            if key == "voice" and voice_named(name) not in voices["frozen"]:
                voices["frozen"].append(voice_named(name))
        fired.append("track-by-id")
        spans.append(m.span())
    found = {"frozen": frozen, "protected": protected, "all_except": all_except, "voices": voices, "tracks": tracks}
    return dict(found, fired=fired, spans=spans)


def _without_freezes(rules, text):
    """The text without the negations whose object is complete ("画面别动", "其他不要改", "别动音乐,"); what is only
    kept ("保留原声") may still be meant to change."""
    done = [m.span() for m in REST_KEPT.finditer(text)]
    done += [
        (s, e)
        for s, e in extract_freeze(rules, text)["spans"]
        if (text[e - 1] in "动碰改换" and text[e : e + 1] not in ("成", "到", "为"))
        or (text[e:].lstrip()[:1] in ("", *",.;!?") and not text[s:e].startswith("保留"))
    ]
    return _mask(text, done)


def _forbidden_ops(rules, text):
    """Operations the words rule out: a negation in front of them, or one that closes their clause.

    When the reach of a negation is in doubt the operation counts as forbidden: a question costs less
    than an edit the user said no to.
    """
    plain, out = _without_freezes(rules, text), []
    for clause, start in clauses(text):
        shown = plain[start : start + len(clause)]
        after = _NOT_AFTER.search(shown)
        for rule in _triggered(rules, clause, text):
            if rule["atomic"] in _NEVER_WRITES:
                continue
            at = re.search(rule["trigger"], clause).start()
            before = next((m for m in _NOT.finditer(shown) if m.start() < at), None)
            if before is None and after is None:
                continue
            span = (start + (before.start() if before else 0), start + len(clause))
            said = clause[before.end() :] if before else clause[: after.start()]
            out.append(
                {"action": rule["atomic"], "object": said.strip(), "rule": "ng.no-operation", "op": rule["id"]}
                | {"span": span, "clause": start}
            )
    return out


def extract_negations(rules, text):
    out = _forbidden_ops(rules, text)
    for rule in rules["negations"]:
        for m in re.finditer(rule["regex"], text):
            out.append({"action": "add", "object": m.group("obj"), "rule": rule["id"], "span": m.span()})
    return out


def _mask(text, spans):
    chars = list(text)
    for s, e in spans:
        for i in range(s, e):
            chars[i] = " "
    return "".join(chars)


NO_PLAN = re.compile(r"(?:不[用必要]|无需|不需要|别)(?:再|先)?[给出写做看]*我?(?:[个1一]份?)?(?:剪辑|修改)?方案")


def delivery_mode(rules, text, *, work_exists, frozen_spans=()):
    fired, forbidden, candidates = [], set(), []
    text = NO_PLAN.sub(lambda m: " " * len(m.group(0)), text)  # "不用给方案" asks for no plan
    probe = _mask(text, frozen_spans)
    produce_raw = bool(re.search(rules["produce_words"], text))
    for rule in rules["delivery_mode"]:
        if not re.search(rule["pattern"], probe if rule.get("mode") == "REVISION" else text):
            continue
        if rule.get("effect") == "forbid":
            forbidden.add(rule["mode"])
            fired.append(rule["id"])
            continue
        if rule.get("requires_work") and not work_exists:
            continue
        if rule.get("unless_produce") and produce_raw and "PRODUCE" not in forbidden:
            continue
        candidates.append((rule["priority"], rule["mode"], rule["id"]))
    if work_exists and frozen_spans and not any(c[1] == "REVISION" for c in candidates):
        candidates.append((60, "REVISION", "dm.revision-by-freeze"))
    candidates.sort(reverse=True)
    produce_words = bool(re.search(rules["produce_words"], text)) and "PRODUCE" not in forbidden
    conflict = None
    for _, mode, rule_id in candidates:
        if mode in forbidden or (mode == "REVISION" and "PRODUCE" in forbidden):  # a revision is rendered too
            continue
        if mode == "ANALYZE" and produce_words:
            conflict = "ANALYZE_WITH_PRODUCE_REQUEST"
        fired.append(rule_id)
        return mode, fired, conflict, forbidden
    if "PRODUCE" in forbidden:
        return "PLAN", fired + ["dm.default-when-produce-forbidden"], None, forbidden
    if work_exists and not re.search(rules["new_work_words"], text):
        return "REVISION", fired + ["dm.default-with-work"], None, forbidden
    return "PRODUCE", fired + ["dm.default"], None, forbidden


# "3秒到8秒" names two ends; in "从第3秒开始提取5秒" the second number is a length
_UP_TO = re.compile(r"(?i)到|至|~|-|结束|终点|\b(?:to|until|till)\b")
# "每隔2秒", "最后3秒", "第3秒到第5秒之间": the numbers are not the times of the frames
_NOT_TIMES = re.compile(r"每|隔|之间|均匀|平均|(?:前|后|倒数第?|[片开]头|[片结]尾|末尾)的?\s*\d")
_TAKES_TIMES = ("op.frame", "op.audio-extract")
_LEVELS = ("op.gain", "op.level")
_OVER_CLIPS = (*_LEVELS, "op.speed")  # one value may go to several clips


def _track(text):
    return next((key for key, words in TRACK_WORDS.items() if re.search(words, text)), None)


# The whole piece, or all of one sound: "整首音乐", "全片的声音", "整体"
_EVERYWHERE = re.compile(r"整[首条个体片](?:视频|片子|影片|作品|成片)?|全[部片程]|所有|从头到尾")
_ABOUT_IT = re.compile(  # beside the name of a sound; what is left over is more than its level
    r"视频|片子|影片|成片|作品|里面?|[把将给让的都也就先请它中上]|只(?=\s*[降减调升提增加改变设])|音轨|轨道?|部分|声音|音量|音频|响度|增益|整体|稍微?|略微?"
    r"|设置?|调整?|改|变|弄|控制|减少?|增加?|升|降|加|压|拉|放|开|关|[成为到至在以约]|个(?=\s)|[+-]"
)


_ROUGHLY = re.compile("大概|大约|差不多|左右")  # "整体降大概3dB"


def _whole_sound(words):
    """The segment for words about one sound all through the piece ("背景音乐降3dB", "整体降3dB"), or ``None``.

    A clip, a part of the sound ("副歌部分") or a second sound beside it is not that.
    """
    begins = [(m, start) for clause, start in clauses(words) if (m := places.OPENING.match(clause))]
    words = _mask(words, [(start, start + m.end()) for m, start in begins])  # "就是音乐再升2dB"
    everywhere, named, by_id = _EVERYWHERE.search(words), named_sound(words), TRACK_ID.search(words)
    words = _mask(words, [by_id.span()]) if by_id else words
    kinds = [k for k, names in TRACK_WORDS.items() if k != "audio" and re.search(names, words)]
    if len(kinds) > 1 or named["track"] == "captions" or not (everywhere or by_id or _SOUND.search(words)):
        return None
    if places.names_a_clip(words) or any(o["noun"] for o in nz.parse_ordinals(words)):
        return None
    rest = _EVERYWHERE.sub(" ", _ROUGHLY.sub(" ", words))
    rest = _LOUDER_OR_NOT.sub(" ", re.sub("|".join(TRACK_WORDS.values()), " ", rest))
    rest = _SYMPTOM["gain_db"].sub("", _FILLER.sub("", _ABOUT_IT.sub(" ", re.sub(r"\d+(?:\.\d+)?\s*dB", " ", rest))))
    if re.sub(r"[\W_]+", "", rest):
        return None
    return {"index": None, "noun": "段", "whole": True, **named, "track": named["track"] or "audio"}


_ALL_OF_IT = re.compile(
    r"整体|(?:整[个条片部]|全[部片程]|所有)?的?(?:视频|片子|影片|作品|成片|全片)|整[个条片部]|全[部片程]|从头到尾"
)
_EACH = re.compile(
    r"都|统[1一]|全部|每"
)  # "都改成1.2倍速" is one speed for all; "整体1.2倍速" may be on top of what they have
_A_SPEED = re.compile(r"\d+(?:\.\d+)?\s*(?:倍速?|[x×])")
_THE_SPEED = re.compile(  # what may stand beside the value; what is left over is more than a speed
    _A_SPEED.pattern
    + r"|(?:播放)?(?:速度|倍速)|播放|加速|减速|提速|变速|放慢|加快|变快|变慢|统[1一]|[把将给让的都也就先请用以按]"
    r"|设置?|调整?|改|变|弄|恢复|[成为到至在]|[快慢](?=\s*(?:到|成|至|$))"
)


def _whole_speed(clause):
    """Whether a clause is a speed for all of the piece ("整个视频1.2倍速": ``True``) or for nothing that it names
    ("改成1.2倍速": ``False``); ``None`` when it holds more than that."""
    if any(re.search(names, clause) for names in TRACK_WORDS.values()) or places.names_a_clip(clause):
        return None
    rest = _THE_SPEED.sub(" ", _ALL_OF_IT.sub(" ", _ROUGHLY.sub(" ", clause.replace("还是", " "))))
    if re.sub(r"[\W_]+", "", _FILLER.sub("", rest)):
        return None
    return bool(_ALL_OF_IT.search(clause))


def _speeds(parts, triggered):
    """``{clause number: _whole_speed}`` for the changes of speed; "整体降3dB,1.2倍速" is all of it twice.

    "都改成1.2倍速" is every clip where none is named before it.
    """
    out, clip = {}, False
    for i, (clause, _) in enumerate(parts):
        clip = clip or places.names_a_clip(clause)
        if any(rule["id"] == "op.speed" for rule in triggered[i]):
            before = parts[i - 1][0] if i and triggered[i - 1] else ""
            goes_on = _ALL_OF_IT.search(before) and not places.names_a_clip(before)
            out[i] = _whole_speed(clause)
            out[i] = out[i] if out[i] is not False else bool(goes_on or (_EACH.search(clause) and not clip))
    return out


# "除了音乐,其他声音都降3dB"; "音乐别动,其他声音降3dB" says what "其他" leaves out in a clause of its own
_A_SOUND = rf"(?:{TRACK_WORDS['music']}|人声|原声|对白|旁白|解说|配音|画外音|(?i:\bvoice\b))"
_BUT_A_SOUND = re.compile(
    rf"(?<![删去清移扣])(?:除[了开去]?)(?P<sound>{_A_SOUND})(?:(?:和|与|跟|以及|、)(?P<also>{_A_SOUND}))?"
    r"(?:之外|以外|外)?[,的]?\s*(?:其[他它余]|别的|剩下)?的?(?:声音|音轨)?"
)
_OTHER_SOUNDS = re.compile(r"(?:其[他它余]|剩下)的?(?:声音|音轨)")


def _sounds_left_out(rules, text, plain):
    """``(plain without the words for "every sound but this one", [(their span, the sound), ...])``.

    The sound is ``{}`` when a clause of its own leaves it alone. Beside a clip such words stay unread, unless their
    clause says that it is about all of the piece: "第2段降3dB,除了音乐整体降1dB".
    """
    found = [(m.span(), _both_sounds(m["sound"], m["also"])) for m in _BUT_A_SOUND.finditer(plain)]
    kept = {"music", "voice"} & set(extract_freeze(rules, text)["frozen"])
    if not found and kept and "sound" not in kept and (others := _OTHER_SOUNDS.search(plain)):
        found = [(others.span(), {})]
    rest = _mask(plain, [span for span, _ in found])
    for (at, _), sound in found:
        here = next(rest[s : s + len(c)] for c, s in clauses(plain) if s <= at < s + len(c))
        if places.names_a_clip(here if sound and _EVERYWHERE.search(here) else rest):
            return plain, []
    return rest, found


def names_what_is_left_out(clause):
    """Whether a clause is no more than "除了音乐", for the change of "其他声音" after it."""
    return bool(_BUT_A_SOUND.fullmatch(clause))


def _both_sounds(sound, also):
    """What "除了原声" or "除了原声和音乐" leaves out: the voice by its keys, with ``music`` where that is out as well."""
    rows = [named_sound(one) for one in filter(None, (sound, also))]
    voice = [row for row in rows if row["track"] == "voice"]
    if not voice or len(rows) == 1:
        return rows[0]
    out = {"track": "voice"} if any(row.get("own") != voice[0].get("own") for row in voice) else voice[0]
    return dict(out, music=True) if len(voice) < len(rows) else out


# "小声一点", "把音乐关小", "音量调低一些"; "小了一点" and "有点小" say how it is, which asks for the opposite
_LOUDER_OR_NOT = re.compile(
    r"(?P<verb>[调关压放开弄改降拉提加升减])?(?:(?P<down>[小低轻弱])|[大高响])"
    r"(?:(?P<few>点|些)(?=声|音))?(?P<voice>声|音量?)?(?P<bit>[一1]?(?:点|些)|[一1]下)?(?!了|的)"
)
_SOUND = re.compile("|".join(v for k, v in TRACK_WORDS.items() if k != "captions") + "|[声音吵响听]")
_GOES_ON = re.compile(r"再[^,]{0,3}?(?:[1一]?[点些]|[1一]下)")  # "再小一点", "再快一些"
LEVEL_STEP = 3.0  # dB for "小一点", as for "再小声一点" in a conversation


def level_step(clause):
    """The change of level a clause asks for without a number ("背景音乐小一点"), or ``None`` when any of it is unread."""
    clause = TRACK_ID.sub("声音", clause)
    found = [m for m in _LOUDER_OR_NOT.finditer(clause) if m["verb"] or m["bit"] or m["few"]]
    analysis = nz.analyze(clause)
    if len(found) != 1 or any(analysis[k] for k in ("durations", "speeds", "gains_db", "gains_to_db", "unread_times")):
        return None
    (start, end), sound = found[0].span(), re.compile("|".join(TRACK_WORDS.values()))
    if _SAID_FIRST.search(clause[:start]) or re.search(TRACK_WORDS["captions"], clause):
        return None
    named = _mask(clause, [m.span() for m in sound.finditer(clause) if m.end() <= start or m.start() >= end])
    rest = named[:start] + "," + named[end:]
    rest = places.blanked(rest)
    if "%" in rest or re.search(r"\d", rest):
        return None
    rest = _FILLER.sub("", _ABOUT_IT.sub(" ", _EVERYWHERE.sub(" ", sound.sub(" ", rest))))
    return None if re.sub(r"[\W_]+", "", rest) else -LEVEL_STEP if found[0]["down"] else LEVEL_STEP


def _segment(analysis, text):
    """The segment the words name and what they name in it; ``text`` has the parts to leave alone masked."""
    # "第一，…" and "最后把音乐调小" order the work; only with a noun do they name a place
    ordinal = next((o for o in analysis["ordinals"] if o["noun"] or o["index"] not in (1, -1)), None)
    if ordinal is None:
        return None
    return {"index": ordinal["index"], "noun": ordinal["noun"], **named_sound(text)}


_OVER_VOICE = r"(?:人声|旁白|解说|配音|画外音|对白)"
_NARRATION = re.compile(r"旁白|解说|配音|画外音|(?i:\bnarration\b|\bvoice-?over\b)")
_BOTH_VOICES = re.compile(rf"原声(?:和|跟|与|、|以及){_OVER_VOICE}|{_OVER_VOICE}(?:和|跟|与|、|以及)[^,;。]{{0,6}}原声")


# An audio track by its id: "音轨 music-a 降3dB". "音轨 旁白" may be one too; only the Work tells, see ``of_a_kind``
_IN_AN_ID = {"music": "(?i:music|bgm)", "voice": "配音|(?i:voice|vocal|narrat|speech|dialog)"}
_KINDS_OF_SOUND = "背景音乐|音乐|配乐|人声|原声|对白|旁白|解说|配音|画外音"
TRACK_ID = re.compile(rf"音轨\s*[“\"]?(?P<id>[A-Za-z][A-Za-z0-9_.\-]*|(?:{_KINDS_OF_SOUND})(?![A-Za-z0-9_\-]))[”\"]?")
_BY_ID = TRACK_ID.pattern.replace("?P<id>", "?:")
_TRACKS = rf"{_BY_ID}(?:\s*(?:和|跟|与|、|以及)\s*{_BY_ID})*"
_NO_TOUCH = r"(?:别|不要|不许|不用|不能|千万别)(?:动|改|换|碰|调)"
TRACK_KEPT = re.compile(
    rf"{_TRACKS}\s*(?:都|也|就|先)?(?:{_NO_TOUCH}(?!得?(?:太|过|那么|这么))|保持不变|保持原样|原样保留|不变)"
    rf"|(?:先)?{_NO_TOUCH}\s*{_TRACKS}"
)
_SPELLED = "id_"
_LETTERS = "cfghjkmnpqrtvwyz"  # for four bits each: without vowels, "b", "s" and "x" they make no word and no unit


def _spelled_out(word):
    """The id that ``track_named`` spelled in letters; any other word is the id itself."""
    pairs = re.fullmatch(rf"{_SPELLED}((?:[{_LETTERS}]{{2}})+)", word)
    if not pairs:
        return word
    half = [_LETTERS.index(letter) for letter in pairs.group(1)]
    try:
        return bytes(a << 4 | b for a, b in zip(half[::2], half[1::2], strict=True)).decode("utf-8", "surrogatepass")
    except UnicodeDecodeError:
        return word


def track_ids(text):
    """The ids of the audio tracks the words name, in their order, also those ``track_named`` spelled in letters."""
    return [_spelled_out(m["id"]) for m in TRACK_ID.finditer(text)]


def kind_of(name):
    """The kind of thing a track id is the word for: "music" for "配乐", ``None`` for "bed"."""
    return named_sound(name)["track"] if re.fullmatch(_KINDS_OF_SOUND, name) else None


def of_a_kind(segment):
    """``segment`` read as a kind of sound when its ``audio_id`` is a word for one ("音轨 旁白"), else ``None``: what the
    words mean in a Work without a track of that id."""
    if not re.fullmatch(_KINDS_OF_SOUND, segment.get("audio_id", "")):
        return None
    return {k: v for k, v in segment.items() if k != "audio_id"} | named_sound(segment["audio_id"])


def sounds_said(track_id):
    """The kinds of sound the id of a track says it is, by the words of the Work as well as those of a request:
    ``runtime/judgments.py`` takes "narration" and "speech-1" for a voice. "music-narration" says both, "bed" none: what
    these are only the Work tells."""
    return [kind for kind in ("music", "voice") if re.search(rf"{TRACK_WORDS[kind]}|{_IN_AN_ID[kind]}", track_id)]


def may_be(track_id, segment):
    """Whether a track of this id may be the music or the voice laid over that ``segment`` names: "music-a" is no voice,
    "bed" may be either, and the clips' own sound is no track."""
    if segment.get("track") not in ("music", "voice") or segment.get("own"):
        return False
    says = sounds_said(track_id)
    return len(says) != 1 or says == [segment["track"]]


def track_named(track_id):
    """The words for one audio track. An id that would be read as something else ("旁白-第二段", "bed-10s") is spelled in
    letters: it names this track and nothing else."""
    plain = f"音轨 {track_id} "
    read = apply(f"{plain}降3dB", work_exists=True)["fast_path"] or []
    if [(op["params"].get("segment") or {}).get("audio_id") for op in read] == [track_id]:
        return plain
    letters = (_LETTERS[byte >> 4] + _LETTERS[byte & 15] for byte in track_id.encode("utf-8", "surrogatepass"))
    return f"音轨 {_SPELLED}{''.join(letters)} "


def named_sound(text):
    """``{"track"}``: what the words name in a segment, with ``audio_id`` when it is one track by its id.

    ``own`` tells which voice it is when the words do: the clip's own recording ("原声"), or one laid over it ("旁白").
    """
    track, by_id = _track(text), TRACK_ID.search(text)
    if by_id:
        return {"track": "audio", "audio_id": _spelled_out(by_id["id"])}
    if track is None and _NARRATION.fullmatch(text.strip()):
        track = "voice"  # "配音" alone, as in "配音别动"; in a sentence it may be what to make
    if track != "voice" or _BOTH_VOICES.search(text):
        return {"track": track}
    own, over = "原声" in text, bool(_NARRATION.search(text))
    return {"track": track, "own": own} if own != over else {"track": track}


def _another_sound(changed, stays):
    """Whether "第2段原声别动" leaves alone something else than what a change is of, so that its clip is not the place of
    that change: "旁白降3dB,第2段原声别动", and any beside "第2段画面别动"."""
    if stays["track"] not in ("voice", "audio"):
        return True
    voices = {changed.get("own"), stays.get("own")} == {True, False}
    return stays["track"] == "voice" and (voices or changed.get("track") == "music")


def clauses(text):
    out, start = [], 0
    for m in list(_SEP.finditer(text)) + [None]:
        end = m.start() if m else len(text)
        if text[start:end].strip():
            out.append((text[start:end], start))
        start = m.end() if m else end
    return out


# What was done to a file says which one it is: "调色后的视频", "加了字幕的成片", "没压缩过的素材". Without the noun
# after it, it is a job before the next ("调色后导出").
_A_FILE = (
    r"(?:(?:那|这)[1一]?[个条段版]|[1一][个条段版])?(?:新|最终)?(?:视频|片子|影片|成片|文件|素材|音频|作品|版本|录音|录像"
    r"|时长|分辨率|帧率|码率|编码|流信息|哈希|有?多[长大高少])"
)
_DOING = (
    r"(?:改|换|修|压|调|降|升|加|弄|转|提|统一|剪|缩|拉|延|变|裁|去|配|翻|处理|做|导出|渲染|合成|生成|保存|输出|制作)"
)
EDITED = re.compile(
    rf"(?:没有?|未|还没有?)(?:经过?)?{_DOING}[^\s,;.!?]{{0,6}}?过?的(?={_A_FILE})"
    rf"|{_DOING}[^\s,;.!?把将]{{0,10}}?(?:(?:之后|以后|后|[好完过])的?|[好完过了][^\s,;.!?把将]{{1,6}}?的)(?={_A_FILE})"
)


def _triggered(rules, clause, text):
    out, whole = [], (clause, text)
    seen = [EDITED.sub(lambda m: " " * len(m.group(0)), words) for words in whole]
    for rule in rules["explicit_ops"]:
        clause, text = seen if rule["atomic"] == "media-inspect" else whole
        if not re.search(rule["trigger"], clause):
            continue
        if rule.get("context") and not re.search(rule["context"], text):
            continue
        if rule.get("excludes") and re.search(rule["excludes"], text):
            continue
        if rule["id"] == "op.level" and level_step(clause) is None:
            continue
        out.append(rule)
    return out


def _stated(spans, scope):
    """``(asked, was)``: the numbers the words ask for and those they only describe, as spans.

    ``spans`` are numbers with their unit; a number that shares the unit of the next one is added.
    """
    bare = [m.span(1) for start, _ in spans for m in [_BARE.search(scope[:start])] if m]
    every = sorted({*spans, *(b for b in bare if not any(s < b[1] and b[0] < e for s, e in spans))})
    was = [(s, e) for s, e in every if _WAS_BEFORE.search(scope[:s]) or _WAS_AFTER.match(scope, e)]
    return [row for row in every if row not in was], was


def _value_spans(rule_id, analysis, scope):
    if rule_id in _UNIT:
        return [m.span() for m in re.finditer(_UNIT[rule_id], scope)]
    return [span for _, span in analysis["durations"]] if rule_id == "op.trim" else []


def _of(rows, span):
    """The parsed value the number at ``span`` belongs to."""
    return next((value for value, (s, e) in rows if s < span[1] and span[0] < e), None)


def _change(rule_id, analysis, scope):
    """The one value a change of sound, speed or edge asks for; empty when the words leave more than one reading.

    A value that is wrong is written into the Work without a question, so anything but one plain value is
    left to whoever reads the whole sentence.
    """
    asked, was = _stated(_value_spans(rule_id, analysis, scope), scope)
    if len(asked) != 1:
        return {}
    span = asked[0]
    before = scope[: span[0]]
    if rule_id == "op.trim":
        if analysis["unread_times"] or re.search(r"\d\s*帧", scope):
            return {}  # "入点2秒出点1:5", "2秒5帧": half of it would be written
        value = None if _SHIFTED.search(before) else _of(analysis["durations"], span)
        return {} if value is None else {"time": value}
    if _BY_STEPS.search(scope):
        return {}
    if rule_id == "op.speed":
        if _BACKWARDS.search(scope):
            return {}  # no operation plays a clip backwards: "倒放2倍速" is not 2x forwards
        if _TIMES_OF.search(scope) and not _SPEED_WORD.search(scope):
            return {}
        value = _of(analysis["speeds"], span)
        if value is None:
            return {}  # a bare number whose unit went to a value left behind ("1.5-2倍速太快了")
        against = value <= 1 and _FASTER.search(before) or value >= 1 and _SLOWER.search(before)
        return {} if against else {"speed": value}
    level, change = _of(analysis["gains_to_db"], span), _of(analysis["gains_db"], span)
    if level is not None:
        return {"gain_to_db": level}
    # "从降3dB改成降5dB": the first change is in the Work already, so the second is not what to add
    return {} if change is None or _changed_before(analysis, was) else {"gain_db": change}


def _changed_before(analysis, was):
    return any(s < w[0] < e for _, (s, e) in analysis["gains_db"] for w in was)


def _describes(rule_id, analysis, scope):
    """Whether the words only say how it is now ("第一段现在是2倍速"), which asks for nothing by itself."""
    asked, was = _stated(_value_spans(rule_id, analysis, scope), scope)
    return bool(was) and not asked and not _changed_before(analysis, was)


def _only_describes(rules, clause, text, ops=()):
    """``ops`` are operations of other clauses, which this one may say the present value of ("原来是2秒")."""
    analysis = nz.analyze(clause)
    about = {rule["id"] for rule in _triggered(rules, clause, text)} | {op["rule"] for op in ops}
    return any(_describes(rule_id, analysis, clause) for rule_id in about)


def _chosen(rows, scope):
    """The one value of ``[(value, span)]`` the words ask for, or None when they leave more than one or none.

    One they leave behind ("从48k改成16k") or rule out ("不要单声道要立体声") is not asked for.
    """
    asked, _ = _stated([span for _, span in rows], scope)
    left = {
        value
        for value, (start, end) in rows
        if (start, end) in asked and not _OUT_BEFORE.search(scope[:start]) and not _OUT_AFTER.match(scope, end)
    }
    return left.pop() if len(left) == 1 else None


def _params(rule, analysis, scope, attachments):
    params = _change(rule["id"], analysis, scope) if rule["id"] in ("op.gain", "op.speed", "op.trim") else {}
    if rule["id"] == "op.trim":
        edge = re.search(r"(入点|出点)", scope)
        if edge:
            params["edge"] = "in" if edge.group(1) == "入点" else "out"
    if rule["id"] == "op.frame":
        times = [d for d, _ in analysis["durations"]]
        if times and not _NOT_TIMES.search(scope):
            params["times"] = times
    if rule["id"] == "op.audio-extract":
        if len(analysis["durations"]) == 2:
            (start, (_, a)), (end, (b, _)) = analysis["durations"]
            if _UP_TO.search(scope[a:b]) and start < end:
                params["start"], params["end"] = start, end
        rates = [
            (int(float(m.group(1)) * 1000) if m.group(1) else int(m.group(2)), m.span())
            for m in re.finditer(r"(\d+(?:\.\d+)?)\s*(?:kHz|khz|KHz|k|K)(?![A-Za-z])|(\d{4,6})\s*Hz", scope)
        ]
        layouts = [
            (1 if m.group(1) else 2, m.span()) for m in re.finditer(r"(单声道|mono)|双声道|立体声|stereo", scope)
        ]
        for key, rows in (("sample_rate", rates), ("channels", layouts)):
            value = _chosen(rows, scope)
            if value is not None:
                params[key] = value
    if rule["id"] == "op.lut" and (
        re.search(r"\S+\.cube", scope) or any(str(a).endswith(".cube") for a in attachments)
    ):
        params["lut_file"] = True
    if rule["id"] == "op.qc" and re.search(rule.get("target", r"时长|分辨率|宽高|音频流|帧率"), scope):
        params["qc_target"] = True
    return params


def _times_whole(rules, rule, parts, triggered, i, scope):
    """Whether the times read from ``scope``, the scope of clause ``i``, are all that is asked of ``rule``."""
    others = [r for r in rules["explicit_ops"] if r["id"] != rule["id"]]
    before = next((k for k in range(i - 1, -1, -1) if triggered[k]), None)
    theirs = before is not None and any(r["id"] in _TAKES_TIMES for r in triggered[before])
    lead = [] if theirs else [clause for clause, _ in parts[(0 if before is None else before + 1) : i]]
    return time_list.wholly_read(scope, lead, lambda words: any(re.search(r["trigger"], words) for r in others))


_AT_AN_END = re.compile(r"开头|开场|结尾|收尾")  # looked for in the piece as a local revision


def _over_all(said, scope, segment, left_out, found):
    """The segment of a change of level that names no clip itself: one sound all through the piece, or ``segment``.

    ``said`` are its words without what stays as it is, ``segment`` the place named before it, ``left_out`` the
    sound that "其他声音" leaves out (``None`` without such words) and ``found`` the operations before it.
    """
    whole, said = None, ",".join(c for c, _ in clauses(said) if not only_delivery(c))  # "...,先给方案"
    if not segment or _EVERYWHERE.search(said) or TRACK_ID.search(said):
        whole = _whole_sound(said if left_out is None else said + "声音")
    if left_out is not None:
        unread = {"index": None, "noun": "段", "track": None, "unread": scope.strip()}
        return dict(whole, **({"without": left_out} if left_out else {})) if whole else unread
    if not whole and found and not _SOUND.search(said):  # "背景音乐调低一点,降3dB"
        before = found[-1]["params"].get("segment") or {}
        whole = before if before.get("whole") else None
    if whole or segment or _AT_AN_END.search(said):
        return whole or segment
    # "降5dB吧", "把选中的片段降3dB": a change of level, and no telling of what; "字幕降3dB": nor of where
    named = "captions" if _track(said) == "captions" else None
    return {"index": None, "noun": "段", "track": named, "unread": scope.strip()}


_BECOMES = re.compile(r"[换改](?:成|为|[一1]?[个首种条])")


def _becomes(clause):
    """Whether a clause says what the captions or the music become: "字幕颜色换成黄色", "背景音乐换成b.mp3"."""
    return bool(_BECOMES.search(clause)) and _track(clause) in ("captions", "music")


def _goes_by_itself(clause, change, after):
    """Whether such a clause tells nothing of the change of level or speed beside it.

    "第2段降3dB" is about the clip after "字幕换成黄色", too, and "音乐降3dB" about all of the music after "第2条字幕换成
    黄色". But "第2段字幕换成黄色,音乐降3dB" stays with that clip, "音乐换成b.mp3,音量降3dB" with that music.
    """
    if _of_a_line(change):
        return False  # "字幕第2句改成欢迎,第3句…"
    if after or _says_all(change) or places.groups(change) or places.names_a_clip(change):
        return True
    of = _track(change)
    if of in (None, "captions") or (of == "audio" and _track(clause) == "music"):
        return False
    return _of_a_line(clause) or not places.groups(clause)


def _of_a_line(clause):
    """Whether the place a clause names is one of the captions: "第2条"."""
    return any(o["noun"] in ("条", "句") for o in nz.analyze(clause)["ordinals"])


def explicit_ops(rules, analysis, *, materials, attachments=(), negations=(), work_exists=False):
    """Explicit-parameter operations, scoped clause by clause.

    An operation's scope is the clause that triggers it plus following clauses that trigger
    nothing (``提取…音频，16k，单声道``). A segment named in an earlier clause carries forward
    (``第二段降 3dB，再改成 1.5 倍速``). An operation the words forbid is not one of them, and one that
    rules a value out is never complete: reading it takes more than a rule. A change of sound or speed may be
    about several segments ("除了第二段，其他都降3dB"); ``places`` reads which. In a Work a change of sound that
    names no segment is about all of the sound it names ("背景音乐降3dB").
    """
    forbidden = {(n["clause"], n["op"]) for n in negations if n["rule"] == "ng.no-operation"}
    text = joined_exception(analysis["text"])
    plain, left_out = _sounds_left_out(rules, text, _without_freezes(rules, text))
    parts = clauses(text)
    triggered = [_triggered(rules, c, text) for c, _ in parts]
    if not work_exists:
        triggered = [[rule for rule in row if rule["id"] != "op.level"] for row in triggered]
    kept = [bool(PLACE_KEPT.fullmatch(c)) or (plain[s : s + len(c)] != c and "partly") for c, s in parts]
    wishes = [_own_wish(c) for c, _ in parts]
    changing = [
        any(rule["id"] in _OVER_CLIPS for rule in row) or own for row, own in zip(triggered, wishes, strict=True)
    ]
    plain = _without_the_drowned(plain, parts, triggered)
    shown = _mask(plain, [m.span() for m in TRACK_ID.finditer(plain)])
    over_all = [_says_all(c) for c, _ in parts]
    moans = {k for k, (c, _) in enumerate(parts) if not changing[k] and not triggered[k] and _COMPLAINS.search(c)}
    # "整体降3dB,第2段画面别动" is no change of the 2nd clip alone, and no more is "原声降3dB,第2段画面别动"
    held = {k for k, how in enumerate(kept) if how == "partly" and places.groups(parts[k][0]) and not changing[k]}
    held = {k: named_sound(parts[k][0]) for k in held}
    beside = {i: moans | {k for k in held if _another_sound({}, held[k])} for i, whole in enumerate(over_all) if whole}
    for i in (i for i, asks in enumerate(changing) if asks and i not in beside and named_sound(parts[i][0])["track"]):
        beside[i] = {k for k in held if k > i and _another_sound(named_sound(parts[i][0]), held[k])}
    becomes = {k for k, (c, _) in enumerate(parts) if not triggered[k] and _becomes(c)}
    for i in (i for i in range(len(parts)) if triggered[i] or changing[i]):
        beside[i] = {*beside.get(i, ()), *(k for k in becomes if _goes_by_itself(parts[k][0], parts[i][0], k > i))}
    lines = {k for i, row in beside.items() for k in row & becomes if k < i and _of_a_line(parts[k][0])}
    speeds = _speeds(parts, triggered) if work_exists else {}
    asked = [shown[s : s + len(c)] for c, s in parts]
    values = {i: m.group() for i, whole in speeds.items() if whole and (m := _A_SPEED.search(asked[i]))}
    asked = ["每段" + values[i] if i in values else c for i, c in enumerate(asked)]
    aims = places.aims(asked, changing, kept, beside)  # "整体1.2倍速" is read as "每段1.2倍速" is
    found, last_segment = [], None
    for i, (clause, start) in enumerate(parts):
        j, scope = i + 1, clause
        while j < len(parts) and not triggered[j] and not wishes[j] and j not in beside.get(i, ()):
            scope += "," + parts[j][0]
            j += 1
        ruled_out = _NOT_VALUE.search(plain[start : parts[j - 1][1] + len(parts[j - 1][0])])
        named = {o["index"] for o in nz.analyze(clause)["ordinals"] if o["noun"]}
        sub = nz.analyze(scope)
        # "音乐太大了，第一段降3dB": what the lead-in complains about is what the change is for
        apart = beside.get(i, set())
        lead = next((k + 1 for k in range(i - 1, -1, -1) if triggered[k] or k in apart - becomes), 0)
        told = {k: plain[s : s + len(c)] for k, (c, s) in enumerate(parts) if lead <= k < j and k not in apart}
        own_segment = _segment(sub, ",".join(told.values()))
        if own_segment:
            itself = named_sound(",".join(words for k, words in told.items() if k >= i))
            if itself["track"] not in (None, "audio"):  # "音乐太吵了，第一段人声升2dB" is about the voice
                own_segment = {"index": own_segment["index"], "noun": own_segment["noun"], **itself}
            if i not in lines and (kept[i] is not True or not last_segment):  # "第1段降3dB，第3段别动，再改成1.5倍速"
                last_segment = own_segment
        elif last_segment and (sound := named_sound(clause))["track"] not in (None, "audio"):
            last_segment = {
                **{k: v for k, v in last_segment.items() if k != "own"},
                **sound,
            }  # "第2段音乐降3dB，人声升2dB"
        if aim := aims.get(i):
            sound = own_segment or named_sound(plain[start : start + len(clause)])
            if speeds.get(i) and "unread" in aim:
                aim = {"unread": aim["unread"].replace(asked[i], clause)}
            over = places.segment(aim, sound["track"]) | {k: sound[k] for k in ("own", "audio_id") if k in sound}
            if speeds.get(i) and over.get("places") == [[1, -1]] and not _EACH.search(clause):
                over["all"] = True
            if not last_segment or places.where(over) != places.where(last_segment):
                last_segment = over
        elif over_all[i] and not own_segment:
            last_segment = None  # "第3段降3dB,整体1.2倍速"
        for rule in triggered[i]:
            if (start, rule["id"]) in forbidden or _describes(rule["id"], sub, scope):
                continue
            params = _params(rule, sub, scope, attachments)
            if rule["id"] == "op.level":
                params["gain_db"] = level_step(clause)
            if rule["id"] in _TAKES_TIMES and not _times_whole(rules, rule, parts, triggered, i, scope):
                params = {k: v for k, v in params.items() if k not in ("times", "start", "end")}
            segment, said = last_segment, ",".join(told.values())
            until = parts[j - 1][1] + len(parts[j - 1][0])
            all_but = next((one for (s, e), one in left_out if s < until and e > parts[lead][1]), None)
            near = [parts[k][0] for k in beside.get(i, ()) if abs(k - i) == 1]  # "每段小一点,第3段太吵了"
            if rule["id"] == "op.level" and all_but is None and not _SOUND.search(",".join([said, *near])):
                continue  # "第2段放大一点" is about the picture
            if rule["id"] in _LEVELS and work_exists and not own_segment and not aims.get(i):
                if i and _apart(parts, i - 1) and i - 1 not in {op["clause"] for op in found}:
                    segment, said = None, plain[start : parts[j - 1][1] + len(parts[j - 1][0])]
                everywhere = (segment or {}).get("all")  # "整体1.2倍速,再降3dB"
                segment = _over_all(said, scope, None if everywhere else segment, all_but, found)
                if everywhere and "unread" in segment and not segment["track"]:
                    segment = {"index": None, "noun": "段", "whole": True, "track": "audio"}
            if rule["id"] == "op.speed" and not segment and speeds.get(i) is False:  # "改成1.2倍速"
                segment = {"index": None, "noun": "段", "track": None, "unread": clause.strip()}
            if rule["id"] in (*_OVER_CLIPS, "op.trim") and segment:
                params["segment"] = alone.noted(segment, said) if rule["id"] == "op.speed" else segment
            if materials:
                params["materials"] = True
            given = {*params, *(["gain_db"] if "gain_to_db" in params else [])}
            missing = [r for r in rule["required"] if r not in given]
            if ruled_out and rule["atomic"] not in _NEVER_WRITES:
                missing.append("ruled-out-value")
            if "segment" in params and len(named) > 1 and rule["id"] not in _OVER_CLIPS:
                missing.append("one-segment")  # "第1段和第2段入点…" is more than this one change
            found.append(
                {
                    "rule": rule["id"],
                    "atomic": rule["atomic"],
                    "params": {k: v for k, v in params.items() if k != "materials"},
                    "complete": not missing,
                    "missing": missing,
                    "clause": i,
                }
            )
    return _one_value_each(over_another(_without_lead_ins(found), parts))


def _without_the_drowned(plain, parts, triggered):
    """``plain`` without the sounds that a complaint names beside the one a change is of: "音乐盖住人声了,小一点" turns
    down the music, "音乐盖住人声了,人声大一点" the voice up; "人声听不清,音乐小一点" is no change of the voice."""
    for i, (clause, start) in enumerate(parts):
        if triggered[i] or not (told := DROWNED.search(clause)):
            continue
        near = [k for k in (*range(i + 1, len(parts)), *range(i - 1, -1, -1)) if triggered[k]]
        way = next((step for k in near if (step := _louder_by(parts[k][0]))), 0)
        names = [m.span() for m in re.finditer(SOUND_NAMES, told.group()) if m.group() not in ("声音", "音量")]
        by = re.search("[盖压]", told.group())
        if by and "被" in told.group():  # the loud ones, then the one that is drowned
            quiet = [span for span in names if span[0] < told.group().index("被")]
        elif by:
            quiet = [span for span in names if span[0] > by.start()] or names[1:]  # "音乐把人声盖住了"
        else:
            quiet = names
        spare = quiet if way < 0 else [span for span in names if span not in quiet] if way > 0 else []
        at = start + told.start()
        plain = _mask(plain, [(at + s, at + e) for s, e in spare])
    return plain


def _louder_by(clause):
    """Which way a clause changes a level: below 0 for less of it, 0 where it does not tell."""
    said = nz.parse_gain_db(clause)
    return said[0][0] if said else level_step(clause) or 0


_ON_TOP = re.compile(r"再(?=[降升提调减加]|往)")
_BY_ITSELF = re.compile(r"单独(?=[降升提调减加改]|把)|(?:改成|改为|换成)(?=[降升])")


def over_another(ops, parts):
    """``ops`` with ``over`` in the segment of one that goes on from another of the request or takes its place: "每段降
    3dB,最后1段再降1dB" is 4 dB there, "每段降3dB,最后1段改成降5dB" is 5 dB. Which clips have both the Work tells."""
    for i, op in enumerate(ops):
        segment = op["params"].get("segment") or {}
        clause = parts[op["clause"]][0]
        told = op["complete"] and "unread" not in segment and (segment.get("without") or _names_a_place(clause))
        kind = _OF_ONE_KIND.get(op["rule"]) if told else None
        more = kind == "level" and "gain_db" in op["params"] and _ON_TOP.search(clause)
        if not kind or not (more or _BY_ITSELF.search(clause)):
            continue
        before = [row for row in ops[:i] if _OF_ONE_KIND.get(row["rule"]) == kind and row["clause"] != op["clause"]]
        if any(may_be_one(row["params"].get("segment") or {}, segment, kind) for row in before):
            op["params"]["segment"] = dict(segment, over="more" if more else "instead")
    return ops


_OF_ONE_KIND = {"op.gain": "level", "op.level": "level", "op.speed": "speed"}


def may_be_one(before, segment, kind):
    """Whether a change may be of a clip and a sound that one before it is of, too: "整体降3dB" is of every sound."""

    def sound(row):  # "第2段", "第2段音量", "第2段原声" and "整条原声" are of the clip's own one
        by_itself = not row.get("whole") and "audio_id" not in row
        if row.get("own") is True or (by_itself and row.get("track") in (None, "audio")):
            return "own"
        return tuple(row.get(k) for k in ("track", "own", "audio_id"))

    def every_sound(row):
        return row.get("whole") and row.get("track") == "audio" and "audio_id" not in row

    def leaves_out(row, other):  # "除了音乐整体降3dB" is not of the music
        out, mine = row.get("without"), {k: other.get(k) for k in ("track", "own")}
        if not out or "audio_id" in other or every_sound(other):
            return False
        if sound(other) == "own":
            mine = {"track": "voice", "own": True}
        if mine["track"] == "music" and out.get("music"):  # "除了旁白和音乐以外的整体声音降3dB"
            return True
        return out["track"] == mine["track"] and out.get("own") in (None, mine["own"])

    alike = every_sound(before) or every_sound(segment) or sound(before) == sound(segment)
    alike = alike and not leaves_out(before, segment) and not leaves_out(segment, before)
    if kind == "level" and not alike:
        return False
    return reach.may_share(before, segment)


def _names_a_place(clause):
    """Whether a clause says of its own which clips or which sound it is about: "再降1dB" does not."""
    return bool(places.groups(clause) or places.names_a_clip(clause) or _whole_sound(clause))


def _says_all(clause):
    """Whether a clause names all of the piece itself: "整体降3dB,第3段太吵了" is no change of the 3rd clip alone."""
    return not places.groups(clause) and bool(_EVERYWHERE.search(clause) or places.counts_all(clause))


def _own_wish(clause):
    """Whether a clause asks for more of something in a clip of its own: "背景音乐降3dB,第3段再小一点" is two wishes."""
    return bool(_GOES_ON.search(clause)) and places.names_a_clip(clause)


def _apart(parts, i):
    """Whether clause ``i`` asks for more or less in a clip and the next is about a sound all through or all of it.

    The 3 dB of "第3段小一点,背景音乐降3dB" are not told of the 3rd clip; those of "第3段小一点,降3dB" are.
    """
    if i + 1 >= len(parts) or not places.names_a_clip(clause := parts[i][0]):
        return False
    after = parts[i + 1][0]
    more = _GOES_ON.search(clause) or level_step(clause) is not None
    own = _EVERYWHERE.search(after) or _track(after) in ("music", "voice")
    return bool(more and own and not places.names_a_clip(after))


def _without_lead_ins(ops):
    """``ops`` without "声音调低一点" where a number follows for the same place: "声音调低一点,降3dB" is 3 dB."""
    rows = [(op, op["params"].get("segment") or {}) for op in ops]
    spot = {id(op): (places.where(s), s.get("track"), s.get("audio_id"), s.get("own")) for op, s in rows}

    def same(op, other):  # "原声小一点,旁白降3dB" are two sounds; "人声小一点,原声降3dB" may be one
        return spot[id(op)][:3] == spot[id(other)][:3] and spot[id(op)][3] in (None, spot[id(other)][3])

    def told(op):
        return any(
            o["rule"] == "op.gain"
            and same(op, o)
            and ("gain_to_db" in o["params"] or o["params"].get("gain_db", 0) * op["params"]["gain_db"] > 0)
            for o in ops
        )

    return [op for op in ops if op["rule"] != "op.level" or not told(op)]


def _one_value_each(ops):
    """Two values for the same thing ("第1段2倍速，整体1.5倍速", "降3dB，再降2dB"): neither is the one to set."""
    by_place = {}
    for op in ops:
        for key in {"gain_db", "gain_to_db", "speed", "time"} & set(op["params"]):
            segment = op["params"].get("segment") or {}
            if "over" in segment:
                continue  # "第2段降3dB,第2段再降1dB"
            kind = op["params"].get("edge") if key == "time" else key.replace("gain_to_", "gain_")
            left_out = sorted(map(str, (segment.get("without") or {}).items()))
            sound = segment.get("audio_id"), segment.get("track"), segment.get("own"), *left_out
            place = (kind, places.where(segment), sound if kind == "gain_db" else None)
            by_place.setdefault(place, []).append((op, key))
    for rows in by_place.values():
        if len(rows) > 1:
            for op, key in rows:
                del op["params"][key]
                op["missing"].append(key.replace("gain_to_", "gain_"))
                op["complete"] = False
    return ops


# How strong a LUT is and how it reads between its points: "强度50%", "用四面体插值"
_LUT_SETTING = re.compile(
    r"不透明度|强度|浓度|插值(?:方式)?|[三3]线性|四面体|减半|[一1]半|\d成[半一二三四五六七八九]?|[%用按以设调改为成是到]"
    r"|(?i:\b(?:opacity|strength|intensity|trilinear|tetrahedral)\b)"
)


def _residue(words, ops):
    """``words`` without values, politeness and the symptom an operation of the same kind fixes."""
    if any(op["rule"] == "op.lut" for op in ops):
        words = _LUT_SETTING.sub("", words)
    words = _FILLER.sub("", _PARAM.sub("", words))
    for param, pattern in _SYMPTOM.items():
        if any({param, param.replace("gain_", "gain_to_")} & set(op["params"]) for op in ops):
            words = pattern.sub("", words)
    return words


def effect_asked(text):
    """The effect the words ask for that no edit of one segment gives ("淡入淡出", "加字幕"), or ``None``."""
    plain = re.sub(_NOT.pattern + r"[^,;.!?]*", lambda m: " " * len(m.group(0)), text)
    found = _EFFECT.search(_WHICH.sub(lambda m: " " * len(m.group(0)), plain))
    return found and found.group(0)


_EACH_BUT = re.compile(
    r"除[了开去]?[^,]{0,30}?(?:以外|之外|外)的?(?:(?:其[他它余]|剩[下余]|别)的?)?[每各几]*[个片]*段?"
)


def _more_asked(rules, clause, ops):
    """What the clause of an explicit operation asks for besides it: "淡入淡出" in "第1段降低3dB并淡入淡出".

    A part joined to the operation counts when anything in it is left unread; beside the operation itself only
    a known effect or edit does, because there every other word may be about the operation.
    """
    ids = {op["rule"] for op in ops}
    does = [m.span() for r in rules["explicit_ops"] if r["id"] in ids for m in re.finditer(r["trigger"], clause)]
    clause = _WHICH.sub(lambda m: " " * len(m.group(0)), clause)
    if any("audio_id" in (op["params"].get("segment") or {}) for op in ops):  # "音轨 bed 再降1dB"
        clause = re.sub(_BY_ID, lambda m: " " * len(m.group(0)), clause)
    segments = [op["params"].get("segment") or {} for op in ops]
    if any("places" in segment for segment in segments):  # "除了第1段以外的各段再降1dB"
        clause = _mask(clause, [m.span() for m in _EACH_BUT.finditer(clause)])
    opening = places.OPENING.match(clause)
    if opening and any({"places", "whole"} & set(segment) for segment in segments):  # "可是前2段再降1dB"
        clause = _mask(clause, [opening.span()])
    if ids & set(_LEVELS):  # "除了音乐和原声以外的整体声音降3dB"
        clause = _mask(clause, [m.span() for m in _BUT_A_SOUND.finditer(clause)])
    cuts = [m.span() for m in _JOINT.finditer(clause) if not any(s < m.end() and m.start() < e for s, e in does)]
    out = []
    for start, end in zip([0, *(e for _, e in cuts)], [*(s for s, _ in cuts), len(clause)], strict=True):
        part = clause[start:end]
        known = [m for m in (_EFFECT.search(part), _OTHER_EDIT.search(part)) if m]
        if "op.lut" in ids:
            known = [m for m in known if m.group(0)[-2:] not in ("调色", "滤镜")]  # what a LUT is for
        beside = any(s < end and start < e for s, e in does)
        if all(op["atomic"] in READ_ONLY for op in ops):
            more = known and not beside
        else:
            more = known or (not beside and len(_residue(_NAMES.sub("", part), ops)) >= 2)
        if more:
            at = min(m.start() for m in known) if beside else 0
            out.append(re.match(r"[^\d]*", part[at:]).group(0).strip() if beside else part.strip())
    return out


_NOT_PRODUCED = re.compile(
    r"(?:不用|不要|不需要|不必|无需|(?<![分特区个])别|先不|暂不|暂时不)[^,;。!?]{0,4}?(?:出片|导出|渲染)"
)


def delivery_said(text):
    """The delivery mode the words themselves name, ``"NO_RENDER"`` when they only rule out rendering, or ``None``."""
    rules = default_rules()
    mode, fired, _, forbidden = delivery_mode(rules, text, work_exists=False)
    if fired[-1] == "dm.default-when-produce-forbidden":
        return "NO_RENDER"
    if fired[-1] != "dm.default":
        return mode
    asked = _NOT_PRODUCED.sub("", text)  # "不要导出字幕" says nothing about the video
    return "PRODUCE" if re.search(rules["produce_words"], asked) and "PRODUCE" not in forbidden else None


_DELIVERY_WORDS = re.compile(
    r"(?:剪辑|拍摄|修改|改版)?方案|思路|建议|分析|诊断|评估|评价|点评|出片|成片|导出|渲染|动手"
    r"|可编辑|工程(?:文件)?|剪映|草稿|时间线(?:文件)?|EDL|XML|FCPXML"
)
_DELIVERY_FILLER = re.compile(
    r"然后|最后|只|先|就|再|请|给我|帮我|我|给|要|用|需要|出|做|看看?|直接|暂时|这次|现在|不|别|急着|着急|一下|[一这]?个|一份"
    r"|吧|行|了|即可|就好|好|的|可以|没问题|嗯|就这样|[按照]这个|\W|_"
)


def only_delivery(text):
    """Whether the words say how to deliver and nothing else: "只给方案", "先不要渲染", "直接出片".

    "做成15秒短视频" and "写个口播稿" name a delivery too, but also what to make: those are requests.
    """
    return delivery_said(text) is not None and not _DELIVERY_FILLER.sub("", _DELIVERY_WORDS.sub("", text))


_COMPLAINS = re.compile(
    r"太|偏|过于|有点|有些|感觉|好像|[小大轻响低高快慢吵弱]了|听不[清见到]|[盖压](?:住|过)"
)  # how it is, not what to do


def of_another_clip(clause, ops):
    """Whether a clause is about a clip that none of the operations changes.

    Beside "第2段降6dB" the words of "第3段小一点" are no symptom that the 6 dB mend.
    """
    if "比" in clause or not places.names_a_clip(clause):
        return False
    many = 100  # clips there could be, to tell the last from the 3rd
    aim = places.read(clause) or {"unread": clause}
    if "unread" in aim:
        aim = {"places": [place for group in places.groups(clause) for place in group["places"]], "but": False}
    segments = [op["params"].get("segment") or {} for op in ops]
    done = {n for one in segments for n in places.positions(one, many) or ()}
    everywhere = any(one.get("whole") and one["track"] == "audio" and one.get("own") is not False for one in segments)
    return not aim["places"] or not (everywhere or done.issuperset(places.among(aim, many)))


def of_a_part(clause, ops):
    """Whether a clause wants more or less for some of the clips that the operations before it change alike: "全部升1dB,第1段小
    一点" is no more words for the 1 dB."""
    found = [m for m in _LOUDER_OR_NOT.finditer(clause) if m["verb"] or m["bit"] or m["few"]]
    aim = places.read(clause) if found and not _COMPLAINS.search(clause) and places.names_a_clip(clause) else None
    if not aim or not aim.get("places") or not all(op["rule"] in _LEVELS for op in ops):
        return False
    many = 100
    here = places.among(aim, many)
    each = [op["params"].get("segment") or {} for op in ops]
    return all(one.get("whole") or set(here) < set(places.positions(one, many) or ()) for one in each)


_OF_LEVEL = re.compile(r"[吵响轻弱声音]")
_OF_SPEED = re.compile(r"[快慢拖]")


def left_open(text, ops, free):
    """The clauses that say how a clip or a sound is which no operation is about: "第2段降3dB,第3段太小声了".

    They say nothing of what to do, so nothing is done; but the user is to hear of it. "第2段太吵了,降3dB" is
    answered by the change beside it.
    """
    used, out = {op["clause"] for op in ops}, []
    for i, (clause, _) in enumerate(clauses(joined_exception(text))):
        if ops and i not in used and clause not in free and _COMPLAINS.search(clause):
            out.append(clause)
    return still_open(out, ops)


def still_open(clauses, changes):
    """Those of the clauses that none of the changes is about; a change is anything with ``params``."""
    return [clause for clause in clauses if not _answered(clause, changes)]


def _answered(clause, ops):
    """Whether one of the changes is to what the clause complains of: its clip, its sound, its speed or level."""
    if DROWNED.search(clause):  # "人声听不清" is mended by less music as well as by a louder voice
        return any("speed" not in op["params"] for op in ops) and not of_another_clip(clause, ops)
    speed, level = _OF_SPEED.search(clause), _OF_LEVEL.search(clause)
    if bool(speed) != bool(level):
        ops = [op for op in ops if ("speed" in op["params"]) == bool(speed)]
    sound = named_sound(clause) if level and _track(clause) in ("music", "voice") else None
    if sound:
        ops = [op for op in ops if _is_heard_in(sound, op["params"].get("segment") or {})]
    return bool(ops) and not of_another_clip(clause, ops)


def _is_heard_in(sound, segment):
    """Whether a change of ``segment`` reaches the ``sound``; without a track it is the clip's own recording."""
    track, own = segment.get("track"), segment.get("own", True if segment.get("track") is None else None)
    if track == "audio" and "audio_id" not in segment:
        return True
    if sound["track"] == "music" or track == "music":
        return sound["track"] == track
    return None in (own, sound.get("own")) or own == sound["own"]


def free_clauses(rules, text, ops, spans):
    """Clauses, or parts of one, that ask for something beyond the explicit operations and constraints."""
    used = {op["clause"] for op in ops}
    out, parts = [], clauses(joined_exception(text))
    for i, (clause, start) in enumerate(parts):
        if i in used:
            kept = [(max(s - start, 0), min(e - start, len(clause))) for s, e in spans if s < start + len(clause)]
            kept += [m.span() for m in REST_KEPT.finditer(clause)]
            out += _more_asked(rules, _mask(clause, kept), [op for op in ops if op["clause"] == i])
            continue
        if any(s < start + len(clause) and start < e for s, e in spans):
            continue
        if any(re.search(r["regex"], clause) for r in rules["confirmation"]) or (i and COURTESY.fullmatch(clause)):
            continue
        if any(op["rule"] in _OVER_CLIPS for op in ops) and places.takes_out(clause):
            continue  # "都降3dB，第2段除外": read with the change it is taken out of
        # what a clause says next to how it is now still asks for something ("现在是2倍速的那段换成产品图")
        wanted = _AS_IT_IS.sub("", clause) if _only_describes(rules, clause, text, ops) else clause
        wanted = REST_KEPT.sub("", wanted)
        elsewhere = not _COMPLAINS.search(wanted) and of_another_clip(wanted, ops)
        # "再小一点" after "第2段降6dB" is no symptom that the 6 dB mend; "声音再小一点,降3dB" tells how much
        behind = used and i > max(used)
        elsewhere = elsewhere or (behind and (_GOES_ON.search(wanted) or of_a_part(wanted, ops))) or _apart(parts, i)
        if len(_residue(wanted, [op for op in ops if op["rule"] not in _OVER_CLIPS] if elsewhere else ops)) >= 2:
            out.append(clause)
    return out


def apply(utterance, *, work_exists=False, materials=0, attachments=(), rules=None, settled_mode=None, names=()):
    """Return the partial task spec fields R1 can decide, with fired rule IDs and locked fields.

    ``settled_mode`` is the delivery mode the user chose when the words ask for two at once. ``names`` are the
    files supplied: a number in one of them is no time, level or speed.
    """
    rules = rules or default_rules()
    analysis = nz.analyze(utterance, names)
    text = analysis["text"]
    freeze = extract_freeze(rules, text)
    negations = extract_negations(rules, text)
    mode, mode_rules, conflict, forbidden = delivery_mode(
        rules, text, work_exists=work_exists, frozen_spans=freeze["spans"]
    )
    if settled_mode:
        mode, conflict = settled_mode, None
    ops = explicit_ops(
        rules, analysis, materials=materials, attachments=attachments, negations=negations, work_exists=work_exists
    )
    constraint_spans = freeze["spans"] + [n["span"] for n in negations]
    constraint_spans += [(s, s + len(c)) for c, s in clauses(joined_exception(text)) if PLACE_KEPT.fullmatch(c)]

    def beyond():  # "先给方案" is read already, as the delivery mode
        return [c for c in free_clauses(rules, text, ops, constraint_spans) if not only_delivery(c)]

    if any(op["rule"] == "op.level" for op in ops) and (
        not all(op["complete"] for op in ops) or beyond()
    ):  # without a number only a request read to the last word is one change of level
        ops = [op for op in ops if op["rule"] != "op.level"]
    free = free_clauses(rules, text, ops, constraint_spans)
    mode_ok = mode in ("PRODUCE", "REVISION") or (mode == "ANALYZE" and all(op["atomic"] in READ_ONLY for op in ops))
    fast_path = None
    settled = ops and all(op["complete"] for op in ops) and not beyond() and not _JUDGMENT.search(text) and not conflict
    if settled and mode_ok:
        fast_path = [{"atomic": op["atomic"], "params": op["params"], "rule": op["rule"]} for op in ops]
    confirmation = [r["id"] for r in rules["confirmation"] if re.search(r["regex"], text)]
    missing = []
    if conflict:
        missing.append("delivery-conflict")
    if not materials and not work_exists and mode not in ("PLAN",) and not confirmation:
        missing.append("materials")
    # "把那段删了" points into a work or material without saying where; "这段口播" names the material itself
    if re.search(rules["missing"]["pronoun_target"], text) and (work_exists or materials) and not analysis["ordinals"]:
        missing.append("target")
    elif work_exists and re.search(rules["missing"]["part_of_unsaid_clip"], text) and not analysis["ordinals"]:
        missing.append("target")  # "那段的声音小一点" is about one clip, whichever kind of video it is in
    if re.search(rules["missing"]["relative_change"], text) and not work_exists:
        missing.append("previous-version")
    nothing = any(n["rule"] == "ng.no-operation" for n in negations)
    nothing = nothing or any(_only_describes(rules, clause, text) for clause, _ in clauses(text))
    if nothing and not ops and not free:
        missing.append("change")  # the words only say what not to do, or how it is now
    locked = ["delivery_mode"] if mode_rules and mode_rules[-1] not in ("dm.default",) else []
    if freeze["frozen"] or freeze["all_except"]:
        locked.append("frozen")
    return {
        "normalized": text,
        "delivery_mode": mode,
        "forbidden_modes": sorted(forbidden),
        "frozen": freeze["frozen"],
        "protected": freeze["protected"],
        "frozen_all_except": freeze["all_except"],
        "voices": {field: kinds for field, kinds in freeze["voices"].items() if kinds},
        "frozen_tracks": freeze["tracks"],
        "negations": [{k: n[k] for k in ("action", "object", "rule")} for n in negations],
        "explicit_ops": ops,
        "free_clauses": free,
        "left_open": left_open(text, ops, free),
        "fast_path": fast_path,
        # "背景音乐降3dB,先给方案": what is to change is as plain as without the last words
        "planned_edit": bool(settled) and mode == "PLAN" and all(op["rule"] in _OVER_CLIPS for op in ops),
        "requires_confirmation": confirmation,
        "missing": missing,
        "ask": bool(missing),
        "locked_fields": locked,
        "fired_rules": mode_rules + freeze["fired"] + [n["rule"] for n in negations] + confirmation,
        "rules_version": rules["version"],
    }
