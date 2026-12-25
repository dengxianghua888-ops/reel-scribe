"""Which files the user's words name: the supplied ones, and files nobody supplied.

Only names are read here. What a missing name means (a question, a default) is the caller's to decide.
"""

import re
import unicodedata
from pathlib import Path

from harness.intent import material_brief

FONT_SUFFIXES = (".ttf", ".otf", ".ttc", ".otc")
_SUFFIXES = {s for suffixes in material_brief.EXT_KIND.values() for s in suffixes} | {".json", *FONT_SUFFIXES}
_SUFFIX = "|".join(sorted(s[1:] for s in _SUFFIXES))
# Chinese is written without spaces, so such a name needs quotes or a word like "从" or "换成" before it.
FILE_NAME = re.compile(
    rf"(?:(?<=[“\"「『《])[^”\"」』》]{{1,60}}|(?<=[从把将用给对成为])[\u4e00-\u9fff][\u4e00-\u9fff\w\-]{{0,30}}"
    rf"|(?a:\w)(?a:[\w\-.])*)\.(?:{_SUFFIX})(?![A-Za-z0-9]|\s*格式)",
    re.I,
)
_RESULT = re.compile(  # "存成voice.wav" names what is to be made; "叫voice.wav的那个" a file that is there
    r"(?:(?:[存写剪做生合变转拼]|保存|另存|导出|输出|命名|改名|提取)(?:成|为|到|作)|叫做?|名为|文件名(?:是|用)?)"
    r"\s*[“\"「『《]?[^\s,;，；。]*?\.[A-Za-z0-9]{2,4}(?![A-Za-z0-9]|[”\"」』》]?\s*的)"
    r"|(?i:\b(?:as|saved?\s+to|written?\s+to)\s+(?:(?:a|an|the|new|file|named|called)\s+)*\S+?\.[a-z0-9]{2,4}\b)"
)
_TOO_COMMON = re.compile(r"\d*|音频|视频|声音|录音|原声|素材|画面|片段|音乐|(?i:audio|video|sound|clip|music|file)")
_CHINESE = re.compile(r"[\u4e00-\u9fff\u3000-\u303f\uff00-\uffef“”\"]")


def _composed(text):
    return unicodedata.normalize("NFC", text)


def says(name):
    """The pattern for ``name`` as a whole: "my-voice.wav" does not say "voice.wav"."""
    before = r"(?<![A-Za-z0-9_\-.])" if re.match(r"[A-Za-z0-9_]", name) else ""
    after = r"(?![A-Za-z0-9_]|\.[A-Za-z0-9])" if re.search(r"[A-Za-z0-9_]$", name) else ""
    return re.compile(before + re.escape(name) + after, re.I)


def whole_names(words, names):
    """``(the names the words give in full, the words without them)``."""
    found = []
    for name in sorted(set(names), key=len, reverse=True):  # one name may hold another
        if says(name).search(words):
            found.append(name)
            words = says(name).sub(" ", words)
    return [n for n in dict.fromkeys(names) if n in found], words


def _says_stem(words, stem):
    """Whether the words name a file by ``stem``: "从b截" does, "extract a frame" says nothing about a.mp4."""
    if _TOO_COMMON.fullmatch(stem):
        return False
    for m in says(stem).finditer(words):
        before, after = words[: m.start()].rstrip(), words[m.end() :].lstrip()
        if not re.search(r"[A-Za-z]", stem) or _CHINESE.match(before[-1:]) or _CHINESE.match(after[:1]):
            return True
        if len(stem) > 1 and re.search(r"(?i)(?:^|\b(?:from|of|use|using))$", before):
            return True
    return False


def without(words, names, stems=True):
    """The words without the ``names`` they give in full, and with ``stems`` without the suffix."""
    words = whole_names(_composed(words), [_composed(n) for n in names])[1]
    for stem in sorted({Path(_composed(n)).stem for n in names if stems}, key=len, reverse=True):
        if _says_stem(words, stem):
            words = says(stem).sub(" ", words)
    return words


def read(query, names):
    """``(supplied names the words give, file names they give that nobody supplied)``.

    A whole file name counts first; else the name without its suffix, unless that is an everyday word.
    What a result is to be called is no material.
    """
    as_given = {_composed(n): n for n in names}
    found, rest = whole_names(_RESULT.sub(" ", _composed(query)), list(as_given))
    missing = FILE_NAME.findall(rest)
    if not found:
        rest = FILE_NAME.sub(" ", rest)
        found = [n for n in as_given if _says_stem(rest, Path(n).stem)]
    return [as_given[n] for n in found], missing
