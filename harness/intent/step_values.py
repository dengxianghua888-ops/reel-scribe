"""A request for still frames, sound or a look at a file that lacks its values: which are missing, and the answer to that.

"在5、10、15秒截图" names a job a rule knows and times it cannot read whole. What kind of film to make is not the
question then; which times are is. Requests that want anything else besides ("口播去掉停顿，再截图") are left to routing.
"""

import re
import unicodedata

from harness.intent import normalize as nz
from harness.intent import rules, time_list
from harness.plan import named_files

REASON = "step-values"
LOOKS = ("media-inspect", "media-qc")  # these lack nothing but the file
STEPS = ("frame-extract", "audio-extract", *LOOKS)
_VALUES = {
    "frame-extract": ("times",),
    "audio-extract": ("start", "end", "sample_rate", "channels"),
}
# What a picture may be asked to be like that taking a frame does not do; the compiler asks about it
STILL = (
    r"jpe?g|webp|bmp|tiff?|[方竖横圆][形图]|正方|[左右上下]半|宫格|拼[图成]|局部|黑白|放大|缩小|裁[成切剪掉到]|马赛克|打码"
    r"|[调提变][亮暗]|调色|滤镜|美颜|去(?:掉|除)?(?:字幕|水印|logo|背景)|加上?(?:字幕|水印|标题|文字)"
    r"|翻转|镜像|旋转(?!木马|门|楼梯|餐厅)|倒过来|反过来|对调|[转横竖]过来|转\d+度|模糊|虚化|锐化|抠[图像]|边框|圆角|特效"
    r"|\b(?:cropped|square|vertical|flip(?:ped)?|mirror(?:ed)?|rotated?|upside|blur(?:red)?|sharpen(?:ed)?|gr[ae]yscale)\b"
)
_SOUND = re.compile(
    r"(?i)\d+(?:\.\d+)?\s*k(?:hz)?(?![a-z])|\d{4,6}\s*hz|单声道|双声道|立体声|\b(?:mono|stereo)\b|采样率?"
)
# When the thing to take happens, in words: "主角出场时", "高潮部分"; what else is wanted has its own verbs
_MOMENT = re.compile(
    r"[^\s,;。、剪删去掉加换调改配压拼做]{1,12}?(?:的?时候|的?那?1?(?:时刻|瞬间|刻)|的?部分|的?(?:地方|位置)|那[里儿]|时(?=[截抽提]|\s*$))"
    r"|每隔?\s*\d*\s*秒?|整[条段个首]|全[部片程]|高潮|精彩|随便|任意|[最1]开始"
)
_FILE = re.compile(r"(?i)[^\s,;、的在从把]+\.(?:mp4|mov|mkv|webm|avi|m4v|mxf|wav|mp3|m4a|aac|flac|ogg)")
_SOUND_FILE = re.compile(r"(?i)wav|mp3|m4a|aac|flac|ogg")
_FORMAT = re.compile(rf"(?i)jpe?g|png|webp|bmp|tiff?|{_SOUND_FILE.pattern[4:]}")
_WISH = re.compile(rf"(?i){STILL}|png")
_TIME_WORDS = re.compile(
    r"[\d.:~\-到至秒分时帧第个点半前后开始结束钟]|之间|(?i:\b(?:seconds?|secs?|minutes?|mins?|s|m)\b)"
)
_THE_JOB = re.compile(
    r"能不能|能否|可不可以|可以|[1一]下|第[\d一二三四五六七八九十]+步|然后|随后|最后|并且?|另外|顺便|左右|附近|大概|大约|差不多"
    r"|[当做作](?:封面|头图|头像|壁纸)|发朋友圈|格式|后缀|桌面|相册|文件夹|本地|高清|清晰"
    r"|音频|声音|音轨|视频|素材|片子|影片|原片|成片|单独|时间点?|时刻|处|抓"
    r"|[1一]?些|[几多两二三四五六七八九十]|[要想需里内中段条用是那就吧它这]"
    r"|(?i:\b(?:audio|sound|video|clip)\b)"
)


_WHEN = re.compile(rf"\d|开始|结束|[前半]|(?<![然随])后(?!缀)|{time_list._PLACES.pattern}", re.IGNORECASE)
_LOOK = re.compile(
    r"检查|核对|列出|查下?|看下?|只|有|高不高|确认|验证|告诉|知道|报|多[少长大高]|是?什么|对不对|是不是|是否|符不符合|结果|信息|参数|规格"
    r"|时长|分辨率|帧率|编码|码率|哈希|格式|声道|宽高|导出的?|(?i:sha\d*)|\d{3,4}p(?![a-z])|4k"
)


def _residue(words, *also):
    """What is left of the words once the job, its times and its places, and what ``also`` matches, are taken out."""
    for pattern in (_FILE, _FORMAT, _SOUND, *also, time_list._PLACES, time_list._JOIN):
        words = pattern.sub(" ", words)
    words = re.sub(r"截.{0,2}?帧|抽.{0,2}?帧|截几?张|抽几?张|静帧", " ", words)
    return re.sub(r"\s", "", time_list._OF_THE_JOB.sub("", _TIME_WORDS.sub(" ", _THE_JOB.sub("", words))))


def _says_when(clause):
    return bool(re.fullmatch(rf"\W*(?:那?就|在|到)?(?:{_MOMENT.pattern})[的吧呢啊了\W]*", clause))


def _listed(clause):
    """Whether the clause lists something next to a time: "5秒和主角出场各截一张"."""
    items = time_list._JOIN.split(clause)
    timed = [bool(nz.parse_durations(item)) for item in items]
    left = [_residue(item, _WISH, _MOMENT) if t else _residue(item)[8:] for t, item in zip(timed, items, strict=True)]
    return any(timed) and not all(timed) and not any(left)


def _of_the_step(clause, free, look):
    """Whether the clause is about the step; ``free`` when no rule read it, ``look`` what a look at the file says."""
    if free:
        return _says_when(clause) or not _residue(clause, *look)
    if rules.CUTS.search(clause):
        return False  # "把停顿剪了再截图"
    return not _residue(clause, _WISH, _MOMENT, *look) or _listed(clause)


def _without_names(words, names, free):
    """The normalized words without the files supplied: "从第5集截图" asks for no more than "截图".

    In a clause of its own (``free``) "去停顿" is a job, whatever a file is called.
    """
    read = [nz.normalize(name) for name in names]
    blank = [nz.as_a_name(stem) + "." + suffix for stem, _, suffix in (name.rpartition(".") for name in read)]
    return named_files.without(words, [*read, *blank], stems=not free)


def unfinished(r1, names=()):
    """``[(intent target, [missing parameters])]`` when such steps are all the words ask for, or ``[]``.

    ``names`` are those of the files supplied.
    """
    ops, free = r1["explicit_ops"], set(r1["free_clauses"])
    if not ops or any(op["atomic"] not in STEPS or "ruled-out-value" in op["missing"] for op in ops):
        return []
    if all(op["complete"] for op in ops) or r1["delivery_mode"] not in ("PRODUCE", "REVISION"):
        return []
    if set(r1["missing"]) - {"materials"}:
        return []
    look = (rules.EDITED, _LOOK) if any(op["atomic"] in LOOKS for op in ops) else ()
    clauses = [clause for clause, _ in rules.clauses(r1["normalized"])]
    if not all(_of_the_step(_without_names(clause, names, clause in free), clause in free, look) for clause in clauses):
        return []
    return [(op["atomic"], op["missing"]) for op in ops]


def _frame_question(said):
    words = nz.normalize(said)
    if unsure := [words[a:b] for a, b in sorted(nz.unread_times(words))]:
        return f"{_quoted(unsure)}是几分几秒，我读不准。请把每个时间点都说出来，比如“5秒、10秒、1分20秒”。"
    words = time_list._COUNT.sub("", _FILE.sub("", words))
    if re.search(r"\d", words) or time_list._PLACES.search(words):
        return f"“{said.strip()}”要截的是哪几个时间点，我没有读全。请把每个时间点都说出来，比如“5秒、10秒、1分20秒”。"
    return "要截第几秒的画面？现在只能按时间点截图，请说出时间，比如“5秒、1分20秒”。"


def _sound_question(said, wanted):
    words, names = (
        nz.normalize(said),
        {"start": "从几秒到几秒", "sample_rate": "采样率", "channels": "单声道还是立体声"},
    )
    unsure = [words[a:b] for a, b in sorted(nz.unread_times(words))] if "start" in wanted else []
    first = f"{_quoted(unsure)}是几分几秒，我读不准。" if unsure else ""
    if "start" in wanted and not unsure and len(nz.parse_durations(words)) > 1:
        first = f"“{said.strip()}”里从哪里到哪里，我没有读全。"
    lacks = "、".join(names[name] for name in names if name in wanted)
    return f"{first}提取声音还要知道：{lacks}。完整的说法比如“从5秒到1分20秒，48k，立体声”。"


def _quoted(words):
    return "".join(f"“{w}”" for w in dict.fromkeys(words))


def question(said, missing):
    """What to ask for the values that are ``missing`` from the words, or ``None`` when none is."""
    out = []
    for target, names in missing:
        wanted = [name for name in names if name in _VALUES.get(target, ())]
        if wanted:
            out.append(_frame_question(said) if target == "frame-extract" else _sound_question(said, wanted))
    if out and len(missing) > 1:
        out.append("这句话里不止一件事，请连同其他的整句再说一遍。")
    return "".join(out) or None


def _names_apart(words, names):
    """``(the files the words name, the words without them)``: "从film5.mp4截图" says nothing about a fifth second."""
    words = unicodedata.normalize("NFC", words)
    found, missing = named_files.read(words, names)
    rest = named_files.FILE_NAME.sub(" ", named_files.whole_names(words, names)[1])
    return [*found, *missing], nz.spoken(rest).strip(" ,。!")


def _with_format(said, names, forms):
    """``said`` with the format of the sound put to it: "提取wav音频"; a file called "音频.mp4" keeps its name."""
    if not forms:
        return said
    keep = "|".join([re.escape(name) for name in names] or ["(?!)"])
    spots = [m for m in re.finditer(rf"{keep}|(?P<sound>音频|声音|音轨)", said) if m["sound"]]
    at = spots[0].start() if spots else len(said)
    return said[:at] + "".join(forms) + said[at:]


def answered(said, answer, given=False, names=()):
    """The request ``said`` with the values of ``answer`` put in, or ``None`` when the words are no such answer.

    ``unfinished`` holds for ``said``, so that all it has besides its values is the files it names and what the
    picture should be like. ``given`` says that files came with the answer, which may be all there is to it.
    ``names`` are those of the files supplied. Both texts are the words as said: read as speech, "film5.mp4" loses
    its number.
    """
    files, request = _names_apart(said, names)
    theirs, answer = _names_apart(answer, names)
    if (
        any(_residue(part) and not _says_when(part) for part in answer.split(","))
        or rules.apply(answer)["explicit_ops"]
    ):
        return None
    if len(rules.apply(said, names=names)["explicit_ops"]) != 1:
        return None  # which of the two is it for? The question asked for all of it again
    timed = bool(nz.parse_durations(answer) or nz.unread_times(answer))
    sound, words = [m.group(0) for m in _SOUND.finditer(answer)], _SOUND.sub(" ", answer)
    forms, words = [m.group(0) for m in _FORMAT.finditer(words)], _FORMAT.sub(" ", words)  # "5秒,要jpg"
    if timed:  # "这个视频,5秒,10秒"; "5秒,片尾" keeps both, so that the one no time was read from is asked about
        parts = [part for part in words.split(",") if _WHEN.search(part) or _says_when(part)]
        words = "、".join(parts).strip(" 、")
    elif not (sound or forms or _says_when(answer) or time_list._PLACES.search(answer)):
        return ",".join([said, *theirs]) if given else None
    prefix = "".join(f"{name} " for name in dict.fromkeys([*files, *theirs]))
    if not re.search(r"音频|声音|音轨", request):
        if sound or any(_SOUND_FILE.fullmatch(form) for form in forms):
            return None
        if forms and not timed:
            return ",".join([said, *theirs, *forms])
        wishes = [m.group(0) for m in _WISH.finditer(request)]
        return f"{prefix}在{words}截图{''.join([*wishes, *forms])}"
    if not all(_SOUND_FILE.fullmatch(form) for form in forms):
        return None
    if not timed:
        return ",".join([_with_format(said, files, forms), *theirs, *sound])
    form, kept = "".join([*_SOUND_FILE.findall(request), *forms]), [m.group(0) for m in _SOUND.finditer(request)]
    return ",".join([f"提取{prefix}{words}的{form}音频", *kept, *sound])
