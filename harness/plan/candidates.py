"""What the program can read from the user's words, and the options it can offer instead of a blank (K5, K6).

Two uses, both deterministic:

- ``assess`` compares a judge's answer with the words: ``agrees``, ``contradicts`` (with a message the
  judge can act on) or ``unknown`` when the words do not settle the point. A program never overrules
  the words with a guess: what it cannot read stays ``unknown``.
- ``offer`` turns a judgment into numbered choices, so a weak model picks a number instead of writing
  ids, times and gains. ``program_answer`` is the choice the program itself would make; it is used only
  for a candidate the user has not adopted, never for a finished Work.

Only the user's own words are read here. Material text appears as labels, never as instructions.
"""

import re
from fractions import Fraction
from pathlib import Path

from harness.intent import normalize as nz
from harness.intent import places as clip_places
from harness.intent import rules
from harness.plan import named_files

LOCAL_REVISION = "raven-local-revision"
LENGTH_TOLERANCE = Fraction(1, 10**6)  # seconds, as in runtime/judgments.py
VOICE = re.compile(r"人声|对白")
MUSIC = re.compile(r"背景音乐|音乐|配乐|(?i:bgm|music)")
CAPTION = re.compile(r"字幕")
CHANGE_VERB = re.compile(r"替换成|替换为|换成|改成|改为|换为|写成|替换|换")
TEXT_VERB = re.compile(r"改写成|改成|换成|改为|换为|写成")
QUOTED = re.compile(r"[“\"「『]([^”\"」』]+)[”\"」』]")
KEEP_REST = re.compile(
    r"(?:其他|其它|其余|别的|剩下|音乐|字幕|画面|声音)[^，,。；;]{0,6}(?:别动|不动|不要动|不变|保持|别改|不要改)"
)

# --- where: a place named by number, "last" or "middle", always with a noun ("第2秒" names no clip)
_CLIP_NOUN = r"(?:段|个片段|个镜头|个画面|片段|镜头|个)"
_LINE_NOUN = r"(?:句|条)"
PLACES = (
    (re.compile(r"倒数第(\d+)\s*" + _CLIP_NOUN), lambda m, n: n + 1 - int(m.group(1))),
    (re.compile(r"(?<!倒数)第(\d+)\s*" + _CLIP_NOUN), lambda m, n: int(m.group(1))),
    (re.compile(r"(?:最后|结尾|末尾)的?(?:那?[1一]?)" + _CLIP_NOUN), lambda m, n: n),
    (re.compile(r"(?:开头|最前面)的?(?:那?[1一]?)" + _CLIP_NOUN), lambda m, n: 1),
    (re.compile(r"正?中间的?(?:那?[1一]?)" + _CLIP_NOUN), lambda m, n: n // 2 + 1 if n % 2 else 0),
)
LINE_PLACE = re.compile(r"(?<!倒数)第(\d+)\s*" + _LINE_NOUN)

# --- how loud
AUDIBLE = re.compile(r"声|音|吵|响|听|(?i:bgm|db)")
ABSOLUTE_GAIN = re.compile(r"(?:到|成|为|至)\s*([-+]?\d+(?:\.\d+)?)\s*dB")
RELATIVE_GAIN = re.compile(
    r"(降低|调低|压低|减小|减少|降|减|升高|提高|调高|增大|增加|升|加)\s*了?\s*(\d+(?:\.\d+)?)\s*dB"
)
TOO_LOUD = re.compile(r"(?:太|有点|有些|过于)(?:大声|吵|大|响|高)")
TOO_QUIET = re.compile(r"(?:太|有点|有些|过于)(?:小声|小|轻|低)|听不(?:清|见|到)")
LOWER = re.compile(r"(?:调|放)?(?:小|轻|低)(?:点声|(?:声)?(?:1|一)?(?:点|些))|小声|压低|调低|调小|降低|减小")
RAISE = re.compile(r"(?:调|放)?(?:大|响|高)(?:点声|(?:声)?(?:1|一)?(?:点|些))|大声|调高|调大|提高|放大")

# --- which part of a material
RANGE = re.compile(r"(\d+(?:\.\d+)?)\s*秒?\s*(?:到|至|-|~)\s*(\d+(?:\.\d+)?)\s*秒")
SECONDS = re.compile(r"(\d+(?:\.\d+)?)\s*秒")
FROM_START = re.compile(r"开头|最前面?|前面|前半|前(?=\s*\d)")
TO_THE_END = re.compile(r"结尾|末尾|最后面?|后(?=\s*\d)")  # ends where the material ends
LATER_PART = re.compile(r"后面|后半")  # anywhere in its second half

# --- selections
TOP_PROTECTED = re.compile(
    r"(?:不要|别|不能|避免|避开)[^，,。；;]{0,4}(?:挡|遮|盖|压)[^，,。；;]{0,6}(?:顶部|上方|顶上|上面|标题)"
)
OTHER_PLACE = re.compile(r"中间|左|右|旁边")
CROWD = re.compile(r"欢呼|呐喊|喝彩|掌声|叫好|尖叫")
FLASH = re.compile(r"闪光|闪白|闪灯|闪的")
ALL_OF = re.compile(
    r"都要|都得|都(?:剪|放|留|收|加)(?:进|入|下|到)?|全要|全都|全部|所有|(?:1|一)个(?:都)?(?:不|别)(?:能)?(?:少|漏)"
    r"|每(?:1|一)?(?:处|个|次)|(?i:\b(?:all|every|each)\b)"
)
MOMENT_KINDS = {"loud": CROWD, "flash": FLASH}  # the names runtime/plan_material.py gives them
# How a request for a highlight says which moments it wants: "欢呼的地方都要，闪光的不要".
_MOMENT = (
    rf"(?:{CROWD.pattern}|{FLASH.pattern})(?:声|音)?"
    r"(?:的|那些|这些|那种|这种|地方|时刻|瞬间|时候|画面|镜头|片段|部分|场面)*"
)
_MOMENTS = re.compile(rf"{_MOMENT}(?:\s*(?:和|跟|与|或者?|、|以及|还有|/)\s*{_MOMENT})*")
_MOMENT_NOT = r"(?:别|不要|不想要?|不用|不必|不需要?|不能|不许|不准|不该|无需|无须|不(?=[剪放留收加选算]))"
_MOMENT_CUT = r"(?:去掉|去除|除去|删掉?|剪掉|剪去|砍掉?|拿掉|丢掉?|漏掉?|略过|跳过|排除|剔除|避开|错过)"
_NOT_KEPT = rf"{_MOMENT_NOT}(?:再|给|能)?(?:{_MOMENT_CUT}|少)"  # "别漏掉": they are wanted
_TAKE = r"(?:要|剪|放|保?留|收|加|选|挑)"
_ALL_KINDS = r"任何|所有|全部|每[1一]?(?:个|处|次)|那些|这些"
_MOMENT_LOST = re.compile(r"(?:没有?|无)$")
_MOMENT_NO = re.compile(rf"[不别没勿无除]|{_MOMENT_CUT}")
_MOMENT_HARMLESS = re.compile(  # no word on what is wanted
    r"不错|特别|差不多|不少|不同|不管|不论|无论|没问题|别的(?=.*[都全])|不(?:超过|多于|长于)"
    r"|(?:别|不要|不能|不用)(?=\s*(?:太|那么|这么|过于))"
)
_MOMENT_EXCEPT = re.compile(
    rf"除(?:了|去|开)?\s*(?:有|带)?{_MOMENTS.pattern}\s*(?:以外|之外|外)?的?|{_MOMENTS.pattern}\s*(?:以外|之外)的?"
)
_MOMENT_LIST = re.compile(rf"((?:^|[,.;!?])\s*{_MOMENT})\s*,\s*(?={_MOMENT}\s*,?\s*[都全])")  # "欢呼，闪光，都要"
_MOMENT_VERB_ALONE = re.compile(  # "闪光的，不要"
    rf",(?=\s*(?:就|也|都|全)*(?:{_MOMENT_NOT}{_TAKE}?|{_MOMENT_CUT})(?:了|吧|的)*\s*(?:[,.;!?]|$))"
)
_MOMENT_CLAUSES = re.compile(r"[,;!?\n]|\.(?!\d)|但是?|不过|然后|而(?!且)")
_OTHERS = re.compile(r"其[他它余]的?|剩下的?")
FILLER = re.compile(r"语气词|口头禅|嗯|呃|啊")
RETAKE = re.compile(r"口误|重复|几遍|重说|最后(?:1|一)?(?:次|遍)|说错")

# --- words that carry no request of their own. A reading counts only when nothing else is left over.
_FILLERS = re.compile(
    r"能不能|可不可以|可以|麻烦|请|帮我|帮忙|给我|谢谢|辛苦|拜托|好的|好吗|行吗|一下|1下|把|将|让|给|稍微|稍|再|就|都|吧|呢|啊|了|呀|哈|要|想|的"
)
_OBJECTS = re.compile(
    r"画面|镜头|片段|声音|音量|人声|原声|对白|背景音乐|音乐|配乐|(?i:bgm)|字幕|那句|这句|那段|这段|那个|这个"
)
_JOIN = re.compile(r"和|跟|与|、|以及")
_PART = re.compile(
    r"替换成|替换为|替换掉|换成|换为|换掉|替换|换|(?:1|一)?个|别的|其他|其它|另外|新|另|素材|视频|文件|里面?|中|部分|那段|(?:1|一)段|用|长度不变|时长不变|等长|(?:1|一)样长"
)
_SPEECH = re.compile(
    r"这段|那段|这条|口播|讲解|视频|录音|素材|精剪|剪辑|剪|去掉|删掉|去除|删除|清掉|长?停顿|同(?:1|一)句|说了|说|只留|只保留|保留|留|完整|那?(?:1|一)?(?:次|遍)|和|与|、|以及|里|干净|:"
)
# A clause that picks sentences by what they say or where they are, and one that asks to spare them.
_PICKS = re.compile(
    r"只(?:保留|留|剩|要(?!.*就))|留下|删|去掉|去除|清掉|剪掉|剪去|砍掉|拿掉|不要.*(?:段|句|部分|内容|话)"
)
_WHETHER = re.compile(r"([能要用该想可是])不\1(?:以|够|该)?")  # "能不能去掉…" asks for the very thing
_NOT_TO = r"(?:别|不要|不能|不用|不可以?|不想|不该|不许|不准|不必|不需要?|不应该?|没有?必要|无需|无须)"
_SPARES = re.compile(_NOT_TO + r"[^,.;!?]{0,8}(?:删|剪|去掉|丢|漏|砍)")
_UNDER_RULE = re.compile(
    r"长?停顿|卡壳|卡顿|磕巴|结巴|气口|口癖|空白|静音|沉默|嗯+|啊+|呃+|[“\"'「](?:那个|就是)[”\"'」]"
)
_WHERE = re.compile(r"每?(?:1|一)?(?:句话?|段话?|个字)?之间|中间|多余|开头|结尾|前后|首尾|每(?:1|一)?(?:句|段|处|个)")
_ANY_SPEECH = re.compile(r"删|清|掉|下|地方|部分|句子|所有|全部?|太多|得|最|顺|好|流畅|清楚")
_HIGHLIGHT = re.compile(
    r"从|这段|这场|这个|比赛|录像|视频|素材|里|剪|出|(?:1|一)?条|(?:1|一)?个|\d+(?:\.\d+)?\s*(?:秒|分钟)|左右|高光|集锦|声|地方|时刻|瞬间|和|与|、|以及|都|有"
)
# What a cleanup is told to do with each kind of thing it knows: "去掉停顿，语气词都保留".
# The 啊 of "停顿去掉啊" is only the end of a sentence.
_SAID_FILLER = re.compile(r"语气词|口头禅|嗯++啊*+|呃++|(?:^|(?<=[、和跟与或把些,，:：\s\"“「']))啊++")
_KINDS = {"filler": _SAID_FILLER, "retake": RETAKE, "pause": re.compile(r"停顿|气口|空白|静音|沉默")}
_CUTS = r"(?:删|剪|去|丢|漏|砍|清|掐|拿|动(?![画态作感])|碰|管|处理)(?:掉|除|走|干净)?"
_LAST_ONE = re.compile(  # keeping the last take is dropping the others
    r"(?:只|仅|就)?(?:保留|留下?|要|用)那?最后的?那?(?:1|一)?(?:次|遍|个)(?:完整)?的?"
)
_VERBS = re.compile(
    rf"(?P<drop>(?:{_NOT_TO}|不)再?(?:保留|留)(?:着|下)?)"
    rf"|(?P<keep>(?:{_NOT_TO}|不)(?:再|都|全|乱|把[^,.]{{0,8}}?)?{_CUTS}|保留|留(?:着|下|住)?(?![白言意出]))"
    r"|(?P<cut>不要了?|不想要|(?:去|删|清|剪|砍|拿|掐)(?:掉|除|干净)|删|清|(?<!精)剪(?!辑|一下|1下|个|成|得))"
)
_KIND_NAMES = {"filler": "语气词", "retake": "前一次说法"}
_SPARED = re.compile(r"只|仅|除了?|以外|之外|外|(?:是|用)")
_SOME = re.compile(r"\s*(?:下)?(?:1|一)?(?:点|些|部分|两个)|\s*(?:几个|少量|部分)")
_ONE_TAKE = re.compile(r"[^,.]{0,8}(?:遍|次)")
_SOME_BEFORE = re.compile(r"(?:适当|适量|稍微|少|部分|大部分|1些|一些)(?:地)?\s*$")
_ANY_KIND = "|".join(pattern.pattern for pattern in _KINDS.values())
_LINKS = re.compile(
    r"[\s、和与跟及或]|以及|还有|这些|这类|这种|那些|之类|都|全部?|也|就是?|给我|的|了|请|所有|各种|长|短|[着下来掉吧啊呢]"
)
_LISTED = re.compile(rf"(?:^|(?<=[,，。;；:：]))((?:{_ANY_KIND}|[、和\s])+)[,，]")  # "语气词，停顿，都保留" is one list
_VERB_ALONE = re.compile(  # "语气词，都保留"
    r"[,，](?=\s*(?:都|全|也|统统|全部)*(?:保留|留着|留下|别[删剪动]|不要[删剪动]|去掉|删掉)\s*(?:[,，.。;；!！?？]|$))"
)
GAIN_STEPS = (3.0, 6.0)
SOFT_CHANGE = (1.0, 12.0)  # "一点" is a change someone hears, not a mute
NONE_FITS = 0  # the number that says no offered choice is right

AGREES, CONTRADICTS, UNKNOWN = "agrees", "contradicts", "unknown"


_STAYS = r"(?:(?:别|不要|不许|不用|不能|先别|千万别)(?:动|改|换|碰|调)|保持不变|保持原样|不变|不动)"
_PLACE_STAYS = (
    re.compile(
        rules.AND_YET + r"(?P<but>除了?)?(?P<where>.+?)(?P<beyond>以外|之外|外)*的?(?:其他|其它|别的|其余|剩下)?的?"
        r"(?:地方|部分|内容)?(?:都|全|也|就|先)*" + _STAYS + r"[吧啊了]?\s*"
    ),
    re.compile(rules.AND_YET + r"(?P<but>)(?:别|不要|不许|千万别)(?:动|改|换|碰)(?P<where>.+)"),
    re.compile(rules.AND_YET + r"(?P<but>(?<!不)只(?:能|可以|许|准|允许)(?:动|改|换|碰|调))(?P<where>.+?)[吧啊了]?\s*"),
)


def _whole_clips(words):
    """What ``places.named`` makes of the clips the words list, or ``None``.

    "字幕和第3段" names clip 3 beside the captions, "开头和第3段" beside the opening, "第2段音乐" the music alone, and
    "其他片段" are for ``REST_KEPT``.
    """
    lookup = rules.default_rules()["_object_lookup"]
    every, kinds = (
        "|".join(re.escape(w) for w, k in lookup if ranges or not k.startswith("range:")) for ranges in (True, False)
    )
    words = re.sub(rf"^(?:(?:{every})(?:{_JOIN.pattern}))+|(?:(?:{_JOIN.pattern})(?:{every}))+$", "", _as_clips(words))
    return None if re.search(kinds, words) or clip_places.OTHERS.search(words) else clip_places.named(words)


_ENDS = {"开头": 1, "结尾": -1, "末尾": -1, "最后": -1}  # beside a clip: "除了第2段和结尾都别动"


def _as_clips(words):
    return words.strip().replace("个画面", "个片段")


def _place_freezes(text, count):
    """``(span, positions, is an exception)`` for each clause like "第3段别动" or "除了第2段以外都别动".

    The positions are ``None`` when some clips are to stay and nobody can tell which: "选中的片段别动".
    """
    for clause in re.finditer(r"[^,，。.;；!！?？]+", rules.joined_exception(text)):
        said = next((m for m in (p.fullmatch(clause.group(0)) for p in _PLACE_STAYS) if m), None)
        if said:
            where, rest = _places(said.group("where"), count)
            but = bool(said.group("but") or said.groupdict().get("beyond"))
            if where and not _left(rest, _JOIN):
                yield clause.span(), set(where), but
            elif aim := _whole_clips(said.group("where")):
                told = "unread" not in aim and not (but and (aim["but"] or aim.get("part")))
                ends = {_ENDS[w] % (count + 1) for w in _JOIN.split(_as_clips(said.group("where"))) if w in _ENDS}
                yield clause.span(), set(clip_places.among(aim, count)) | ends if told else None, but


def places_left_alone(words, count):
    """``(positions named as fixed, positions named as the only ones to change)`` among ``count`` segments.

    A position the Work does not have stays in the second set: then nothing it has may change.
    """
    fixed, only = set(), set()
    for _, where, but in _place_freezes(nz.spoken(words or ""), count):
        (only if but else fixed).update(where or ())
    return {i for i in fixed if 1 <= i <= count}, only


def unplaced(words):
    """The spans of the clauses that leave some clips alone without telling which: "选中的片段别动"."""
    return [span for span, where, _ in _place_freezes(nz.spoken(words or ""), 1) if where is None]


BEFORE_A_CLIP = re.compile(_CLIP_NOUN + r"的?前面")  # "第2段前面都别动": the clips before it, not "前面别动"
_MAY = r"(?:可以|能)(?:再)?(?:动|改|调|换|碰)"
_PLACE_MAY = (
    re.compile(r"\s*(?P<where>.*?)(?P<may>(?:现在|这次|也|都|又|就)*" + _MAY + r"(?:了|啦|吧)*)\s*"),
    re.compile(r"\s*(?P<may>(?:现在|这次|那)*" + _MAY + r")(?P<where>.+?)(?:了|啦|吧)*\s*"),
)
_EVERYTHING = re.compile(r"全部|所有|全都|哪里|什么|整个|都")


def lifts(words, count):
    """What the words set free again: "第3段可以动了", "可以动音乐了", "都可以动了".

    One row per clause: ``span``, the span of the permission itself (``may``), ``places`` (positions among
    ``count`` segments), ``objects`` (frozen-object keys), ``voices`` (which ones, when a voice is among them, see
    ``harness.intent.voices``), ``tracks`` (the ids of single ones) and ``everything``. A row with neither a place, a kind of thing nor everything
    ("可以动了") names nothing itself. "不能动", "第3段可以动吗" and anything unread are no permission.
    """
    text, doc = nz.spoken(words or ""), rules.default_rules()
    for clause in re.finditer(r"[^,，。.;；!！?？]+", text):
        said = next((m for m in (p.fullmatch(clause.group(0)) for p in _PLACE_MAY) if m), None)
        if not said:
            continue
        tracks = rules.track_ids(said.group("where"))
        places, rest = _places(rules.TRACK_ID.sub(" ", said.group("where")), count)
        objects = [key for t in tracks if (key := rules.kind_of(t))]  # "音轨 旁白别动" held the narration as well
        voices = {rules.voice_named(t) for t in tracks if rules.kind_of(t) == "voice"}
        for word, key in doc["_object_lookup"]:
            if word in rest:
                rest = rest.replace(word, " ")
                objects.append(key)
                voices |= {rules.voice_named(word)} if key == "voice" else set()
        if _left(rest, _JOIN, _EVERYTHING, re.compile(r"现在|这次|那")) or BEFORE_A_CLIP.search(said.group("where")):
            kinds = {w: k for w, k in doc["_object_lookup"] if k in objects and not k.startswith("range:")}
            clips = _JOIN.sub(" ", said.group("where")) if kinds else said.group("where")
            for word in kinds:
                clips = clips.replace(word, " ")
            aim = clip_places.named(re.sub(r"现在|这次", "", clips).strip())
            if not aim or "unread" in aim or aim.get("part"):
                continue
            places, objects = clip_places.among(aim, count), list(kinds.values())
        everything = not places and not objects and not tracks and bool(_EVERYTHING.search(clause.group(0)))
        at = clause.start()
        yield {
            "span": clause.span(),
            "may": (at + said.start("may"), at + said.end("may")),
            "places": places,
            "objects": sorted(set(objects)),
            "voices": sorted(voices),
            "tracks": tracks,
            "everything": everything,
        }


def sounds_left(held, free):
    """What of the sounds of a clip is still to stay after a row of ``lifts`` for it: "第2段旁白可以动了" leaves its
    own sound as it is, "第2段可以动了" nothing."""
    named = {key for key in free["objects"] if not key.startswith("range:")}
    if free["everything"] or (not named and (free["places"] or free["objects"])):
        return set()
    out = set(held) - ({"music"} if named & {"music", "sound"} else set()) - {*free["voices"]}
    return out - ({"own", "over"} if "sound" in named or "any" in free["voices"] else set())


_SOUNDS = {"own", "over", "music"}


def frees_for(free, kinds):
    """Whether a row of ``lifts`` lets a clip that is fixed change in these ways: "第2段旁白可以动了" frees it for its
    narration, not for its own sound or another speed. ``None`` is for any other change, of what is seen."""
    named = {key for key in free["objects"] if not key.startswith("range:")}
    if free["everything"] or not named:
        return True
    if kinds is None or not kinds <= _SOUNDS:
        return bool(named - {"voice", "sound", "music"})
    return not sounds_left(kinds, free)


def sounds_changed(changes):
    """What changes of sound or speed are of, for ``frees_for``."""
    out = set()
    for params in changes:
        aim = params.get("segment") or {}
        voice = {True: {"own"}, False: {"over"}}.get(aim.get("own"), {"own", "over"})
        of = {None: {"own"}, "voice": voice, "music": {"music"}}.get(aim.get("track"), _SOUNDS)
        out |= {"speed"} if "speed" in params else _SOUNDS if "audio_id" in aim else of
    return out


def fixes_places(words):
    """Whether the words fix a place in the Work ("第3段别动", "结尾别动"), not just a kind of thing."""
    text = nz.spoken(words or "")
    found = rules.extract_freeze(rules.default_rules(), text)
    ranges = any(o.startswith("range:") for o in found["frozen"] + found["all_except"])
    return ranges or any(True for _ in _place_freezes(text, 1))


def only_fixes(words):
    """Whether the words do nothing but fix something ("字幕和第3段都别动")."""
    text = nz.spoken(words or "")
    spans = rules.extract_freeze(rules.default_rules(), text)["spans"]
    spans = spans + [span for span, _, _ in _place_freezes(text, 1)]
    return bool(spans) and not _left(rules.REST_KEPT.sub(" ", rules._mask(text, spans)))


def places_named(words, count):
    """The positions the words aim at, among ``count`` segments."""
    return _places(nz.spoken(asked(words)), count)[0]


def named_words(words):
    """The places and kinds of thing the words aim at, as said: ``["第3段", "音乐"]``."""
    text, found = nz.spoken(asked(words)), []
    for pattern, _ in PLACES:
        found += [m.group(0) for m in pattern.finditer(text)]
        text = pattern.sub(" ", text)
    for word, _ in rules.default_rules()["_object_lookup"]:
        if word in text:
            found.append(word)
            text = text.replace(word, " ")
    return found


def freeze_words(words):
    """Just the part of the words that says what stays as it is."""
    text = nz.spoken(words or "")
    return " ".join(text[a:b] for a, b in rules.extract_freeze(rules.default_rules(), text)["spans"])


_BY_NOW, _AND_SO = re.compile(r"现在|这次"), re.compile(r"[\s,，]*(?:那么?就?|就)?")


def without_lifts(words):
    """The words without their permissions. "第3段可以动了" still names the place when nothing else does, and so does
    "音乐可以动了" the sound: "音乐可以动了,降3dB" is "音乐降3dB"."""
    text = nz.normalize(words or "")
    freed = list(lifts(text, 1))
    rest = rules._mask(nz.spoken(text), [r["span"] for r in freed])
    own = [p for kind, p in rules.TRACK_WORDS.items() if kind != "audio" or not any(r["places"] for r in freed)]
    named = _places(rest, 1)[0] or any(re.search(p, rest) for p in own)  # "第2段可以动了,声音小一点" is of that clip
    named = named or any(rules._says_all(clause) for clause, _ in rules.clauses(rest))  # "第2段可以动了,整体降1dB"
    if len(freed) == 1 and not (named or freed[0]["everything"]):
        (start, end), first = freed[0]["may"], freed[0]["span"][0]
        now = [(first + m.start(), first + m.end()) for m in _BY_NOW.finditer(text[first:start])]
        return rules._mask(text, [*now, (start, end + len(_AND_SO.match(text[end:]).group()))])
    return rules._mask(text, [r["span" if named or r["everything"] else "may"] for r in freed])


def asked(words):
    """The words with freezes and negations blanked out: "其他别动" and "第3段别动" name no target.

    "第3段可以动了" is the target only when the words name no other: "第3段可以动了，降3dB".
    """
    text = without_lifts(words)
    doc = rules.default_rules()
    # what a caption is to say fixes nothing, and stays; read before the blanks, which are cut off at the start
    plain = "".join(" " if left == " " else said for said, left in zip(nz.spoken(words or ""), text, strict=True))
    spans = rules.extract_freeze(doc, plain)["spans"] + [n["span"] for n in rules.extract_negations(doc, plain)]
    spans += [span for span, _, _ in _place_freezes(plain, 1)]
    spans += [m.span() for m in rules.REST_KEPT.finditer(rules._mask(plain, spans))]
    return rules._mask(text, spans)


def _left(text, *patterns):
    """What remains of the words once everything recognised is taken out."""
    for pattern in (*patterns, _FILLERS):
        text = pattern.sub(" ", text)
    return re.sub(r"[\s,.:;!?\"'()~|“”]+", "", text)


def replaces_picture(words):
    """Whether the words ask for other footage ("第2段换成D素材", "把那个镜头换掉"), not another caption or music."""
    part, change = _split(asked(words))
    return "换" in (change or part) and not CAPTION.search(part) and not MUSIC.search(part)


def _split(text):
    """The part naming the target and the part saying what it becomes ("把第2段" / "换成D素材")."""
    found = CHANGE_VERB.search(text)
    if found and _left(text[: found.start()]):
        return text[: found.start()], text[found.start() :]
    return (text, "") if not found else (text[found.end() :], text[found.start() : found.end()])


# ---------------------------------------------------------------- targets


def _places(part, count):
    """``(positions, the text without them)``; a position is 1-based and may be out of range."""
    found = []
    for pattern, at in PLACES:
        for m in pattern.finditer(part):
            found.append((m.start(), at(m, count)))
        part = pattern.sub(lambda m: " " * len(m.group(0)), part)
    out = []
    for _, index in sorted(found):
        if index not in out:
            out.append(index)
    return out, part


def read_targets(words, options):
    """``{"ids": {clip_ids, caption_ids, audio_ids} | None, "why": text}`` from the words alone.

    Every word of the part that names the target must be accounted for: "第2段前面那个镜头" is not clip 2.
    When the words settle nothing, ``wrong`` may still list what they cannot mean: a voice-over is no music.
    """
    part, change = _split(asked(words))
    clips = [o for o in options if o["kind"] == "clip"]
    captions = [o for o in options if o["kind"] == "caption"]  # in the order they are seen
    tracks = [o for o in options if o["kind"] == "audio"]

    def ids(**found):
        return {k: found.get(k, []) for k in ("clip_ids", "caption_ids", "audio_ids")}

    def unread(why, wrong=()):
        return {"ids": None, "why": why, "wrong": list(wrong)}

    quoted = QUOTED.search(part) if CAPTION.search(part) else None
    where, rest = _places(QUOTED.sub(" ", part), len(clips))
    lines = [int(m.group(1)) for m in LINE_PLACE.finditer(rest)] if CAPTION.search(part) else []
    rest = LINE_PLACE.sub(" ", rest) if lines else rest
    # without a "换成/改成" the same words also say what changes; with one they may only name the target
    known = (_OBJECTS, _JOIN) if change else (_OBJECTS, _JOIN, *_GAIN_WORDS)
    left = _left(rest, *known)
    if change and "," in rest.strip(" ,"):
        return unread("原话前半句还有别的要求")
    if left:
        return unread(f"原话里“{left}”这部分，程序对不上目标")
    later = " ".join(change.split(",")[1:])
    if not CAPTION.search(part) and (_places(later, len(clips))[0] or CAPTION.search(later) or MUSIC.search(later)):
        return unread("原话后半句还点到了别的目标")
    if any(not 1 <= i <= len(clips) for i in where) or any(not 1 <= i <= len(captions) for i in lines):
        return unread(f"原话点到的位置超出了作品的 {len(clips)} 段")
    if CAPTION.search(part):
        if quoted:
            same = [c["id"] for c in captions if nz.normalize(quoted.group(1)) in nz.normalize(c["text"])]
            if len(same) == 1 and not where and not lines:
                return {"ids": ids(caption_ids=same), "why": "原话引用了这句字幕"}
            return unread("引用的字幕不唯一")
        if lines and not where:
            return {"ids": ids(caption_ids=[captions[i - 1]["id"] for i in lines]), "why": "原话点名了第几句字幕"}
        inside = [[c["id"] for c in captions if c["position"] == i] for i in where]
        if where and not lines and all(len(rows) == 1 for rows in inside):
            return {"ids": ids(caption_ids=[r[0] for r in inside]), "why": "原话点名了片段位置，该段只有一句字幕"}
        return unread("原话没有说清是哪句字幕")
    if MUSIC.search(part):
        if VOICE.search(part):
            return unread("原话同时提到音乐和人声")
        named = [t["id"] for t in tracks if t["role"] == "music"]
        named = named or [t["id"] for t in tracks if t["role"] is None]
        if len(named) == 1 and not where:
            return {"ids": ids(audio_ids=named), "why": "作品里只有这一条音乐"}
        return unread("原话提到音乐，但对不上唯一一条音轨", [t["id"] for t in tracks if t["role"] == "voice"])
    if where:
        voices = [t["id"] for t in tracks if t["role"] != "music" and set(t["positions"]) & set(where)]
        if voices and VOICE.search(part):
            return unread(f"原话说的人声可能是画面自带的，也可能是音轨 {'、'.join(voices)}")
        return {"ids": ids(clip_ids=[clips[i - 1]["id"] for i in where]), "why": "原话点名了片段位置"}
    return unread("原话没有点名位置")


# ---------------------------------------------------------------- what changes

_GAIN_WORDS = (ABSOLUTE_GAIN, RELATIVE_GAIN, TOO_LOUD, TOO_QUIET, LOWER, RAISE, re.compile(r"调|改|降|升|小声|大声|声"))


def _direction(text, heard=False):
    """Which way the words turn the sound; ``heard`` when what is said around them is about sound already."""
    if not (heard or AUDIBLE.search(text)):
        return None
    absolute, relative = ABSOLUTE_GAIN.search(text), RELATIVE_GAIN.search(text)
    if absolute:
        return {"sign": None, "amount": None, "value": float(absolute.group(1))}
    if relative:
        sign = -1 if relative.group(1)[0] in "降压减" or relative.group(1) == "调低" else 1
        return {"sign": sign, "amount": sign * float(relative.group(2)), "value": None}
    symptoms = {s for rx, s in ((TOO_LOUD, -1), (TOO_QUIET, 1)) if rx.search(text)}
    rest = TOO_QUIET.sub("", TOO_LOUD.sub("", text))
    wanted = {s for rx, s in ((LOWER, -1), (RAISE, 1)) if rx.search(rest)}
    signs = wanted or symptoms
    return {"sign": signs.pop(), "amount": None, "value": None} if len(signs) == 1 else None


def _named_material(text, materials):
    """The material the words name (and the words without its name), or the only one there is."""
    named, text = named_files.whole_names(text, list(materials))
    if not named:
        for name in materials:
            stem = re.escape(Path(name).stem)
            pattern = re.compile(r"(?i)(?<![A-Za-z0-9_\-.])" + stem + r"(?![A-Za-z0-9])")
            if pattern.search(text):
                named.append(name)
                text = pattern.sub(" ", text)
    if len(named) == 1:
        return named[0], text
    return (materials[0] if not named and len(materials) == 1 else None), text


def replacement_not_among(words, names):
    """Files the words want put in ("换成c.mp4") that are not among the supplied ``names``."""
    found = CHANGE_VERB.search(words)
    if not found or not replaces_picture(words):
        return []
    return named_files.read(words[found.start() :], names)[1]


def _new_text(words):
    """``(text, sure)``: the caption the words dictate; unsure when it may run into another request."""
    found = TEXT_VERB.search(words or "")
    if not found:
        return None, False
    tail = words[found.end() :].strip()
    quoted = QUOTED.search(tail)
    if quoted:
        return quoted.group(1).strip(), not _left(nz.normalize(KEEP_REST.sub("", QUOTED.sub("", tail))))
    parts = re.split(r"([，,。；;])", tail)
    while len(parts) > 1 and (not parts[-1].strip("，,。；; ") or KEEP_REST.search(parts[-1])):
        parts.pop()
    text = "".join(parts).strip("，,。；; ")
    return text or None, not re.search(r"[，,；;]", text)


def read_change(words, targets, materials):
    """``{"kind": "gain" | "replace" | "text" | None, ...}``: the change the words ask for, if they settle it."""
    whole = asked(words)
    part, verb = _split(whole)

    def unread(why):
        return {"kind": None, "why": why}

    if targets.get("caption_ids"):
        text, sure = _new_text(words)
        if text and sure:
            return {"kind": "text", "text": text}
        return unread("新字幕的文字到哪里为止，原话没有说清" if text else "原话没有给出新的字幕文字")
    gain = _direction(whole)
    if gain and _two_changes(whole):
        return unread("原话给了不止一个音量要求")
    if CHANGE_VERB.search(whole) is None:
        if gain is None:
            return unread("原话没有说清要改什么")
        left = _left(_places(whole, 0)[1], _OBJECTS, _JOIN, *_GAIN_WORDS)
        return unread(f"原话还有别的要求：“{left}”") if left else {"kind": "gain", **gain}
    if gain or not targets.get("clip_ids"):
        return unread("原话不止一种改动" if gain else "原话要换的不是画面")
    after = verb if part is not whole and verb.strip() and len(verb) > 4 else whole[CHANGE_VERB.search(whole).start() :]
    source, after = _named_material(after, materials)
    if source is None:
        return unread("原话没有说清用哪个素材" if materials else "没有可以替换的素材")
    if nz.unread_times(after):
        return unread("原话里的时间没有说全，或是负数")
    after = _in_seconds(after)
    windows = {tuple(float(x) for x in m.groups()) for m in RANGE.finditer(after)}
    after = RANGE.sub(" ", after)
    lengths = {float(m.group(1)) for m in SECONDS.finditer(after)}
    edges = (("start", FROM_START), ("end", TO_THE_END), ("later", LATER_PART))
    named = [name for name, pattern in edges if pattern.search(after)]
    if len(windows) > 1 or len(lengths) > 1 or ("start" in named and len(named) > 1):
        return unread("原话给新画面说了不止一处，没法确定换成哪一段")
    span, seconds, where = next(iter(windows), None), next(iter(lengths), None), next(iter(named), None)
    places, after = _places(after, 0) if part == whole[CHANGE_VERB.search(whole).end() :] else ([], after)
    left = _left(after, *(pattern for _, pattern in edges), SECONDS, _PART, _OBJECTS)
    if left:
        return unread(f"原话对新画面还有要求：“{left}”")
    return {
        "kind": "replace",
        "source": source,
        "span": list(span) if span else None,
        "seconds": seconds,
        "where": where,
    }


def _two_changes(text):
    """Whether the words about one clip tell two changes: "降3dB然后升6dB", "升3dB,再小一点"."""
    values = len(ABSOLUTE_GAIN.findall(text)) + len(RELATIVE_GAIN.findall(text))
    gain, rest = _direction(text, heard=True), TOO_QUIET.sub("", TOO_LOUD.sub("", RELATIVE_GAIN.sub(" ", text)))
    wanted = {s for rx, s in ((LOWER, -1), (RAISE, 1)) if rx.search(rest)}
    return values > 1 or len(wanted) > 1 or bool(gain and gain["sign"] and wanted - {gain["sign"]})


_CLAUSE = re.compile(r"[,;:!?\n]|\.(?!\d)|然后|接着|同时|而且|并且|另外|但是?")


def read_changes(words, options):
    """``{target id: the change the words ask for there}``.

    That is one change for all of them, unless each clip is told its own: "第2段升3dB,第3段再小一点" turns the 3rd down.
    """
    rows = options.get("target_details", [])
    whole = read_change(words, options["targets"], options["materials"])
    told = _told_apart(asked(words)) if all(row["kind"] == "clip" for row in rows) else []
    if not told:
        return {row["id"]: whole for row in rows}
    unread = {"kind": None, "why": "原话对各段的要求不一样，程序对不上哪一段要改多少"}
    left = _left(_places(asked(words), 0)[1], _CLAUSE, _OBJECTS, _JOIN, *_GAIN_WORDS)
    numbered = {i for places, _ in told for i in places if i < _MANY // 2}
    from_the_end = sorted({i for places, _ in told for i in places} - numbered)
    others = sorted(row["position"] for row in rows if row["position"] not in numbered)
    if left or any(gain is None for _, gain in told) or len(others) != len(from_the_end):
        return {row["id"]: unread for row in rows}
    said = {i: i for i in numbered} | dict(zip(others, from_the_end, strict=True))
    found = {row["id"]: [gain for places, gain in told if said[row["position"]] in places] for row in rows}
    if any(len(mine) != 1 for mine in found.values()):
        return dict.fromkeys(found, unread)
    return {target: {"kind": "gain", **mine[0]} for target, mine in found.items()}


_MANY = 10**6 + 1  # stands for the number of clips, which a change is read without: "最后一段" is after "中间那段"


def _told_apart(text):
    """``[(positions, direction or None)]`` when the clauses give several clips changes of their own, else ``[]``."""
    told, shared = [], False
    for clause in _CLAUSE.split(text):
        places = _places(clause, _MANY)[0]
        same = next((one for one in told if one[0] == places), None)
        if places and same is None:
            told.append([places, clause])
        elif same is not None or len(told) == 1:
            (same or told[0])[1] += "," + clause
        elif told and _direction(clause, heard=True):
            shared = True  # "第2段太吵,第3段太吵,都降3dB"
    ways = [(places, _direction(clause, heard=True)) for places, clause in told]
    if len(ways) < 2 or not AUDIBLE.search(text) or not any(gain for _, gain in ways):
        return []
    if any(_two_changes(clause) for _, clause in told):
        return [(places, None) for places, _ in ways]
    signs = {gain["sign"] for _, gain in ways if gain}
    if shared or not all(gain for _, gain in ways):
        whole = _direction(text)  # "第2段,第3段都降3dB" is one change
        return [] if whole and signs == {whole["sign"]} else [(places, None) for places, _ in ways]
    return ways


# ---------------------------------------------------------------- selections


def sentences_chosen(words):
    """The clause asking for particular sentences to go or stay ("只保留最后一句", "把讲价格的那段删掉"), else None.

    Fillers, pauses and earlier takes are what the cleanup rule removes by itself; anything else that is to be
    cut is the user's own choice of content, which that rule would hold against them.
    """
    text = _WHETHER.sub("", nz.normalize(words or ""))
    text = rules._mask(text, [n["span"] for n in rules.extract_negations(rules.default_rules(), text)])
    for clause in re.split(r"[,，。.;；!！?？:：]", text):
        if not _PICKS.search(clause) or _SPARES.search(clause):
            continue
        where = (_WHERE,) if _UNDER_RULE.search(clause) or FILLER.search(clause) else ()  # "删掉中间的停顿"
        if _left(clause, FILLER, RETAKE, _UNDER_RULE, *where, _SPEECH, _ANY_SPEECH):
            return clause.strip()
    return None


def _wish(clause, kind, verbs):
    """What a clause does with the thing named at ``kind``: "keep", "drop", "some", or None when no verb says so."""
    before = next((v for v in reversed(verbs) if v.start() < kind.start()), None)
    after = next((v for v in verbs if v.start() >= kind.end()), None)
    if before and kind.end() <= before.end():  # "不要把语气词删了"
        verb = before
    elif before and after:
        end = next((v.start() for v in verbs if v.start() > after.start()), len(clause))
        has_object = _LINKS.sub("", clause[after.end() : end])  # "去掉停顿保留内容": what stays is 内容
        verb = before if has_object or _LINKS.sub("", clause[kind.end() : after.start()]) else after
    else:
        verb = before or after
    if verb is None:
        return None
    wish = "keep" if verb.lastgroup == "keep" else "drop"
    if _SOME.match(clause, verb.end()) or _SOME_BEFORE.search(clause[: verb.start()]):
        return "some"
    if kind.re is RETAKE and (
        kind.group().startswith("最后") or wish == "keep" and _ONE_TAKE.match(clause, verb.end())
    ):
        return "some"  # "去掉最后一遍", "重复的保留第一遍": not the take the rule leaves
    spared = verb is after and (
        re.search(r"除了?[^,.]*$", clause[: kind.start()]) or re.match(r"[^,.]{0,2}(?:以|之)?外", clause[kind.end() :])
    )  # "除了语气词都别动", "语气词以外都保留"
    return {"keep": "drop", "drop": "keep"}[wish] if spared else wish


def cleanup_wishes(words):
    """``{"filler" | "retake" | "pause": "drop" | "keep" | "some"}`` for each kind of thing the words name.

    A kind named without a verb is one to clean up ("精剪：口误、语气词"). "some" is a part of them, or words
    that say both.
    """
    text = _WHETHER.sub("", nz.normalize(words or ""))
    said = {}
    if RETAKE.search(text) and _LAST_ONE.search(text):
        said["retake"] = {"drop"}
        text = _LAST_ONE.sub(lambda m: "。" * len(m.group(0)), text)
    text = _VERB_ALONE.sub(" ", _LISTED.sub(r"\1、", text))
    for clause in re.split(r"[,，。.;；!！?？:：]|但是?|不过|然后", text):
        verbs = list(_VERBS.finditer(clause))
        for name, pattern in _KINDS.items():
            for kind in pattern.finditer(clause):
                said.setdefault(name, set()).add(_wish(clause, kind, verbs))
    return {
        name: next(iter(w)) if len(w := found - {None}) == 1 else "some" if w else "drop"
        for name, found in said.items()
    }


def _in_seconds(text):
    """Every time in the words as plain seconds: "1分3秒到1:08" is "63秒到68秒"."""
    for value, (start, end) in reversed(nz.parse_durations(text)):
        text = text[:start] + f"{value:.3f}".rstrip("0").rstrip(".") + "秒" + text[end:]
    return text


def _said_before(words):
    """What stands before a moment makes of it: "keep", "drop", "unclear", or None when it says nothing."""
    if _MOMENT_LOST.search(words):
        return "unclear"  # "没有闪光的地方"
    if re.search(rf"{_NOT_KEPT}(?:了|{_ALL_KINDS})*$", words):
        return "keep"
    if re.search(rf"(?:不是|{_MOMENT_NOT}(?:再|有|{_TAKE})*|{_MOMENT_CUT})(?:了|有|{_ALL_KINDS})*的?$", words):
        return "drop"
    if _MOMENT_NO.search(words):
        return "unclear"
    return "keep" if re.search(rf"{_TAKE}(?:出|有|{_ALL_KINDS})*的?$", words) else None


def _said_after(words):
    """The same for what stands after it ("闪光的不要", "欢呼的都要")."""
    words = re.sub(r"^(?:就|也|还是|都|全|[1一]律|统统|通通|请|先|可以|最好|\s)+(?=[^\s])", "", words)
    if re.match(_NOT_KEPT, words) or re.match(rf"{_MOMENT_NOT}[^,]{{0,2}}(?:都|全|每)", words):
        return "keep"  # "别漏掉", "不用都要"
    if re.fullmatch(r"(?:别|不要)再?剪(?:了|吧)?", words):
        return "unclear"  # not to be cut in, or not to be cut out
    if re.fullmatch(
        rf"(?:{_MOMENT_NOT}(?:再|有|{_TAKE})*(?:进去?|进来|入|下|上)?|{_MOMENT_CUT})(?:了|的|吧|啊|哦|哈)*", words
    ):
        return "drop"
    if re.match(rf"{_TAKE}|有|{ALL_OF.pattern}", words):
        return "keep"
    return "unclear" if _MOMENT_NO.search(words) else None


def _moments_in(clause):
    """``[(kinds, said, words about them)]`` for each moment, or list of moments, that a clause names."""
    found, at, gaps = list(_MOMENTS.finditer(clause)), 0, []
    for m in found:
        gaps.append(clause[at : m.start()].strip())
        at = m.end()
    gaps.append(clause[at:].strip())
    before, after = [_said_before(g) for g in gaps[:-1]], [_said_after(g) for g in gaps[1:]]
    out = []
    for n, m in enumerate(found):
        if len(found) == 1 and before[0] and after[0]:
            some = re.search(rf"{_MOMENT_NOT}(?:{_ALL_KINDS})$", gaps[0])  # "不用每个欢呼都要"
            said = "keep" if before[0] == after[0] == "keep" else "some" if some and after[0] == "keep" else "unclear"
        elif not after[-1]:
            said = before[n]  # "剪欢呼的不要闪光的"
        elif not before[0]:
            said = after[n]  # "欢呼的都要闪光的不要"
        else:
            said = "keep" if {*before, *after} <= {"keep", None} else "unclear"
        near = [gaps[n]] * (n == 0 or not after[-1]) + [gaps[n + 1]] * (n == len(found) - 1 or bool(after[-1]))
        kinds = [kind for kind, pattern in MOMENT_KINDS.items() if pattern.search(m.group(0))]
        out.append((kinds, said, near))
    return out


def _wants_all(words):
    """Whether the words ask for all there are, not for a choice among them ("不用每个都要")."""
    return any(not rules._NOT.search(words[: m.start()]) for m in ALL_OF.finditer(words))


def _moments_except(text):
    """The words without "除了闪光的", and what that says of the kinds in it."""
    said = {"keep": set(), "drop": set()}

    def read(m):
        more = re.search(r"(也|还)|都|全|所有|其[他它余]|别的|剩|只|不", re.split(r"[.;!?]", text[m.end() :])[0])
        kinds = {kind for kind, pattern in MOMENT_KINDS.items() if pattern.search(m.group(0))}
        said["keep" if more and more.group(1) else "drop"].update(kinds)  # "除了欢呼的，闪光的也要"
        return ","

    return _MOMENT_EXCEPT.sub(read, text), said


def read_moments(words):
    """Which kinds of moment (``MOMENT_KINDS``) a request for a highlight wants.

    ``wanted``: the kinds that count, all but those turned down when it names none. ``unwanted``: the ones turned
    down ("闪光的不要"). ``every``: those of which no moment may be missing. ``named``: whether it names any.
    ``rest``: the words without what they turn down. ``unclear``: a clause that turns something down and cannot be
    read, or None; to guess there would make moments mandatory that nobody wants.
    """
    text = _MOMENT_HARMLESS.sub(" ", _WHETHER.sub("", nz.spoken(words or "")))
    text, said = _moments_except(_MOMENT_LIST.sub(r"\1、", text))
    said |= {"some": set(), "unclear": set(), None: set()}
    every, unclear, rest = set(), None, []
    for clause in _MOMENT_CLAUSES.split(_MOMENT_VERB_ALONE.sub(" ", text)):
        rows = _moments_in(clause)
        for kinds, how, near in rows:
            said[how].update(kinds)
            if how == "unclear":
                unclear = unclear or clause.strip()
            elif how in ("keep", None):
                every |= {k for k in kinds if any(map(_wants_all, near))}
        if not any(how == "drop" for _, how, _ in rows):
            rest.append(clause)
        # "一个都不能少", "其他都要": about the moments, unlike "字幕全部去掉"
        about = not _MOMENTS.search(text) or not _left(clause, ALL_OF, _HIGHLIGHT, _OTHERS)
        if not rows and about and _wants_all(clause):
            every |= set(MOMENT_KINDS)
    down = said["drop"]
    wanted = (said["keep"] | said["some"] | said[None]) - down or set(MOMENT_KINDS) - down
    if (said["keep"] | said["some"]) & down or not wanted:
        unclear = unclear or text.strip(" ,")
    return {
        "wanted": [k for k in MOMENT_KINDS if k in wanted],
        "unwanted": [k for k in MOMENT_KINDS if k in down],
        "every": [k for k in MOMENT_KINDS if k in wanted & every],
        "named": any(said.values()),
        "rest": ",".join(rest),
        "unclear": unclear,
    }


def _read_moment_options(words, options):
    read = read_moments(words)
    if read["unclear"] or not read["named"]:
        return {"must": None, "must_not": [], "why": "原话没有说清哪类时刻算高光"}
    having = {
        name: [o["id"] for o in options if any(o[k] for k in read[name])] for name in ("wanted", "unwanted", "every")
    }
    named, down = having["wanted"], having["unwanted"]
    left = _left(_in_seconds(read["rest"]), CROWD, FLASH, ALL_OF, _HIGHLIGHT, *([_OTHERS] if read["unwanted"] else []))
    if left:
        must_not = [i for i in down if i not in named]
        return {"must": None, "must_not": must_not, "least": having["every"], "why": f"原话还有别的要求：“{left}”"}
    exact = read["every"] == read["wanted"] and not set(named) & set(down)  # a cheer with a flash is both
    return {
        "must": named if exact else None,
        "must_not": [o["id"] for o in options if o["id"] not in named],
        "least": having["every"],
        "why": "原话点名了欢呼或闪光的地方",
    }


def read_select(words, options):
    """``{"must": ids | None, "must_not": ids, "why": text}`` for the option lists the templates make.

    ``must`` is set only when nothing in the words is left unexplained: "把讲价格的部分也删了" changes what
    has to stay, and the program cannot tell how.
    """
    text = nz.normalize(words or "")
    known = [o["id"] for o in options]
    if all("filler_only" in o for o in options):
        wishes = {k: w for k, w in cleanup_wishes(words).items() if k != "pause"}
        if not wishes:
            return {"must": None, "must_not": [], "why": "原话没有说删哪一类句子"}
        flags = {"filler": "filler_only", "retake": "earlier_take"}
        rows = {k: [o["id"] for o in options if o[flag]] for k, flag in flags.items()}
        drop = [i for i in known if any(w == "drop" and i in rows[k] for k, w in wishes.items())]
        least = [i for i in known if i not in drop and any(w == "keep" and i in rows[k] for k, w in wishes.items())]
        if "some" in wishes.values():
            return {"must": None, "must_not": drop, "least": least, "why": "原话只要留下其中一部分"}
        left = _left(_VERBS.sub(" ", text), FILLER, RETAKE, _SPEECH, _SPARED)
        if left:
            return {"must": None, "must_not": drop, "least": least, "why": f"原话还有别的要求：“{left}”"}
        said = {"drop": "删掉", "keep": "保留"}
        named = "，".join(f"{_KIND_NAMES[k]}按原话{said[w]}" for k, w in wishes.items())
        return {"must": [i for i in known if i not in drop], "must_not": drop, "why": f"{named}，其余原话没有要求删"}
    if all("flash" in o and "loud" in o for o in options):
        return _read_moment_options(words, options)
    if all("margin_v" in o for o in options):
        drop = ["top"] if TOP_PROTECTED.search(text) and "top" in known else []
        left = [i for i in known if i not in drop]
        sure = len(left) == 1 and not OTHER_PLACE.search(text)
        return {"must": left if sure else None, "must_not": drop, "why": "原话要求让开顶部标题"}
    return {"must": None, "must_not": [], "why": "程序读不出这些选项和原话的关系"}


def read_scenario(words, options, context):
    """A named place in an existing Work plus a readable change, and nothing else, is a local revision."""
    if not context.get("work_exists") or LOCAL_REVISION not in options:
        return None
    text = nz.spoken(asked(words))
    part, change = _split(text)
    named, rest = _places(QUOTED.sub(" ", part), 0)
    if not (named or LINE_PLACE.search(rest) or MUSIC.search(part)):
        return None
    caption = bool(CAPTION.search(part))
    left = _left(LINE_PLACE.sub(" ", rest), _OBJECTS, _JOIN, *_GAIN_WORDS)
    if not caption and _left(" ".join(change.split(",")[1:])):
        return None  # "…，再出一个竖版" is another request, not part of this change
    changed = all(_new_text(words)) if caption else CHANGE_VERB.search(text) or _direction(text)
    return LOCAL_REVISION if changed and not left else None


# ---------------------------------------------------------------- agreement


def _span_is_there(change, limit):
    """Whether seconds and a place said together can be one stretch: "开头的1到3秒" can, "0到2秒，结尾" is two."""
    (start, end), where = change["span"], change["where"]
    if where and limit and (start >= limit / 2 if where == "start" else end <= limit / 2):
        return (
            CONTRADICTS,
            f"原话既说 {start:g} 到 {end:g} 秒，又说素材的{'开头' if where == 'start' else '后面'}，对不上",
        )
    return AGREES, ""


def _assess_edit(edit, change, rows, offered):
    kind = next(k for k in ("clip", "caption", "audio") if k + "_id" in edit)
    row, new = rows[(kind, edit[kind + "_id"])], edit["set"]
    if change["kind"] == "gain":
        if set(new) != {"gain_db"}:
            return CONTRADICTS, "原话只要求改音量，只写 gain_db。"
        delta = new["gain_db"] - row["gain_db"]
        if change["value"] is not None:
            same = abs(new["gain_db"] - change["value"]) <= 0.01
            return (AGREES, "") if same else (CONTRADICTS, f"原话要的是 {change['value']:g} dB。")
        if change["amount"] is not None:
            if abs(delta - change["amount"]) > 0.01:
                want = round(row["gain_db"] + change["amount"], 6)
                return (
                    CONTRADICTS,
                    f"原话是变化 {change['amount']:+g} dB，现在是 {row['gain_db']} dB，改后应是 {want}。",
                )
            return AGREES, ""
        if delta * change["sign"] <= 0:
            now = row["gain_db"]
            return CONTRADICTS, f"方向反了：原话要{'大' if change['sign'] > 0 else '小'}声一点，现在是 {now} dB。"
        if not SOFT_CHANGE[0] <= abs(delta) <= SOFT_CHANGE[1]:
            return CONTRADICTS, f"原话是“一点”，变化应在 {SOFT_CHANGE[0]:g} 到 {SOFT_CHANGE[1]:g} dB 之间。"
        return AGREES, ""
    if change["kind"] == "replace":
        if set(new) != {"source", "start", "end"}:
            return CONTRADICTS, "原话要求换画面：只写 source、start、end，别的不要改。"
        if new["source"] != change["source"]:
            return CONTRADICTS, f"原话说的素材是 {change['source']}。"
        if change["span"] and [float(new["start"]), float(new["end"])] != change["span"]:
            return CONTRADICTS, f"原话点名用 {change['span'][0]:g} 到 {change['span'][1]:g} 秒。"
        length = new["end"] - new["start"]  # of the material; a clip with a speed plays longer or shorter
        if change["seconds"] is not None and abs(change["seconds"] - length) > 1e-6:
            return UNKNOWN, f"原话说 {change['seconds']:g} 秒，但这段要用 {length:g} 秒，长度又要保持不变"
        limit = (offered["material_info"].get(new["source"]) or {}).get("duration_seconds")
        if change["span"]:
            return _span_is_there(change, limit)
        if change["where"] == "start" and new["start"] > 0.05:
            return CONTRADICTS, "原话说用素材的开头，start 应为 0。"
        if change["where"] in ("end", "later") and not limit:
            return UNKNOWN, "素材有多长不知道，核对不了是不是后面的部分"
        if change["where"] == "end" and abs(new["end"] - limit) > 0.05:
            return CONTRADICTS, f"原话说用素材的结尾，end 应为 {limit:g}。"
        if change["where"] == "later" and new["start"] < limit / 2 - 1e-6:
            return CONTRADICTS, f"原话说用素材后面的部分，start 不应早于 {limit / 2:g} 秒。"
        return AGREES, ""
    if new.get("text") != change["text"]:
        return CONTRADICTS, f"原话给的字幕是“{change['text']}”，要一字不差。"
    return AGREES, ""


def assess(request, answer):
    """``(verdict, message)`` for an answer that already passed ``judgments.validate``."""
    op, words, options = request["op"], request.get("request"), request["options"]
    if op == "locate":
        read = read_targets(words, options)
        if read["ids"] is None:
            wrong = [i for i in read["wrong"] if i in answer.get("audio_ids", [])]
            return (CONTRADICTS, f"原话说的是音乐，{'、'.join(wrong)} 是人声。") if wrong else (UNKNOWN, read["why"])
        if all(sorted(answer.get(k, [])) == sorted(v) for k, v in read["ids"].items()):
            return AGREES, read["why"]
        want = "、".join(i for v in read["ids"].values() for i in v)
        return CONTRADICTS, f"{read['why']}，对应的是 {want}，只选它。"
    if op == "choose":
        rows = {(r["kind"], r["id"]): r for r in options.get("target_details", [])}
        if not rows:
            return UNKNOWN, "没有目标的当前数值，无法核对"
        changes = read_changes(words, options)
        unread = next((change["why"] for change in changes.values() if change["kind"] is None), None)
        if unread:
            return UNKNOWN, unread
        edited = {i for e in answer["edits"] for k, i in e.items() if k.endswith("_id")}
        left = [i for _, i in rows if i not in edited]
        if left:
            return CONTRADICTS, "这些点名的目标还没有改：" + "、".join(left)
        for edit in answer["edits"]:
            aim = next(i for k, i in edit.items() if k.endswith("_id"))
            verdict, message = _assess_edit(edit, changes[aim], rows, options)
            if verdict != AGREES:
                return verdict, message if len(rows) == 1 else f"{aim}：{message}"
        return AGREES, "改动与原话一致"
    if op == "select":
        read = read_select(words, options)
        picked = answer["ids"]
        wrong = [i for i in picked if i in read["must_not"]]
        if wrong:
            return CONTRADICTS, f"{read['why']}：不该选 {'、'.join(wrong)}。"
        missing = [i for i in read["must"] or read.get("least", []) if i not in picked]
        if read["must"] is None and not missing:
            return UNKNOWN, read["why"]
        if missing:
            return CONTRADICTS, f"{read['why']}：还缺 {'、'.join(missing)}。"
        return AGREES, read["why"]
    if op == "resolve-scenario":
        read = read_scenario(words, options, request.get("context") or {})
        if read is None:
            return UNKNOWN, "原话分不出是哪一类"
        if answer == read:
            return AGREES, "原话点名了已有作品里的一处改动"
        return CONTRADICTS, f"原话点名了已有作品里的一处改动，属于 {read}。"
    return UNKNOWN, "没有核对规则"


# ---------------------------------------------------------------- numbered choices


def _choice(n, label, answer):
    return {"n": n, "label": label, "answer": answer}


def _windows(length, info, change, limit=5):
    """Equal-length stretches of a material, earliest first; those another segment uses last, if at all."""
    total = info["duration_seconds"]
    if change["span"]:
        a, b = (Fraction(str(x)) for x in change["span"])
        spans = [(a, b)] if abs(b - a - length) <= LENGTH_TOLERANCE else []
    elif total is None:
        spans = []
    else:
        whole, total = Fraction(str(total)), Fraction(int(total * 1000), 1000)
        starts = []
        while len(starts) < 50 and (len(starts) + 1) * length <= total:
            starts.append(len(starts) * length)
        if starts and total - length not in starts:
            starts.append(total - length)
        if not starts and length <= whole + LENGTH_TOLERANCE:
            starts = [Fraction(0)]  # as long as the segment itself
        if change["where"] == "start":
            starts = starts[:1]
        elif change["where"] == "end":
            starts = [total - length] if starts else []
        elif change["where"] == "later":
            starts = [s for s in starts if s >= total / 2] or starts[-1:]
        spans = [(s, s + length) for s in starts]
    spans = [(_plain(a), _plain(b)) for a, b in spans]
    free = [[a, b] for a, b in spans if not any(a < y and x < b for x, y in info["used"])]
    again = [[a, b] for a, b in spans if [a, b] not in free] if info.get("reuse_allowed") else []
    return (free + again)[:limit]


def _plain(value):
    """The nearest number JSON can carry: a segment cut at 1001/300 s keeps its length to the last digit."""
    value = float(value)
    return int(value) if value == int(value) else value


def _offer_edits(request):
    options = request["options"]
    rows = options.get("target_details", [])
    if not rows:
        return []
    changes = read_changes(request.get("request"), options)
    change = changes[rows[0]["id"]]
    if any(other != change for other in changes.values()):
        return _offer_each(rows, changes)
    if change["kind"] == "gain":
        if change["value"] is not None:
            edits = [{row["kind"] + "_id": row["id"], "set": {"gain_db": _plain(change["value"])}} for row in rows]
            return [(f"{'、'.join(r['id'] for r in rows)} 音量设为 {change['value']:g} dB", {"edits": edits})]
        steps = [change["amount"]] if change["amount"] is not None else [change["sign"] * s for s in GAIN_STEPS]
        found = []
        for step in steps:
            edits = [
                {row["kind"] + "_id": row["id"], "set": {"gain_db": _plain(round(row["gain_db"] + step, 6))}}
                for row in rows
            ]
            found.append((f"{'、'.join(r['id'] for r in rows)} 音量变化 {step:+g} dB", {"edits": edits}))
        return found
    if change["kind"] == "replace" and len(rows) == 1:
        row = rows[0]
        length = Fraction(str(row["end"])) - Fraction(str(row["start"]))
        info = options["material_info"][change["source"]]
        return [
            (
                f"{row['id']} 换成 {change['source']} 的 {a:g} 到 {b:g} 秒",
                {"edits": [{"clip_id": row["id"], "set": {"source": change["source"], "start": a, "end": b}}]},
            )
            for a, b in _windows(length, info, change)
        ]
    if change["kind"] == "text" and len(rows) == 1:
        return [
            (
                f"{rows[0]['id']} 改成“{change['text']}”",
                {"edits": [{"caption_id": rows[0]["id"], "set": {"text": change["text"]}}]},
            )
        ]
    return []


def _offer_each(rows, changes):
    """Choices when each clip is told its own change: only what is left open ("小一点") differs between them."""
    found = []
    for size in GAIN_STEPS:
        edits, label = [], []
        for row in rows:
            change = changes[row["id"]]
            if change["value"] is not None:
                new, said = change["value"], f"{row['id']} 音量设为 {change['value']:g} dB"
            else:
                step = change["amount"] if change["amount"] is not None else change["sign"] * size
                new, said = round(row["gain_db"] + step, 6), f"{row['id']} 音量变化 {step:+g} dB"
            edits.append({"clip_id": row["id"], "set": {"gain_db": _plain(new)}})
            label.append(said)
        found.append(("，".join(label), {"edits": edits}))
    return found[:1] if found[0] == found[1] else found


def _offer_targets(options):
    keys = {"clip": "clip_ids", "caption": "caption_ids", "audio": "audio_ids"}
    roles = {"music": "（音乐）", "voice": "（人声）", None: ""}
    found = []
    for o in options:
        if o["kind"] == "clip":
            # "video", not "picture": a segment brings its own sound, and "第二段声音太小了" means this row
            label = f"第 {o['position']} 段视频（{o['id']}）"
        elif o["kind"] == "caption":
            label = f"第 {o['position']} 段的字幕“{o['text']}”"
        else:
            label = f"音轨 {o['id']}{roles[o['role']]}"
        found.append((label, {keys[o["kind"]]: [o["id"]]}))
    return found


def _offer_sets(request):
    options, limits = request["options"], request.get("limits") or {}
    if limits.get("max") == 1:
        return [(str(o.get("position") or o.get("label") or o["id"]), {"ids": [o["id"]]}) for o in options]
    if all("filler_only" in o for o in options):
        spoken = [o for o in options if not o["filler_only"]]
        named = [
            ("去掉语气词，重复说法只留最后一次", [o for o in spoken if not o["earlier_take"]]),
            ("只去掉语气词，重复说法都留", spoken),
            ("全部保留", options),
        ]
        if cleanup_wishes(request.get("request")).get("filler") == "keep":
            named.append(("重复说法只留最后一次，语气词都留", [o for o in options if not o["earlier_take"]]))
    elif all("flash" in o and "loud" in o for o in options):
        named = [
            ("所有欢呼或闪光的时刻", [o for o in options if o["flash"] or o["loud"]]),
            ("只要既欢呼又闪光的时刻", [o for o in options if o["flash"] and o["loud"]]),
            ("只要欢呼的时刻", [o for o in options if o["loud"]]),
        ]
    else:
        named = [("全部", options)]
    found, seen = [], []
    for label, rows in named:
        ids = [o["id"] for o in rows]
        if ids and ids not in seen:
            seen.append(ids)
            found.append((f"{label}：{'、'.join(ids)}", {"ids": ids}))
    return found


def offer(request):
    """Numbered choices for a judgment, or ``[]`` when the program cannot list any."""
    op = request["op"]
    if op == "locate":
        rows = _offer_targets(request["options"])
    elif op == "choose":
        rows = _offer_edits(request)
    elif op == "select":
        rows = _offer_sets(request)
    elif op == "resolve-scenario":
        labels = request.get("labels") or {}
        rows = [(labels.get(o, o), o) for o in request["options"]]
    else:
        rows = []
    return [_choice(n, label, answer) for n, (label, answer) in enumerate(rows, start=1)]


def describe(request, answer):
    """An answer in the words of the numbered choices, or ``None`` when no choices spell it out."""
    rows = offer(request)
    whole = next((c["label"] for c in rows if c["answer"] == answer), None)
    if whole or request["op"] != "locate":
        return whole
    wanted = {(k, i) for k, ids in answer.items() for i in ids}
    named = [(c["label"], {(k, i) for k, ids in c["answer"].items() for i in ids}) for c in rows]
    parts = [(label, ids) for label, ids in named if ids <= wanted]
    if not wanted or set().union(*(ids for _, ids in parts)) != wanted:
        return None
    return "、".join(label for label, _ in parts)


def merge(request, picked):
    """One answer from the picked choices (only ``locate`` may take more than one)."""
    if request["op"] != "locate":
        return picked[0]["answer"]
    out = {}
    for row in picked:
        for key, ids in row["answer"].items():
            out.setdefault(key, []).extend(ids)
    return out


def program_answer(request):
    """The program's own cautious choice from the words and its stated rules, or ``None``."""
    op, words, options = request["op"], request.get("request"), request["options"]
    if op == "locate":
        return read_targets(words, options)["ids"]
    if op == "select":
        read = read_select(words, options)
        if read["must"]:
            return {"ids": read["must"]}
        least = set(read.get("least", []))
        rows = [
            c for c in offer(request) if not (ids := set(c["answer"]["ids"])) & set(read["must_not"]) and least <= ids
        ]
        return rows[0]["answer"] if rows else None
    if op == "choose":
        rows = offer(request)
        return rows[0]["answer"] if rows else None
    if op == "resolve-scenario":
        return read_scenario(words, options, request.get("context") or {})
    return None
