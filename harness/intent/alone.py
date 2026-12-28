"""Whether a change of speed is wanted for only the picture or only the sound of a clip, which has one speed for both.

The plan compiler asks then. ``rules`` notes it with the place, so that a request that is said again after an answer
("第2段画面单独改成1.5倍速") still asks for no more than the user did.
"""

import re

SOUND = r"(?:人声|原声|对白|旁白|解说|口播|声音|音频|(?i:\b(?:voice|sound|audio)))"
PICTURE = r"(?:画面|影像|图像)"
_ITS_SPEED = r"(?:的?(?:播放)?(?:速度|语速|倍速))?(?:也|都|再|稍微|稍|单独|给我|要|能|可以|\s)*"
_FASTER = r"(?:加速|减速|加快|放慢|提速|变速|快进|调快|调慢|变快|变慢)"
_GETS_A_SPEED = (  # "人声改成1.5倍", "声音的速度再快点"; not "人声太慢了，改成1.5倍速": that is about the whole segment
    rf"{_ITS_SPEED}(?:(?:改|调|设|变|用|以|按|{_FASTER}|(?i:to|at|play))?(?:成|为|到|至)?\s*\d+(?:\.\d+)?\s*(?:倍|[x×])"
    rf"|(?:{_FASTER}|[快慢](?:一|1)?[点些])(?!了))"
)
_SOUND_RETIMED = re.compile(rf"{SOUND}{_GETS_A_SPEED}|(?i:\b(?:speed|slow)\b[^,;.!?]{{0,16}}\b(?:voice|sound|audio)\b)")
_WITH_PICTURE = re.compile(
    rf"(?:画面|视频|镜头|整段)[^,;.!?]{{0,6}}{SOUND}{_ITS_SPEED}|[连同]画面|画面(?:也|一起|同步)"
)
# Not "一只猫的画面", "灯光画面".
ONLY = (
    r"(?:(?<![一二两三四五六七八九十几每这那半不\d])[只仅]|(?<![灯阳日月逆背侧闪曝])光(?=[把将让给改调动变第画])|单独)"
)
_PICTURE_RETIMED = re.compile(
    rf"{ONLY}[^,;.!?换留删剪裁]{{0,20}}?(?:{PICTURE}{_GETS_A_SPEED}|{_FASTER}[^,;.!?]{{0,10}}?{PICTURE})"
    rf"|{PICTURE}\s*(?:单独|自己){_GETS_A_SPEED}"
)
PICTURE_ONLY = re.compile(  # said beside the speed: "第一段改成1.5倍速，只变画面"
    rf"(?:^|[,;.!?])\s*(?:但|就)?{ONLY}(?:[是要让]|[改变动调]的?)?{PICTURE}(?:[改变动]|就?[行好])?\s*(?:$|[,;.!?])"
    r"|(?i:\b(?:only|just)\s+(?:the\s+)?(?:picture|visuals?|image)\b|\b(?:picture|visuals?|image)\s+only\b)"
)
_SOUND_KEEPS_ITS_SPEED = re.compile(  # "声音保持原速", "人声别变速"; "声音不变" is frozen by the intent rules
    rf"{SOUND}(?:的?(?:速度|语速))?(?:还是|还|仍然?|依然|就|要)?(?:保持|维持|用|按)?"
    r"(?:原速|原来的?(?:速度|语速|倍速)|正常(?:速度|语速|倍速))"
    rf"|{SOUND}的?(?:速度|语速)不变|{SOUND}(?!不变)[不别][要用能]?(?:跟着|变速|加速|减速|加快|放慢)|[不别][要能]?影响{SOUND}"
)
_ANY_SPEED = re.compile(rf"\d\s*(?:倍|[x×])|{_FASTER}|(?i:\b(?:speed|slow|faster|slower)\b)")
WITH_SOUND = re.compile(
    rf"{SOUND}(?:也|都|跟着|跟随|随着|一起|同步|一并)(?!不|别|保持)|(?<!不)[连带含][同着上]?{SOUND}"
    rf"|{SOUND}[^,;.!?]{{0,3}}{PICTURE}|{PICTURE}\s*(?:和|跟|与|及|、|以及|加)\s*{SOUND}"
)
_CALLED = {"picture": "画面单独", "sound": "声音单独", "both": ""}


def sound(words):
    """Whether the words want only the sound faster or slower: "第1段的声音改成1.5倍速"."""
    return bool(_SOUND_RETIMED.search(words)) and not _WITH_PICTURE.search(words)


def picture(words):
    """Whether they want only the picture faster or slower: "只把画面改成1.5倍速"."""
    beside = PICTURE_ONLY.search(words) or _SOUND_KEEPS_ITS_SPEED.search(words)
    alone = _PICTURE_RETIMED.search(words) or (beside and _ANY_SPEED.search(words))
    return bool(alone) and not WITH_SOUND.search(words)


def noted(segment, words):
    """The segment of a change of speed with what of it is meant, where its track does not tell."""
    voice = segment.get("track") == "voice"
    if sound(words):
        return segment if voice else dict(segment, alone="sound")
    if picture(words):
        return dict(segment, alone="picture")
    return dict(segment, alone="both") if voice else segment  # "人声太慢了,第2段改成1.5倍速"


def called(segment):
    """What a segment is about, as words that are read back as the same: "画面单独"; ``None`` when its track tells."""
    return _CALLED.get(segment.get("alone"))
