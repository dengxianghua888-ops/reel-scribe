"""A plain edit of what somebody says in the finished work: "把口头禅去掉", "这句说了两遍，留一遍".

Retrieval finds several workflows about equally near to so few words, so the user was asked which kind of work was
meant, or was sent to another kind (evals/reports/E5.md, the recheck). ``settle`` answers for them when the words
name something of the speech (a filler, a slip, a take, a pause, the point made or its condition) and what is cut or
kept of it. A few words may stay unread where a filler, slip or take is named, and next to none where it is only the
point made. A caption, music, a picture, a guest, a product, another version, something to add or a question is a
different request, which stays as retrieval left it.
"""

import re

from . import rules
from .named_change import _KEPT, _WHERE_THINGS_ARE, _WIDER

SPEECH_EDIT = "raven-speech-edit"
RULE = "spoken-words"

_QUOTED = re.compile(r"\"(?:[嗯啊呃额哎]+|那个|这个|就是说?|然后|对吧|我觉得|其实|所以说)\"")
_SPOKEN = (
    r"口头禅|口癖|口吃|结巴|磕磕巴巴|磕巴|卡壳|语气词|填充词|废话|水词|[啰罗][嗦唆]|口误|嘴瓢|[说讲念读]错|改口|重说"
    r"|[说讲念读录]了\s*\d+\s*遍|重复的?(?:话|词|字|句子?)|没[说讲念]完|[说讲念]到1半|犹豫|停顿|气口|换气声?|[喘吸]气声?|呼吸(?:的?声音?)|清嗓子?(?:的?声音?)?"
    rf"|(?:第\s*\d+|最后\d?|[前后上这那]\d?|\d+)\s*遍|[嗯啊呃额]{{2,}}|嗯|呃"
)
_POINT = r"观点|论点|论据|论证|结论|举例|例子|条件|原话|原意"
_LASTS = r"(?:精简|压缩|缩短|剪短|控制|[剪压缩收])(?:到|成|在|进)?\s*\d+(?:\.\d+)?\s*(?:秒钟?|分钟)(?:以内|之内|左右|上下|内)?"
_ACT = re.compile(
    rf"{_LASTS}|删(?:掉|除|了)?|去(?:掉|除|了|干净)|剪(?:掉|了|短|紧|干净)|拿掉|裁掉|切掉|清(?:理|掉|除)(?:干净)?|精剪|缩短|收紧|精简"
    r"|不要(?=了?$)|只要(?=[前后最第这那])|(?:只|就)?留(?!着|下|$)"
)
_OF_SPEECH, _OF_THE_POINT = re.compile(_SPOKEN), re.compile(_POINT)
_UNREAD = 4  # characters of a clause that may stay unread beside a filler, a slip or a take ("太久", "一样的话")
# "说错的弹幕", "第1遍彩排", "结论页": the unread word is what is to go, and the speech only tells which one
_NAMES_IT = re.compile(rf"(?:的|{_SPOKEN}|{_POINT})\s*(?:[那这]\d?个?)?$")
# Something else than the words that were said, or something to be made of them or put in their place
_OTHER = re.compile(
    r"第\s*\d+\s*[段条句个集]|字幕|标题|花字|贴纸|文案|卡片|封面|摘要|音乐|配乐|(?i:bgm)|歌|音效|噪|背景|配音|旁白|画面|镜头|空镜|图|转场|特效|动画|片[头尾]"
    r"|主持|嘉宾|采访|访谈|对话|问答|会议|课程|教程|讲师|老师|客户|两个?人|抢话|步骤|操作|黑[屏场]|卡顿|产品|商品|卖点|价格|高潮|故事|解说"
    r"|语速|速度|倍速|音量|[大小]声|声调|静音|消音|打码|加[上个入速]|插入|放[到大]|[换改做变剪写配]成|替换|换[掉个上]|调[大小高低]|导出|发[到布]"
)
_STAYS = r"(?:别|不能|不要|不许)(?:丢|少|漏)掉?|(?:都|也|全)?(?:要|得)(?:留着?|保留|在)|都?(?:留[着下]|保留|不丢|还在)"
_AROUND = (
    r"开头|结尾|中间|前面|后面|全[片程篇]|整\d?[段条句个]|所有|全部|每\d?[句段个处]|这\d?[段句条个些]|那\d?[段句条个些]|那?几[下处句个]"
    r"|同1句|口播|讲话|说话|录音|原声|人声|片子|视频|里面?|之间|半?句子?|话|这个?[字词]|[1一]样|相同|地方|部分|内容|数字|数据|重点|意思|重复|[说讲念读录举](?:的|过|得)?|核心|主要|关键|从?正题(?:开始|说起)?"
    r"|误差\s*\d+(?:\.\d+)?\s*秒(?:以内|之内|内)?|(?:半|\d+(?:\.\d+)?)\s*秒|越紧越好|[太过][长久多重大响]|长|多余|明显|[更最]?(?:好|顺|完整)|正确|[说讲念]对|对|其他|别的|剩下"
)
_BETWEEN = (
    r"麻烦你?|请|能不能|可不可以|可以|想要?|帮我|给我|把|给|将|它们?|我|只|就|先|再|都|全|也|又|要|从|[一\d]?(?:点儿?|些|下)|[的地得了吧呗啊呢和与跟或及]|还有|以及"
    r"|\"[^\",]{1,4}\"|[\s\"、。.!！~]"
)
_KNOWN = re.compile("|".join((_ACT.pattern, _SPOKEN, _POINT, _STAYS, _AROUND, _BETWEEN)))
_ASKS_BACK = re.compile(r"[?？吗]|要不要|是不是|有没有|会不会|该不该|什么|哪|怎么|为何|多[长少久]")


def _unread(clause):
    """What is left of the clause without the words that are known, or ``None`` when that is what it is about."""
    left, at = "", 0
    for m in [*_KNOWN.finditer(clause), None]:
        gap = clause[at : m.start() if m else len(clause)]
        if gap and _NAMES_IT.search(clause[:at]):
            return None
        left, at = left + gap, m.end() if m else at
    return left


def _about_speech(normalized):
    """Whether the words ask for a cut of the speech and for nothing else."""
    speech = point = act = False
    left = 0
    normalized = _QUOTED.sub("语气词", normalized).replace("只保留", "只留")  # a quoted "然后" begins no clause
    for clause, _ in rules.clauses(rules.joined_exception(normalized)):
        if _WHERE_THINGS_ARE.search(clause):
            continue
        clause = re.sub(r"^.*[:：]", "", clause)  # "请完成委托:把口头禅去掉"
        acts, unread = bool(_ACT.search(_KEPT.sub(" ", clause))), _unread(clause)
        if unread != "" and not acts and _KEPT.search(clause):
            continue  # "音乐不要动"
        if unread is None or _OTHER.search(clause) or _WIDER.search(unread):
            return False
        of_speech, of_the_point = bool(_OF_SPEECH.search(clause)), bool(_OF_THE_POINT.search(clause))
        if unread and not (acts or of_speech or of_the_point):
            return False  # "再调个色": something else is asked for beside the cut
        speech, point, act = speech or of_speech, point or of_the_point, act or acts
        left = max(left, len(unread))
    return act and (left <= _UNREAD if speech else point and left <= 1)


def settle(decision, r1, *, work_exists):
    """``decision``, or the route to a speech edit when the words ask for nothing but that."""
    open_ = decision["kind"] in ("route", "disambiguate") or decision.get("missing") == ["scenario"]
    if not work_exists or not open_ or r1["ask"] or r1["delivery_mode"] not in ("REVISION", "PLAN"):
        return decision
    if _ASKS_BACK.search(r1["normalized"]) or not _about_speech(r1["normalized"]):
        return decision
    return {"kind": "route", "capability": SPEECH_EDIT, "rule": RULE}
