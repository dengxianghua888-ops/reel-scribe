"""R0 normalization for Chinese editing requests.

Every parser returns values together with the character span in the *normalized* text, so rules
can cite the exact words they relied on. Nothing here guesses: unparseable phrases are left alone.
"""

import re

CN_DIGITS = {"零": 0, "〇": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
CN_UNITS = {"十": 10, "百": 100, "千": 1000}
CN_NUM = "[零〇一二两三四五六七八九十百千]+"

HOMOPHONES = {"子幕": "字幕", "减辑": "剪辑", "剪缉": "剪辑", "背景音月": "背景音乐", "配月": "配乐", "BGM": "BGM"}
PUNCT = {
    "，": ",",
    "。": ".",
    "：": ":",
    "；": ";",
    "！": "!",
    "？": "?",
    "（": "(",
    "）": ")",
    "“": '"',
    "”": '"',
    "‘": "'",
    "’": "'",
    "～": "~",
    "　": " ",
}

PLATFORMS = {
    "抖音": "douyin",
    "douyin": "douyin",
    "tiktok": "tiktok",
    "视频号": "wechat-channels",
    "b站": "bilibili",
    "哔哩哔哩": "bilibili",
    "bilibili": "bilibili",
    "小红书": "xiaohongshu",
    "快手": "kuaishou",
    "youtube": "youtube",
    "油管": "youtube",
}
ORIENTATION_ALIASES = {"竖屏": "9:16", "横屏": "16:9", "方屏": "1:1", "正方形": "1:1"}


def to_halfwidth(text):
    out = []
    for ch in text:
        code = ord(ch)
        if 0xFF01 <= code <= 0xFF5E:
            out.append(chr(code - 0xFEE0))
        else:
            out.append(PUNCT.get(ch, ch))
    return "".join(out)


def cn_to_int(text):
    """Convert a Chinese numeral up to the thousands (e.g. 二十三, 一百零五, 两千) to int."""
    if not text or any(ch not in CN_DIGITS and ch not in CN_UNITS for ch in text):
        raise ValueError("CN_NUMERAL_INVALID")
    if re.search(r"[一二两三四五六七八九]{2}", text):  # 两三 is "two or three", 一二 is "one and two"
        raise ValueError("CN_NUMERAL_INVALID")
    total, current = 0, 0
    for ch in text:
        if ch in CN_DIGITS:
            current = CN_DIGITS[ch]
        else:
            total += (current or 1) * CN_UNITS[ch]
            current = 0
    return total + current


_CN_CONTEXT = re.compile(
    r"(第|降|升|减|加|提高|降低|调高|调低|压低|增加|减少)?("
    + CN_NUM
    + r")(?=(个|段|条|处|号|倍|秒|分钟|分|帧|小时|dB|db|分贝|版|遍|张|镜头|句|成|%))"
)


# 一点五倍 is 1.5倍. Not 分: 八点五分 is a time of day.
_CN_DECIMAL = re.compile(
    r"(?<![\d.零〇一二两三四五六七八九十百千])(\d+|"
    + CN_NUM
    + r")点([零〇一二三四五六七八九]+|\d+)(?=\s*(?:倍|秒|分钟|个?小时|dB))"
)
_PERCENT = re.compile(rf"百分之(\d+(?:\.\d+)?|{CN_NUM})(?:点([零〇一二三四五六七八九]+))?")
_A_BIT = tuple("小大高低快慢轻响长短亮暗多少")  # 快一点五倍 may be "a bit faster, 5x": neither is taken
_HALF_MORE = re.compile(
    r"(?<![\d.])(\d+)(?:\s*个\s*半\s*(?=dB)|\s*(倍|dB)\s*半(?![透身屏幅价成圆边段个分秒程夜天路句场]))"
)


def _decimal(match):
    whole, digits = match.group(1), match.group(2)
    if whole == "一" and match.string[: match.start()].endswith(_A_BIT):
        return match.group(0)
    try:
        whole = whole if whole.isdigit() and whole.isascii() else str(cn_to_int(whole))
    except ValueError:
        return match.group(0)
    return whole + "." + "".join(str(CN_DIGITS.get(ch, ch)) for ch in digits)


def _percent(match):
    try:
        whole = match.group(1) if match.group(1)[0].isdigit() else str(cn_to_int(match.group(1)))
    except ValueError:
        return match.group(0)
    return whole + ("." + "".join(str(CN_DIGITS[ch]) for ch in match.group(2)) if match.group(2) else "") + "%"


# "第 2 段", "前 2 段", "降 3 dB": Chinese set with a space around its numbers says the same as without
# (not in "0:30 三张图", where the space keeps two numbers apart)
_SET_APART = re.compile(
    r"(?<=[\u4e00-\u9fff])[ \t\u00a0]+(?=\d)|(?<=\d)[ \t\u00a0]+(?![零〇一二两三四五六七八九十百])(?=[\u4e00-\u9fff])"
    r"|(?<=第)[ \t\u00a0]+(?=[一二两三四五六七八九十])|(?<=第[一二三四五六七八九十])[ \t\u00a0]+(?=[\u4e00-\u9fff])"
)


def normalize(text):
    """Half-width punctuation, known speech-input homophones and Chinese numerals next to units."""
    text = re.sub(r"(?<=\d)。(?=[\d零〇一二两三四五六七八九十])", "。 ", text)  # "0:05。2倍速" is no 5.2 seconds
    text = re.sub(r"(?<=\S) +(?=[,;!?])", "", to_halfwidth(text).strip())  # "第2段可以 ,第3段降1dB"
    for wrong, right in HOMOPHONES.items():
        text = text.replace(wrong, right)
    text = re.sub(r"(?i)(?<![A-Za-z])db(?![A-Za-z])|分贝", "dB", text)
    text = _SET_APART.sub("", text)

    text = _CN_DECIMAL.sub(_decimal, _PERCENT.sub(_percent, text))

    def numeral(match):
        if re.search(r"(?:[\d零〇一二两三四五六七八九十百千]点|分之)$", text[: match.start()]):
            return match.group(0)  # the second half of a number that is not read: 二分之一倍 is not 一倍
        if not match.group(1) and re.search(r"\d$", text[: match.start()]):
            return match.group(0)  # "3:15两帧" is not 3:152帧
        try:
            value = cn_to_int(match.group(2))
        except ValueError:
            return match.group(0)
        return (match.group(1) or "") + str(value)

    text = _CN_CONTEXT.sub(numeral, text)
    text = re.sub(r"(?<!个)半(?=分钟)", "0.5", text)
    text = _HALF_MORE.sub(lambda m: f"{m.group(1)}.5{m.group(2) or ''}", text)
    text = re.sub(r"(\d)\s*个\s*(?=dB)", r"\1", text)
    text = re.sub(r"(\d)\s+(?=(dB|秒|分钟|倍|帧|号))", r"\1", text)
    return _NORMAL_SPEED.sub(lambda m: m.group(0) if _in_quotes(text, m.start()) else "1倍速", text)


# "第2段恢复正常速度" is 1x; "比正常速度快一点" and "正常速度的1.5倍" are not
_NORMAL_SPEED = re.compile(r"(?<![比非无])(?<!不是)(?<!没有)(?:正常|标准)的?(?:播放速度|速度|倍速)(?!的?\s*[\d快慢])")


def _in_quotes(text, at):
    """Whether a place is inside the words of a caption or of a title."""
    return any(text.count(a, 0, at) > text.count(b, 0, at) for a, b in ("“”", "‘’", "「」", "『』")) or (
        text.count('"', 0, at) % 2 == 1
    )


_NUMBER = r"(\d+(?:\.\d+)?)"

_MINUS = re.compile(r"(负|[-−–])\s*$")
_VALUE_BEFORE = re.compile(  # "3秒-5秒" is a range
    r"(?:\d|[秒分钟时半倍]|钟头|倍速|\d\s*(?:[x×]|(?i:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)))\s*$"
)


def _negative(text, start):
    """Whether the number at ``start`` has a minus of its own: nothing here takes a speed or a time below zero."""
    sign = _MINUS.search(text, 0, start)
    if not sign or sign.group(1) == "负":
        return bool(sign)
    return not _VALUE_BEFORE.search(text, 0, sign.start())


# One part of a spoken time: a number with its unit, and the half that may come before or after the unit.
# 分 is no minute in 3分屏 or 3分之1, and 半 is no half in 10秒半透明.
_TIME_PART = re.compile(
    r"(?<![\d.])(?<!\d:)(?:(?P<n>\d+(?:\.\d+)?)\s*(?:个\s*(?P<and_half>半)?\s*(?=小时|钟头))?"
    r"|(?<![大小])(?P<only_half>半)\s*(?:个\s*)?(?=小时|钟头))"
    r"(?P<unit>小时|钟头|时(?=[\s零〇]*\d+\s*分)|分钟|分(?![之屏镜段辨割离贝别集类开成组场])|秒钟|秒"
    r"|(?i:hours?|hrs?|h|minutes?|mins?|m|seconds?|secs?|s)(?![A-Za-z]))"
    r"(?P<half>\s*半(?![透身屏幅价成圆边段个分秒程夜天路句场]|小时|截(?![图屏帧取]))钟?)?"
)
_SECONDS_IN = {"小": 3600, "钟": 3600, "时": 3600, "h": 3600, "分": 60, "m": 60, "秒": 1, "s": 1}
_JOINS = re.compile(r"[\s零〇又]*")  # not "and": 5m and 10s may be two times
_ALONE = re.compile(r"(?:小时|钟头|分钟|秒钟|秒)|(?i:s|sec)\b")  # units that make a time by themselves
_CUT_SHORT = re.compile(  # "1分30截图", "3分20秒5": the last number has no unit of its own
    r"\s*\d{1,2}(?!\d|\.\d|\s*(?:[个段条张处帧倍句版遍镜号次组份秒分时小]|[A-Za-z%×:]))"
)


def _spoken_times(text):
    """``[(seconds, span, kind)]`` for every time said with units, each one whole: 1小时2分3秒 is one time.

    ``kind`` is "time"; "length" when only a length is said that way (3分, 3 min); "unread" when the words
    name a time but leave part of it open (1分30, 8时5分).
    """
    groups = []
    for m in _TIME_PART.finditer(text):
        size = _SECONDS_IN[m["unit"][0].lower()]
        value = float(m["n"] or 0) + (0.5 if m["and_half"] or m["only_half"] or m["half"] else 0)
        last = groups[-1][-1] if groups else None
        whole = last and size < last[1] and last[0] == int(last[0]) and _JOINS.fullmatch(text, last[2].end(), m.start())
        if whole:
            groups[-1].append((value, size, m))
        else:
            groups.append([(value, size, m)])
    rows = []
    for parts in groups:
        first, last = parts[0][2], parts[-1][2]
        if _CUT_SHORT.match(text, last.end()) or (first["unit"] == "时" and parts[-1][1] != 1):
            kind = "unread"
        elif _negative(text, first.start()):
            kind = "unread"
        elif len(parts) > 1 or last["half"] or _ALONE.match(text, last.start("unit")):
            kind = "time"
        else:
            kind = "unread" if last["unit"].lower() in ("h", "m") else "length"
        rows.append((round(sum(value * size for value, size, _ in parts), 3), (first.start(), last.end()), kind))
    return rows


def parse_lengths(text):
    """``[(seconds, span)]`` where the words can only mean a length ("剪到3分"): bare 分 and min count as well."""
    return [(value, span) for value, span, kind in _spoken_times(text) if kind != "unread"]


def parse_durations(text):
    """Return [(seconds, (start, end))] for 1小时2分3秒, 1分20秒, 1:20, 80秒, 80s, 1.5分钟, 两分半, 1h2m3s."""
    found = [(value, span) for value, span in _clock_times(text) if not _negative(text, span[0])]
    found += [(value, span) for value, span, kind in _spoken_times(text) if kind == "time"]
    return sorted(found, key=lambda row: row[1][0])


_CLOCK = re.compile(  # with its whole fraction, or not at all; subtitle files write 00:00:01,500
    r"(?<!\d)(?<!\d[.:])(\d{1,2}):([0-5]\d)(?::([0-5]\d))?(\.\d+|(?<=:\d\d:\d\d),\d{3}(?!\d))?(?![\d:]|\.\d)"
)
_COLONS = re.compile(  # any numbers joined by colons, whether a clock can show them or not
    r"(?<!\d)(?<!\d[.:])(\d+(?:\.\d+)?)\s*:\s*(\d+(?:\.\d+)?)((?:\s*:\s*\d+(?:\.\d+)?)*)"
)


def _clock_times(text):
    found = []
    for m in _CLOCK.finditer(text):
        a, b, c = m.group(1), m.group(2), m.group(3)
        rest = float((m.group(4) or "0").replace(",", "."))
        if c is not None:
            found.append((round(int(a) * 3600 + int(b) * 60 + int(c) + rest, 3), m.span()))
        elif _clock_or_ratio(text, m) == "time":
            found.append((round(int(a) * 60 + int(b) + rest, 3), m.span()))
    return found


def unread_times(text):
    """Spans that name a time ``parse_durations`` does not give: whoever takes its list as all there is must ask."""
    left = [m.span() for m in re.finditer(CN_NUM + r"\s*(?:小时|钟头|分钟|秒)", text)]  # 二三十秒 stays in words
    left += [span for _, span in _clock_times(text) if _negative(text, span[0])]
    clocks = list(_CLOCK.finditer(text))
    left += [m.span() for m in clocks if not m.group(3) and _clock_or_ratio(text, m) == "open"]
    read = {m.start() for m in clocks}
    left += [m.span() for m in _COLONS.finditer(text) if m.start() not in read and not _only_a_ratio(text, m)]
    return left + [span for _, span, kind in _spoken_times(text) if kind != "time"]


_EN_GAIN = re.compile(
    r"(?i)\b(lower|reduce|drop|decrease|cut|turn (?:it )?down|down|raise|boost|increase|turn (?:it )?up|up)\b"
    r"[^.;,]{0,40}?(?:\bby\s*)?(\d+(?:\.\d+)?)\s*dB"
)


_SOME = r"\s*(?:个|差不多|大概|大约|约|(?i:about|around|roughly)\s)?\s*"  # "降大约3dB" is 3 dB
_GAIN_LEVEL = re.compile(rf"(?:到|成|为|至|=|(?i:\b(?:to|at)\b)){_SOME}([-+]?\d+(?:\.\d+)?)\s*dB")


def parse_gain_to_db(text):
    """dB levels to set, not changes: 设为 -6dB → -6, 恢复到 0dB → 0.

    "降到 6dB" is not read: without a sign nobody can tell -6 from +6.
    """
    found = [(m.group(1), m.span()) for m in _GAIN_LEVEL.finditer(text)]
    return [(float(n) + 0.0, span) for n, span in found if n[0] in "+-" or float(n) == 0]


def level_without_sign(text):
    """Whether the words set a level that ``parse_gain_to_db`` leaves unread: "降到 6dB"."""
    return any(m.group(1)[0] not in "+-" and float(m.group(1)) for m in _GAIN_LEVEL.finditer(text))


def parse_gain_db(text):
    """Signed dB changes: 降3dB → -3, 提高 2.5 dB → +2.5, 音量 -6dB → -6. A level to set is not a change."""
    text = _GAIN_LEVEL.sub(lambda m: " " * len(m.group(0)), text)
    rows = []
    for m in re.finditer(
        r"(降低|调低|压低|减小|减少|降|减|小|升高|提高|调高|增大|增加|升|加|大)" + _SOME + _NUMBER + r"\s*dB", text
    ):
        sign = -1 if m.group(1) in ("降低", "调低", "压低", "减小", "减少", "降", "减", "小") else 1
        rows.append((sign * float(m.group(2)), m.span()))
    for m in _EN_GAIN.finditer(text):
        if not any(s <= m.start() < e for _, (s, e) in rows):
            sign = 1 if re.match(r"(?i)raise|boost|increase|turn (?:it )?up|up", m.group(1)) else -1
            rows.append((sign * float(m.group(2)), m.span()))
    for m in re.finditer(r"(?<![\w.])([+-]\d+(?:\.\d+)?)\s*dB", text):
        if not any(s <= m.start() < e for _, (s, e) in rows):
            rows.append((float(m.group(1)), m.span()))
    return rows


def parse_speed(text):
    """Speeds as said: 1.5倍速, 2x. One with a minus ("-2倍速") is left out, so that it is asked about."""
    rows = []
    for m in re.finditer(r"(?<![\d./])" + _NUMBER + r"\s*(?:倍(?:速)?|[x×](?![A-Za-z]))", text):
        if not _negative(text, m.start()) and not re.search(r"\d\s+[-−–]$", text[: m.start()]):  # "clip 1 -2x"
            rows.append((float(m.group(1)), m.span()))
    return rows


KNOWN_RATIOS = {(9, 16), (16, 9), (4, 3), (3, 4), (1, 1), (21, 9), (4, 5), (2, 1), (3, 2), (2, 3)}
_RATIO_WORDS = ("画幅", "比例", "竖屏", "横屏", "裁", "画面", "尺寸")


_SHAPE = r"\s*的?\s*(?:画幅|比例|竖屏|横屏|竖版|横版|竖的|横的|尺寸|画布)"
_SHAPE_AFTER, _SHAPE_BEFORE = re.compile(_SHAPE), re.compile(_SHAPE + r"(?:是|为|改?成|[:,])?\s*$")
_MOMENT_BEFORE = re.compile(r"(?:在|从|第|(?i:\b(?:at|from)\b))\s*$")
_MOMENT_AFTER = re.compile(r"\s*(?:$|[,;。!?]|截|抓|抽|取|定格|开始|[这那]|处|时|的时候|左右|[之以]?[前后])")
_MOMENT_ITSELF = re.compile(r"\s*(?:处|的?时候|[这那](?:里|儿|时|[1一]?[帧刻]))")
_MOMENTS_JOINED = r"\s*(?:和|与|跟|、|,|到|至|~|-|(?i:and|to|until))\s*"
_TAKES_A_FRAME = re.compile(r"[截抓抽][^,;。!?]{0,6}[图帧屏张]|静帧|(?i:screenshot|\bframes?\b)")


def _clock_or_ratio(text, match):
    """``"time"``, ``"ratio"`` or ``"open"`` for two numbers with a colon that a clock could show.

    Nobody writes a ratio with a zero in front, so 1:01 and 3:04 are times. Of the known ratios only 9:16 can be
    either: the words around it decide, and where a frame is asked for and they do not, it stays open.
    """
    a, b = match.group(1), match.group(2)
    before, after = text[: match.start()], text[match.end() :]
    if "0" in (a[0], b[0]) or after.startswith(("秒", "分")):
        return "time"
    if _SHAPE_AFTER.match(after):
        return "ratio"
    if (int(a), int(b)) not in KNOWN_RATIOS:
        return "time"
    if _SHAPE_BEFORE.search(before):
        return "ratio"
    joined = re.search(r"(\d{1,2}):([0-5]\d)" + _MOMENTS_JOINED + "$", before)
    joined = joined or re.match(_MOMENTS_JOINED + r"(\d{1,2}):([0-5]\d)(?![\d:])", after)
    if joined and (int(joined.group(1)), int(joined.group(2))) not in KNOWN_RATIOS:
        return "time"
    if _MOMENT_ITSELF.match(after) or _MOMENT_BEFORE.search(before) and _MOMENT_AFTER.match(after):
        return "time"
    clause = re.split(r"[,;。!?]", before)[-1] + " " + re.split(r"[,;。!?]", after)[0]
    return "open" if _TAKES_A_FRAME.search(clause) else "ratio"


def _only_a_ratio(text, match):
    """Whether numbers no clock shows are a shape (4:3, 2.39:1) and not a time that cannot be read.

    00:01:02:10 counts frames; 1:5, 0:60, 120:30 and 0:01.5:30 are no clock times, and nobody can tell which are meant.
    """
    a, b, more = match.groups()
    if more:
        return False
    if _SHAPE_BEFORE.search(text[: match.start()]) or _SHAPE_AFTER.match(text, match.end()):
        return True
    if "." in a or "." in b:
        return "." in a and b == "1"
    return _clock_or_ratio(text, match) == "ratio"


def _looks_like_ratio(text, match):
    if ":" in match.group(0) and re.fullmatch(r"[0-5]\d", match.group(2)):
        return _clock_or_ratio(text, match) != "time"
    a, b, after = int(match.group(1)), int(match.group(2)), text[match.end() : match.end() + 4]
    if after.startswith(("秒", "分")):
        return False
    return (a, b) in KNOWN_RATIOS or any(after.lstrip(" 的").startswith(w) for w in _RATIO_WORDS)


def parse_ratio(text):
    rows = []
    for m in re.finditer(r"(?<![\d.:])(\d{1,2})\s*(?::|比)\s*(\d{1,2})(?![\d.:])", text):
        if _looks_like_ratio(text, m):
            rows.append((m.group(1) + ":" + m.group(2), m.span()))
    for word, ratio in ORIENTATION_ALIASES.items():
        for m in re.finditer(word, text):
            if not any(s <= m.start() < e for _, (s, e) in rows):
                rows.append((ratio, m.span()))
    rows.sort(key=lambda r: r[1][0])
    seen, unique = set(), []
    for ratio, span in rows:
        if ratio not in seen:
            seen.add(ratio)
            unique.append((ratio, span))
    return unique


_NOUNS = "段|个片段|个镜头|个|条|处|句|张|镜头|片段"  # 第2版 is a version, never a segment


def parse_ordinals(text):
    """第2段 → index 2; 最后一段/最后那个 → index -1; 倒数第2个 → -2."""
    rows = []
    for m in re.finditer(r"倒数第(\d+)(?!\d)(?!\s*版)\s*(" + _NOUNS + ")?", text):
        rows.append({"index": -int(m.group(1)), "noun": m.group(2), "span": m.span()})
    for m in re.finditer(r"(?<!倒数)第(\d+)(?!\d)(?!\s*版)\s*(" + _NOUNS + ")?", text):
        rows.append({"index": int(m.group(1)), "noun": m.group(2), "span": m.span()})
    for m in re.finditer(r"(最后|结尾|末尾)(?:的)?(?:一|1|那)?(" + _NOUNS + "|那个)?", text):
        rows.append({"index": -1, "noun": m.group(2), "span": m.span()})
    for m in re.finditer(r"(开头|最前面|第一)(?:的)?(" + _NOUNS + ")?", text):
        if not any(r["span"][0] <= m.start() < r["span"][1] for r in rows):
            rows.append({"index": 1, "noun": m.group(2), "span": m.span()})
    for m in re.finditer(r"(?i)\b(?:clip|segment|seg|part|shot|section)\s*#?(\d+)", text):
        rows.append({"index": int(m.group(1)), "noun": "段", "span": m.span()})
    for m in re.finditer(
        r"(?i)\bthe\s+(first|second|third|fourth|fifth|last)\s+(?:clip|segment|part|shot|section)", text
    ):
        rows.append({"index": EN_ORDINALS[m.group(1).lower()], "noun": "段", "span": m.span()})
    rows.sort(key=lambda r: r["span"][0])
    return rows


EN_ORDINALS = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": -1}


def parse_platforms(text):
    lower = text.lower()
    rows = []
    for word, platform in PLATFORMS.items():
        start = lower.find(word)
        while start != -1:
            rows.append((platform, (start, start + len(word))))
            start = lower.find(word, start + 1)
    seen, out = set(), []
    for platform, span in sorted(rows, key=lambda r: r[1][0]):
        if platform not in seen:
            seen.add(platform)
            out.append((platform, span))
    return out


_WRITTEN = r"(?:字幕|标题|文字|文案|花字|台词|(?i:\b(?:captions?|subtitles?|titles?)\b))"
_BECOMES = r"(?:改写成|改成|换成|改为|换为|写成|写上|写着|写|内容(?:是|为)?|(?i:\b(?:to|says?)))\s*[:,]?\s*"
_WRITES = re.compile(  # what stands before the quote: "第1句字幕改成", "加1句字幕"
    rf"{_WRITTEN}.*{_BECOMES}$|(?:加|添|配|打|放|(?i:\badd\b)).*{_WRITTEN}\s*[:]?\s*$"
)
_ONLY_BECOMES = re.compile(rf"(?:就|请|帮我|给我|把[它这那]句?|直接|统一|\s)*{_BECOMES}")
_NAMES_LINE = re.compile(
    rf"\s*[这那][1一]?[句条行个](?:话|的)?{_WRITTEN}|\s*的?{_WRITTEN}(?=[改换删去写太有])"
    rf"|\s*(?:[这那][1一]?[句条行])?{_BECOMES}"
)
QUOTE = re.compile(r"\"([^\"]+)\"|「([^」]+)」|『([^』]+)』|(?<![A-Za-z])'([^']+)'(?![A-Za-z])")


_TITLE = re.compile(r"(?<=《)[^《》]+(?=》)")
_NEW_MUSIC = re.compile(  # "背景音乐换成2倍速.mp3"; not "音乐换成慢一点的然后加b.mp3"
    r"(?:(?<=音乐[换改][成为])|(?<=配乐[换改][成为])|(?<=bgm[换改][成为]))(?:(?!然后|并且|同时|再[加配把用放])[^,;《》]){1,30}?"
    r"(?=\.(?:mp3|wav|m4a|aac|flac)(?![A-Za-z0-9]))",
    re.I,
)
_SUFFIXES = (
    r"(?:mp4|mov|mkv|webm|avi|m4v|mxf|wav|mp3|m4a|aac|flac|ogg|png|jpe?g|webp|heic|tiff?|srt|vtt|ass|ssa|txt|md|docx?|pdf"
    r"|cube|json|ttf|otf|ttc|otc)"
)
_FILE_NAME = (
    re.compile(  # Chinese stands without spaces: only quotes, or a time right before the dot, show where it begins
        rf"(?<=[\"「『《])[^\"」』》]{{1,60}}(?=\.{_SUFFIXES}[\"」』》])"
        rf"|(?<![\w\-./\\:])(?a:[\w\-./\\]*)(?:\d(?:秒钟?|分钟?|小时))?(?=\.{_SUFFIXES}(?![A-Za-z0-9]))"
        rf"|(?<=[\u4e00-\u9fff])(?a:[\w\-./\\]*)(?:\d(?:秒钟?|分钟?|小时))?(?=\.{_SUFFIXES}(?![A-Za-z0-9]))",
        re.I,
    )
)


# A name that only says what the file is for: "背景音乐.mp3", "voice_02.wav"
_ITS_PART = re.compile(
    r"(?:背景|音乐|配乐|旁白|配音|解说|原声|人声|录音|字幕|台词|逐字稿|音频|视频|素材|封面|参考|bgm|music|voice|over|narration"
    r"|audio|video|subtitles?|captions?|transcript|lut|cover|reference|[\d\s_\-()])+",
    re.I,
)
_REST_OF_A_FILE = re.compile(rf"[^\s,;!?\"“”《》]*\.{_SUFFIXES}(?![A-Za-z0-9])", re.I)


def is_in_a_file_name(text, at):
    """Whether what stands right before ``at`` is part of the name of a file: "不过" of "不过音乐.mp3"."""
    return at > 0 and text[at - 1] not in " ,;!?" and bool(_REST_OF_A_FILE.match(text, at))


def without_digits(name):
    return re.sub(r"\d", "_", name)


def as_a_name(stem):
    """How ``spoken`` writes the name of a file supplied, without its suffix: "旅行vlog" asks for no travel vlog.

    It is short, so that a verb and its object stay together: "提取(a very long name).mp4的音频".
    """
    return without_digits(stem) if _ITS_PART.fullmatch(stem) else "_" * min(len(stem), 4)


def to_quote(words):
    """Words of ``spoken`` as a question repeats them: the name of a file, blank there, is left out."""
    return re.sub(rf"_+(?=\.{_SUFFIXES}(?![A-Za-z0-9]))", "…", words, flags=re.I)


def _names_out(text, names):
    """``text`` with the names of the files supplied (``names``) blanked out, and the digits in those of others.

    "clip5s.mp4的1秒处" names one time, not two, and "调色后.mp4 截图" asks for no colors. A name counts without its
    suffix too where that would read as a time.
    """

    def blank(m):
        return without_digits(m.group(0))

    for name in sorted((normalize(n) for n in names), key=len, reverse=True):
        stem, _, suffix = name.rpartition(".")
        if not stem:
            continue
        whole = rf"{re.escape(stem)}(?=\.{re.escape(suffix)}(?![A-Za-z0-9]))"
        text = re.sub(whole, lambda m: as_a_name(m.group(0)), text, flags=re.I)
        if re.match(r"[A-Za-z]", stem) and stem.isascii() and (parse_durations(stem) or unread_times(stem)):
            text = re.sub(rf"(?<![A-Za-z0-9_\-.]){re.escape(stem)}(?![A-Za-z0-9_\-])", blank, text, flags=re.I)
    return _FILE_NAME.sub(blank, text)


def spoken(text, names=()):
    """``normalize(text)`` without what is not said about the edit: names of files lose their digits, those supplied
    (``names``) all of their letters, and the quoted words of a caption or title are blanked out. Without ``names``
    the length stays the same.

    In "把第1句字幕改成“音乐别动”" the quote is what the caption is to say: it fixes, asks for and names nothing.
    Other quotes stay ("第1段改成“2倍速”", "字幕“别动”"): losing a limit is worse than a question too many. What
    《》 holds is always a title: "背景音乐换成《别动》". So is the file that new music comes from: "音乐换成别动.mp3".
    """
    text = _names_out(normalize(text), names)
    for title in (_TITLE, _NEW_MUSIC):
        text = title.sub(lambda m: "…" * len(m.group(0)), text)
    out = text
    for m in QUOTE.finditer(text):
        head = re.split(r"[,;.!?]", out[: m.start()].rstrip(" ,"))
        dictated = _WRITES.search(head[-1]) or (
            len(head) > 1 and _ONLY_BECOMES.fullmatch(head[-1]) and re.search(_WRITTEN, head[-2])
        )
        names = _NAMES_LINE.match(text, m.end()) and re.search(_WRITTEN, head[-1] + text[m.end() : m.end() + 8])
        if dictated or names:
            out = out[: m.start() + 1] + "…" * (len(m.group(0)) - 2) + out[m.end() - 1 :]
    return out


def analyze(text, names=()):
    norm = spoken(text, names)  # what a caption is to say is no part of the request
    return {
        "text": norm,
        "durations": parse_durations(norm),
        "unread_times": unread_times(norm),
        "gains_db": parse_gain_db(norm),
        "gains_to_db": parse_gain_to_db(norm),
        "speeds": parse_speed(norm),
        "ratios": parse_ratio(norm),
        "ordinals": parse_ordinals(norm),
        "platforms": parse_platforms(norm),
    }
