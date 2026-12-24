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
_AND = r"(?:和(?![平谐声弦服])|与(?!众)|跟(?![拍随焦踪])|(?<![涉普])及(?![时其格])|以及|还有|加上|外加|、|\+|&|(?i:\b(?:and|plus)\b))"
_JOIN = re.compile(rf"\s*{_AND}(?:\s*{_AND})*\s*")
# What an item may say besides a time without asking for another one: the words of the job itself.
_OF_THE_JOB = re.compile(
    r"帮我|帮忙|给我|发给|麻烦|谢谢|1下|顺便|分别|1起|1共|同时|然后|出来|下来|保存|另存|导出|输出|提取|截取|抽取|抓取"
    r"|截图|图片|照片|静帧|画面|截屏|[请都各也就再先把将给在从到对第的地了吧呢啊为成作来出好我截抓抽取提导存保做拿剪图帧张幅屏]"
    r"|(?i:\b(?:then|please|and|at|in|on|of|from|to|the|a|an|one|each|both|me|it|them|as|save|export|take|grab|capture|extract"
    r"|give|send|frames?|screenshots?|pictures?|stills?|images?|png|jpe?g)\b)"
    r"|[\W\d_]"
)
# Places nobody gave a time for; "开头第5秒" is one with a time
_PLACES = re.compile(
    r"[片结]尾|末尾|尾声|[首尾末]帧|首尾|最后(?=[1的那这几]|\s*$)|正?中间(?=[和、,截抽各]|\s*$)|[片开]头(?!的?第\s*\0)"
    r"|(?i:\b(?:ending|beginning|opening|middle|(?:first|last)\s+frame|the\s+(?:end|start))\b)"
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


def _items_left(words, times, other_job):
    """Whether something is listed with the times that has none: 片尾 in "5秒那一刻和片尾各截一张".

    What follows a time in its own item ("5秒主角回头的瞬间") only describes it, in whatever words. An item
    without a time is another thing to extract, unless all of it is about the job or it is a job of its own.
    """
    if _PLACES.search(words):
        return True
    for clause in re.split(r"[,;。!?]", words):
        if _TIME not in clause:
            continue
        items = _JOIN.split(clause)
        for item in items:
            if _TIME not in item and _OF_THE_JOB.sub("", _FILE.sub("", item)) and not other_job(item):
                return True
        # "5秒高潮各截一张": one time cannot be "each", unless there are several files
        if times == 1 and re.search(r"各(?![位种])|分别", clause) and len(_FILE.findall(clause)) < 2:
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
        if (
            nz.parse_durations(clause)
            or nz.unread_times(clause)
            or _PLACES.search(clause)
            or _numbers_left(_NUMBERING.sub("", clause), 0)
        ):
            return False
    read = [span for _, span in nz.parse_durations(scope)]
    words = _NUMBERING.sub("", _blank(scope, read))
    return not _numbers_left(words, len(read)) and not _items_left(words, len(read), other_job)
