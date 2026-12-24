"""What a request says that the template carrying it out would pass over.

A template that makes a new work, or an operation on a file, reads a few things (a length, which moments, a caption's size and colour) and
settles the rest by policy. Nothing later notices words it did not read: each judgment picks from one list, and
the gates check what the plan says. So the words are looked at again here. Every number has to be one that was
read, whatever is known not to be done is asked about, and a clause that says nothing to the template is noted.
"""

import re

from harness.intent import normalize as nz
from harness.intent import rules, task_spec, time_list

_READ = "\0"  # stands for what the template has read, or what describes the material

_SHAPE = r"竖屏|横屏|方屏|竖版|横版|竖着|画幅|画面比例|宽高比|裁[成切剪掉到]|分辨率|帧率"
_SOUND = (
    r"配乐|音乐|bgm|音效|卡点|踩点|配音|旁白|降噪|静音|消音|无声|音量|(?:声音?|音)[^,;]{0,2}[大小轻][一1]?[点些]"
    r"|(?:去掉|删掉|去除|关掉|消掉|消除|不要|没有)(?:原|现场|背景|素材的?|里面的?)*(?:声音|人声|[原音]声|音轨|声|音乐|bgm)"
    r"|[只仅](?:保留|留|要)(?:人声|声音|画面)"
)
_EFFECT = (
    r"转场|[淡渐][入出显隐]|叠化|慢动作|慢放|慢镜头?|升格|快进|加速|倍速|变速|放慢|加快|倒放|回放|重播|定格|特效|滤镜|调色"
    r"|[调提变][亮暗]|黑白|画中画|放大|推近|拉近|变焦|防抖|美颜|马赛克|打码|模糊|倒序|倒叙|打乱|重排|循环|换[成掉]|替换|动图|gif|虚化|留白|先放|排序"
)
_TEXT = r"字幕|标题|片头|片尾|花字|贴纸|水印|logo|封面|弹幕|\b(?:captions?|subtitles?|titles?|watermark)\b"
_ENGLISH = (
    r"\b(?:vertical|portrait|landscape|square|crop(?:ped)?|music|mute[d]?|voice ?over|transitions?|slow[- ]?mo(?:tion)?|fades?"
    r"|reversed?|speed(?: up)?|zoom|filters?|colou?r|only the (?:first|last))\b"
)
_LOOK = (  # how captions look, past their size and one colour
    r"描边|边框|[黑白红黄蓝绿]边|阴影|投影|背景|底[色框板]|[黑白红黄蓝绿]底|蒙版|[加变]?粗体?|斜体|下划线|高亮|卡拉|逐[字词](?!稿)"
    r"|动画|弹出|打字机|透明|渐变|发光|样式|风格|双语|翻译|中英|[英日韩法德俄][文语]|竖排|左(?!右)|(?<!左)右|[一1两2双单每]行|\d+行|换行"
    r"|行距|间距|边距|(?<!底部)(?<!底下)(?<!下方)(?<!顶部)(?<!上方)居中|中间|中央|正中|[上下]移|往[上下]|[高低][一1]?[点些]"
    r"|离[^,;]{0,4}(?:边|底|顶)|[大小][一1]?[点些号]|[大小]字|[更最][大小]|醒目|标点|简体|繁体|关键词|表情"
    r"|字体(?:用|换|改|要|是|选)(?![^,;]{0,6}(?:附件|提供|给|上传|发))|[黑宋楷圆仿隶]体|字号|字体大小|srt|外挂|颜色|标[白黑红黄蓝绿橙紫粉灰]"
    r"|[浅深淡亮暗米][白黑红黄蓝绿橙紫粉灰]|[\u4e00-\u9fff]色"
    r"|\b(?:red|white|yellow|blue|green|black|orange|purple|pink|gr[ae]y|bold|italics?|outlined?|shadows?|background|font"
    r"|bigger|smaller|larger|left|right|cent(?:er|re)(?:ed|d)?|bilingual|translated?|english|chinese)\b"
)
_STRONG = (  # how strong a LUT is, in words that give no value
    r"强度|浓度|力度|透明|opacity|strength|intensity|插值|叠加|[2-9]\d*[遍次]|\0\s*[%遍次]|微微|轻微|稍微|略微|柔和"
    r"|([淡轻弱浅])\1|[淡轻弱浅浓重强][一1]?[点些]"
)
_FILE = (  # what a sound file is written as, or changed by, that extracting it does not do
    r"mp3|aac|m4a|flac|ogg|opus|wma|[左右]边?声道|\d+\s*(?:bit|位)|人声|伴奏|分离|响度|lufs|\b(?:left|right) channel|vocals?"
)
_STILL = (
    r"jpe?g|webp|bmp|tiff?|[方竖横圆][形图]|正方|[左右上下]半|宫格|拼[图成]|局部|黑白|放大|缩小|裁[成切剪掉到]|马赛克|打码"
    r"|[调提变][亮暗]|调色|滤镜|美颜|去(?:掉|除)?(?:字幕|水印|logo|背景)|加上?(?:字幕|水印|标题|文字)"
    r"|翻转|镜像|旋转(?!木马|门|楼梯|餐厅)|倒过来|反过来|对调|[转横竖]过来|转\d+度|模糊|虚化|锐化|抠[图像]|边框|圆角|特效"
    r"|\b(?:cropped|square|vertical|flip(?:ped)?|mirror(?:ed)?|rotated?|upside|blur(?:red)?|sharpen(?:ed)?|gr[ae]yscale)\b"
)
_WISHES = {
    "color-lut-apply": re.compile(
        "|".join([_STRONG, _SHAPE, _SOUND, _EFFECT.replace("|滤镜|调色", "").replace("|换[成掉]", ""), _TEXT])
    ),
    "audio-extract": re.compile("|".join([_FILE, _SOUND, _EFFECT])),
    "frame-extract": re.compile(_STILL),
    "highlights": re.compile("|".join([_SHAPE, _SOUND, _EFFECT, _TEXT, _ENGLISH])),
    "speech-cleanup": re.compile("|".join([_SHAPE, _SOUND, _EFFECT, _TEXT, _ENGLISH])),
    "captions": re.compile("|".join([_SHAPE, _SOUND, _EFFECT, _LOOK, _ENGLISH])),
}
_PART = (
    r"开头|开场|结尾|末尾|片头|片尾|[前后上下][一1]?半|前段|后段|中段|最后(?:[一1几]?[段部]|那)"
    r"|第[一二三四五六七八九十\d]+[节场局盘]|[前后]面的?(?=都?(?:不|别))"
)
_PARTS = {  # words for a part of the source; the plans go over all of it
    "color-lut-apply": re.compile(_PART + r"|[三3]线性|四面体|trilinear|tetrahedral"),  # or a way that is still open
    "highlights": re.compile(  # a place alone may say which moment ("最后的绝杀要有"); with these it is a limit
        r"(?=[^,;。!?]*(?:[只仅]|不要|不用|别|去掉|跳过|略过|除了|之间|以内|范围|[里中]面?[挑选找剪截取]))"
        rf"[^,;。!?]*?(?:{_PART}|中间|前面|后面|最后(?=[的几一1]))"
    ),
    "speech-cleanup": re.compile(_PART),
    "captions": re.compile(
        rf"{_PART}|[只仅](?:要|用)?(?:(?:给|加|标|写|显示)(?!(?:上|个|点)?(?:字幕|这|那|视频|素材)|\s*$)|在|为|有)"
    ),
}
# What a clause says to its template: a clause without any of it did nothing.
_OWN = {
    "color-lut-apply": re.compile(""),  # the rules have read every clause of a request for one operation
    "audio-extract": re.compile(""),
    "frame-extract": re.compile(""),
    "highlights": re.compile(r"高光|集锦|精彩|欢呼|掌声|尖叫|闪[光白]|highlight|响"),
    "speech-cleanup": re.compile(r"精剪|口误|语气词|停顿|[遍重]|废话|卡壳|嗯|啊|说错|口头禅|剪|口播|去掉|干净"),
    "captions": re.compile(r"字幕|逐字稿|文字|字体用|标题|挡|遮|[顶底]部|[上下][方面]|底下|caption|subtitle"),
}
# The clause that names the job: of this one the question quotes only the words it is about.
_JOB = {
    "color-lut-apply": re.compile(""),
    "audio-extract": re.compile(""),
    "frame-extract": re.compile(""),
    "highlights": re.compile(r"高光|集锦|精彩|highlight"),
    "speech-cleanup": re.compile(r"精剪|口播|口误|去掉|剪干净"),
    "captions": re.compile(r"逐字稿|[加配上烧]字幕|(?:add|with) (?:captions?|subtitles?)"),
}
_SAID = re.compile(
    r"保留[原现场]*声音?|谢谢|麻烦|辛苦|帮我|请|导出|成片|保存|视频|素材|片子|[\W\d_]|[吧啊呢了啦呀嘛哦的一就行好可以]|\b(?:please|thanks?)\b"
)

_NO = r"(?:不(?:要|用|需要|必|加|配|带|做|放)|无需|别|没有|\b(?:no|without|don't|do not)\b)"
_TO_ADD = r"(?:再|给我|加[上入]?|配[上]?|放|用|做|有|带|任何|什么|\s)*"
_TURNED_DOWN = re.compile(rf"{_NO}{_TO_ADD}(?:[^,;。!?要加配做换但]{{1,6}}(?:和|或者?|、|跟|与|以?及){_TO_ADD})*$")
_NOT_NEEDED = re.compile(rf"\s*(?:效果|什么的?|就|都|也|先|的)*{_NO}(?:加|配|了|吧|做)*(?=\s*(?:$|[,;。!?]))")

_KIND = r"素材|视频|录像|录屏|片子|原片|采访|访谈|口播|讲解|比赛|球赛|直播|课程"
_SORT = (
    r"(?:[竖横方][屏版]|[英日韩法德俄][文语]|双语|中英|黑白|音乐|\d+(?:[pk位帧]|fps|bit)|(?:[a-z]-?)?log-?\d?|[hs]dr)"
)
_OF_THE_MATERIAL = re.compile(  # "把这段竖屏录像…", "给20分钟的口播…"
    rf"(?:这|那|从|把|给|对|拿|用|原)[^,;。我]{{0,3}}?{_SORT}的?(?={_KIND})"
    r"|\d+(?:\.\d+)?\s*(?:秒钟?|分钟?|小时|个小时)(?:\d+秒)?(?:多|左右)?长?的(?:这|那)?[段条个]?"
    + rf"{_SORT}?(?=[^,;。]{{0,4}}(?:{_KIND}))"
    rf"|(?:{_KIND})(?:有|是|长|1共|总共|时长|大概|差不多)*\d+(?:\.\d+)?\s*(?:秒钟?|分钟?|小时)(?:\d+秒)?"
    rf"|[带有][^,;。有带]{{1,6}}的(?=(?:这|那)?[段条个]?(?:{_KIND}))|[红白黑黄蓝绿]色的?(?=标题|台标|logo|水印)"
)
_NO_VALUE = re.compile(  # numbers that name something, and "1" where it only means "a"
    r"(?<!\d)(?:19|20)\d\d(?!\d|\s*(?:秒|帧|p|px|像素|[x×*]))年?|\d{1,2}月(?:\d{1,2}[日号])?|第?\d+[届季集期]"
    r"|\d+(?:分球|强|人制|连?[杀击])|10分(?=[^\d\s钟之秒左以])|(?:最后|前|第)?[1几\d]+[遍次]"
    r"|(?<![\d第.:])1(?![\d.:]|\s*(?:秒|分|小时|帧|倍|k|p|px|号|像素|%|比|/|到|-|~))"
)
_NUMBER = re.compile(r"[^,;。!?\s\0]{0,3}\d[^,;。!?\0]{0,12}")
_BOUNDS = re.compile(
    rf"(?:前|后|头|从|第)\s*{_READ}|{_READ}\s*(?:以后|之后|后面|以前|之前|前面|开始|起|往后|到|至|-|~)"
)

COLOURS = {
    **{"白": "FFFFFF", "黑": "000000", "红": "FF0000", "黄": "FFFF00", "蓝": "0000FF", "绿": "00FF00"},
    **{"橙": "FFA500", "紫": "800080", "粉": "FFC0CB", "灰": "808080"},
}
_COLOUR = re.compile(
    r"(?<![浅深淡亮暗米大鲜橘明天墨酒玫标])(?P<name>[白黑红黄蓝绿橙紫粉灰])"
    r"(?:(?=字)|色(?=\s*(?:的?\s*(?:字|文字|$|[,;。!?、()])|吧|就|也?可以|[和加配带用])))"
    r"|#(?P<hex>[0-9a-f]{6})(?![0-9a-z])|(?<![0-9a-z#])(?P<bare>(?=\d*[a-f])[0-9a-f]{6})(?![0-9a-z])",
    re.I,
)
_SET_TO = r"(?:就|都|请|再|改|设|调|用|要|换|是|为|成|到|定|大小|[:=的\s])*"
_ABOUT = r"(?!\d|\.\d|/|e[-+]?\d|\s*(?:以[内上下]|到|至|-|~|%|倍|点))"
_SIZE = re.compile(
    rf"(?:字号|字体大小|字的?大小|font ?size){_SET_TO}(?P<size>\d+){_ABOUT}(?:\s*(?:号|px|像素))?"
    rf"|(?:^|(?<=[,;。用成为是要幕字加配上\s]))(?P<number>\d+)\s*(?:号|px|像素)(?=\s*(?:$|[,;。、和]|的?(?:字|[白黑红黄蓝绿橙紫粉灰])))"
)


_OUTLINE = re.compile(  # captions have a thin black one unless it is turned down
    rf"(?:(?<=字)黑边|(?:黑色?的?)?描边)(?:{_SET_TO}(?P<px>\d+){_ABOUT}\s*(?:px|像素)?)?"
)


_OF_THE_OUTLINE = re.compile(r"(?:描边|黑边|边框)[^字]*$")


_LABEL = r"(?:不透明度|强度|浓度|力度|opacity|strength|intensity)"
_DOWN_TO = r"(?:(?:降低?|减[少弱低]?|下调|调低|提高|升高?)(?:到|至|成|为))?"
_POWER = r"(?:e[-+]?\d+)?"
_WHOLE = (
    r"(?<![\d./])(?<!\d,)(?<!\de)(?<!\de[-+])"  # the number starts here, not within "1.5", "1/2", "1,000" or "1e-1"
)
_ENDS = r"(?!\.?\d|[/a-z])"
_STRENGTH = re.compile(
    rf"(?:{_LABEL}{_SET_TO}{_DOWN_TO})?(?:{_WHOLE}(?P<percent>\d*\.?\d+{_POWER})\s*%"
    rf"|{_WHOLE}(?P<tenth>\d)成(?P<more>[半1-9一二三四五六七八九])?"
    rf"|(?P<half>减半|[一1]半|半(?=强度)|\bhalf\b))(?:\s*的?{_LABEL})?"
    rf"|{_LABEL}{_SET_TO}{_DOWN_TO}(?P<after>\d*\.?\d+{_POWER}){_ENDS}(?!\s*(?:(?:到|至|-|~)\s*\d|%|成|倍))"
    rf"|{_WHOLE}(?P<before>\d*\.\d+{_POWER}|\d+e[-+]?\d+)\s*的?{_LABEL}"
    rf"|{_WHOLE}(?P<bare>0\.\d+{_POWER}){_ENDS}(?!\s*(?:到|至|-|~|%|成|倍|秒|分|小时|帧|db))"
)
_MINUS = re.compile(r"(?:负|\b(?:minus|negative))\s*$|[-−–]$")
# Less or more by that much, or up to it; without "强度" also that much of the picture or the source.
_BY = re.compile(r"(?:降低?|减[少弱低]?|下调|调低|弱|提高|增加?|加强?|升高?|多|少|再|\+|\d\s*%?\s*(?:到|至|-|~))\s*$")
_OF_IT = re.compile(r"(?:[前后剩]|(?:素材|视频|画面|片子|时长)的?)\s*$")
_INTERPOLATION = re.compile(
    r"(?:(?P<trilinear>[三3]线性|trilinear)|(?P<tetrahedral>四面体|tetrahedral))(?:\s*(?:插值|interpolation))?"
)
_WAYS = {"trilinear", "tetrahedral"}  # all there are
_RULED_OUT = re.compile(  # said of a value or a way of doing it: "不是三线性", "除了三线性"
    r"(?:不(?:是|想要?|能|可以?|准|许|该|应该?|建议|喜欢|选)|别|勿|禁止?|避免|除了?"
    r"|\b(?:not|never|avoid|except|instead of|rather than))(?:再|要|用|使用|采用|选择?|按|以|with|using|use|\s)*$"
)
_OTHER_THAN = re.compile(r"\s*的?(?:以外|之外|除外)")


def _blank(text, spans):
    for a, b in spans:
        text = text[:a] + _READ * (b - a) + text[b:]
    return text


def _words(spec, names):
    """What the request asks for, without names, limits (checked elsewhere) and what describes the material."""
    text = nz.spoken(spec["query"], names).lower()
    kept = rules.extract_freeze(rules.default_rules(), text)["spans"]
    text = rules._mask(
        text, [s for s in kept if not re.search(r"[只仅]\s*$", text[: s[0]])]
    )  # "只保留人声" drops the rest
    text = rules.REST_KEPT.sub(lambda m: " " * len(m.group(0)), text)
    colours = [m.span() for m in re.finditer(r"(?<![0-9a-z])[0-9a-f]{6}(?![0-9a-z])", text)]
    named = [m.span() for m in time_list._NAME.finditer(text) if m.group(0) not in ("mp3", "m4a")]
    powers = [m.span() for m in re.finditer(r"(?<=\d)e[-+]?\d+(?![0-9a-z])", text)]  # "1e-1" is a number
    return _blank(text, [(a, b) for a, b in named if not any(x <= a and b <= y for x, y in [*colours, *powers])])


def _refused(text, span):
    """Whether the words turn down what stands at ``span``: "不要转场", "转场就不用了"."""
    return bool(_TURNED_DOWN.search(text[: span[0]]) or _NOT_NEEDED.match(text, span[1]))


def _ruled_out(text, span):
    return _refused(text, span) or bool(_RULED_OUT.search(text[: span[0]]) or _OTHER_THAN.match(text, span[1]))


def _colour(match):
    return (match.group("hex") or match.group("bare") or COLOURS[match.group("name")]).upper()


def caption_style(spec, names=()):
    """``{"font_size", "color_rgb", "outline_px", "spans"}`` the words give the captions.

    Two values for one thing give none, and stay to be asked about, and so does one that is only turned down.
    ``outline_px`` is None for an outline of no stated width.
    """
    text, found = _words(spec, names), {"spans": []}
    # "描边不要2px，要4px" is about the outline
    sizes = [m for m in _SIZE.finditer(text) if m.group("size") or not _OF_THE_OUTLINE.search(text[: m.start()])]
    values = {int(m.group("size") or m.group("number")) for m in sizes if not _ruled_out(text, m.span())}
    if len(values) == 1:
        found["font_size"] = values.pop()
        found["spans"] += [m.span() for m in sizes]
    colours = list(_COLOUR.finditer(text))
    wanted = [m for m in colours if not _refused(text, m.span())]
    exact = [m for m in wanted if not m.group("name")]  # "黄色（FFD400）"
    values = {_colour(m) for m in exact or wanted}
    if len(values) == 1:
        found["color_rgb"] = values.pop()
        found["spans"] += [m.span() for m in [*colours, *re.finditer(r"颜色", text)]]
    outlines = [(m, _refused(text, m.span())) for m in _OUTLINE.finditer(text)]
    widths = {0 if refused else m.group("px") and int(m.group("px")) for m, refused in outlines}
    if len(widths) == 1:
        found["outline_px"] = widths.pop()
        found["spans"] += [m.span() for m, _ in outlines]
    return found


def _share(match):
    """The strength a match of ``_STRENGTH`` gives, 1 for all of the LUT; below 0 with a minus."""
    if match.group("half"):
        return 0.5
    if match.group("tenth"):
        more = match.group("more") or "0"  # 七成五 is 75%, 三成半 is 35%
        share = (int(match.group("tenth")) * 10 + int({"半": 5, **nz.CN_DIGITS}.get(more, more))) / 100
    elif match.group("percent"):
        share = round(float(match.group("percent")) / 100, 6)
    else:
        share = float(match.group("after") or match.group("before") or match.group("bare"))
    return -share if _MINUS.search(match.string[: match.start()]) else share


def lut_settings(spec, names=()):
    """``{"strength", "interpolation", "spans"}`` the words give a LUT.

    What they leave open, say two ways or only turn down is missing, and stays to be asked about. Of the two ways to
    interpolate, turning down one asks for the other.
    """
    text, found = _words(spec, names), {"spans": []}
    rows = list(_STRENGTH.finditer(text))
    unclear = [
        m
        for m in rows
        if not m.group("half")
        and (_BY.search(text[: m.start()]) or (not re.match(_LABEL, m.group(0)) and _OF_IT.search(text[: m.start()])))
    ]
    shares = {_share(m) for m in rows if not _ruled_out(text, m.span())}
    if len(shares) == 1 and not unclear:
        found["strength"] = shares.pop()
        found["spans"] += [m.span() for m in rows]
    ways = list(_INTERPOLATION.finditer(text))
    against = {m.lastgroup for m in ways if _ruled_out(text, m.span())}
    wanted = {m.lastgroup for m in ways if not _ruled_out(text, m.span())}
    left = wanted - against if wanted else (_WAYS - against if against else set())
    if len(left) == 1 and not wanted & against:
        found["interpolation"] = left.pop()
        found["spans"] += [m.span() for m in ways]
    return found


def _target(text, seconds):
    """The spans of the length a highlight is to have."""
    named = [span for value, span in task_spec.target_lengths(text) if value == seconds]
    return named or [span for value, span in nz.parse_durations(text) if value == seconds][:1]


def passed_over(spec, template, *, names=(), seconds=None, read=(), default_colour="FFFFFF"):
    """``(asked for and not done, clauses that say nothing to the template)``, both as said.

    ``seconds`` and ``read`` are what the template took from the words. A colour left in them is one turned down:
    "不要白色" is nothing to ask about unless captions have the ``default_colour`` without it.
    """
    text = _words(spec, names)
    text = _blank(text, [*read, *(_target(text, seconds) if seconds else ())])
    text = _blank(text, [m.span() for m in _OF_THE_MATERIAL.finditer(text)])
    bare = _blank(text, [m.span() for m in _NO_VALUE.finditer(text)])
    as_said, missed, silent = nz.spoken(spec["query"], names), [], []
    for clause, start in rules.clauses(text):
        end = start + len(clause)
        wishes = [(m, _refused(text, m.span())) for m in _WISHES[template].finditer(text, start, end)]
        rows = [m for m, refused in wishes if not refused]
        rows += [
            m for m in _COLOUR.finditer(text, start, end) if template == "captions" and _colour(m) == default_colour
        ]
        if template in _PARTS:
            rows += [*_PARTS[template].finditer(text, start, end), *_NUMBER.finditer(bare, start, end)]
        if seconds:  # a length that was read may be a limit after all: "前10秒"
            rows += _BOUNDS.finditer(text, start, end)
        said = as_said[start:end].strip()
        rows = [
            m
            for m in rows
            if not any(o.start() <= m.start() and m.end() <= o.end() and o.span() != m.span() for o in rows)
        ]
        if rows and (_JOB[template].search(clause) or len(said) > 20):
            missed += [as_said[m.start() : m.end()].strip() for m in rows]
        elif rows:
            missed.append(said)
        elif not (wishes or _READ in clause or _OWN[template].search(clause)) and _SAID.sub("", clause):
            silent.append(said)
    return list(dict.fromkeys(missed)), silent


def bounds_the_source(spec, names=(), read=()):
    """What of the words names a part of the source ("前10秒", "10秒到20秒", "开头"), or None."""
    text = _blank(_words(spec, names), read)
    text = _blank(text, [m.span() for m in _OF_THE_MATERIAL.finditer(text)])
    times = [span for _, span in nz.parse_durations(text)] + [m.span() for m in re.finditer(_PART, text)]
    return text[min(a for a, _ in times) : max(b for _, b in times)] if times else None
