"""Whether a request for frames or sound was read whole: every number in it, and every item listed with a time.

``normalize`` returns the times it can read. Taking that list as all there is does half of "在0:05和1:5截图",
"在5、10、15秒截图" or "在5秒和片尾截图" without a word, so what is left of the words has to be looked at too.
"""

import re

from harness.intent import normalize as nz

_TIME = "\0"
# Digits that are no part of a time: names, list numbers, and the sample rates that are read elsewhere.
_NAME = re.compile(
    r"[A-Za-z_][\w\-]*\d[\w\-]*(?:\.\w+)?|\d[\w\-]*\.(?=[A-Za-z])\w+"
    r"|(?:素材|视频|音频|文件|机位|镜头|片段)\s*\d+(?!\d*\s*[:.秒分帧])|第\d+个(?:素材|视频|音频|文件)",
    re.A,
)
_FILE = re.compile(r"[\w\-]*\.(?=[A-Za-z])\w+|第\d+个(?:素材|视频|音频|文件)")
_NUMBERING = re.compile(  # "1、在0:05截图"; but "10、15秒截图" may be two times
    r"\(\s*\d+\s*\)|(?:^|(?<=[,;。\n]))\s*(?:\d+\s*\)|\d+\s*[.、](?!\s*[\d\0])|第\d+步)"
)
_RATE = re.compile(r"(?i)\d+(?:\.\d+)?\s*k(?:hz)?(?![a-z])|\d{4,6}\s*hz")
_COUNT = re.compile(r"(?P<each>[各每])?[^\d,;\0]{0,3}?(?<!第)(?<!\d)(?P<n>\d+)\s*(?:张|帧|幅|格|处|个)")
_AND = r"(?:和|与|跟|及|以及|还有|加上|外加|、|\+|&|(?i:\b(?:and|plus)\b))"
_JOIN = re.compile(rf"\s*{_AND}(?:\s*{_AND})*\s*")
_ENDS_WITH_TIME = re.compile(
    _TIME + r"\s*(?:左右)?(?:处|时|的?时候|的?(?:画面|位置|地方)|[这那](?:里|儿|时|个?画面|[1一]?[帧刻])|的?[1一]?帧)?$"
)
_STARTS_WITH_TIME = re.compile(r"(?:[在从到第的\s]|(?i:at|from|to|the)\s)*\s*" + _TIME)
_GOES_ON = re.compile(  # "5秒处截图和…": the list of times is over
    r"(?:都|各|也|就|再|请|把|帮我|给我|分别|顺便|一起|然后)*\s*(?:[截抓抽取提导存保做拿剪]|\d+\s*[张帧幅格])"
    r"|(?i:(?:then\s+)?(?:save|export|take|grab|capture|extract|name|call|put)\b)"
)


def _blank(text, spans):
    out, at = [], 0
    for start, end in sorted(spans):
        out += [text[at:start], _TIME]
        at = end
    return "".join([*out, text[at:]])


def _numbers_left(words, times):
    """Whether a number is left that is neither a name, a rate nor how many pictures those times make."""

    def counted(m):
        fits = m["n"] == "1" or (not m["each"] and int(m["n"]) == times)
        return "" if fits else m.group(0)

    for pattern in (_RATE, _NAME):
        words = pattern.sub(" ", words)
    return re.search(r"\d", _COUNT.sub(counted, words)) is not None


def _items_left(words, other_job):
    """Whether something that is no time is listed beside one: 片尾 in "5秒和片尾"."""
    for clause in re.split(r"[,;。!?]", words):
        items = [_FILE.sub(" ", item) for item in _JOIN.split(clause)]  # which file is the compiler's question
        for left, right in zip(items, items[1:], strict=False):
            before, after = _ENDS_WITH_TIME.search(left), _STARTS_WITH_TIME.match(right)
            if before and not after and not _GOES_ON.match(right) and not other_job(right):
                return True
            if after and _TIME not in left and re.sub(r"[\s在把从将给的]", "", left) and not other_job(left):
                return True
    return False


def wholly_read(scope, lead=(), other_job=lambda words: False):
    """Whether the times of ``scope`` are all it asks for.

    ``lead`` holds the clauses in front of it that no operation took: "在5秒,10秒,15秒截图" is three times, and
    only the last stands in the clause that names the job. ``other_job`` tells words that ask for something else.
    """
    if nz.unread_times(scope):
        return False
    for clause in lead:
        if nz.parse_durations(clause) or nz.unread_times(clause) or _numbers_left(_NUMBERING.sub("", clause), 0):
            return False
    read = [span for _, span in nz.parse_durations(scope)]
    words = _NUMBERING.sub("", _blank(scope, read))
    return not _numbers_left(words, len(read)) and not _items_left(words, other_job)
