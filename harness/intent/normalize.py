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


def normalize(text):
    """Half-width punctuation, known speech-input homophones and Chinese numerals next to units."""
    text = to_halfwidth(text).strip()
    for wrong, right in HOMOPHONES.items():
        text = text.replace(wrong, right)
    text = re.sub(r"(?i)(?<![A-Za-z])db(?![A-Za-z])|分贝", "dB", text)

    def numeral(match):
        try:
            value = cn_to_int(match.group(2))
        except ValueError:
            return match.group(0)
        return (match.group(1) or "") + str(value)

    text = _CN_CONTEXT.sub(numeral, text)
    text = re.sub(r"半(?=分钟)", "0.5", text)
    text = re.sub(r"(\d)\s*个\s*(?=dB)", r"\1", text)
    text = re.sub(r"(\d)\s+(?=(dB|秒|分钟|倍|帧|号))", r"\1", text)
    return text


_NUMBER = r"(\d+(?:\.\d+)?)"


def parse_durations(text):
    """Return [(seconds, (start, end))] for 1分20秒, 1:20, 80秒, 80s, 1.5分钟, 2小时."""
    found, taken = [], []

    def add(value, span):
        if any(not (span[1] <= s or span[0] >= e) for s, e in taken):
            return
        taken.append(span)
        found.append((round(value, 3), span))

    for m in re.finditer(r"(\d+)\s*小时\s*(?:(\d+)\s*分(?:钟)?)?", text):
        add(int(m.group(1)) * 3600 + int(m.group(2) or 0) * 60, m.span())
    for m in re.finditer(r"(\d+)\s*分(?:钟)?\s*(\d+(?:\.\d+)?)\s*秒", text):
        add(int(m.group(1)) * 60 + float(m.group(2)), m.span())
    for m in re.finditer(r"(?<![\d:])(\d{1,2}):([0-5]\d)(?::([0-5]\d))?(?![\d:])", text):
        a, b, c = m.group(1), m.group(2), m.group(3)
        if c is not None:
            add(int(a) * 3600 + int(b) * 60 + int(c), m.span())
        elif not _looks_like_ratio(text, m):
            add(int(a) * 60 + int(b), m.span())
    for m in re.finditer(_NUMBER + r"\s*分钟", text):
        add(float(m.group(1)) * 60, m.span())
    for m in re.finditer(_NUMBER + r"\s*(?:秒钟|秒|s\b|sec\b)", text):
        add(float(m.group(1)), m.span())
    found.sort(key=lambda row: row[1][0])
    return found


_EN_GAIN = re.compile(
    r"(?i)\b(lower|reduce|drop|decrease|cut|turn (?:it )?down|down|raise|boost|increase|turn (?:it )?up|up)\b"
    r"[^.;,]{0,40}?(?:\bby\s*)?(\d+(?:\.\d+)?)\s*dB"
)


_GAIN_LEVEL = re.compile(r"(?:到|成|为|至|=|(?i:\b(?:to|at)\b))\s*([-+]?\d+(?:\.\d+)?)\s*dB")


def parse_gain_to_db(text):
    """dB levels to set, not changes: 设为 -6dB → -6, 恢复到 0dB → 0.

    "降到 6dB" is not read: without a sign nobody can tell -6 from +6.
    """
    found = [(m.group(1), m.span()) for m in _GAIN_LEVEL.finditer(text)]
    return [(float(n) + 0.0, span) for n, span in found if n[0] in "+-" or float(n) == 0]


def parse_gain_db(text):
    """Signed dB changes: 降3dB → -3, 提高 2.5 dB → +2.5, 音量 -6dB → -6. A level to set is not a change."""
    text = _GAIN_LEVEL.sub(lambda m: " " * len(m.group(0)), text)
    rows = []
    for m in re.finditer(
        r"(降低|调低|压低|减小|减少|降|减|小|升高|提高|调高|增大|增加|升|加|大)\s*" + _NUMBER + r"\s*dB", text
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
    rows = []
    for m in re.finditer(_NUMBER + r"\s*(?:倍(?:速)?|[x×](?![A-Za-z]))", text):
        rows.append((float(m.group(1)), m.span()))
    return rows


KNOWN_RATIOS = {(9, 16), (16, 9), (4, 3), (3, 4), (1, 1), (21, 9), (4, 5), (2, 1), (3, 2), (2, 3)}
_RATIO_WORDS = ("画幅", "比例", "竖屏", "横屏", "裁", "画面", "尺寸")


def _looks_like_ratio(text, match):
    a, b = int(match.group(1)), int(match.group(2))
    after = text[match.end() : match.end() + 4]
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
        rows.append({"index": _EN_ORD[m.group(1).lower()], "noun": "段", "span": m.span()})
    rows.sort(key=lambda r: r["span"][0])
    return rows


_EN_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "last": -1}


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


def analyze(text):
    norm = normalize(text)
    return {
        "text": norm,
        "durations": parse_durations(norm),
        "gains_db": parse_gain_db(norm),
        "gains_to_db": parse_gain_to_db(norm),
        "speeds": parse_speed(norm),
        "ratios": parse_ratio(norm),
        "ordinals": parse_ordinals(norm),
        "platforms": parse_platforms(norm),
    }
