"""Text put together from the words of a transcript, and how much room and reading time it takes.

A recogniser writes a word as ``Hello`` or as `` Hello``; Chinese ones write a character or two at a time. Joined
as they are, the first kind loses its spaces. A line of captions is measured in full-width characters: a letter,
a digit or a space takes about half of one.
"""

import re
import unicodedata

_UNSPACED = re.compile(  # Chinese, Japanese, Thai, Lao, Burmese and Khmer write no spaces between words
    r'[\u0e00-\u0eff\u1000-\u109f\u1780-\u17ff\u3000-\u30ff\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\uff00-\uffef]'
)
_UNSPACED_LANGUAGE = re.compile(r'(?:zh|yue|cmn|ja|th|lo|my|km)(?:$|[-_])', re.I)
_OPENS = re.compile(r'(?:[(\[{“‘«¿¡#$@/\\-]|^.{1,3}[\'’])$')  # "(", "#", "state-", "l'"
_CLOSES = re.compile(r"[,.;:!?%…)\]}”»/\\]|[-_](?=\w)|n?['’](?:s|t|re|ve|ll|d|m|em)\b", re.I)
_WIDE_MARKS = '“”‘’…—'  # as wide as a Chinese character in the fonts that have both


def joiner(words, language=''):
    """A function that joins some of ``words`` (rows of one transcript) into the text they stand for."""
    texts = [w['text'] for w in words]
    spelled = sum(t != t.strip() for t in texts) * 2 > len(texts)  # the words bring their own spaces
    unspaced = _UNSPACED_LANGUAGE.match(language) or sum(bool(_UNSPACED.search(t)) for t in texts) * 2 > len(texts)

    def between(left, right):
        if left != left.rstrip() or right != right.lstrip():
            return ' '
        if spelled or _UNSPACED.match(left[-1]) or _UNSPACED.match(right):
            return ''
        if unspaced:  # "machine", "learning" within Chinese; "A", "I" and "GPT", "4" are one word
            apart = left[-1].isalpha() and right[0].isalpha() and max(len(left), len(right)) > 1
            return ' ' if apart else ''
        return '' if (_OPENS.search(left) and left != '-') or _CLOSES.match(right) else ' '

    def join(some):
        out, last = '', ''
        for text in (w['text'] for w in some):
            out += (between(last, text) if last else '') + text.strip()
            last = text
        return out

    return join


def width(text):
    """How many full-width characters ``text`` is as long as."""
    return sum(1 if unicodedata.east_asian_width(c) in 'WF' or c in _WIDE_MARKS else 0.5 for c in text)


def spoken(text):
    """What is said of ``text``: without punctuation and case, one space where something was left out."""
    kept = (c if unicodedata.category(c)[0] not in 'PSZC' else ' ' for c in text)
    return ' '.join(''.join(kept).split()).casefold()


def nothing_but(phrases):
    """A test of whether a text says only some of ``phrases``, however it is split into words or punctuated."""
    listed = sorted(filter(None, map(spoken, phrases)), key=len, reverse=True)
    if not listed:
        return lambda text: False
    # a phrase in letters starts a word: "so me" are two of them, "some" is not
    only = re.compile(rf'(?:\s*(?<![a-z0-9])(?:{"|".join(map(re.escape, listed))}))+')
    return lambda text: only.fullmatch(spoken(text)) is not None
