"""Session intent stack (roadmap batch 1.3, M3.6, gap G4): follow-up turns in one conversation.

Keyless and deterministic. Each turn is compiled by ``task_spec.compile_spec`` and then settled
against the conversation so far:

- an answer to the previous question (``第一个``, or an option's label) takes that option, never one it turns down;
- a correction (``不对，是第三段``, ``不是访谈，是单人口播``, ``我要的是…``) records the old understanding
  as rejected: a bare segment swaps the segment in the previous intents, anything else is routed
  again with the rejected scenario left out, and a remainder that names no scenario only changes
  the delivery mode;
- a relative change (``再短一点``, ``再快一点``, ``再大声一点``) takes the value from the active intent
  and moves it one default step; the value used is written down as an assumption. One that names another
  place or track (``第二段再快一点`` after an edit of the first) is a revision of its own, and one the words
  forbid (``别再快一点``) changes nothing;
- a follow-up that names no scenario (``再来一版``) keeps the active scenario;
- ``刚才那版``, ``上一版``, ``第2版`` point at the turn that delivered that version;
- frozen objects, protected items and negations stated earlier stay in force, places by number included
  (``第三段别动``), until the user frees them (``第三段可以动了``).

Relative changes and corrections produce absolute values against the same base as the turn they
change (``+3dB`` then ``再大声一点`` is ``+6dB`` on the original, not ``+3dB`` on top of ``+3dB``), so
redoing a turn never compounds. Nothing here calls a model; what the stack cannot settle stays a
question in the spec.
"""

import copy
import json
import re

from harness.intent import (
    agreement,
    answers,
    by_id,
    from_now,
    further,
    held_back,
    in_full,
    kept_only,
    named_change,
    other_place,
    planned,
    route,
    rules,
    same_again,
    second_thoughts,
    step_values,
    take_back,
    task_spec,
    taste,
    undone,
    voices,
)
from harness.intent import normalize as nz
from harness.intent import places as clip_places
from harness.plan import candidates

LOCAL_REVISION = candidates.LOCAL_REVISION
WRITE_MODES = ("PRODUCE", "REVISION", "EDITABLE")
NAMED_MIN_SCORE = 0.3  # below this the turn is treated as naming no scenario of its own
CORRECTION_QUESTION = "哪里不对？可以直接说要改成什么，比如“是第三段”或“我要的是竖版”。"
OTHER_PLACE_QUESTION = "要改的是哪里、改成什么样？请连起来再说一遍，比如“第3条字幕颜色换成黄色”。"
OTHER_TIME_QUESTION = (
    "截图和提取声音看的是整条视频里的时间，某一段里的第几秒我分不清。请说整条视频里的时间，比如“1分20秒”。"
)
WHICH_CHANGE_QUESTION = "上一轮改了不止一处，是哪一处不对？请把对的改法整句再说一遍，比如“第1段降3dB，第3段降6dB”。"
NOTED_QUESTION = "好，记下了。要做什么改动？"
PLAN_WAITS = "“{}”记下了。方案还没有做：照着做，请说“可以”；还要改哪里，直接说就行。"
PERHAPS_PLANNED = (
    "方案还没执行，里面改的是{}；{}和它是不是同一条，我拿不准，所以没有动。"
    "请连同一共要改多少一起说，比如“{}降6dB”，要马上改就加一句“直接出片”。"
)
_ENDS = " ,.!，。！"
_MAKES_ONE = re.compile(r"做|剪|拍|视频|片子|短片|(?i:\b(?:make|cut|edit|video)\b)")  # a new wish, not an answer
KEPT_QUESTION = agreement.KEPT_QUESTION
DROPPED_QUESTION = "刚才那个要求还没有执行，已经取消，作品没有变。要做什么改动？"
STEPS = {"target_duration_s": 0.2, "speed": 0.25, "gain_db": 3.0}  # the duration step is a ratio
SPEEDS = (0.5, 2.0)  # what the runtime can render (``judgments.SPEED_RANGE``)
LABELS = {"target_duration_s": "目标时长（秒）", "speed": "倍速", "gain_db": "增益（dB）"}
WORDS = {
    ("target_duration_s", -1): "shorter",
    ("target_duration_s", 1): "longer",
    ("speed", 1): "faster",
    ("speed", -1): "slower",
    ("gain_db", 1): "louder",
    ("gain_db", -1): "quieter",
}
_KEYS = {"gain_db": ("gain_db", "gain_to_db")}  # "设为-4dB" states a volume as much as "降3dB" does
_BIT = r"[一1]?(?:点|些)"
_HEARD = "(?:声音|音量|(?<=[音配]乐)|(?<=[人原]声)|(?<=旁白)|(?<=解说)|(?<=配音)|(?<=bgm))"  # "音乐再小一点"
_BY_ID = re.compile(rules.TRACK_ID.pattern + r"\s*")
RELATIVE = [
    (
        re.compile(
            rf"再(?:短|精简|紧凑|压缩|压){_BIT}|还是(?:太|有点)长|\b(?:a bit |a little |even )?shorter\b", re.IGNORECASE
        ),
        "target_duration_s",
        -1,
    ),
    (
        re.compile(rf"再长{_BIT}|还是(?:太|有点)短|\b(?:a bit |a little |even )?longer\b", re.IGNORECASE),
        "target_duration_s",
        1,
    ),
    (re.compile(rf"再快{_BIT}|\bfaster\b", re.IGNORECASE), "speed", 1),
    (re.compile(rf"再慢{_BIT}|\bslower\b", re.IGNORECASE), "speed", -1),
    (re.compile(rf"再(?:大声|响){_BIT}|{_HEARD}再(?:调|开)?大{_BIT}|\blouder\b", re.IGNORECASE), "gain_db", 1),
    (
        re.compile(rf"再(?:小声|轻){_BIT}|{_HEARD}再(?:调|关)?[小低]{_BIT}|\b(?:quieter|softer)\b", re.IGNORECASE),
        "gain_db",
        -1,
    ),
]
# Words around a relative change that name no place of their own: "老板说整体还能再短一点吗", "make it a bit faster"
_NOWHERE = re.compile(
    r"谢谢|辛苦了?|(?:老板|客户|甲方|领导|朋友|大家|他们|我们?|你们?|[他她])(?:说|觉得|想要?|希望|反馈|要求)?"
    r"|整体|整个|整片|全片|全部|全长|成片|视频|片子|影片|作品|内容|片长|总?时长|长度|时间|节奏|语速|速度|声音|音量"
    r"|这1?[版条个段]|那1?[版条个段]|刚才|上面|[这那它把将给让帮请]|麻烦|基础上?|[在上里]"
    r"|能不能|可不可以|是不是|要不要|可以|需要|希望|觉得|感觉|好像|应该|最好|稍微|稍|可能|[能要想会得好行]"
    r"|但是?|不过|可是|然后|所以|那么|另外|还是|还|也|都|就|再|又|太|挺|很|有点|有些|更|最后|第1|1下|[一1]?[点些]"
    r"|[剪改调做弄放变搞讲说加]|[的地得了吗吧呢啊呀哈嘛哦成到]"
    r"|\b(?:make|it|a|an|bit|little|even|much|some|slightly|please|the|this|that|whole|video|clip|cut|version|thing|"
    r"still|could|can|would|you|be|is|too|just|now|again|speed|sound|volume|audio|let'?s|i|we|want|like|to|way|more|"
    r"go|play|get|and|then|ok|okay|yes)\b",
    re.IGNORECASE,
)
_EDGES = ("开头", "最前", "结尾", "末尾")
_COMPLAINT = re.compile(r"太|有点|有些|过于|还是|不够|偏|嫌|听不|看不")
_YES_NO = re.compile(r"要不要|想不想|用不用|需不需要|是不是|可不可以|能不能|好不好|行不行")
_NEVER = re.compile(
    rules._NOT.pattern + r"|(?<!是)不是|没(?:有)?(?:让|叫|说|要)|(?i:\b(?:not|no|can'?t|cannot|stop)\b)"
)
_ONLY_NAMES = re.compile(r"(?:\s|[把将那这的呢吧啊]|" + "|".join(rules.TRACK_WORDS.values()) + r")*")
# a clause that remarks on the piece and asks for nothing: "音乐挺好", "现在有点拖"; "还是加上字幕吧" asks for something
_REMARK = re.compile(
    _COMPLAINT.pattern
    + r"|[好棒赞]|不错|满意|喜欢|可以|没问题|(?i:\b(?:ok|okay|good|nice|fine|great|love|like|perfect)\b)"
)
_JOB = re.compile(
    r"[加换删裁拆抠]|配(?![乐音色])|剪(?!辑)|转(?![场折])|颜色调|(?<![色语强格单])调(?![子性色])|改(?!动)|去掉|提取|静音|翻译|合并"
    rf"|[做出来](?=[一1]?[个版条张份段])|(?:[大小高低暗暖冷粗细淡浓轻响多少长短快慢]|[亮重](?!点)|柔和|明显){_BIT}"
    r"|(?i:\b(?:add|remove|cut|extract|translate|put|change|replace|delete|crop|mute|swap)\b)"
)
_SMALL_TALK = re.compile(r"看看?|效果|发|给|(?i:\b(?:thanks?|thank|cheers)\b)")
_EXPORT = re.compile(r"导出|生成|输出|(?i:\bexport\b)")  # delivering the piece is no job of its own: "然后导出成片"
_LENGTH_AFTER = re.compile(r"(?:缩短|[缩压剪改变做]|控制|限制|保持|不(?:要)?超过|[成到在])*\s*$")
_LENGTH_BEFORE = re.compile(r"\s*(?:以内|之内|内|左右)?")
_HOW = re.compile(r"[\u4e00-\u9fff]得")  # "剪得不错" says how it was cut
# a clause that only calls the work off: "别剪了", "不要再来一版了", "不用了", "算了"
_CALLED_OFF = re.compile(
    r"\s*(?:那|还是|就|先|暂时|我说|请|你)*(?:(?:不要|不用|不必|不想|不需要|别)(?:再|继续)*(?:给我|帮我)?"
    r"(?:[来做弄剪改动调换搞]|渲染|生成|导出|处理|继续|加?快|[放减]?慢|[缩剪]?短|[加变]?长|大声|小声|响|轻|紧凑|精简|压缩)?"
    r"(?:[一1]?(?:版|遍|次|条|个|点|些))?|算|停(?:[一1]?下来?|止)?|到这里?|就这样|到此为止)(?:了|啦|吧|啊)*\s*"
    r"|\s*(?:please\s+)?(?:stop|never ?mind|forget it|don'?t|cancel(?: (?:it|that))?)(?:\s+(?:it|that|this))?\s*",
    re.IGNORECASE,
)
# To "想换成什么样的？" or "要截第几秒的画面？": the wish is dropped. "不要音乐了" would be one of its own
_LET_BE = re.compile(
    r"(?:(?:那|还是|就|先|暂时|我)*(?:算了|取消|(?:不|不用|不要|不想|不必|别)再?(?:换|改|截图?|提取|弄)(?:颜色|字体|音乐|声音|(?<!截)图)?"
    r"|(?:颜色|字体|音乐)(?:先|就)*不动|(?<![换改截取弄])(?<!截图)(?:颜色|字体|音乐)(?:先|就)*不[换改]|这样|保持(?:原样|不变)|不变)[了吧啊啦]*[\s,.;]*)+"
)
# To "想换成什么样的？拿不准的话，我先出两三个对照": no need of those, or no to all of it, so it is asked again
_BARE_NO = re.compile(r"[\s,.!]*(?:不|否|no|nope)[\s,.!了啊哦]*", re.IGNORECASE)
_CORRECT = re.compile(
    r"^\s*(?:不对|不是这样|不是这个(?:意思)?|错了|搞错了|弄错了|理解错了"
    r"|(?:我|你|刚才?|是|\s)*(?:[搞弄说讲打写记选改]错了?|口误)(?:了|啦)*"
    r"(?=[\s,.!。！]|$|(?:应该)?是(?!不是)|第\d+[段条个]\s*$|[升降加减提]\D{0,2}\d)"  # not "说错的地方剪掉"
    r"|不(?=,\s*(?:应该)?(?:是(?!吧)|(?:最后|倒数)|第\d|[升降加减提]\D{0,2}\d))"  # "不,第3段"
    r"|no\b(?!\s+\w+er\b)|nope\b|not that\b)[\s,.!。！]*",
    re.IGNORECASE,
)
_NOT_GOOD = re.compile(
    r"(?:还是|这样|这版)?不(?:太|大|是很)?(?:行|好|可以|满意|喜欢|理想)[啊呀吧了的哦\s,.!]*"
)  # of what was made
_MEANT = re.compile(r"^\s*(?:我说的是|我要的是|我指的是|我是说|应该是|i meant|i mean)\s*", re.IGNORECASE)
_NOT_X_BUT_Y = re.compile(r"^\s*不是(?P<x>[^,]{1,16}?)[,\s]*(?:而)?是(?P<y>.+)$")
_Y_NOT_X = re.compile(r"^\s*(?:应该)?是(?P<y>[^,]{1,16}?),\s*(?:而)?不是(?P<x>[^,]{1,16}?)[啊呀吧\s]*$")
_LEAD = re.compile(r"^[\s,]*(?:而)?是\s*")
_FILLER = re.compile(r"[\s,.!。！~吧啊呀哦的那这个]")
_REF_LAST = re.compile(
    r"刚才(?:那|这)?1?(?:版|个|条)|上1?版|上1个版本|之前(?:那|的)?1?版|上次(?:那|的)?1?(?:版|个)|"
    r"\b(?:last|previous) version\b",
    re.IGNORECASE,
)
# not a file ("v2.mp4") and not "第2版式"
_REF_N = re.compile(r"第(\d+)个?版(?![式面块])|\b(?:v|version )(\d+)\b(?![.\-]\w)", re.IGNORECASE)
_START_FROM = re.compile(r"(?:版本?|\d)\s*的?基础")
_MAKES_VERSIONS = re.compile(r"(?:出|做|剪|来|生成)[^\d,;。第]{0,2}第?\d+个?版")  # "做2版，第1版短一点", "出第2版"
_VERSION_PHRASE = re.compile(
    rf"(?:就|请)?(?:在|用|按|以|从|基于|把)?(?:{_REF_N.pattern})本?的?(?:基础)?上?的?(?:来改?)?", re.IGNORECASE
)
# what "先恢复到那一版，还是直接在现在这一版上改？" is answered with
_WHICH_VERSION = ({"label": "先恢复到那一版"}, {"label": "直接在现在这一版上改"})
_CHANGE_THIS_ONE = re.compile(
    r"(?:(?:不用|不要|不必|先不|别|不)恢复了?,?)?(?:那就|就|还是|请)*(?:直接改|(?:直接)?(?:在|用|按|改)?(?:现在|当前|目前|最新)(?:的|这)*1?个?版本?"
    r"的?(?:基础)?上?(?:直接|继续)?(?:改|来|做)?)(?:就行|就好|就可以|吧|了)*"
)
_ORDINALS = (
    (1, r"第1(?:个|种|项)?|1|前者|头1个|first"),
    (2, r"第2(?:个|种|项)?|2|后者|second"),
    (3, r"第3(?:个|种|项)?|3|third"),
)


class _Without:
    """A retriever view that leaves out rejected scenarios."""

    def __init__(self, inner, exclude):
        self.inner, self.exclude = inner, set(exclude)

    def search(self, *args, **kwargs):
        found = self.inner.search(*args, **kwargs)
        return dict(found, candidates=[c for c in found["candidates"] if c["id"] not in self.exclude])


def _relative_words(text):
    """``(param, sign, span, wanted)`` for each relative change named; ``wanted`` is False when it is forbidden.

    In doubt a change counts as forbidden: a question costs less than an edit the user said no to.
    """
    out = []
    text = _BY_ID.sub(lambda m: "声音".rjust(len(m.group(0))), text)  # "音轨 bed 再小一点" is about a sound
    for clause, start in rules.clauses(_YES_NO.sub(lambda m: " " * len(m.group(0)), text)):
        for pattern, param, sign in RELATIVE:
            for m in pattern.finditer(clause):
                no = _NEVER.search(clause[: m.start()]) or rules._NOT_AFTER.search(clause[m.end() :])
                out.append((param, sign, (start + m.start(), start + m.end()), not no))
    return out


def relative_changes(normalized):
    """The relative changes the words ask for, in the order of ``RELATIVE``."""
    wanted = {(param, sign) for param, sign, _, ok in _relative_words(normalized) if ok}
    return [(param, sign) for _, param, sign in RELATIVE if (param, sign) in wanted]


def _is_open(clause):
    """Whether a clause wishes for another level, or for a speed in numbers, and names no place: "再小声一点", "音量降2dB".

    "音乐挺好" beside "再快一点" says nothing of what is to be faster."""
    louder = any(param == "gain_db" for param, _ in relative_changes(nz.spoken(clause)))
    if further.is_one(clause) or louder:
        return not further.names_a_place(clause)
    ops = [op["params"] for op in rules.apply(clause, work_exists=True)["explicit_ops"]]
    return (
        bool(ops)
        and all({"gain_db", "gain_to_db", "speed"} & {*params} for params in ops)
        and not further.names_a_place(clause)
    )


def _is_open_and_new(clause):
    """``_is_open`` for a wish that does not go on from what was changed: "音量降2dB" and not "再降2dB"."""
    return _is_open(clause) and not further.is_one(clause) and not relative_changes(nz.spoken(clause))


def calls_off(normalized):
    """True when the words only say what not to do: "别再快一点", "不要再来一版了", "算了"."""
    refused = [span for _, _, span, ok in _relative_words(normalized) if not ok]
    off, more = False, False
    for clause, start in rules.clauses(normalized):
        no = _CALLED_OFF.fullmatch(clause) or agreement.NO.fullmatch(clause)
        if no or any(start <= a < start + len(clause) for a, _ in refused):
            off = True
        elif re.sub(r"[\W_]+", "", _NOWHERE.sub("", clause)) and not rules.only_delivery(clause):
            more = True
    return off and not more and not agreement.no_and_yes(normalized)


def versions_named(normalized):
    """The numbers of the versions the words start from: "在第1版基础上", else every "第N版" in them."""
    refs = [(int(next(filter(None, m.groups()))), m.end()) for m in _REF_N.finditer(normalized)]
    starts = [n for n, end in refs if _START_FROM.match(normalized, end - 1)]
    return list(dict.fromkeys(starts or [n for n, _ in refs]))


def _states(param, params):
    """Whether ``params`` hold a value for what a relative change is about."""
    return any(key in params for key in _KEYS.get(param, (param,)))


def _spot(params):
    """``(segment index, track)`` an atomic change is about; "第一段音量" names no track of its own.

    For several segments the first is what ``places.where`` makes of them.
    """
    segment = params.get("segment") or {}
    return clip_places.where(segment), None if _sound(segment) == "audio" else _sound(segment)


def _sound(segment):
    """What tells one sound from another: its track, and which voice ("voice:own") or which one by its id it is."""
    track, own = segment.get("track"), segment.get("own")
    if segment.get("audio_id"):
        return f"audio:{segment['audio_id']}"
    return track if own is None else f"{track}:{'own' if own else 'over'}"


def _segment(sound):
    """The part of a segment ``_sound`` makes ``sound`` of."""
    track, _, more = sound.partition(":")
    if track == "audio" and more:
        return {"track": track, "audio_id": more}
    return {"track": track, "own": more == "own"} if more else {"track": track}


def _may_mean(named, sound):
    """Whether words for a sound may mean this one: "人声" may be the clip's own as well as one laid over it."""
    return named in (None, sound) or (named == "voice" and (sound or "").startswith("voice:"))


def _is_about(params, named):
    """Whether what ``named_place`` found is, or may be, the place and track an atomic change is about."""
    if not named:
        return named is None
    segment = params.get("segment") or {}
    return named[0] in (None, clip_places.where(segment)) and _may_mean(named[1], _sound(segment))


def valued_track(normalized):
    """The track a clause that gives a number is about ("再小声一点，人声升2dB"), or ``None``."""
    changes = [span for _, _, span, ok in _relative_words(normalized) if ok]
    for clause, start in rules.clauses(candidates.asked(normalized)):
        found = [k for k, words in rules.TRACK_WORDS.items() if k != "audio" and re.search(words, clause)]
        found = ["audio"] if rules.TRACK_ID.search(clause) else found
        if found and re.search(r"\d", clause) and not any(start <= a < start + len(clause) for a, _ in changes):
            return _sound({**rules.named_sound(clause), "track": found[0]})
    return None


def named_place(normalized):
    """What a relative change is aimed at: ``None`` (nothing named), ``(segment index, track)``, or ``False``
    when the words name something the program cannot place ("那个大叔说话的地方再快一点")."""
    text = candidates.asked(normalized)
    changes = [(param, span) for param, _, span, ok in _relative_words(normalized) if ok]
    index, tracks, at_change = [], [], False
    for clause, start in rules.clauses(text):
        spans = [(a - start, b - start) for _, (a, b) in changes if start <= a < start + len(clause)]
        at_change, by_id = at_change or bool(spans), [*rules.TRACK_ID.finditer(clause)]
        rest = rules._mask(clause, [*spans, *(m.span() for m in by_id)])
        # "第一，再短一点" and "最后再短一点" order the work; only a noun or "开头", "结尾" makes a place
        places = [o for o in nz.parse_ordinals(rest) if o["noun"] or rest[slice(*o["span"])][:2] in _EDGES]
        rest = rules._mask(rest, [o["span"] for o in places])
        found = [k for k, words in rules.TRACK_WORDS.items() if k != "audio" and re.search(words, rest)]
        if all(param == "target_duration_s" for param, _ in changes):
            found = [k for k in found if k != "voice"]  # "口播再短一点" is the piece itself
        found = [_sound({**rules.named_sound(rest), "track": k}) if k == "voice" else k for k in found]
        found += [_sound(rules.named_sound(m.group(0))) for m in by_id]
        if spans:
            for words in (*rules.TRACK_WORDS.values(), _REF_LAST, _REF_N, _NOWHERE):
                rest = re.sub(words, " ", rest)
            if re.sub(r"[\W_]+", "", rest):
                return False
        elif not (
            (_COMPLAINT.search(clause) and not _JOB.search(clause))
            or _ONLY_NAMES.fullmatch(rest)
            or (places and not at_change)
        ):
            continue  # "音乐挺好，再短一点", "再短一点，第二段加个字幕": not what this change is aimed at
        index += [o["index"] for o in places]
        tracks += found
    if any(t.startswith("voice:") for t in tracks):  # "人声太大了，原声再小一点": the plainer word is no other sound
        tracks = [t for t in tracks if t != "voice"]
    if len(set(index)) > 1 or len(set(tracks)) > 1:
        return False
    return (index[0] if index else None, tracks[0] if tracks else None) if index or tracks else None


def stated_length(clause):
    """Seconds, when the clause states the length of the piece and nothing else: "压到30秒", "30秒以内就行"."""
    rows = nz.parse_lengths(clause)
    if not rows:
        return None
    seconds, (start, end) = rows[0]
    rest = _LENGTH_AFTER.sub("", clause[:start]) + "," + clause[_LENGTH_BEFORE.match(clause, end).end() :]
    return None if re.sub(r"[\W_]+", "", _NOWHERE.sub("", rest)) else seconds


def other_clauses(normalized):
    """What a turn says beside its relative change: ``(asks, unclear)``.

    "再出一个竖版" asks for something; "观众没耐心" and "谢谢" do not, whatever a search makes of them.
    """
    text = candidates.asked(normalized)
    changes = [start for _, _, (start, _), _ in _relative_words(normalized)]
    asks, unclear = [], []
    for clause, start in rules.clauses(text):
        if any(start <= at < start + len(clause) for at in changes) or _CALLED_OFF.fullmatch(clause):
            continue
        if agreement.told_to_go(clause) == agreement.GO:  # "再小声一点，直接改"
            continue
        if stated_length(clause) is not None:
            continue
        said = _HOW.sub(" ", clause)
        if _JOB.search(said) or _EXPORT.search(said) or rules._triggered(rules.default_rules(), clause, normalized):
            asks.append(clause.strip())
        elif not _REMARK.search(said) and re.sub(r"[\W_]+", "", _NOWHERE.sub("", _SMALL_TALK.sub("", clause))):
            if not _ONLY_NAMES.fullmatch(rules._mask(clause, [o["span"] for o in nz.parse_ordinals(clause)])):
                unclear.append(clause.strip())
    return asks, unclear


# "你看着办", "帮我弄一下", "改好发我": words that leave a wish as it is
_PLEASE = re.compile(
    r"(?:那|就|请|麻烦|拜托|帮我|给我|[你您]们?|来|看着|尽快|赶紧|快点?|再|\s)*(?:(?:[改调弄搞办定做]|处理|看着办)(?:[完好]了?|[1一]下|[1一]?[版遍次])?)?"
    r"(?:(?:后|了|再|就|直接)*(?:发(?:给)?我?|给我|导出|出[1一]?版))?[吧啊呀了哦\s!.~]*"
)


def _is_polite(clause):
    """Whether a clause asks for nothing of its own: "帮我弄一下", "你看着办"."""
    return bool(_PLEASE.fullmatch(clause)) or not re.sub(r"[\W_]+", "", _NOWHERE.sub("", clause))


def _is_understood(clause):
    """Whether a clause beside a wish says nothing, or asks for a job of its own that is known: "再加上字幕"."""
    asks = other_clauses(clause)[0] and not re.search(rf"{_NEVER.pattern}|来不及|懒得|没|错|坏|白", clause)
    return bool(asks) or _is_polite(clause)


def _goes_back_for(utterance, told):
    """The words without the wishes ``told``, where these are no more than why a place goes back to what it was:
    "第2段改回去" of "第2段改回去,太小了"."""
    why = [clause for clause, _, _ in told if further.complains(clause) and not further.names_a_place(clause)]
    rest = [clause for clause, _ in rules.clauses(nz.normalize(utterance)) if clause not in why]
    return ",".join(rest) if why and len(why) == len(told) and any(map(undone.of_what, rest)) else None


def _without_courtesy(text):
    """Without the polite clauses at the end: "第2段" of "第2段，谢谢"."""
    said = rules.clauses(text)
    while len(said) > 1 and rules.COURTESY.fullmatch(said[-1][0]):
        said.pop()
    return text[: said[-1][1] + len(said[-1][0])] if said else text


def split_correction(normalized):
    """(is_correction, remainder, rejected_mention) for an utterance that may correct the last turn."""
    text, corrected, mention = normalized, False, None
    m = _NOT_X_BUT_Y.match(text) or _Y_NOT_X.match(text)
    if m:
        return True, m.group("y").strip(), m.group("x").strip()
    m = _CORRECT.match(text)
    if m:
        text, corrected = text[m.end() :], True
        m2 = _NOT_X_BUT_Y.match(text) or _Y_NOT_X.match(text)
        if m2:
            return True, m2.group("y").strip(), m2.group("x").strip()
    m = _MEANT.match(text)
    if m:
        text, corrected = text[m.end() :], True
    if corrected:
        text = _without_courtesy(_LEAD.sub("", text))
    return corrected, text.strip(), mention


# --- the answer to a question with options ---------------------------------------------------------

_LOOSE = re.compile(r"[某这那此的]|都(?=要)")  # "只改这一处" picks "只改某一处"
_AND = re.compile(r"以及|[和跟及]")
_OR = re.compile(r"与|或者?|还有|还是")
_NO = (  # "不要", "不是", "先别"; "要不…" and "是不是…" turn nothing down
    r"(?:(?<![要是])不(?:想|需|必|是|说|要|用|选|做)*|(?<![特区级分个])别|无需|除了"
    r"|\b(?:not|no|without|don'?t(?: want)?)\b)"
)
_VERBS = r"(?:再|去|是|想|要|动|改|做|选|用|搞|the\b|\s)*"
_NO_BEFORE = re.compile(_NO + _VERBS + "$", re.IGNORECASE)
_NO_AFTER = r"(?:就|都|先|也|我|\s)*(?:不(?:想|需|用|要|选|做|行|对|是|动|改|考虑)+|别(?:动|改|做|选|要)?|算了|免了)(?:了|吧|啊)*"
_BARE = re.compile(  # an option and nothing else: "不要第1个", "整体节奏先不动", "就后者吧"
    rf"(?:我|那|就|还是|但是?|而|先|要不|不如|\s)*(?P<no>{_NO})?{_VERBS}(?P<core>.*?)"
    rf"(?:(?P<down>{_NO_AFTER})|(?:[就都]?(?:行|好|可以)|要|吧|啊|呀|了|种|\s)*)",
    re.IGNORECASE,
)
_ALL_OR_NONE = re.compile(
    r"(?:[23两几]|所有)?[个种样]?都(?:(?P<no>不)(?:想|需|用|要|选|行|对|是|合适)+|想?要|选|做)(?:了|吧|啊)*"
    r"|(?P<neither>(?:neither|none)(?: of (?:them|these))?)|both(?: of them)?",
    re.IGNORECASE,
)
ONE_FIRST = "一次先做一件。"
_NOTHING_MORE = re.compile(
    r"(?:好|行|可以|没问题|嗯|对|是|不对?|不是|错了|ok|yes|no|谢谢你?|thanks?)(?:的|吧|啊|呀|了)*", re.I
)


def _plain(text):
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s+|\s+(?=[\u4e00-\u9fff])", "", text).lower()
    return _AND.sub("与", _LOOSE.sub("", text)).strip(" .!！。~")


def _options_in(clause, labels):
    """``[(indexes, wanted, sure)]``: the options one clause names, each as wanted or as turned down.

    ``sure``: by its whole label, or "不要第1个"; "不要音乐" for "音乐混剪" and "第1" may belong to a new request.
    """
    every = _ALL_OR_NONE.fullmatch(clause)
    if every:
        no = bool(every["no"] or every["neither"])
        return [({n}, not no, no) for n in range(len(labels))]
    clause, spans, end = _plain(clause), [], 0
    for at, size, n in sorted((clause.find(label), -len(label), n) for n, label in enumerate(labels) if label):
        if at >= end or (at >= 0 and not spans):  # not inside a longer one
            spans, end = [*spans, (at, at - size, n)], at - size
    edges = [0, *(end for _, end, _ in spans)], [*(at for at, _, _ in spans[1:]), None]
    found = []
    for (at, end, n), start, stop in zip(spans, *edges, strict=False):
        before, after = clause[start:at], clause[end:stop]
        yes = not (_NO_BEFORE.search(before) or re.fullmatch(_NO_AFTER, after))
        if found and _OR.fullmatch(before):  # "不要A和B", "A和B都不要"
            yes = yes and found[-1][1]
            found = [(named, yes, True) for named, *_ in found]
        found.append(({n}, yes, True))
    if found:
        return found
    said = _BARE.fullmatch(clause)
    no = said["no"] or said["down"]
    if (said["no"] and said["down"]) or (no and candidates.only_fixes(clause)):  # "音乐别动" is a limit
        return []
    for core in _OR.split(said["core"].strip()):
        named = {i - 1 for i, p in _ORDINALS if i <= len(labels) and re.fullmatch(p, core, re.IGNORECASE)}
        sure = bool(named and no)
        named = named or {n for n, label in enumerate(labels) if len(core) >= 2 and core in label}
        if not named:
            return []
        found.append((named, not no, sure))
    return found


def _clauses_as_said(words):
    """``[(clause, start)]`` cut where ``rules.clauses`` cuts, in the words as said and never inside a quote.

    The clause is what it asks for (``nz.spoken``), read with what stands before it: "第一句字幕，改成“别动”".
    """
    plain = nz.to_halfwidth(words)  # character by character, so places in it are places in ``words``
    plain = nz.QUOTE.sub(lambda m: "…" * len(m.group(0)), plain)
    out = []
    for clause, start in rules.clauses(plain):
        before = len(nz.normalize(words[:start]))
        out.append((nz.spoken(words[: start + len(clause)])[before:].strip(), start))
    return out


def _joined_as_said(words, clauses, taken):
    """The clauses numbered in ``taken`` as said; neighbours stay in one piece, with the marks between them."""
    ends = [*(start for _, start in clauses[1:]), len(words)]
    out, last = [], None
    for n in taken:
        if last is not None and n == last + 1:
            out[-1] = (out[-1][0], ends[n])
        else:
            out.append((clauses[n][1], ends[n]))
        last = n
    return [words[start:end].strip().rstrip(" ,，;；。\n") for start, end in out]


def _without_version(words):
    """The words as said without the version they start from ("在第1版的基础上")."""
    found = _VERSION_PHRASE.search(nz.spoken(words))
    if not found:
        return words
    read = nz.normalize(words)
    head, tail = read[: found.start()].strip(), read[found.end() :].strip()
    before = next((words[:n] for n in range(len(words) + 1) if nz.normalize(words[:n]) == head), head)
    after = next((words[n:] for n in range(len(words), -1, -1) if nz.normalize(words[n:]) == tail), tail)
    return before + _without_version(after)


def read_answer(words, options):
    """What the words make of the options they were asked to choose from, or ``None`` when they are no answer.

    ``open``: the options that are left, the one to take first when they say which. ``settled``: whether they do, by
    naming it (``named``) or by turning down all the others. ``more``: what else they ask for; ``said``: all of it but the refusals.
    Both are the words as said, not as normalized: they may hold the new text of a caption.
    """
    labels = [_plain(nz.normalize(o.get("label", ""))) for o in options]
    wanted, refused, sure, asks, more, said = [], set(), False, False, [], []
    clauses = _clauses_as_said(words)
    for at, (clause, _) in enumerate(clauses):
        found = _options_in(clause, labels)
        if not found and re.match(r"只(?:要|用)?[改动]", clause):  # "只改第1句" fills in "只改某一处"
            found = [({n}, True, True) for n, label in enumerate(labels) if label.startswith("只改")]
            more.append(at)
            asks = True
        elif not found and not _NOTHING_MORE.fullmatch(clause) and not candidates.only_fixes(clause):
            more.append(at)
            asks = asks or not rules.only_delivery(clause)
        wanted += [named for named, yes, _ in found if yes]
        refused |= {n for named, yes, _ in found if not yes for n in named}
        sure = sure or any(row[2] for row in found)
        said += [at] if not found or any(yes for _, yes, _ in found) else []
    if not (wanted or refused) or (asks and not sure):
        return None  # "第一，把音乐调小": a new request
    every = set(range(len(options)))
    left = (set.intersection(*wanted) if wanted else every) - refused
    settled = bool(left) and (bool(wanted) or len(left) == 1)
    if wanted and not left:  # two of them, or one both wanted and turned down
        left = set.union(*wanted) - refused or every
    left = [options[n] for n in sorted(left)]
    more, said = (_joined_as_said(words, clauses, taken) for taken in (more, said))
    return {"open": left, "settled": settled, "named": bool(wanted), "more": more, "said": said}


def choose_option(words, options):
    """The option the words settle on when they say nothing else."""
    answer = read_answer(words, options)
    return answer["open"][0] if answer and answer["settled"] and not answer["more"] else None


def _wishes(text):
    """The clauses of a turn without the thanks: "音乐可以动了,谢谢" is one."""
    return [clause for clause, _ in rules.clauses(text) if not rules.COURTESY.fullmatch(clause)]


def _freed_beside(words):
    """The permissions in a turn that asks for a change as well: ["音乐可以动了"] of "音乐可以动了,降1dB"."""
    text = nz.spoken(words)
    freed = [text[slice(*row["span"])] for row in candidates.lifts(text, 1)]
    return freed if len(freed) < len(_wishes(text)) else []


def _freezes(clause):
    return rules.extract_freeze(rules.default_rules(), clause)["frozen"]


def _segment_only(text):
    """What the words name when that is all they do: "第3段吧", "第2段和第3段", "除了第1段"."""
    aim = clip_places.named_only(_FILLER.sub("", text))
    return clip_places.segment(aim, None) if aim else None


def _place_words(segment):
    """A segment as words the next turn understands: "第1段音乐"."""
    known = segment and "unread" not in segment
    return answers.aim(segment) if known else clip_places.words({})


def _may_be_one(places, others):
    """Whether places counted among 1000 clips may meet in a shorter Work: "倒数第2段" is the 2nd clip of three."""
    late, late_too = ({n > 500 for n in row} for row in (places, others))
    return bool(late and late_too) and late != late_too


def _merge_unique(*lists):
    out, seen = [], set()
    for items in lists:
        for item in items:
            key = json.dumps(item, sort_keys=True, ensure_ascii=False)
            if key not in seen:
                seen.add(key)
                out.append(item)
    return out


class Session:
    def __init__(self, *, work_exists=False, retriever=None):
        self.retriever = retriever or route.default_retriever()
        self.work = bool(work_exists)
        # {"utterance", "spec", "given", "base_turn", "version", "rejected", "repeats", "doubt", "undoes", "back_of"}, and
        # "where" when ``held_back.WHERE_IN_PLAN`` was asked
        self.turns = []
        self.corrections = []  # {"turn", "kind", "rejected", "replaced_by"}
        self.fixed_places = []  # turns that fix or free places, by the number of the "turn", see ``_keep_places``

    # --- conversation state ---------------------------------------------------------------------

    def active(self, looks=True):
        """The latest turn that settled on something to do and was not later rejected.

        Without ``looks`` it is not one that only looked at the piece: "再小声一点" goes on from before the screenshot.
        """
        for turn in reversed(self.turns):
            spec = turn["spec"]
            if not looks and spec["intents"] and all(i["target"] in rules.READ_ONLY for i in spec["intents"]):
                continue
            if not turn["rejected"] and (
                spec["scenario"] or any(i["target"] or i["candidates"] for i in spec["intents"])
            ):
                return turn
        return None

    def delivered(self, version=None):
        """Record that the latest turn produced a work version (numbered 1, 2, … by default).

        A revision keeps the segments and their order. After anything that makes the piece anew, "第三段别动"
        may stand for another segment, so the compiler asks for the place again.
        """
        turn = self.turns[-1]
        turn["version"] = version if version is not None else 1 + sum(1 for t in self.turns if t["version"])
        self.work = True
        self._forget_withdrawn()
        if any(i["target"] not in ("timeline-patch", LOCAL_REVISION) for i in turn["spec"]["intents"]):
            self.fixed_places = [dict(row, moved=True) for row in self.fixed_places]
        return turn["version"]

    def _forget_withdrawn(self, words=None):
        """Clips that are left alone only because a change of them was taken back are so for that request, not for good,
        and no longer for a change that ``words`` ask for after all: "第2段1.5倍速" frees its speed, not its sound."""
        ops, named = rules.apply(nz.spoken(words), work_exists=True)["explicit_ops"] if words else (), {}
        for op in ops:
            for n in take_back.numbers(op["params"].get("segment") or {}) or ():
                named.setdefault(n, set()).add(answers.kind_of(op["params"]))

        def held(row):  # "第3段别动" is left of "第2段、第3段别动" when clip 2 is to change
            clips = candidates.places_left_alone(row["said"], 1000)[0]
            if not row.get("withdrawn") or (words and not named.keys() & clips):
                return [row]
            stay = [[n, n] for n in sorted(clips - named.keys())] if words else []
            left = [dict(row, said=clip_places.words({"places": stay, "but": False}) + "别动")] if stay else []
            for n in sorted(clips & named.keys()):
                left.append(dict(row, said=f"第{n}段别动", but_for=sorted({*named[n], *row.get("but_for", ())})))
            return left

        self.fixed_places = [left for row in self.fixed_places for left in held(row)]

    def _only_withdrawn(self, heard):
        """Whether nobody said "第2段别动": the open request holds it for "第2段不改了,最后1段降1dB" (``take_back``)."""
        before = self._open()
        said = [nz.spoken(heard), *([] if before.get("withdrawn") else [nz.spoken(before["spec"]["query"])])]
        return not any(map(candidates.fixes_places, said))

    def _last_delivered(self):
        for n in range(len(self.turns) - 1, -1, -1):
            if self.turns[n]["version"]:
                return n
        return None

    def _turn_of_version(self, version):
        for n, turn in enumerate(self.turns):
            if turn["version"] == version:
                return n
        return None

    def _values_answer(self, utterance, brief):
        """The request of the turn before with the values it was asked for, or ``None`` when this is no answer."""
        turn = self._open()
        if not self._wants_values(turn):
            return None
        query = turn["spec"]["query"]
        names = route.names_of(brief or turn["given"]["brief"])

        def with_values(request):
            if turn["spec"]["ask"]["reason"] == taste.REASON:
                return taste.answered(request, utterance)
            return step_values.answered(request, utterance, given=brief is not None, names=names)

        place, utterance = self._for_another_place(query, utterance)
        if place is None:
            return with_values(query)
        return other_place.answered(query, place, with_values if utterance else str) if place else None

    def _names_a_file(self, utterance):
        """Whether an answer begins with the name of a file that has a comma: "不过第3段,音乐.mp3"."""
        turn = self._open()
        return self._wants_values(turn) and taste.begins_a_name(turn["spec"]["query"], nz.normalize(utterance))

    @staticmethod
    def _for_another_place(query, utterance):
        """``(the place that is named instead of the one in the request that waits for a value, what else is said)``:
        "不对，是第3条" and "不对，是第3条，黄色". "" for a place that can not be put in, ``None`` when none is named."""
        corrected, rest, _ = split_correction(nz.normalize(utterance))
        rows = [(clause, other_place.named(clause, query)) for clause, _ in rules.clauses(rest)]
        found = [place for _, place in rows if place is not None]
        named = not corrected and other_place.in_a_file(rows) if found else True
        if named:  # "第3段,音乐.mp3" is the music asked for
            return None, utterance
        place = found[0] if named is False and len(found) == 1 and other_place.moved(query, found[0]) else ""
        return place, other_place.as_typed(utterance, [clause for clause, place in rows if place is None])

    @staticmethod
    def _wants_values(turn):
        """Whether this turn was asked for nothing but a value: which colour, which second."""
        spec = turn["spec"] if turn else {"ask": None}
        return bool(spec["ask"]) and (spec["ask"]["reason"] == taste.REASON or step_values.REASON in spec["missing"])

    def asked(self, question):
        """Tell the session what the compiler asked about the latest turn (a ``CompileError``).

        The next words may then be as short as "可以" or "原声". Without this, answers that name a clip, a sound or a
        value are still understood.
        """
        self.turns[-1]["question"] = {
            "answers": dict(question.answers),
            "segment": question.segment,
            "text": question.question,
            # said again after that, it is to be done once more, or all the same
            "had": question.code not in ("PLAN_ALREADY_CHANGED", "PLAN_OTHER_WAY"),
        }

    def _open(self):
        """The turn that waits for an answer: the last one, or the one whose question that one had to repeat."""
        last = self.turns[-1] if self.turns else None
        return last["repeats"] if last and last.get("repeats") else last

    def _asks(self, turn):
        """Whether the compiler asked something about this turn that is still open."""
        ask = turn and turn["spec"]["ask"]
        return bool(turn and turn.get("question", {}).get("text")) and not (ask and ask["blocking"])

    def _asked_again(self, prev, spec, utterance, kw):
        """The spec that repeats an open question to words nobody can read as an answer ("后一个"), or ``None``.

        A place alone that answers nothing, like "第2条" where one track was named, asks for nothing either.
        """
        where = self.turns[-1].get("where") if self.turns else None
        if where and not other_clauses(nz.spoken(utterance))[0]:  # "中间那段" to the question where to
            if not self._lost(spec, utterance, ("scenario", "disambiguation")):
                return None
            return self._nothing_to_do(utterance, f"“{utterance.strip(_ENDS)}”我没听明白。{where[0]}", kw)
        place = prev and not prev["rejected"] and clip_places.named_only(nz.spoken(utterance).strip(_ENDS))
        if not self._asks(prev) or not (place or self._lost(spec, utterance, ("scenario", "disambiguation"))):
            return None
        return self._nothing_to_do(utterance, f"“{utterance.strip(_ENDS)}”我没听明白。{prev['question']['text']}", kw)

    def _last_asked(self):
        """The turn that still waits for a value, or the last one."""
        turn = self._open()
        return turn if self._wants_values(turn) else self.turns[-1] if self.turns else None

    def _not_understood(self, utterance, kw):
        """The spec that asks what is to change, or once more what the turn that waits for an answer asked."""
        ask, words = self._last_asked()["spec"]["ask"], f"“{utterance.strip(_ENDS)}”我没听明白。"
        if not ask or ask["reason"] in ("change", "correction"):
            return self._nothing_to_do(utterance, f"{words}要做什么改动？", kw)
        question = words + ask["question"].rpartition("我没听明白。")[2]
        if not ask["options"]:
            return self._nothing_to_do(utterance, question, kw)
        return dict(copy.deepcopy(self._last_asked()["spec"]), ask=dict(ask, question=question))

    @staticmethod
    def _lost(spec, utterance, reasons=("scenario",), limit=10):
        """Whether a few words led to nothing but the question what kind of video to make."""
        asks = spec["ask"] and spec["ask"]["reason"] in reasons and not any(i["target"] for i in spec["intents"])
        words = utterance.strip(_ENDS)
        return bool(asks) and len(words) <= limit and not _MAKES_ONE.search(words)

    def _waiting(self):
        """``(the open request in words or None, what was asked about it, whether it waits for an answer)``."""
        prev = self._open()
        if not self.work or not prev or prev["version"] or prev["rejected"]:
            return None, None, False
        spec, question = prev["spec"], prev.get("question")
        said = None if spec["ask"] and spec["ask"]["blocking"] else self._in_words(prev)
        waits = said and (question or spec["delivery_mode"] == "PLAN")
        return said, question or {"answers": {}, "segment": None}, bool(waits)

    def _planned(self):
        """The turn with the plan nobody has agreed to or let go of yet, although something was asked since."""
        for turn in reversed(self.turns if self.work else []):
            rows = turn["spec"]["intents"]
            if rows and all(row["target"] in (*rules.READ_ONLY, "audio-extract") for row in rows):
                continue  # "截第5秒的图" leaves the work as it is
            if turn["version"] or turn["rejected"]:
                return None
            if rows and not (turn["spec"]["ask"] and turn["spec"]["ask"]["blocking"]):
                return turn if turn["spec"]["delivery_mode"] == "PLAN" else None
        return None

    def _not_yet(self, spec, normalized, materials):
        """``spec`` as a plan as well when it only changes sound or speed beside a plan that waits for a yes."""
        changes = spec["intents"] and all(i["target"] == "timeline-patch" for i in spec["intents"])
        waits = self._planned() if changes else None
        return self._still_a_plan(spec, waits, normalized, materials) if waits else spec

    def _puts_aside(self, utterance, spec, info, kw):
        """Whether ``spec`` is about sound or speed and nothing else, in place of a plan of such changes that waits for a yes
        and would be let go of; not when the words say of all that was planned that it stays as it is."""
        plan = self._open() if self._waiting()[2] and self._plans() else None
        if not plan or info["relative"] or info["inherited"] or (spec["ask"] and spec["ask"]["blocking"]):
            return False
        rows = spec["intents"]
        steps = bool(rows) and all(row["kind"] == "atomic" and row["target"] == "timeline-patch" for row in rows)
        if not steps and not second_thoughts.is_about_changes(utterance, kept_only.praises):
            return False
        planned = self._planned_step(plan, kw)
        changes = [row["params"] for row in planned["intents"] if row["kind"] == "atomic"] if planned else []
        if any("unread" in (params.get("segment") or {}) for params in changes):
            return False  # nobody could carry it out as it is
        said = [clause for clause, _ in rules.clauses(nz.normalize(utterance))]
        if any(held_back.takes_back(clause, for_now=False) for clause in said):  # "算了,第3段降1dB"
            return False
        kept = [clause for clause in said if further.stays(clause) and further.names_a_place(clause)]
        return any(not any(further.takes_in(place, params) for place in kept) for params in changes)

    def _leaves_open(self, spec):
        """``spec`` with a note when it is about something else than the question or the plan that is still open: what
        that was about is not done, and nobody is asked again."""
        before = self._planned() or self._open()
        begins = any(i["target"] for i in spec["intents"]) and not (spec["ask"] and spec["ask"]["blocking"])
        begins = begins or bool(spec["ask"] and spec["ask"]["options"])  # "加个字幕": which way, of a list
        if not begins or not before or before["version"] or before["rejected"]:
            return spec
        if self._asks(before):
            why = f"“{before['spec']['query']}”还有一个问题没有答复，所以没有做；还要的话，请连同答复再说一遍"
        elif before["spec"]["delivery_mode"] == "PLAN" and before["spec"]["intents"] and self.work:
            why = f"“{before['spec']['query']}”只给了方案，没有照着改；还要的话，请再说一遍"
        else:
            return spec
        note = {"field": "earlier_request", "value": "没有做", "why": why}
        return dict(spec, assumptions=[*spec["assumptions"], note])

    def _left_of_it(self, utterance):
        """The open request without what the words take back (``take_back.without``), or ``None`` when they do not."""
        said, question, waits = self._waiting()
        if not waits:
            return None
        if self._plans() and _freed_beside(utterance):
            utterance = candidates.without_lifts(utterance)  # "音乐可以动了,降1dB": freed at the end of ``_compile``
        utterance = self._as_well(utterance)
        words = undone.unwanted(utterance)  # "第2段改回去" of what nobody has done
        doubt, had = self.turns[-1].get("doubt") if self._plans() else None, self._had_it(self._open(), utterance)
        if doubt and (filled := planned.answered(said, doubt["words"], words, had)):
            return filled  # "1.8倍速" to "一共 1.2 倍速，还是……？"
        if self._plans() and (rest := undone.over_again(utterance)):  # "全部撤销，第2段降1dB"
            return planned.instead(said, rest)
        if self._plans() and (left := kept_only.of_a_plan(utterance, said)):  # "除了音乐都不改了"
            return left
        if self._plans() and (left := by_id.of_a_plan(utterance, said)):  # "音轨 bed 不改了,第2段降1dB"
            return planned.with_the_rest(said, *left, had)
        words = planned.to_the_point(said, doubt["words"], words) if doubt else words
        left = planned.joined(said, words, had) if self._plans() else None
        if left is None:
            left = take_back.without(said, words, segment=question["segment"], asked=question["answers"])
        if left is None and self._plans():
            left = undone.without_a_kind(utterance, said)  # "音量不改了"
        if left is None and self._plans() and (left := planned.beside_a_kept_sound(said, words)):
            return left  # "第2段原声别动" beside a plan for clip 3: kept in ``fixed_places``, and the plan as it is
        if left is None and undone.called_off(utterance, said, self._plans()):
            return ""
        if left is None and self._plans() and (back := self._back_beside_a_plan(utterance)[0]):
            return planned.joined(said, back, had)
        now = self._plans() and any(map(agreement.goes_ahead, take_back.clauses(utterance)))  # "第1段别动,直接改"
        if left is None and (doubt or now):  # "第3段别动" to "方案里没有改第3段"
            return planned.beside(said, utterance)
        return left

    def _had_by_now(self, changes, utterance, left, filled):
        """The changes of ``_had_it`` as the words leave them: without a clip, or with another level than before."""
        said, question, _ = self._waiting()
        if not left:
            return same_again.revalued(changes, filled)  # "降5dB"
        words = undone.unwanted(self._as_well(utterance))
        by_now = planned.known(said, words, changes) if self._plans() else None  # "再降1dB"
        return take_back.changes_left(changes, utterance, question["segment"]) if by_now is None else by_now

    def _as_well(self, utterance):
        """The words with "第3段也一样" as "第3段改回去" where the open request takes changes back."""
        return undone.as_well(utterance, self._went_back(self._open()))[0]

    def _back_beside_a_plan(self, utterance):
        """``(request, question)`` for "第3段改回去" while a plan for other clips waits: clip 3 is as the work has it.

        "取消第3段" may as well be about the plan, which leaves that clip alone already.
        """
        steps = [] if take_back.says(utterance) else self._steps()
        found = undone.asked(utterance, steps, bool(self._went_back(self._turn_done()))) if steps else None
        if found and found[0] == undone.LAST_VERSION and (back := undone.levels_back(utterance, steps)):
            return back, None  # "音量改回去" beside a plan for another speed
        return found[:2] if found else (None, None)

    def _plans(self):
        """Whether a plan waits for a yes, with nothing asked about it."""
        return self._open()["spec"]["delivery_mode"] == "PLAN" and not self._asks(self._open())

    def _unsure(self, utterance, left):
        """The question what words mean that may take something back or may add to a plan.

        It stays until it is answered: what was not cleared up is not done because of a yes, or because something else
        of the request is settled (``left`` is the request without what the words take back).
        """
        said, _, waits = self._waiting()
        if not waits:
            return None
        doubt = self.turns[-1].get("doubt")
        if doubt and left == "" and undone.called_off(utterance, said, self._plans()):
            return None  # "算了": all of it is let go of
        if doubt and left and self._plans() and undone.over_again(utterance):
            return None
        if doubt and not (self._plans() and planned.answered(said, doubt["words"], utterance)):
            parts = take_back.clauses(utterance)
            bare = [take_back.yes_or_no(clause) for clause in parts if not agreement.thanks(clause)] or [True]
            else_where = left is not None or self._short_answer(utterance) or take_back.not_in(said, utterance)
            else_where = else_where or planned.tells_a_speed(utterance) or planned.beside_a_doubt(utterance)
            some = planned.without_some(said, doubt["words"], utterance) if self._plans() else None
            if some and (again := planned.unsure(said, some[1])):
                return {"question": again[0], "ask": some[0] + again[0], "words": some[1]}
            if any(bare) or (else_where and not planned.settled(said, doubt["words"], utterance, left)):
                more = "" if all(bare) else "先说清这一处，刚才这句还没有算进去。"
                return dict(doubt, ask=more + doubt["question"])
        asked, about = (take_back.unsure(utterance) if left is None else None) or (None, utterance)
        if left is None and not asked and self._plans():  # "第3段也一样" of a plan for "第2段改回去"
            utterance, asked = undone.as_well(utterance, self._went_back(self._open()))
        if left is None and not asked and self._plans():
            asked, about = planned.unsure(said, utterance) or (None, utterance)
            asked = asked or self._back_beside_a_plan(utterance)[1] or take_back.not_in(said, utterance)
        return asked and {"question": asked, "ask": asked, "words": about}

    def _short_answer(self, utterance):
        """The open request with the short answer in it ("原声", "第3段", "6dB"), or ``None``."""
        said, question, waits = self._waiting()
        if waits and (again := answers.in_its_place(said, utterance, question["segment"])):
            return again
        return said and answers.completed(
            said,
            utterance,
            asked=question["answers"],
            segment=question["segment"],
            names=route.names_of(self._open()["given"]["brief"]),
        )

    def _still_left_open(self, spec):
        """``spec`` with what the open request complained of and left as it is: only a question was shown, not that."""
        noted = [a for a in self._open()["spec"]["assumptions"] if a["field"] == task_spec.LEFT_OPEN]
        told = {a["value"] for a in spec["assumptions"] if a["field"] == task_spec.LEFT_OPEN}
        open_yet = rules.still_open([a["value"] for a in noted if a["value"] not in told], spec["intents"])
        return dict(spec, assumptions=[*spec["assumptions"], *(a for a in noted if a["value"] in open_yet)])

    def _in_words(self, turn):
        """What a turn asks for in words of its own: "第1段音乐降3dB" for "不对，是音乐" after "第1段原声降3dB".

        ``None`` when that takes more than changes of sound or speed, or an older version than the current one.
        """
        spec = turn["spec"]
        follows = spec["session"]["relative"] or spec["session"]["correction"]
        query = in_full.said(spec["query"])
        if not follows and rules.apply(query, work_exists=True)["explicit_ops"]:
            return query
        planned = ["先只给方案"] if spec["delivery_mode"] == "PLAN" else []
        # of a plan the scenario says no more than that it is one of the work there is
        rows = [i for i in spec["intents"] if not planned or i["target"] != "raven-local-revision" or i["params"]]
        if turn["base_turn"] != self._last_delivered() or any(i["target"] != "timeline-patch" for i in rows):
            return None
        said = [answers.request(i["params"]) for i in rows]
        return ",".join([*said, *planned]) if said and all(said) else None

    def _same_again(self, utterance):
        """``same_again.asked`` for "第3段也一样" and ``undone.asked`` for "第2段改回去" after a change that was carried
        out, or three times ``None``, and what of the request takes changes back."""
        ask, done, last = self.turns[-1]["spec"]["ask"] if self.turns else None, [], self.active(looks=False)
        nothing = None, None, None, False
        if not self.work or (ask and ask["options"]) or self._asks(self._open()):
            return nothing
        for turn in reversed(self.turns):
            rows = turn["spec"]["intents"]
            if turn["version"] and not all(i["target"] in rules.READ_ONLY for i in rows):
                done.append(rows)
        if not last and undone.bare(utterance):  # of what an earlier conversation did
            return None, undone.WHICH_VERSION, None, False
        if not last or not last["version"] or not done or done[0] is not last["spec"]["intents"]:
            return nothing
        words, question = undone.as_well(nz.spoken(utterance), self._went_back(last))
        if question:
            return None, question, None, False
        if words == nz.spoken(utterance) and (again := same_again.asked(words, done)):
            return *again, False
        found = undone.asked(words, self._steps(), bool(self._went_back(last)))
        request, question, back = found or (None, None, False)
        return request, question, None, (back, undone.of_what(words)) if back else False

    def _held_since(self):
        """``undone.held_since`` for what was told to stay after the last change of the work was carried out."""
        if not (turn := self._turn_done()):
            return None
        then, now = turn["spec"], self.turns[-1]["spec"]
        at = next(n for n, one in enumerate(self.turns) if one is turn)
        rows = [row for row in self.fixed_places if row["turn"] > at]  # the same words may have been said before it too
        fields = ("frozen", "protected")
        kinds = {k for field in fields for k in now[field] if k not in then[field]}
        told = {field: voices.named(then, field) for field in fields}
        whose = [k for field in fields for k in voices.named(now, field) if not {k, "any"} & {*told[field]}]
        kinds |= {"voice"} if whose else set()  # "旁白别动" after "原声别动"
        called = {k: voices.names([k], [*dict.fromkeys(whose)]) for k in kinds if not k.startswith("range:")}
        tracks = [t for t in now.get("frozen_tracks", []) if t not in then.get("frozen_tracks", [])]
        only = self._only_since(then, now)
        return undone.held_since(rows, called, tracks, self._steps()[0] or [], only)

    @staticmethod
    def _only_since(then, now):
        """``(kinds, whose voice, their names)`` that alone may change since: "字幕以外都别动", or ``None`` when that is as
        before."""
        before, only = (
            (
                {k for k in spec["frozen_all_except"] if not k.startswith("range:")},
                voices.named(spec, "frozen_all_except"),
            )
            for spec in (then, now)
        )
        return (*only, voices.names(*only)) if only[0] and only != before else None

    @staticmethod
    def _goes_back(turn):
        """Whether a turn asks for the version before the last change."""
        rows = (i["params"] for i in turn["spec"]["intents"] if i["target"] == "work-version")
        return any(row.get("version") == rules.PREVIOUS for row in rows)

    def _turn_done(self):
        """The last turn that changed the work, or ``{}``."""
        rows = (t for t in reversed(self.turns) if t["version"])
        return next((t for t in rows if any(i["target"] not in rules.READ_ONLY for i in t["spec"]["intents"])), None)

    @staticmethod
    def _went_back(turn):
        """``undone.of_what`` a turn takes back when that is all it does, else nothing: its values are then no wish of
        their own."""
        rows = [i["params"] for i in turn["spec"]["intents"]] if turn and turn["undoes"] else []

        def within(mine, theirs):  # "第3段不改了" leaves clip 2 of "第2段、第3段升3dB"
            some, all_of = (clip_places.positions(one or {"index": None}, 1000) for one in (mine, theirs))
            return clip_places.where(mine) == clip_places.where(theirs) or set(some or [0]) <= set(all_of or ())

        def is_one(params):
            mine, undoes = params.get("segment") or {}, [u for u in turn["undoes"] if same_again.same_change(params, u)]
            undoes = [u.get("segment") or {} for u in undoes]
            return any(answers.whose(mine) == answers.whose(theirs) and within(mine, theirs) for theirs in undoes)

        return (turn["back_of"] or {""}) if rows and all(map(is_one, rows)) else set()

    @staticmethod
    def _takes_back_in(words):
        """The changes that words such as "第3段升2dB" make, for ``undoes``."""
        return [op["params"] for op in rules.apply(words, work_exists=True)["explicit_ops"]]

    def _steps(self):
        """What the turns that were carried out changed, the newest first, each as steps from the version before it."""
        out = []
        for turn in reversed([turn for turn in self.turns if turn["version"]]):
            rows, held = turn["spec"]["intents"], turn["spec"]["session"]["applied"]
            if all(row["target"] in rules.READ_ONLY for row in rows):
                continue
            plain = (
                all(row["target"] == "timeline-patch" for row in rows) and not turn["spec"]["session"]["base_is_older"]
            )
            steps = []
            for row in rows if plain else ():
                had = held.get("gain_db" if len(rows) == 1 else f"{row['id']}.gain_db", 0)
                level = {"gain_db": round(row["params"]["gain_db"] - had, 3)} if "gain_db" in row["params"] else {}
                steps += undone.steps_of(dict(row, params={**row["params"], **level}), had)
            unknown = any(
                row["target"] == "work-version" or "over" in (row["params"].get("segment") or {}) for row in rows
            )  # what each clip got of "每段降3dB,最后1段再降1dB" the work tells
            out.append(None if unknown else steps)
        return out

    @staticmethod
    def _had_it(turn, answer=""):
        """The changes of a request if the segment of one tells more than its words (``same_again.beyond_words``): with
        those of its other sounds, which that does not hold for.

        After "that is slower than now, all the same?" it tells no more of the one that was asked about, or of the one
        the answer names instead. The question may still have to be asked about the others.
        """
        rows = [i["params"] for i in turn["spec"]["intents"] if i["params"].get("segment")]
        if not any(same_again.beyond_words(params) for params in rows):
            return []
        question = turn.get("question") or {"had": True}
        if question["had"]:
            return rows
        named = [op["params"] for op in rules.apply(nz.spoken(answer), work_exists=True)["explicit_ops"]]
        settled = [row for row in rows if any(same_again.same_thing(row, params) for params in named)]
        if answers.beside_a_yes(answer)[0] or not (settled or take_back.says(answer)):  # "可以,第3段降6dB"
            settled += [row for row in rows if row["segment"] == question["segment"]] or rows
        return [same_again.in_words(row) if row in settled else row for row in rows]

    def _shown(self):
        """The turn a yes is for: the last one, or the plan that ``held_back.WHERE_IN_PLAN`` left as it was."""
        waits = self.turns and (self.turns[-1].get("where") or self.turns[-1].get("noted"))
        return self._open() if waits else self.turns[-1] if self.turns else None

    def _agreed(self, utterance):
        """What words that only agree mean here: ``"go"`` for a plan, ``"kept"`` for the piece as it is.

        ``"heard"`` when something else was asked: they are then no more than "可以". ``None`` for other words.
        """
        prev, last = self._shown(), self.active(looks=False)
        out = agreement.wants_it_out(utterance)
        if not out and not agreement.agrees(utterance):
            return None
        ask, other = prev and prev["spec"]["ask"], None if out else "heard"
        if self._asks(self._open()) or (ask and ask["reason"] != "change"):
            return other
        kept = self.work and ask and ask["question"] in (KEPT_QUESTION, DROPPED_QUESTION)
        if kept and other and not agreement.goes_ahead(utterance):
            return "kept"  # "可以" to "好，作品保持现在这一版" is no yes to a plan from before
        if prev and prev is last and self.work and self._still_to_do(prev) and not ask:
            read = prev["spec"]["delivery_mode"] == "ANALYZE"  # "好的" to an analysis asks for no change
            return "go" if out or not read or agreement.goes_ahead(utterance) else "kept"
        return "kept" if self.work and (last["version"] if last else not out) else other

    def _carried_out(self, prev, utterance, materials, kw):
        """The request of ``prev`` once more, to be done now instead of planned.

        A plan of one change ("第2段降3dB，先给方案") becomes that change; anything more keeps its scenario.
        """
        mode = prev["spec"]["delivery_mode"]
        step = self._planned_step(prev, kw) if mode != "EDITABLE" else None  # an editable draft stays one
        more = f"{utterance}，直接出片" if mode in ("PLAN", "ANALYZE") else utterance
        return step or self._also_said(copy.deepcopy(prev["spec"]), more, materials, kw)

    def _planned_step(self, turn, kw):
        """What a turn plans as a spec of its own when that is one step, without its scenario, or ``None``."""
        root, before = turn, self.turns[: self.turns.index(turn)]
        while (root["spec"]["session"]["relative"] or root["spec"]["session"]["correction"]) and before:
            root = before.pop()
        rows = [i for i in turn["spec"]["intents"] if i["kind"] == "atomic"]
        words = agreement.apart(root["spec"]["query"])[0]
        beyond = any(i["params"] for i in turn["spec"]["intents"] if i not in rows)  # "再快一点" of no clip
        plain = words and rows and not beyond and self._one_step(words, kw)
        if plain and root is not turn:  # "再小声一点" after the plan: the values are those of the last turn
            said = [answers.request(i["params"]) for i in rows]
            plain = None if None in said else self._one_step(",".join(said), kw)
        return plain if plain and [i["target"] for i in plain["intents"]] == [i["target"] for i in rows] else None

    def _one_step(self, words, kw):
        """The spec of ``words`` when they are changes that need no scenario, or ``None``."""
        spec = task_spec.compile_spec(
            words, work={"exists": self.work}, retriever=self.retriever, settled_mode="REVISION", **kw
        )
        return spec if spec["routing"]["decision"] == "fast_path" and not spec["ask"] else None

    # --- one turn --------------------------------------------------------------------------------

    def compile(self, utterance, **kw):
        """The task spec of the next turn; see ``task_spec.compile_spec`` for what may come with the words."""
        if self.work and not self._names_a_file(utterance) and (now := voices.in_one_word(utterance)) != utterance:
            self.compile(now, **kw)  # "配音别动"
            return self._as_said(utterance, now, second_thoughts.instead(utterance, now))
        words = further.without_empty_words(utterance, kept_only.praises) if self.turns else utterance
        if words == utterance and (now := self._of_it_all(utterance)) != utterance:
            self.compile(now, **kw)  # "整体再小声一点"
            return self._as_said(utterance, now, second_thoughts.instead(utterance, now))
        if words != utterance and (other_place.is_meant(words) or not self._names_a_file(utterance)):
            self.compile(words, **kw)
            return self._as_said(utterance, words, [])
        if self.turns and self.turns[-1].get("where"):
            question, wish = self.turns[-1]["where"]
            if words := held_back.at_the_place(utterance, wish, self._all_of_it()):  # "第2段" to the question where to
                self.compile(words, **kw)
                return self._as_said(utterance, words, [])
            if words == "" or held_back.tells_no_place(utterance):
                return self._asks_where(utterance, question, wish, kw)
        asked = self.turns and self._asks(self._open())  # what is said next is an answer
        last = self.active(looks=False) if self.work and not asked else None
        done = bool(last) and not self._waiting()[2]
        if done and last["spec"]["delivery_mode"] == "PLAN" and not last["version"]:
            done = False
            last = last if last is self._open() else None  # "哪里不对？" asked of a plan, or words nobody understood
        rows = last["spec"]["intents"] if last else []
        changes = [row["params"] for row in rows if row["target"] == "timeline-patch"]
        heard = self._only_takes_back(utterance)
        about = further.unchanged(heard, changes) or (KEPT_QUESTION if kept_only.only_praise(heard) else None)
        about = None if self._wants_values(self._open()) else about  # "想换成什么样的？"
        if done and (about := about or kept_only.praised_too(heard, changes, is_open=_is_open)):
            return self._compile(utterance, asks=about, **kw)
        answers_it = last and self._values_answer(heard, kw.get("brief"))
        plans = bool(last) and not done and not answers_it and self._plans()
        if plans and (now := kept_only.yes_beside_praise(agreement.without_the_plan(heard))) != heard:
            self.compile(now, **kw)  # "不要这个方案了", "第2段可以,按方案做"
            return self._as_said(utterance, now, [])
        question = kept_only.praised_too(heard, whole=True) if plans or (self.work and not self.turns) else None
        if plans:  # "第1段可以,音量降2dB"; what goes on from the plan is for ``_is_unplaced``
            question = question or kept_only.praised_too(heard, changes, is_open=_is_open_and_new)
        if question:
            if plans:  # "整体小声一点,第2段可以"
                return self._asks_where(utterance, question, None, kw)
            return self._compile(utterance, asks=question, **kw)
        if plans and kept_only.only_praise(heard, every=True) and not agreement.agrees(heard):  # "第2段可以"
            return self._noted(utterance, kw)
        if last and not answers_it and (wish := self._wish_for_a_place(heard, last, changes, done)):
            asks = held_back.STILL_WHERE if done or not self._plans() else held_back.STILL_WHERE_IN_PLAN
            return self._asks_where(utterance, asks.format(utterance.strip(_ENDS)), wish, kw)
        if last and not answers_it:  # "你好,音乐别动.mp3" may be the music asked for
            heard = kept_only.without_praise(heard, done=done) or heard  # "第2段可以,第3段再降1dB"
            heard = heard if done else kept_only.without_every(heard)  # "每段可以,再降1dB" of a plan
        heard = second_thoughts.without_reason(heard) if plans else heard  # "太吵了,第3段降1dB"
        speeds = self._speed_ways(last, changes) if last else ()
        words, told = further.in_words(heard, changes, speeds, heard=done, fine=kept_only.praises)
        wish, both_ways = second_thoughts.reason_and_wish(heard, told) if told else (None, False)
        if wish:  # "太小了,再升1dB"
            words, told = further.in_words(wish, changes, speeds, heard=done, fine=kept_only.praises)
        words = (told and kept_only.without_praise(words, done=done)) or words  # "好多了,不过有点小了"
        words = further.without_reasons(words) if told and plans else words  # "旁白听不清,再降1dB" of the music
        both_ways = both_ways or bool(told and second_thoughts.takes_from_the_faint(utterance, changes))
        if (
            self.work
            and not asked
            and (question := self._does_not_hold(utterance, words, told, done, plans, both_ways))
        ):
            if plans:
                return self._asks_where(utterance, question, None, kw)
            return self._compile(utterance, asks=question, **kw)
        if done and (told or relative_changes(nz.spoken(heard))):
            held = held_back.by_what(utterance, told, changes, _is_understood, _is_polite, kept_only.praises)
            if held in (held_back.STOPPED, held_back.FINE):  # "太吵了,先别改", "有点大,不过没关系"
                asks = held_back.HELD_QUESTION if held == held_back.STOPPED else KEPT_QUESTION
                return self._compile(utterance, asks=asks, **kw)
            if held == held_back.WHERE:
                question = held_back.WHERE_QUESTION.format(utterance.strip(_ENDS))
                return self._asks_where(utterance, question, further.what_is_wanted(utterance), kw)
            if back := _goes_back_for(utterance, told):  # "音乐改回去,太小了"
                self._compile(back, **kw)
                return self._as_said(utterance, back, [])
            if held:  # beside another matter it is no wish for more
                return self._compile(utterance, **kw)
        elif last and not done and self._plans() and self._is_unplaced(utterance, told, changes, heard):
            question = held_back.WHERE_IN_PLAN.format(utterance.strip(_ENDS))
            return self._asks_where(utterance, question, further.what_is_wanted(utterance), kw)
        if last and (corrected := self._corrected(utterance, told, changes, last["utterance"])):
            words, now = corrected
            if now == from_now.OPEN:
                asks = from_now.OPEN_QUESTION.format(utterance.strip(_ENDS), words.strip(_ENDS))
                if not done and self._plans():
                    return self._asks_where(utterance, asks, None, kw)
                return self._compile(utterance, asks=asks, **kw)
            words, told = (
                further.in_words(words, changes, speeds, heard=done, fine=kept_only.praises) if now else (utterance, [])
            )
            kw = dict(kw, goes_on=bool(now))
            asked = self.turns[-1]
            if now and not done and asked["spec"]["ask"] and len(self.turns) > 1:  # it goes on from the plan itself
                asked["rejected"], asked["repeats"] = True, asked["repeats"] or self.turns[-2]
        if last and not done and self._plans():
            bare, note = self._beside_the_others(words)
            words, told = bare or words, [*told, (words, words, note)]
        if words == utterance:
            return self._compile(utterance, **kw)
        self._compile(words, **kw)
        return self._as_said(utterance, words, told)

    def _of_it_all(self, utterance):
        """``second_thoughts.of_it_all`` for what comes after a change, or for a piece that is there already."""
        if (not self.turns and not self.work) or self._names_a_file(utterance):
            return utterance
        last = self.active(looks=False) if self.turns and self.work else None
        rows = [row for row in last["spec"]["intents"] if row["kind"] == "atomic"] if last else []
        levels = bool(rows) and all({"gain_db", "gain_to_db"} & {*row["params"]} for row in rows)
        return second_thoughts.of_it_all(utterance, bool(self.turns), levels)

    @staticmethod
    def _does_not_hold(utterance, words, told, done, plans, both_ways):
        """The question about a request that takes itself back or goes two ways at once, see ``second_thoughts``.

        What only goes on from a change that is done is for ``held_back.by_what``."""
        goes_on = done and (told or relative_changes(nz.spoken(utterance)))
        if not goes_on and second_thoughts.is_called_off(utterance, plans):
            return second_thoughts.CALLED_OFF_IN_PLAN if plans else second_thoughts.CALLED_OFF
        against = second_thoughts.is_against_itself(utterance, drowned=not told)
        if both_ways or against or second_thoughts.is_against_itself(words):
            return second_thoughts.AGAINST_ITSELF.format(utterance.strip(_ENDS), "方案" if plans else "作品")
        return None

    def _noted(self, utterance, kw):
        """The plan as it is after "第2段可以", which is no yes to all of it; a yes to this turn is one."""
        plan = self._open()
        spec = self._compile(utterance, asks=PLAN_WAITS.format(utterance.strip(_ENDS)), **kw)
        self.turns[-1].update(repeats=plan, noted=True)
        return spec

    def _wish_for_a_place(self, words, last, changes, done):
        """What ``words`` want done when they do not say where and a place was named since the turn ``last`` that is not
        the one of its ``changes``: "再降2dB" after "说话的那段再小一点" or "第3段可以"."""
        if self.turns[-1].get("doubt"):  # "1.8倍速" to "是一共 1.2 倍速，还是在 1.5 倍速上再快 1.2 倍？"
            return ""

        def goes_on(clause):
            speeds = self._speed_ways(last, changes)
            told = further.in_words(clause, changes, speeds, heard=done, fine=kept_only.praises)[1]
            return bool(told) or bool(relative_changes(nz.spoken(clause)))

        wish = held_back.without_a_place(words, several=further.are_several(changes), goes_on=goes_on)
        ask = last["spec"]["ask"]
        first = self.turns.index(last) + (0 if ask and ask["reason"] == "correction" else 1)  # "说错了，是第3段"
        since = [turn["utterance"] for turn in self.turns[first:]] if wish else []
        clauses = [clause for said in since for clause, _ in rules.clauses(nz.spoken(said))]
        elsewhere = any(further.is_elsewhere(said, changes) or held_back.is_for_something(said) for said in clauses)
        return wish if elsewhere else ""

    def _is_unplaced(self, utterance, told, changes, heard):
        """Whether what is to change in a plan is at a place that nobody can tell: "说话的那段再降1dB"."""
        if kept_only.is_fine_of_more(heard, changes) or kept_only.leaves_open(heard, changes, told):
            return True
        if held_back.is_unplaced(utterance, told, changes, _is_understood, kept_only.praises):
            return True
        if not planned.is_unplaced(utterance) or self._left_of_it(utterance) is not None:
            return False
        return self._beside_the_others(utterance)[0] is None  # "第2段少降1dB,其他别动"

    def _beside_the_others(self, words):
        """``planned.beside_the_others`` for words that are said of the plan that waits."""
        said, _, waits = self._waiting()
        return planned.beside_the_others(said, words, self._had_it(self._open(), words)) if waits else (None, None)

    def _all_of_it(self):
        """What "全部" is after the last changes: "每段" of clips, "整体" of the whole, "" when a sound was changed."""
        last = self.active(looks=False)
        rows = [row for row in last["spec"]["intents"] if row["target"] == "timeline-patch"] if last else []
        aims = [answers.aim(row["params"].get("segment")) for row in rows]
        if aims and all(aim == "整体声音" for aim in aims):
            return "整体"
        return "每段" if aims and all(map(clip_places.names_a_clip, aims)) else ""

    def _asks_where(self, utterance, question, wish, kw):
        """The question what a wish is for: a plan that waits stays open as it is, and a mere yes is no answer.

        ``wish`` is what was to be done at the place that was not understood, or ``None``."""
        plan = self._open() if self._waiting()[2] and self._plans() else None
        spec = self._compile(utterance, asks=question, **kw)
        if spec["ask"]["question"] == question:
            self.turns[-1].update(repeats=plan, where=(question, wish))
        return spec

    def _corrected(self, utterance, told, changes, before):
        """``(the words without the "不对" they begin with, how from_now reads them)``, or ``None`` when nothing is
        corrected by them or by an answer to "哪里不对？", or when ``told`` has nothing to do with it."""
        said = nz.normalize(utterance)
        corrected, rest, _ = split_correction(said)
        if told and not corrected and agreement.NO.fullmatch(first := rules.clauses(said)[0][0]):  # "不,降多了"
            corrected, rest = True, said[len(first) :].lstrip(_ENDS)
        ask = self.turns[-1]["spec"]["ask"]
        if not corrected and not (ask and ask["reason"] == "correction"):
            return None
        now = from_now.read(utterance, rest, told, changes, before)
        return (rest, now) if now or told else None

    def _speed_ways(self, last, changes):
        """For each change of the turn ``last``: which way its speed went and what it was before, as far as this talk
        tells: ``(1, 1.5)``, ``(-1, None)`` for "放慢到1.5倍速", ``(0, None)`` where nothing does."""
        at, earlier = self.turns.index(last), ""
        for turn in reversed(self.turns[:at]):
            if turn["version"]:
                break
            earlier = ",".join([turn["utterance"], earlier])

        def before(params):
            for row in last["spec"]["session"]["relative"]:
                if row["param"] == "speed" and row["from"] and row["to"] == params["speed"]:
                    return row["from"]
            for turn in reversed(self.turns[:at]):
                rows = turn["spec"]["intents"] if turn["version"] else []
                if any(row["target"] != "timeline-patch" for row in rows):
                    return None
                was = [row["params"] for row in rows if "speed" in row["params"]]
                if was:  # "每段1.2倍速" may have been of this clip as well
                    here = clip_places.where(params.get("segment") or {})
                    return next((p["speed"] for p in was if clip_places.where(p.get("segment") or {}) == here), None)
            return None

        said = ",".join([last["utterance"], last["spec"]["query"]])
        return [
            (further.way_of(params["speed"], was := before(params), said, earlier), was)
            if "speed" in params
            else (0, None)
            for params in changes
        ]

    def _only_takes_back(self, utterance):
        """The words without the "不对" before "第3段不改了" of a plan: that is no more than what follows it."""
        if not self.turns or not self._waiting()[2] or not self._plans():
            return utterance
        corrected, rest, _ = split_correction(nz.normalize(utterance))
        return rest if corrected and rest and all(map(take_back.says, take_back.clauses(rest))) else utterance

    def _as_said(self, utterance, words, told):
        """The spec of the last turn with what the user said in the place of the words it was read as."""
        turn = self.turns[-1]

        def back(text):
            for said, now, _ in told:
                text = text.replace(now, said)
            return text

        spec, turn["utterance"] = turn["spec"], utterance
        spec = dict(spec, query=utterance if spec["query"] == words else spec["query"])
        spec["assumptions"] = [dict(row, why=back(row["why"])) for row in spec["assumptions"]]
        spec["assumptions"] += [note for _, _, note in told if note]
        spec["ask"] = spec["ask"] and dict(spec["ask"], question=back(spec["ask"]["question"]))
        if turn.get("where"):  # it is asked again until there is an answer
            turn["where"] = back(turn["where"][0]), turn["where"][1]
        turn["spec"] = task_spec.validate(spec)
        return turn["spec"]

    def _compile(
        self,
        utterance,
        *,
        asks=None,
        goes_on=False,
        brief=None,
        material_text="",
        unavailable=(),
        availability=None,
    ):
        n, heard = len(self.turns), utterance
        which, more = self._version_answer(utterance)
        if which is None and self.work and not brief and self._wants_values(self._open()):
            which = "drop" if _LET_BE.fullmatch(nz.normalize(utterance).strip(_ENDS)) else None
        if which == "change" and (more or self.turns[-1]["spec"]["session"]["relative"]):
            # said again without its version: "再小声一点" goes on from what the current version holds
            self.turns[-1]["rejected"] = True  # it was never done, so nothing goes on from it
            before = _without_version(self.turns[-1]["utterance"]).strip(" ,，")
            utterance = ",".join([before, *more])
        left = None if which or brief or asks else self._left_of_it(utterance)  # what is asked about settles nothing
        doubt = None if which or brief else self._unsure(utterance, left)
        left, planning = None if doubt else left, bool(left) and self._plans()
        filled = left or self._values_answer(utterance, brief)
        filled = filled or (None if which or brief or asks or doubt or left == "" else self._short_answer(utterance))
        still = []  # "音乐别动" beside "可以" to "可以动的话，回我“原声可以动了”"
        if filled and filled.endswith(answers.FREES):
            still = [clause for clause in filled.split(",") if candidates.only_fixes(clause)]
            utterance, filled = ",".join(c for c in filled.split(",") if c not in still), None
        skipped = which or filled or brief or left == ""
        again, unclear, had, back = (None, None, None, False) if skipped else self._same_again(utterance)
        last_one = again == undone.LAST_VERSION or rules.goes_back_to(nz.normalize(again or heard)) == rules.PREVIOUS
        if (which == "restore" or again) and last_one and (held := self._held_since()):
            which, again, unclear, back = None, None, held, None
        unclear = doubt["ask"] if doubt else asks or unclear
        utterance = again or utterance
        freed = _freed_beside(utterance) if self._waiting()[2] else []
        yes = (
            ",".join(clause for clause in _wishes(nz.spoken(utterance)) if clause not in freed) if freed else utterance
        )
        agreed = None if skipped or again or unclear else self._agreed(agreement.told_to_go(yes))
        if agreed == "go" and self._goes_back(self.turns[-1]) and (held := self._held_since()):
            agreed, unclear = None, held  # "第2段别动" said while the plan to go back waited
            for turn in self.turns[(-1 if (done := self._last_delivered()) is None else done) + 1 :]:
                turn["rejected"] = True  # "撤销" once more is a wish of its own
        had = self._had_it(self._open(), heard) if filled or agreed == "go" else had
        had = self._had_by_now(had, heard, left, filled) if had and filled else had
        withdrawn = bool(filled) and self._only_withdrawn(heard)
        back, back_of = back or (None, set())
        put_back = back if isinstance(back, str) else None
        if left and planning and (put_back := self._back_beside_a_plan(self._as_well(heard))[0]):
            back_of = undone.of_what(self._as_well(heard))
        utterance = "可以" if agreed == "heard" else utterance
        if left == "":  # "第2段不改了", where nothing else was to change
            self.turns[-1]["rejected"] = self._open()["rejected"] = True
            agreed = "kept"
        if filled:  # "5秒、10秒" after "要截第几秒的画面？"
            self.turns[-1]["rejected"] = self._open()["rejected"] = True
            utterance = filled
        normalized = nz.spoken(utterance)  # what a caption is to say asks for nothing
        materials = len(brief["assets"]) + len(brief.get("attachments", [])) if brief else 0
        kw = {"brief": brief, "material_text": material_text, "unavailable": unavailable, "availability": availability}
        prev, active = (self.turns[-1] if self.turns else None), self.active()
        info = {"turn": n, "base_turn": None, "inherited": [], "relative": [], "correction": None}
        info["answered"] = {"restore": "先恢复到那一版", "change": "直接在现在这一版上改"}.get(which)
        base_turn = self._last_delivered()
        if (which or filled) and prev and brief is None:
            kw, materials = self._given(self._open())
        versions = versions_named(normalized)
        making = versions and self._turn_of_version(versions[0]) is None and _MAKES_VERSIONS.search(normalized)
        if not self.work or making:  # "做两版，第1版短一点": versions still to be made
            versions = []

        waits = not filled and self._wants_values(self._open())
        elsewhere = self._for_another_place(self._open()["spec"]["query"], heard)[0] if waits else None
        said, answer, repeats, aside = normalized, None, None, None
        if prev and prev["spec"]["ask"] and prev["spec"]["ask"]["options"] and which is None:
            answer = read_answer(utterance, prev["spec"]["ask"]["options"])
        if (
            answer and answer["more"] and self._asks_for_another(answer, prev["spec"]["ask"]["options"])
        ):  # "都不要，做成 vlog"
            answer, utterance = None, "，".join(answer["said"])
            said = normalized = nz.spoken(utterance)
        whole = nz.normalize(utterance)  # with the words of a caption: a correction is compiled again from it
        may_correct = active and not goes_on  # "不对,再降2dB" goes on from what is there now
        corrected, rest, mention = split_correction(whole) if may_correct else (False, whole, None)
        if may_correct and not corrected and prev["spec"]["ask"] and prev["spec"]["ask"]["reason"] == "correction":
            corrected, rest = True, _LEAD.sub("", whole).strip()  # the answer to "哪里不对？"
        elif may_correct and active["version"] and _NOT_GOOD.fullmatch(whole):
            corrected, rest = True, ""

        if unclear:
            spec, repeats = self._nothing_to_do(utterance, unclear, kw), self._open() if doubt else None
        elif agreed == "kept":
            spec = self._nothing_to_do(utterance, KEPT_QUESTION, kw)
        elif agreed == "go":
            info["inherited"].append("intents")
            prev = self._shown()
            kw, materials = self._given(prev)
            spec, base_turn = self._carried_out(prev, utterance, materials, kw), prev["base_turn"]
        elif which == "restore":
            spec = self._go_back(utterance, normalized, prev, more, materials, kw)
        elif which == "drop":
            prev["rejected"] = self._open()["rejected"] = True
            spec = self._nothing_to_do(utterance, DROPPED_QUESTION, kw)
        elif which == "neither":
            spec = self._nothing_to_do(utterance, task_spec.QUESTIONS["change"][0], kw)
        elif which == "change" and utterance == heard:
            spec = copy.deepcopy(prev["spec"])
            info["inherited"].append("intents")
        elif answer:
            if brief is None:
                kw, materials = self._given(prev)
            said, spec = ",".join(answer["said"]), self._answered(answer, prev, materials, info, kw)
            base_turn = prev["base_turn"]
        elif elsewhere is not None:
            prev["rejected"] = self._open()["rejected"] = True  # not for the place it was asked for
            timed = self._open()["spec"]["ask"]["reason"] != taste.REASON  # a picture or a sound of that time
            spec = self._nothing_to_do(utterance, OTHER_TIME_QUESTION if timed else OTHER_PLACE_QUESTION, kw)
        elif corrected:
            spec, base_turn = self._correct(active, utterance, rest, mention, materials, info, kw)
        elif prev and (rows := [*candidates.lifts(normalized, 1)]) and len(rows) == len(_wishes(normalized)):
            said, spec, base_turn = self._free(self._open(), normalized, utterance, info, kw)
            said = ",".join([said, *still])
            if info["inherited"]:  # this turn stands for that request now
                prev["rejected"] = self._open()["rejected"] = True
        elif prev and self._still_to_do(prev) and self._goes_with(prev, normalized):
            # "先不要渲染" about a request nobody has done yet: the same request, delivered another way
            info["inherited"].append("intents")
            if brief is None:
                kw, materials = self._given(prev)
            base_turn = prev["base_turn"]
            spec = self._also_said(copy.deepcopy(prev["spec"]), utterance, materials, kw)
            prev["rejected"] = True  # this turn stands for it now, so that "算了" leaves nothing behind
        elif (
            active
            and calls_off(normalized)
            and not (_BARE_NO.fullmatch(normalized) and self._wants_values(self._open()))
        ):
            active["rejected"] = active["rejected"] or not active["version"]  # what nobody has done yet is let go of
            text = KEPT_QUESTION if self.work else task_spec.QUESTIONS["change"][0]  # "不用了"
            spec = self._nothing_to_do(utterance, text, kw)
        elif self.work and self._wants_values(self._open()) and take_back.only_stays(normalized):
            repeats = self._open()
            spec = self._nothing_to_do(utterance, f"好，记下了。{repeats['spec']['ask']['question']}", kw)
        elif self.work and (active is None or active["version"]) and take_back.only_stays(normalized):
            spec = self._nothing_to_do(utterance, NOTED_QUESTION, kw)
        elif self.work and self._asks(self._open()) and take_back.only_stays(normalized):
            # "第2段别动" while a question is open: noted, and the question stays
            repeats = self._open()
            spec = self._nothing_to_do(utterance, f"好，记下了。{repeats['question']['text']}", kw)
        elif self.work and len(versions) > 1:
            text = f"原话提到了{'和'.join(f'第 {v} 版' for v in versions)}。要在哪一版的基础上改？请连同要做的改动再说一遍。"
            spec, versions = self._nothing_to_do(utterance, text, kw), []
        else:
            if versions and self._turn_of_version(versions[0]) is not None:
                active = self.turns[self._turn_of_version(versions[0])]  # its values are the ones to go on from
            words = candidates.without_lifts(utterance) if any(candidates.lifts(normalized, 1)) else utterance
            if (now := agreement.told_to_go(words)) != words:  # "第3段降1dB,直接改"
                words, normalized = now, nz.spoken(now)
            spec = task_spec.compile_spec(words, work={"exists": self.work}, retriever=self.retriever, **kw)
            spec["query"] = utterance
            changes = relative_changes(normalized)
            active = self.active(looks=False) if changes and not versions else active
            alone = self._level_alone(words, active, changes, normalized, kw)
            if unsure := self._perhaps_planned(active, changes, normalized):
                spec, changes = self._nothing_to_do(utterance, unsure, kw), []
            elif alone:
                spec, changes = dict(alone, query=utterance), []
            stated = self._stated(spec, active, changes, normalized)
            against = self._against(changes, stated) if active else None
            if against:
                spec, changes = self._nothing_to_do(utterance, against, kw), []
            elif changes and all(param in stated for param, _ in changes):
                # "再大声一点，调大6dB": the stated value wins and the relative words are redundant
                stripped = nz.normalize(words)
                for pattern, _, _ in RELATIVE:
                    stripped = pattern.sub("", stripped)
                spec = dict(
                    task_spec.compile_spec(stripped, work={"exists": self.work}, retriever=self.retriever, **kw),
                    query=utterance,
                )
                changes = []
            if active and changes:
                jobs = self._other_jobs(spec, active, normalized, kw)
                if jobs["unread"]:  # nothing is taken on, so that saying it all again does not step a value twice
                    text = f"“{jobs['unread']}”具体要怎么改？请说得再细一点，连同这句里的其他改动一起再说一遍。"
                    spec = self._nothing_to_do(utterance, text, kw)
                elif self._elsewhere(active, changes, normalized):
                    spec = self._own_revision(spec, jobs, materials)
                else:
                    changes = [row for row in changes if row[0] not in stated]
                    lengths = [stated_length(clause) for clause, _ in rules.clauses(candidates.asked(normalized))]
                    length = next((n for n in lengths if n is not None), None)
                    spec, base_turn = self._relative(spec, active, changes, length, jobs, materials, info, kw)
                    if info["relative"]:
                        spec = self._still_a_plan(spec, active, normalized, materials)
                spec = dict(spec, assumptions=[*spec["assumptions"], *jobs["notes"]])
            elif repeated := self._asked_again(self._open(), spec, heard, kw):
                spec, repeats = repeated, self._open()
            elif active and self._names_nothing(spec, utterance):
                spec = self._still_a_plan(self._inherit(spec, active, materials, info), active, normalized, materials)
                base_turn = active["base_turn"]
            waits = not filled and self._wants_values(self._open())
            lost = self._lost(spec, heard, limit=100 if waits else 10)
            if waits and not (nz.analyze(heard)["ratios"] or any(i["params"] for i in spec["intents"])):
                # "换成晴天" is no request of its own; "换成1.5倍速" and "改成横版" are
                lost = lost or self._lost(spec, heard, ("disambiguation",)) or taste.unread(heard)
            if self.work and prev and not versions and lost:
                spec = self._not_understood(heard, kw)
                repeats = self._open() if waits else repeats  # "黄色", then "思源黑体"
            elif not versions and not repeats and self._puts_aside(utterance, spec, info, kw):
                aside = held_back.ASIDE_QUESTION, None
                spec, repeats = self._nothing_to_do(utterance, aside[0], kw), self._open()

        if not versions and (filled or answer or corrected or info["inherited"] or info["relative"]):
            # what goes on from a request nobody has done yet starts from the version that one named
            before = active if corrected or info["relative"] else self._open() if filled else prev
            versions = [] if before["version"] or which else self._version_of(before)
        named = self._turn_of_version(versions[0]) if versions else None
        # A relative change keeps its base: its values are totals against the one they were first given for.
        if not info["relative"] and (named is not None or _REF_LAST.search(normalized)):
            base_turn = self._last_delivered() if named is None else named
        info["base_turn"] = base_turn
        info["applied"], info["base_is_older"] = self._already_in_the_work(spec, base_turn)
        if versions:
            info["base_version"] = {"number": versions[0], "known": named is not None}
            if named not in (None, self._last_delivered()):
                info["base_turn"], info["applied"], info["base_is_older"] = named, {}, True
        spec = self._still_left_open(spec) if filled else spec
        goes_on = (
            skipped or answer or corrected or agreed or unclear or repeats or info["inherited"] or info["relative"]
        )  # not because of what is carried on below: "声音不变" holds for any wish
        if not goes_on:
            self._forget_withdrawn()
        elif left:
            self._forget_withdrawn(heard)
        words = nz.spoken(",".join([*(_freed_beside(heard) if left and planning else []), said]))
        if filled:  # its words tell the changes that are left, not that "第2段原声别动" holds from now on
            self._keep_in_part(take_back.staying_in_part(heard))
        elif all(i["kind"] == "atomic" or not i["target"] for i in spec["intents"]):
            rows, rest = take_back.apart_from_staying(words)
            if rows:  # "第3段降3dB,第2段原声别动" leaves the sound of the 3rd clip to change
                self._keep_in_part(rows)
                spec, words = self._fixed_by_alone(spec, rest), rest
        spec = self._carry_constraints(spec, words, info, withdrawn)
        spec = same_again.spare(spec, had, parts=bool(left)) if had else spec
        if left and planning:
            told = planned.assumed(self._as_well(heard))
            told += planned.back_to_none([i["params"] for i in spec["intents"] if i["kind"] == "atomic"])
            spec = dict(spec, assumptions=[*spec["assumptions"], *told])
        spec = spec if goes_on else self._leaves_open(self._not_yet(spec, normalized, materials))
        if back:
            spec = dict(spec, assumptions=[*spec["assumptions"], *undone.tracks_left(heard, spec, self._steps())])
        spec = task_spec.validate(dict(spec, session=info))
        goes_on_from = self._open() if self.turns and (filled or agreed == "go") else {"undoes": [], "back_of": set()}
        carried, back_of = goes_on_from["undoes"], goes_on_from["back_of"] | back_of
        carried = carried + self._takes_back_in(put_back) if put_back else carried
        where = self.turns[-1].get("where") if self.turns else None
        asks_on = where and spec["ask"] and spec["ask"]["question"].endswith(where[0])
        still_asked = {"where": where, "repeats": self.turns[-1]["repeats"]} if asks_on else {}
        still_asked = {"where": aside} if aside else still_asked
        self.turns.append(
            {
                "utterance": heard,
                "spec": spec,
                "given": kw,
                "base_turn": base_turn,
                "version": None,
                "rejected": False,
                "repeats": repeats,
                "doubt": doubt,
                "withdrawn": withdrawn,
                "undoes": [i["params"] for i in spec["intents"]] if back is True else carried,
                "back_of": back_of,
                **still_asked,
            }
        )
        return spec

    def _already_in_the_work(self, spec, base_turn):
        """``(values, older)``: what of this turn the Work holds since its base, and whether it holds more.

        Values are totals against the base version: ``{"gain_db": -3}``, or by intent when there are several
        (``{"i2.gain_db": -3}``). When every version since then set the same thing on the same
        segment, the last one's values are what is already there; after any other edit the base is out of reach.
        "再紧凑一点" without a number is meant against the current version, so nothing has to be taken back.
        """
        since = 0 if base_turn is None else base_turn + 1
        later = [t["spec"]["intents"] for t in self.turns[since:] if t["version"]]
        if not later or any("relative" in i["params"] for i in spec["intents"]):
            return {}, False

        def by_place(intents):
            rows = {}
            for i in intents if all(i["kind"] == "atomic" for i in intents) else ():
                segment = i["params"].get("segment") or {}
                sound = _sound(segment), segment.get("audio_id")
                rows[i["target"], tuple(sorted(i["params"])), clip_places.where(segment), sound] = i
            return rows if len(rows) == len(intents) else {}

        mine = by_place(spec["intents"])
        if not mine or any(set(by_place(rows)) != set(mine) for rows in later):
            return {}, True
        held, alone = by_place(later[-1]), len(mine) == 1
        return {  # a speed is set, not added
            "gain_db" if alone else f"{mine[place]['id']}.gain_db": row["params"]["gain_db"]
            for place, row in held.items()
            if "gain_db" in row["params"]
        }, False

    # --- the cases ------------------------------------------------------------------------------

    def _version_answer(self, utterance):
        """``(answer, more)`` to the compiler's question which version to change; ``(None, [])`` when it is none.

        ``answer`` is ``"restore"``, ``"change"``, ``"neither"`` or ``"drop"``, ``more`` what else the words ask
        for. "恢复到第1版" says it whether or not that was asked.
        """
        said, prev = nz.normalize(utterance).strip(" ,，。.!！~"), self._last_asked()
        back = rules.RESTORE_IT.fullmatch(said)
        if prev and not prev["version"] and prev["spec"]["intents"]:
            older = self._version_of(prev) or prev["spec"]["session"]["base_is_older"]  # "恢复吧" is about that one
            if rules.UNDO_IT.fullmatch(undone.alone(said)) or (
                undone.bare(said) and not older and not self._waiting()[2]
            ):
                return "drop", []  # nobody has done that request yet, so there is nothing in the Work to undo
        if self.work and rules.goes_back_to(said) is not None:
            return "restore", []
        if not prev or prev["version"] or (prev["spec"]["ask"] and prev["spec"]["ask"]["blocking"]):
            return None, []
        if not self._version_of(prev) and not prev["spec"]["session"]["base_is_older"]:
            return None, []
        if back or _CHANGE_THIS_ONE.fullmatch(said):
            return "restore" if back else "change", []
        answer = read_answer(utterance, _WHICH_VERSION)
        if answer and answer["settled"]:
            return "restore" if answer["open"][0] is _WHICH_VERSION[0] else "change", answer["more"]
        return ("neither" if answer and not answer["open"] and not answer["more"] else None), []

    @staticmethod
    def _version_of(turn):
        """The number of the version the turn's words start from, as a list of one or none."""
        named = turn["spec"]["session"].get("base_version")
        return [named["number"]] if named else []

    def _go_back(self, utterance, normalized, prev, more, materials, kw):
        """The turn that only restores a version; a change that waited for it is said again once it is there."""
        number = rules.goes_back_to(normalized)
        waiting = number is None or (prev and number in self._version_of(prev) and not prev["version"])
        if number is None:
            base = prev["spec"]["session"]["base_turn"]
            number = next(iter(self._version_of(prev)), None if base is None else self.turns[base]["version"])
        spec = task_spec.compile_spec(utterance, work={"exists": self.work}, retriever=self.retriever, **kw)
        spec = task_spec.reshape(
            dict(spec, provenance=dict(spec["provenance"], intents="session")),
            intents=[task_spec.restore_step(number, "session:restore")],
            scenario=None,
            resolved_by="session",
            work_exists=self.work,
            materials=materials,
        )
        if waiting:
            prev["rejected"] = True  # it was never done, so nothing goes on from it
            why = "这次只恢复版本；恢复好以后，请再说一遍要做的改动"
            waits = "，".join([prev["utterance"], *more])
            spec["assumptions"] = [*spec["assumptions"], {"field": "query", "value": waits, "why": why}]
        return spec

    def _nothing_to_do(self, utterance, question, kw):
        """A turn that asks for no change: nothing is inherited, the next step is the user's to name."""
        spec = task_spec.compile_spec(utterance, work={"exists": self.work}, retriever=self.retriever, **kw)
        missing = [m for m in spec["missing"] if m not in ("scenario", "change")] + ["change"]
        routing = dict(spec["routing"], decision="ask", chosen=None, resolved_by="session", needs_model=False)
        ask = {"reason": "change", "question": question, "options": [], "blocking": True}
        return task_spec.validate(dict(spec, scenario=None, intents=[], missing=missing, routing=routing, ask=ask))

    def _free(self, prev, said, utterance, info, kw):
        """``(words, spec, base turn)`` for a turn that only frees something: "第3段可以动了", "可以动了".

        When the turn before was held up because it reaches what is freed now, this answers it, and that request
        stands again: what it names, or a kind of thing it was not to touch (a new speed changes the picture).
        "可以动了" alone frees what that request names.
        """
        request, kinds = prev["spec"], rules.default_rules()["freeze"]["objects"]
        but = {k for k in request["frozen_all_except"] if not k.startswith("range:")}
        held = {*request["frozen"], *request["protected"]}
        fixed = {k for k in kinds if not k.startswith("range:") and (k in held or (but and k not in but))}
        rows = [i["params"].get("segment") or {} for i in request["intents"]]
        names = [nz.spoken(clip_places.words(r)) for r in rows if r.get("index") or "places" in r or "whole" in r]
        names += [] if any("places" in r for r in rows) else candidates.named_words(request["query"])
        names = list(dict.fromkeys(names))
        if not names and self._still_to_do(prev):  # "口播去掉停顿，画面别动" aims at the whole piece
            names = [kinds[k].split("|")[0] for k in sorted(fixed)]
        held = "和".join(names) + "可以动了"
        if not prev["version"] and names:
            aim = next(candidates.lifts(held, 1000), {"places": [], "objects": []})
            wanted = {*aim["places"], *aim["objects"], *fixed, *(f"音轨 {t}" for t in request.get("frozen_tracks", []))}
            for row in list(candidates.lifts(said, 1000)):
                named = row["everything"] or row["places"] or row["objects"] or row["tracks"]
                if not named:
                    said = held
                freed = {*row["places"], *row["objects"], *(f"音轨 {t}" for t in row["tracks"])}
                if not named or row["everything"] or freed & wanted or _may_be_one(row["places"], aim["places"]):
                    info["inherited"].append("intents")
                    return said, copy.deepcopy(prev["spec"]), prev["base_turn"]
        if self._still_to_do(prev) and request["delivery_mode"] == "PLAN" and not request["ask"]:
            info["inherited"].append("intents")  # "音乐可以动了" beside a plan for clip 1: the plan still waits
            return said, copy.deepcopy(request), prev["base_turn"]
        return said, self._nothing_to_do(utterance, NOTED_QUESTION, kw), self._last_delivered()

    def _level_alone(self, words, active, changes, normalized, kw):
        """The spec of "原声再小一点" where no turn before changed that sound: a change of the Work as it is.

        ``None`` when there is a value to go on from, or when the words are more than one change of level.
        """
        if not self.work or not changes or any(param != "gain_db" for param, _ in changes):
            return None
        if active and not self._elsewhere(active, changes, normalized):
            made = not any(_states("gain_db", i["params"]) for i in active["spec"]["intents"])
            if not (made and active["version"]):
                return None
        plain = re.sub(r"再(?=(?:[调关开])?(?:[小大]|响|轻|低))", "", words)
        spec = task_spec.compile_spec(plain, work={"exists": True}, retriever=self.retriever, **kw)
        found = spec["routing"]["decision"] == "fast_path" and not spec["ask"]
        return spec if found and all(i["target"] == "timeline-patch" for i in spec["intents"]) else None

    def _elsewhere(self, active, changes, normalized):
        """Whether a relative change names another place or track than those the active turn changed."""
        named = named_place(normalized)
        if named is None:
            return False
        rows = [r for r in active["spec"]["intents"] if any(_states(param, r["params"]) for param, _ in changes)]
        if not rows:
            return self.work  # the active turn made the whole piece; one place in it is a revision
        return not any(_is_about(r["params"], named) for r in rows)

    def _perhaps_planned(self, active, changes, normalized):
        """The question when a plan nobody has carried out yet is about "音乐" and the words are about "音轨 music", or
        the other way round, else ``None``: only the Work tells whether they are one, and so from which value to go on."""
        waits = active and active["spec"]["delivery_mode"] == "PLAN" and not active["version"]
        named = named_place(normalized) if waits and any(param == "gain_db" for param, _ in changes) else None
        if not named or not named[1] or not self._elsewhere(active, changes, normalized):
            return None
        said = _segment(named[1])
        for row in active["spec"]["intents"]:
            if planned.perhaps_one(row, {"params": {"segment": said}}):
                now = answers.aim({"whole": True, **said})
                return PERHAPS_PLANNED.format(answers.aim(row["params"]["segment"]).strip(), now, now)
        return None

    def _stated(self, spec, active, changes, normalized):
        """``{param: rows}`` this turn gives a value for where its relative change is aimed: "再大声一点，调大6dB".

        "再快一点，第二段改成2倍速" after an edit of the first states nothing about the first, and "再小声一点，
        第一段人声升2dB" after one of its music nothing about the music.
        """
        rows = [i["params"] for i in spec["intents"] if i["kind"] == "atomic"]
        named = named_place(normalized) if active else None
        if named is False:
            return {}
        stated = {}
        for param in {p for p, _ in changes}:
            sound = param == "gain_db"
            values = [row for row in rows if _states(param, row)]

            def sets(row, aim, sound=sound):  # one that names no place and no track means the same as before
                index, track = _spot(row)
                track = track if "segment" in row else valued_track(normalized)
                same = _may_mean(track, aim[1]) if track else aim[1] is None or index is None
                return index in (None, aim[0]) and (not sound or same)

            if active:
                aims = [_spot(i["params"]) for i in active["spec"]["intents"] if _states(param, i["params"])]
                if named:
                    aims = [a for a in aims if named[0] in (None, a[0]) and _may_mean(named[1], a[1])] or [named]
                found = [[row for row in values if sets(row, aim)] for aim in aims or [(None, None)]]
                values = [row for rows_there in found for row in rows_there] if all(found) else []
            if values:
                stated[param] = values
        return stated

    @staticmethod
    def _against(changes, stated):
        """The question when a value goes the other way than the words about the same sound, or ``None``."""
        for sign in (sign for param, sign in changes if param == "gain_db"):
            row = next((r for r in stated.get("gain_db", ()) if r.get("gain_db", 0) * sign < 0), None)
            if row:
                return (
                    f"这句里既说要{'大' if sign > 0 else '小'}声一点，又说 {row['gain_db']:+g} dB，方向相反。到底要调多少？"
                    f"请连位置一起说，比如“{_place_words(row.get('segment'))}降3dB”。"
                )
        return None

    def _other_jobs(self, spec, active, normalized, kw):
        """What the turn asks beside its relative change: the intent ``rows``, the ``routing`` and ``question`` when
        it is open which job is meant, ``notes`` for the user, the words left ``unread``, and in ``where`` whether
        they leave open which clip they are about.

        They are read apart from it, so that "再快一点" does not colour what "再出一个竖版" is taken for.
        """
        atomic = [i for i in spec["intents"] if i["kind"] == "atomic"]
        asks, unclear = other_clauses(normalized)
        why = "没看出这句要改什么，没有处理；要改的话请单独说"
        notes = [{"field": "query", "value": words, "why": why} for words in unclear]
        jobs = {"rows": atomic, "routing": None, "question": None, "notes": notes, "unread": None, "where": False}
        if not asks:
            return jobs
        rest = "，".join(asks)
        own = task_spec.compile_spec(rest, work={"exists": self.work}, retriever=self.retriever, **kw)
        jobs["where"] = "target" in own["missing"]

        def what(row):
            return row["target"], sorted(k for k in row["params"] if k != "segment")

        mine = [i for i in own["intents"] if i["kind"] == "atomic"]
        jobs["rows"] = mine + [i for i in atomic if what(i) not in [what(m) for m in mine]]
        if not any(_JOB.search(_HOW.sub(" ", clause)) for clause in asks) and self._names_nothing(own, rest):
            return jobs
        if not own["intents"]:
            return dict(jobs, unread=rest)
        same = active["spec"]["scenario"]  # "再短一点，节奏紧凑些" is one job, said twice
        scenarios = [
            i
            for i in own["intents"]
            if i["kind"] == "scenario" and (same is None or same not in (i["target"], *i["candidates"]))
        ]
        for row in scenarios:
            row["source"] = row["source"] if row["source"].startswith("clause:") else "clause:" + rest
        if len(scenarios) < sum(i["kind"] == "scenario" for i in own["intents"]):
            notes.append({"field": "query", "value": rest, "why": "和上一轮是同一类改动，按原话一起做"})
        jobs["rows"] += scenarios
        if any(not i["target"] for i in scenarios):
            jobs.update(routing=own["routing"], question=own["ask"])
        return jobs

    def _own_revision(self, spec, jobs, materials):
        """ "第二段再快一点" after an edit of the first: a revision of its own, read against the current Work."""
        rows = [i for i in jobs["rows"] if i["target"] != LOCAL_REVISION]
        open_question = spec["ask"] and spec["ask"]["reason"] not in ("scenario", "disambiguation")
        if not self.work or open_question:
            return spec
        spec = task_spec.reshape(
            dict(spec, provenance=dict(spec["provenance"], scenario="session")),
            intents=[self._scenario_row(LOCAL_REVISION, "named-place"), *rows],
            scenario=LOCAL_REVISION,
            resolved_by="session",
            work_exists=self.work,
            materials=materials,
        )
        return self._still_asking(spec, jobs)

    @staticmethod
    def _still_asking(spec, jobs):
        """Which job the other words mean is still open; the answer adds it to the rest of the turn."""
        if jobs["question"] is None:
            return spec
        return task_spec.validate(
            dict(spec, scenario=None, routing=jobs["routing"], ask=copy.deepcopy(jobs["question"]))
        )

    def _names_nothing(self, spec, text):
        """True when the words name no scenario and no operation of their own.

        Only lexical evidence counts: material priors would make any short follow-up look like it
        names whatever the materials suggest.
        """
        if any(i["kind"] == "atomic" for i in spec["intents"]):
            return False
        if named_change.only_how_loud(nz.normalize(text)):
            return self._waiting()[2]  # "太吵了" is a matter of its own, of the work as it is, unless a plan waits
        found = self.retriever.search(nz.spoken(text), k=1, layers=route.SCENARIO_LAYERS)["candidates"]
        lexical = [c for c in found if c["source"] == "retrieval"]
        return not lexical or lexical[0]["score"] < NAMED_MIN_SCORE

    def _asks_for_another(self, answer, options):
        """Whether the words turn options down to ask for something that is none of them."""
        if answer["named"]:
            return False
        own = task_spec.compile_spec("，".join(answer["more"]), work={"exists": self.work}, retriever=self.retriever)
        jobs = {c for i in own["intents"] if i["kind"] == "scenario" for c in (i["target"], *i["candidates"]) if c}
        return not answer["open"] or bool(jobs and not jobs & {o.get("go_to") for o in options})

    def _answered(self, answer, prev, materials, info, kw):
        """The earlier request once its question is answered, or with the question still open."""
        if not answer["open"]:
            question = task_spec.QUESTIONS["change" if self.work else "scenario"][0]
            return self._nothing_to_do(prev["utterance"], question, kw)
        if answer["settled"]:
            spec = self._answer(prev, answer["open"][0], materials, info, kw)
        else:
            spec = copy.deepcopy(prev["spec"])
            gone = {o.get("go_to") for o in spec["ask"]["options"] if o not in answer["open"]}
            for row in spec["intents"]:
                row["candidates"] = [c for c in row["candidates"] if c not in gone]
            first = ONE_FIRST if answer["named"] else ""
            spec["ask"].update(question=first + spec["ask"]["question"].removeprefix(ONE_FIRST), options=answer["open"])
        if answer["more"]:
            spec = self._also_said(spec, "，".join(answer["more"]), materials, kw)
        return task_spec.validate(spec)

    @staticmethod
    def _given(turn):
        """What came with a turn, and how many materials: an answer rarely repeats them."""
        given = turn["given"]["brief"] or {"assets": []}
        return turn["given"], len(given["assets"]) + len(given.get("attachments", []))

    @staticmethod
    def _still_to_do(turn):
        named = turn["spec"]["scenario"] or any(i["target"] or i["candidates"] for i in turn["spec"]["intents"])
        return bool(named) and not turn["version"] and not turn["rejected"]

    def _goes_with(self, turn, words):
        """Whether the words only add to a request nobody has done yet how to deliver it, or what it is to leave."""
        clear = self.work and not turn["spec"]["ask"] and not self._asks(turn)
        rest = [clause for clause in take_back.clauses(words) if not agreement.agrees(clause)]
        return rules.only_delivery(words) or (clear and bool(rest) and all(map(take_back.only_stays, rest)))

    def _also_said(self, spec, more, materials, kw):
        """``spec`` with what else an answer says, read by the same rules as a request."""
        own = rules.apply(more, work_exists=self.work, names=route.names_of(kw.get("brief")))
        spec = dict(spec, query=f"{spec['query']}，{more}", normalized=f"{spec['normalized']}，{own['normalized']}")
        for field in ("negations", "requires_confirmation"):
            spec[field] = _merge_unique(spec[field], own[field])
        if spec["requires_confirmation"]:
            spec["locked_fields"] = sorted({*spec["locked_fields"], "requires_confirmation"})
        said = rules.delivery_said(own["normalized"])
        return task_spec.redeliver(spec, said, work_exists=self.work, materials=materials)

    def _answer(self, prev, option, materials, info, kw):
        """The earlier request with its question settled; ``query`` stays the request, not "第二个"."""
        spec = copy.deepcopy(prev["spec"])
        info["answered"] = option.get("label")
        if option.get("then"):
            spec["ask"] = {**spec["ask"], "question": option["then"], "options": []}
            return task_spec.validate(spec)
        if option.get("mode"):
            # The conflict stopped the compiler before it chose a scenario, so compile the same words again.
            again = task_spec.compile_spec(
                candidates.without_lifts(spec["query"]),
                work={"exists": self.work},
                retriever=self.retriever,
                settled_mode=option["mode"],
                **kw,
            )
            again["query"] = spec["query"]
            again["provenance"] = dict(again["provenance"], delivery_mode="session")
            if spec["routing"]["resolved_by"] != "session":
                return task_spec.validate(again)
            again["assumptions"] = spec["assumptions"]
            return task_spec.reshape(
                again,
                intents=spec["intents"],
                scenario=spec["scenario"],
                resolved_by="session",
                work_exists=self.work,
                materials=materials,
            )
        target = option["go_to"]
        intents = [i for i in spec["intents"] if i["kind"] != "scenario" or i["target"]]
        intents.insert(0, self._scenario_row(target, "answer"))
        spec["provenance"] = dict(spec["provenance"], scenario="session")
        return task_spec.reshape(
            spec, intents=intents, scenario=target, resolved_by="user", work_exists=self.work, materials=materials
        )

    def _correct(self, active, utterance, rest, mention, materials, info, kw):
        old = active["spec"]
        active["rejected"] = True
        rejected = {"scenario": old["scenario"], "intents": [i["target"] for i in old["intents"]]}
        if mention:
            rejected["mention"] = mention
        rest = agreement.told_to_go(rest)
        segment = _segment_only(rest)
        atomic = [i for i in old["intents"] if i["kind"] == "atomic"]
        if segment is not None and len({_spot(i["params"])[0] for i in atomic}) == 1:
            intents = copy.deepcopy(old["intents"])
            for row in intents:
                if row["kind"] == "atomic":
                    was = row["params"].get("segment") or {"noun": "段", "track": None}
                    kept = {k: was[k] for k in ("noun", *answers.OF_A_PLACE) if k in was}
                    now = {**segment, **kept, **same_again.beyond_words(row["params"])}
                    now.pop("named", None)  # another clip was meant
                    row["params"] = dict(row["params"], segment=now)
                    row["anchor"] = "base_version"
                    row["source"] = "session:correction"
            spec = dict(copy.deepcopy(old), query=utterance, ask=None)
            spec["provenance"] = dict(spec["provenance"], intents="session")
            spec = task_spec.reshape(
                spec,
                intents=intents,
                scenario=old["scenario"],
                resolved_by="session",
                work_exists=self.work,
                materials=materials,
            )
            kind = "segment"
        elif said := self._corrected_words(active, atomic, rest, kw):  # "不对，降5dB", "不对，是原声"
            spec = task_spec.compile_spec(said, work={"exists": self.work}, retriever=self.retriever, **kw)
            spec = dict(spec, query=utterance, provenance=dict(spec["provenance"], intents="session"))
            for row in spec["intents"]:
                row.update(anchor="base_version", source="session:correction")
            kind = "value"
        elif segment is not None and atomic or not _FILLER.sub("", rest):
            wrong = CORRECTION_QUESTION if segment is None else WHICH_CHANGE_QUESTION
            # a bare "不对", or "不对，是第三段" when two segments changed: ask what to change, do not guess
            spec = dict(copy.deepcopy(old), query=utterance)
            spec["ask"] = {"reason": "correction", "question": wrong, "options": [], "blocking": True}
            info["correction"] = {"kind": "unspecified", "rejected": rejected}
            self.corrections.append(
                {"turn": info["turn"], "kind": "unspecified", "rejected": rejected, "replaced_by": None}
            )
            active["rejected"] = False  # nothing replaces it yet
            return task_spec.validate(spec), active["base_turn"]
        else:
            excluded = [old["scenario"]] if old["scenario"] else []
            rest = planned.in_parts(rest, self._had_it(active, rest))
            spec = task_spec.compile_spec(
                rest, work={"exists": self.work}, retriever=_Without(self.retriever, excluded), **kw
            )
            spec = dict(self._still_a_plan(spec, active, rest, materials), query=utterance)
            if self._names_nothing(spec, rest):
                # the remainder names no scenario of its own: keep the old one, take the new mode
                rejected = {"delivery_mode": old["delivery_mode"]}
                spec["provenance"] = dict(spec["provenance"], scenario="session")
                spec = task_spec.reshape(
                    spec,
                    intents=[self._scenario_row(old["scenario"], "correction")] if old["scenario"] else spec["intents"],
                    scenario=old["scenario"],
                    resolved_by="session",
                    work_exists=self.work,
                    materials=materials,
                )
                kind = "mode"
            else:
                spec = dict(spec, routing=dict(spec["routing"], resolved_by="session"))
                kind = "scenario"
        if kind != "segment" and (had := self._had_it(active, rest)):
            spec = same_again.spare(spec, same_again.revalued(had, said or rest))
        info["correction"] = {"kind": kind, "rejected": rejected}
        self.corrections.append(
            {
                "turn": info["turn"],
                "kind": kind,
                "rejected": rejected,
                "replaced_by": {"scenario": spec["scenario"], "intents": [i["target"] for i in spec["intents"]]},
            }
        )
        return spec, active["base_turn"]

    def _still_a_plan(self, spec, active, words, materials):
        """ "只给方案", then "再小声一点" or "不对，做成影视解说": still a plan, until they ask for more than that."""
        planned = active["spec"]["delivery_mode"] == "PLAN" and not active["version"]
        if not planned or rules.delivery_said(nz.spoken(agreement.told_to_go(words))) is not None:
            return spec
        return task_spec.redeliver(spec, "PLAN", work_exists=self.work, materials=materials)

    def _corrected_words(self, turn, atomic, rest, kw):
        """The change of a turn said again with another value or sound, or ``None`` when ``rest`` is not just that."""
        said = self._put_right(turn, atomic, rest, kw)
        return said and planned.in_parts(said, self._had_it(turn, rest))

    def _put_right(self, turn, atomic, rest, kw):
        waits = turn["spec"]["delivery_mode"] == "PLAN" and not turn["version"]
        if self.work and not turn["version"] and len(atomic) > 1 and (whole := self._in_words(turn)):
            if (turn["spec"]["ask"] or {}).get("reason") == "correction" and planned.as_many(whole, rest):
                return None  # to "请把对的改法整句再说一遍": this is all of it
            said = answers.in_its_place(whole, rest, (turn.get("question") or {}).get("segment"))
            return said or (planned.put_right(whole, rest, self._had_it(turn, rest)) if waits else None)
        ops = [i for i in atomic if i["target"] == "timeline-patch"]
        alone = self._planned_step(turn, kw) if waits else len(turn["spec"]["intents"]) == 1
        said = answers.request(ops[0]["params"]) if self.work and len(ops) == 1 and alone else None
        rest, how = agreement.apart(rest)  # "降5dB,直接改"
        said = said and rest and answers.completed(said, rest, correcting=True)
        return ",".join(filter(None, [said, how or ("先只给方案" if waits else "")])) if said else None

    def _relative(self, spec, active, changes, length, jobs, materials, info, kw):
        """``(spec, base turn)``: the active turn with its values stepped, and what else this turn asks for.

        ``length`` is the length the turn itself states: "再短一点，压到30秒" is 30 seconds, not a default step.
        """
        others = jobs["rows"]
        intents = copy.deepcopy(active["spec"]["intents"])
        for row in intents if active["version"] else ():  # "第3段也降" was said about the level it was to get then
            (row["params"].get("segment") or {}).pop("way", None)
        assumptions = list(spec["assumptions"])
        applied, base_turn = False, active["base_turn"]
        # Another job is meant for the Work as it is now, so with one the whole turn is told from there.
        held = self._held(intents, base_turn) if others else None
        for row in intents if held else ():
            if "gain_db" in row["params"]:
                left = round(row["params"]["gain_db"] - held[self._place(row)].get("gain_db", 0), 2)
                row["params"] = dict(same_again.only_the_way(row["params"]), gain_db=left)
        for param, sign in changes:
            step = STEPS[param]
            if param == "target_duration_s" and length is not None:
                rows = [r for r in intents if r["kind"] == "scenario" and r["target"]][:1]
                for row in rows:
                    params = {k: v for k, v in row["params"].items() if k != "relative"}
                    row.update(params=dict(params, target_duration_s=length), source="session:relative")
                    applied = True
                continue
            stated = [(key, r) for key in _KEYS.get(param, (param,)) for r in intents if key in r["params"]]
            if len(stated) > 1:  # "第1段降3dB，第2段降6dB", then "第2段再小声一点"
                stated = [(key, r) for key, r in stated if _is_about(r["params"], named_place(spec["normalized"]))]
            if stated:
                for key, row in stated:
                    before = row["params"][key]
                    after = self._step(param, before, sign)
                    if (after - before) * sign <= 0:  # at the end of the range already: nothing is taken on
                        place = _place_words(row["params"].get("segment"))
                        again = "，这句里的其他改动也请一起再说一遍" if others or len(changes) > 1 else ""
                        text = (
                            f"速度只能在 0.5 到 2 倍之间，上一轮说的已经是 {before:g} 倍速。要改成多少？"
                            f"请连位置一起说，比如“{place}改成1.5倍速”{again}。"
                        )
                        info["relative"] = []
                        return self._nothing_to_do(spec["query"], text, kw), self._last_delivered()
                    row["params"] = same_again.with_value(row["params"], key, after)
                    if "way" in (row["params"].get("segment") or {}):  # "再快一点" is to be faster than it is now
                        row["params"]["segment"]["way"] = same_again.way_of(row["params"], sign)
                    row["source"] = "session:relative"
                    stepped = {"param": key, "from": before, "to": after, "step": step}
                    if stepped in info["relative"]:
                        continue
                    info["relative"].append(stepped)
                    if key == "gain_to_db":
                        why = f"上一轮把音量设为 {before:g} dB，按默认步长调到 {after:g} dB"
                    elif held and key == "gain_db":
                        why = f"按默认步长，在作品现在这一版上一共调 {after:+g} dB"
                    else:
                        why = f"上一轮{LABELS[key]}是 {before:g}，按默认步长调到 {after:g}（相对同一基线）"
                    assumptions.append({"field": "intents." + key, "value": after, "why": why})
                applied = True
                continue
            scenario_rows = [r for r in intents if r["kind"] == "scenario" and r["target"]]
            if scenario_rows:
                word = WORDS[(param, sign)]
                scenario_rows[0]["params"] = dict(scenario_rows[0]["params"], relative=word)
                info["relative"].append({"param": param, "from": None, "to": word, "step": step})
                assumptions.append(
                    {
                        "field": "intents.relative",
                        "value": word,
                        "why": "上一轮没有给出具体数值，按当前成片为基准调整一个默认步长",
                    }
                )
                applied = True
        if not applied:
            return spec, base_turn
        if held:  # a speed is set, not added; what the Work already holds is not asked for again
            as_it_is = {place: dict(params, gain_db=0) for place, params in held.items()}
            intents = [r for r in intents if any(as_it_is[self._place(r)].get(k) != v for k, v in r["params"].items())]
            base_turn = self._last_delivered()
        scenario = active["spec"]["scenario"]
        if others:
            intents = [r for r in intents if not any(self._same_change(r, o) for o in others)] + others
            scenario = scenario or next((r["target"] for r in others if r["kind"] == "scenario" and r["target"]), None)
        spec = dict(spec, assumptions=assumptions, provenance=dict(spec["provenance"], intents="session"))
        if not spec["scenario"] or spec["routing"]["decision"] in ("ask", "disambiguate"):
            spec["provenance"]["scenario"] = "session"
        info["inherited"].append("intents")
        spots = {_spot(r["params"])[0] for r in intents if r["source"] == "session:relative"}
        known = len(spots) == 1 and None not in spots and not jobs["where"]
        if known and {"target"} <= {*spec["missing"]} <= {"target", "scenario", "params"}:
            # "那段再小声一点" after "第二段降3dB": the clip is the one just changed
            spec = dict(spec, missing=[m for m in spec["missing"] if m != "target"], ask=None)
        spec = task_spec.reshape(
            spec,
            intents=intents,
            scenario=scenario,
            resolved_by="session",
            work_exists=self.work,
            materials=materials,
        )
        open_question = active["spec"]["ask"]
        if active["spec"]["scenario"] is None and open_question and open_question["reason"] == "disambiguation":
            spec = task_spec.validate(dict(spec, ask=copy.deepcopy(open_question)))  # still unanswered
        else:
            spec = self._still_asking(spec, jobs)
        return spec, base_turn

    @staticmethod
    def _place(row):
        """What an atomic row changes and where: ``(operation, segment index, what)``, and whose gain it is."""
        what = sorted({"gain_db" if k == "gain_to_db" else k for k in row["params"]} - {"segment"})
        index, track = _spot(row["params"])
        return row["target"], index, tuple(what), track if "gain_db" in what else None

    def _same_change(self, row, other):
        return row["kind"] == other["kind"] == "atomic" and self._place(row) == self._place(other)

    def _held(self, intents, base_turn):
        """The params the Work holds since the base, by place, when each version since then changed these places;
        None when nothing was delivered since, or something else was."""
        later = [
            t["spec"]["intents"] for t in self.turns[(-1 if base_turn is None else base_turn) + 1 :] if t["version"]
        ]
        places = {self._place(r) for r in intents}
        if not later or any(r["kind"] != "atomic" for rows in (intents, *later) for r in rows):
            return None
        if any({self._place(r) for r in rows} != places for rows in later):
            return None
        return {self._place(r): r["params"] for r in later[-1]}

    def _inherit(self, spec, active, materials, info):
        scenario = active["spec"]["scenario"]
        if not scenario:
            return spec
        info["inherited"].append("scenario")
        spec = dict(spec, provenance=dict(spec["provenance"], scenario="session"))
        spec["assumptions"] = [
            *spec["assumptions"],
            {"field": "scenario", "value": scenario, "why": "这句话没有点明新的场景，沿用上一轮"},
        ]
        return task_spec.reshape(
            spec,
            intents=[self._scenario_row(scenario, "inherit")],
            scenario=scenario,
            resolved_by="session",
            work_exists=self.work,
            materials=materials,
        )

    def _keep_in_part(self, rows):
        """Remember of which clips one sound alone is to stay, see ``take_back.staying_in_part``."""
        fixed = {"frozen": [], "frozen_all_except": [], "moved": False, "turn": len(self.turns)}
        self.fixed_places += [{**fixed, **row} for row in rows]

    @staticmethod
    def _fixed_by_alone(spec, said):
        """The spec with what ``said`` fixes, and nothing that other words of the request do."""
        own = rules.extract_freeze(rules.default_rules(), said)
        out = {k: v for k, v in spec.items() if k not in ("voices", "frozen_tracks")}
        out |= {"frozen": own["frozen"], "protected": own["protected"], "frozen_all_except": own["all_except"]}
        voices_of = {field: kinds for field, kinds in own["voices"].items() if kinds}
        return (
            out
            | ({"voices": voices_of} if voices_of else {})
            | ({"frozen_tracks": own["tracks"]} if own["tracks"] else {})
        )

    def _carry_constraints(self, spec, said, info, withdrawn=False):
        """What was fixed or ruled out earlier stays so, except what ``said`` frees; places keep their own words."""
        own, freed = rules.extract_freeze(rules.default_rules(), said), list(candidates.lifts(said, 1000))
        self._keep_places(said, own, freed, withdrawn)
        info["fixed_places"] = [
            {k: v for k, v in row.items() if k not in ("withdrawn", "turn")} for row in self.fixed_places
        ]
        if not self.turns:
            return spec
        last, out = self.turns[-1]["spec"], dict(spec)
        everything, keys = any(r["everything"] for r in freed), {k for r in freed for k in r["objects"]}
        stated = {"frozen": own["frozen"], "protected": own["protected"], "frozen_all_except": own["all_except"]}
        allowed, fixed = self._still_allowed([] if everything else last["frozen_all_except"], own["all_except"], keys)
        for field in ("frozen", "protected", "frozen_all_except", "negations"):
            mine = stated.get(field, spec["negations"])
            merged = _merge_unique([] if everything and field in stated else last[field], mine)
            if field == "frozen_all_except":
                merged = allowed
            elif field in stated:
                merged = [k for k in merged if k not in keys]
            if field == "frozen":
                let_go = "music" in merged and "music" not in mine and freed and self._music_let_go()
                merged = [k for k in merged if k != "music" or not let_go]
                merged = _merge_unique(merged, fixed)
            if merged != spec[field]:
                out[field] = merged
                out["provenance"] = dict(out["provenance"], **{field: "session"})
            if len(merged) > len(mine):
                info["inherited"].append(field)
        held = voices.carried(last, own, out, {k for r in freed for k in r["voices"]}, everything)
        for field, kinds in held.items():
            if kinds and "voice" not in out[field]:  # "旁白可以动了" leaves "原声别动" as it is
                out[field] = [*out[field], "voice"]
                out["provenance"] = dict(out["provenance"], **{field: "session"})
        for field in ("voices", "frozen_tracks"):
            out.pop(field, None)
        tracks = _merge_unique([] if everything else last.get("frozen_tracks", []), own["tracks"])
        tracks = [t for t in tracks if t not in {t for r in freed for t in r["tracks"]}]
        out |= {"frozen_tracks": tracks} if tracks else {}
        return dict(out, voices=held) if held else out

    def _music_let_go(self):
        """Whether the music was kept for the sake of some clips only, "第2段音乐别动", and these may change again."""
        held, before = set(), False
        for row in self.fixed_places:
            if row.get("only") == ["music"]:
                held |= take_back.numbers(dict(clip_places.groups(row["said"])[0], but=False)) or {None}
                before = True
            for free in candidates.lifts(row["said"], 1000):
                if candidates.frees_for(free, {"music"}):
                    held -= held if free["everything"] else {*free["places"]}
        said = [clause for turn in self.turns for clause in take_back.clauses(turn["utterance"])]
        by_itself = (c for c in said if not clip_places.groups(c) and "music" in _freezes(c))
        return before and not held and not any(by_itself)

    @staticmethod
    def _still_allowed(before, mine, freed):
        """``(exceptions, kinds)`` once "除了音乐以外都别动" is followed by "除了画面以外都别动".

        Both hold, so only what both let change may change. When that is nothing, this turn's exceptions stand
        and their kinds come back as fixed, by the earlier words: the compiler asks before it touches them.
        """
        places = _merge_unique(*([k for k in row if k.startswith("range:")] for row in (before, mine)))
        before, mine = ([k for k in row if not k.startswith("range:")] for row in (before, mine))
        before += sorted(freed - set(before)) if before else []
        kinds, fixed = before or mine, []
        if before and mine:
            both = rules.reached(before) & rules.reached(mine)
            both -= {"music", "voice"} if "sound" in both else set()
            kinds, fixed = (sorted(both), []) if both else (mine, sorted(set(mine) - freed))
        if kinds:
            kinds = [*kinds, *sorted(k for k in freed - rules.reached(kinds) if not k.startswith("range:"))]
        return [*places, *kinds], fixed

    def _keep_places(self, said, own, freed, withdrawn):
        """Remember the words that fix or free places; the compiler reads them against the clips of the Work.

        With ``withdrawn`` they hold until the request is done, see ``_only_withdrawn``.
        """
        fixes = candidates.fixes_places(said)
        if not fixes and not any(r["places"] or r["objects"] or r["everything"] for r in freed):
            return

        def settled(row):  # said again, or freed, since the segments may have moved
            before = set(candidates.places_left_alone(row["said"], 1000)[0])
            return fixes or any(r["everything"] or (before and before <= set(r["places"])) for r in freed)

        self.fixed_places = [
            row
            for row in self.fixed_places
            if not ((row["moved"] or candidates.unplaced(row["said"])) and settled(row))
        ]
        row = {"said": said, "frozen": own["frozen"], "frozen_all_except": own["all_except"], "moved": False}
        row["turn"] = len(self.turns)  # for ``_held_since``
        self.fixed_places.append(dict(row, withdrawn=True) if withdrawn and fixes else row)

    # --- helpers --------------------------------------------------------------------------------

    @staticmethod
    def _step(param, value, sign):
        if param == "target_duration_s":
            return float(max(1, round(value * (1 + sign * STEPS[param]))))
        if param == "speed":
            return round(min(max(value + sign * STEPS[param], SPEEDS[0]), SPEEDS[1]), 2)
        return round(value + sign * STEPS[param], 2)

    @staticmethod
    def _scenario_row(target, why):
        return {
            "id": "",
            "kind": "scenario",
            "target": target,
            "candidates": [],
            "params": {},
            "stage": task_spec.split.stage_of(target),
            "depends_on": [],
            "anchor": "none",
            "complete": True,
            "missing": [],
            "source": "session:" + why,
        }
