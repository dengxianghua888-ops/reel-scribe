"""Words that hold a change back beside a wish to go on: "太吵了，先别改", "再降一点，撤回这次改动", "有点大，不过没关系".

How the piece sounds asks for more of a change only as long as nothing stands beside it but a place, praise, courtesy or
the same wish in other words. "再降一点" asks for it in so many words, so that only a clause that stops the work or takes it back is held
against it: "再降一点，就这样吧" wants that step and no more.
"""

import re

from harness.intent import agreement, answers, further, rules
from harness.intent import normalize as nz
from harness.plan import candidates

STOPPED, FINE, UNREAD, WHERE = "stopped", "fine", "unread", "where"
HELD_QUESTION = (
    "这句里既说了怎么改，又说了先不动或者撤回，作品保持现在这一版。"
    "要接着改，请直接说改哪里、改多少；要退回去，请说“撤回刚才的修改”。"
)
WHERE_QUESTION = "“{}”里说的位置没看懂，作品保持现在这一版。要改哪一处，请和怎么改连起来说，比如“第3段再降2dB”。"
ASIDE_QUESTION = (
    "这句要怎么和方案里的改动合在一起，我没听懂，方案先不变。可以换个说法，比如“第3段再降2dB”；"
    "也可以先说“按方案做”，做完再改别的；不要这个方案了，请说“算了”，再说要改什么。"
)
WHERE_IN_PLAN = (
    "“{}”里说的位置没看懂，方案先不变。要改哪一处，请和怎么改连起来说，比如“第3段再降2dB”；不用改的话，请说“按方案做”。"
)
STILL_WHERE = "“{}”要改的是哪一处？请连起来说，比如“第3段再降2dB”。"
STILL_WHERE_IN_PLAN = "“{}”要改的是哪一处？方案先不变。请连起来说，比如“第3段再降2dB”；不用改的话，请说“按方案做”。"
_LEVEL = re.compile(r"\d\s*(?:db|分贝)", re.I)  # of the sound, whatever is said around it: "应该是5dB"
_HOW_MUCH = re.compile(
    r"(?:[就那再也都请把将要改降升减加提压抬调放多少变高低大小快慢到成为先更想+-]|一起|全部|直接|帮我|给我|声音|音量|速度|往[上下]"
    r"|刚[才刚]|[这那](?:[1一]?[段处个条次边]|里)|它们?|然后|接着|继续|同样|还是|可以|最好|稍微|略微)*"
    r"(?:\d+(?:\.\d+)?\s*(?:倍速?|%)|[大小]声一?[点些]|(?<=[大小高低快慢轻响])一?[点些])"
    r"[吧啊呀了的左右]*(?:就[行好]|就可以)?[吧啊呀了]*"
)

_WISHED = re.compile(  # wherever it stands in a clause
    r"[-+]?\d+(?:\.\d+)?\s*(?:db|分贝|倍速?|%)|[大小高低轻响吵闹快慢弱强降升]|不够|听不[清见到]|不明显|没变化?", re.I
)
_SOMEWHERE = re.compile(
    r"[这那]边|那[头儿里]|有\s*[1一几两]?\s*[个段处句]|有的|几\s*[个段处句]|某|哪|地方|位置|[前后上下左右][面边头]|中间|开头|[结末]尾"
)
_ON_ITS_OWN = re.compile(  # said around a wish, and no word of what it is for
    r"上[1一]?[次版回]|觉得|感觉|好像|似乎|仿佛|明显|确实|实在|其实|几乎|真的|听[着起来去上]*|看[着起来去上]+|现在|目前|[刚才]|[之以]前|原[来先本]"
    r"|声音?|音量|速度|幅度|力度|效果|改动|变化|差不多|差别|区别|[一1]?样|应[该当]|直接|麻烦|继续|希望|最好|稍微?|略微?|为[啥何]"
    r"|特别|非常|十分|有些|反而|过头|下[来去]|合适|[刚正]好|离谱|可怜|受不|(?<!个)别(?![的处段])"
    r"|[把将让给请帮我你的地得了吧啊呀呢嘛哦吗么是不就都也还再更要想会能可那这个段处句里它下上往有没好行嗯太偏过于点些多少调减加提压拉放到成变先停用够谢1一]"
    r"|[比跟和同](?=[之以]前|原[来先]|[刚上])|又|变|需|必须|建议|哎|唉|天[哪啊]?|[怎什啥倒仍依旧比忽时挺蛮偶超极死慌吞疼以]|[\s,.!?~]"
)


_EVERY = re.compile(
    r"(?:是|就)?(?:(?:全部|所有)(?:都[要是改]*)?|全?都[要是改]*)的?[吧啊呀]?"
)  # "全部" to "要改的是哪一处？"
_NO_ANSWER = re.compile(
    r"(?:我?也?不(?:知道|清楚|确定)|随便|随你|都行|你[定看]|你?看着[办来改]|声音|音量|速度)[吧啊呀了的]*"
)
_LEAD = (
    r"(?:但是?|不过|可是|其实|那么?|就|都|也|还是|先|暂时|暂且|请|你|我们?|咱们?|觉得|要不|不如|干脆|帮我|给我|让我|可"
    r"|拜托|麻烦|把|全部?|统统|[,\s])*"
)
_END = r"(?:了|吧|啊|呀|啦|呢|哦|哈|好|就好|就行|[1一]下|先|[!?~.\s])*"
_DOWN_OR_UP = r"(?P<down>[降减压][低小弱慢]?|调[低小])|(?P<up>[升抬]高?|提[高升]|加[大高强快]?|调[高大])"
_WORK = rf"(?:{_DOWN_OR_UP}|改动?|修改|动|调整?|处理|执行|做|弄|搞|剪|渲染|继续|进行)"
_THAT = r"(?:刚才|刚刚|[这那][1一]?[次个处步轮版]?|上[1一]?[次个步版处]|之前|前面|上面|原来|最初|开始|所有|全部|任何|什么)的?"
_CHANGE = rf"(?:{_THAT})*(?:改动|修改|调整|变化|操作|步骤|版本?|样子?|状态|它|东西)?"
_DONT = (  # "先别改了", "别再降了", "不用了", "先不"
    r"(?:不要|不用|不必|不需要|不想|不该|无需|没必要|别|甭|勿|不)(?:再|继续|先|又|去|给我|帮我|急着?)*"
    rf"{_WORK}(?:的|{_CHANGE})|(?:不用|不要|不必|不需要)了|先(?:别|不|不要|不用)|没必要|不折腾"
)
_GO_BACK = r"(?:撤销|撤回|撤掉|取消|还原|恢复|回退|退回|退到|回到|放弃|作废|[改换变调用]回)掉?(?:到|成|为|回|来|去)*"
_TAKE_BACK = (  # "撤回这次改动", "这次改动作废", "不要这个改动了", "恢复原样"
    rf"{_GO_BACK}{_CHANGE}|{_CHANGE}(?:都|全部?|先|就)*(?:{_GO_BACK}|不算数?|不要)|不要{_CHANGE}|回去"
    r"|(?:恢复|回到|保持|维持)?(?:原样|原状|原来的?(?:样子?|版本|状态)?)|(?:保持|维持)(?:现状|现在这?样子?|不变|这样)"
    r"|当我没说过?|(?:我|是)*(?:开玩笑|说着玩|随口[1一]?说|乱说)的?|忽略(?:它|这[条句个])?"
    r"|(?:要|用|喜欢)*(?:回|的|是)*(?:原来|之前|以前|前[1一]|上[1一]?)[的那]*[1一]?[个版](?:的|更|比较|要|还)*好?|(?:原来|之前|以前)的好"
)
_MOMENT = r"(?:再?等(?:[1一]?等|[1一]?下)|稍等|慢着|且慢|(?:停|打住|暂停)(?:[1一]下|下来?|止|手)?)"
_LATER = (  # "我再想想", "先问问别人", "回头再说"
    r"(?:再|去|得|要|还)*(?:想[1一]?想|考虑(?:考虑)?|商量(?:商量)?|问[1一]?[问下][\u4e00-\u9fff]{0,4})"
    r"|(?:回头|以后|之后|待会儿?|等会儿?|过会儿?|晚点|晚些|有空|到时候?|下次|明天|后天|改天)*再(?:说|改|弄|做|调|处理|来)"
    r"|(?:留到)?(?:下次|明天|后天|改天)|(?:先|就)*[放搁]着"
)
_IN_ENGLISH = (
    r"\s*(?:please\s+|ok\s+)?(?:stop(?:\s+(?:it|here|there))?|wait|hold\s+on|never\s*mind|forget\s+it"
    r"|cancel(?:\s+(?:it|that|this))?|(?:undo|revert)(?:\s+(?:it|that|this|the\s+(?:last\s+)?(?:change|edit)s?))?"
    r"|leave\s+it(?:\s+(?:as\s+it\s+is|alone|there))?"
    r"|(?:don'?t|do\s+not)\s+(?:change|touch|do|edit)(?:\s+(?:it|anything|that|this|any\s*more))*)\s*[.!]*\s*"
)
_STOPS = re.compile(
    rf"{_LEAD}(?:{_DONT}|{_TAKE_BACK}|{_MOMENT}|{_LATER}|算|作罢|免|拉倒|到此为止){_END}|{_IN_ENGLISH}", re.IGNORECASE
)
_ONE_MOMENT = re.compile(rf"{_LEAD}{_MOMENT}{_END}|\s*(?:wait|hold\s+on)\s*", re.IGNORECASE)
_IS_GOOD = re.compile(rf"(?:[嗯那,\s]|我?觉得|感觉|听着)*(?:挺|很|这样|现在|整体|总体|已经)*{agreement._FINE}{_END}")
_LETS_BE = re.compile(  # "不过没关系", "可以接受", "就这样吧", "也还行"
    rf"{_LEAD}(?:没关系|没事儿?|没什么|不要紧|不打紧|不碍事|不影响|无所谓|无妨|不至于|问题不大|[不别]管它?|随它|随便|得了"
    r"|保留(?:这样|着)?|(?:这[1一]?[个版])?(?:就|先)?留着"
    r"|(?:还|也|倒|都|就|勉强|基本|完全|可以|能|会)*(?:接受|忍受?|凑合|将就|习惯)"
    r"|(?:就|先|这|暂时)*(?:这样|如此)[就也都还]*(?:行|好|可以|挺好)?|(?:就|先)*到(?:这(?:里|儿)?|此为止)"
    rf"|(?:也|还|倒|都|就|挺|基本|这样|现在|整体|总体|已经)*{agreement._FINE}"
    rf"|(?:it'?s\s+|that'?s\s+)?(?:fine|ok|okay|good\s+enough|no\s+problem)){_END}",
    re.IGNORECASE,
)
_MORE = re.compile(r"再|还|[点些]|\b(?:more|bit|little|\w+er)\b", re.I)
_UP = re.compile(r"[大高响升加提快]|\b(?:louder|faster|quicker)\b", re.I)
_DOWN = re.compile(r"[小低轻弱降减压慢]|\b(?:quieter|softer|slower)\b", re.I)
_LONGEST = 40  # of a clause that may stop or let be
_ASKED_BACK = re.compile(r"[你您]们?(?:觉得|看(?!着)|认为|说)|是不是|[是对]吧|[是对]不对|[是对]吗")


_FOR_NOW = re.compile(rf"{_LEAD}(?:{_DONT}|{_MOMENT}|{_LATER}){_END}")
_IT_IS_DONE = re.compile(rf"{_LEAD}(?:到此为止|(?:不[用要必]|别)(?:再|继续))")  # and no more than that


def takes_back(clause, for_now=True):
    """Whether a clause behind a change takes it back: "算了", "撤回", and ``for_now`` "等一下" and "先别改" as well."""
    if rules.only_delivery(clause) or not _is_all(_STOPS, clause) or _IT_IS_DONE.match(clause):
        return False
    return for_now or not _is_all(_FOR_NOW, clause)


def which_way(clause):
    """Which way a clause wants the sound to go: 1 for "升2dB" and "再大声一点", -1 for "再降2dB", 0 for neither."""
    gains = [op["params"].get("gain_db") for op in rules.apply(clause, work_exists=True)["explicit_ops"]]
    if gains and all(gains):
        return 1 if min(gains) > 0 else -1 if max(gains) < 0 else 0
    return _way_to_go(clause)


def by_what(words, told, changes, understood, polite, praises):
    """What holds back a wish to go on from the change before: ``STOPPED`` for a clause that stops it or takes the
    change back, ``FINE`` for "有点大,不过没关系", ``UNREAD`` where "太吵了" stands beside another matter or is a question,
    ``WHERE`` for a wish without a place beside one that is not ("再降一点,不是第2段"), or ``None``.

    ``told`` are the clauses that ``further.in_words`` read as such wishes. ``understood`` tells whether a clause says
    or asks something that is known, ``polite`` whether it is "帮我弄一下" and asks for nothing of its own, and ``praises``
    whether it is praise. ``changes`` were made before.
    """
    if nz.spoken(words) != nz.normalize(words):  # a quoted text may be what a caption says
        return None
    text = further.plain(nz.normalize(words))
    clauses = [clause for clause, _ in rules.clauses(text) if clause.strip()]
    feels = [clause for clause, _, _ in told if further.only_feels(clause)]
    complaints = [clause for clause, _, _ in told if further.complains(clause)]
    if _may_stay(clauses, complaints, praises):
        return FINE
    if complaints and any(_is_all(_LETS_BE, said) and not _is_all(_IS_GOOD, said) for said in clauses):
        return STOPPED  # "就这样吧,有点大"
    if any(_stops(clause, clauses[:i], clauses[i + 1 :], praises, bool(feels)) for i, clause in enumerate(clauses)):
        return STOPPED
    if any(re.search(rf"{re.escape(clause)}\s*\?", text) for clause in feels):  # "太吵了?" only asks
        return UNREAD
    if _is_unplaced(clauses, told, changes, understood, praises):
        return WHERE
    placed = bool(told) and all(further.names_a_place(now) for _, now, _ in told)
    rest = [clause for clause in clauses if clause not in feels and not (placed and any(candidates.lifts(clause, 1)))]
    return UNREAD if feels and not all(_adds_nothing(clause, polite, praises) for clause in rest) else None


def tells_no_place(words):
    """Whether they agree without a word of what to, or leave it open: "可以" or "随便" to ``WHERE_IN_PLAN``, but not
    "按方案做"."""
    said = [clause for clause, _ in rules.clauses(nz.normalize(words)) if clause.strip()]
    if re.search("方案|计划|思路|建议", words):
        return False
    return bool(said) and all(agreement.agrees(clause) or _NO_ANSWER.fullmatch(clause) for clause in said)


def at_the_place(words, wish, every):
    """ "第2段再小一点" for "第2段" said to ``WHERE_IN_PLAN``, "" when the ``wish`` is not known, ``None`` for other words.

    ``every`` is what "全部" stands for: "每段", "整体", or "" for no answer."""
    said = [clause for clause, _ in rules.clauses(nz.normalize(words)) if clause.strip()]
    said = [every if every and _EVERY.fullmatch(clause) else clause for clause in said]
    whole = [clause for clause in said if answers.ALL_OF_IT.fullmatch(clause)]
    where = whole or [clause for clause in said if further.names_a_place(clause) and further.is_a_place(clause)]
    rest = [clause for clause in said if clause not in where and not rules.COURTESY.fullmatch(clause)]
    if len(where) != 1 or not all(map(agreement.agrees, rest)):
        return None
    request = f"整体{wish}" if whole else further.plain(f"{where[0]},{wish}")
    return ",".join([request, *rest]) if wish else ""


def without_a_place(words, several, goes_on=lambda clause: False):
    """What the words want done when they do not say where, "再降2dB" of "可以,再降2dB,音乐别动", or "".

    After changes at ``several`` places "都再降2dB" is for them all. ``goes_on`` tells what else would go on from the
    changes: "接着还是太大声"."""
    wishes = []
    for clause, _ in rules.clauses(nz.normalize(words)):
        if further.stays(clause):
            continue
        if further.names_a_place(clause) or (several and re.search("都|一起|全", clause)):
            return ""
        if further.is_one(clause) or _LEVEL.search(clause) or _HOW_MUCH.fullmatch(clause.strip()) or goes_on(clause):
            wishes.append(clause.strip())
    return ",".join(wishes)


def is_for_something(clause):
    """Whether a clause is about a place or a thing that it does not call by a name the rules know: "那个地方不对",
    "有1段太吵了", "风声太大了"."""
    if further.names_a_place(clause):
        return False
    wished = _WISHED.sub(" ", clause)
    return bool(_SOMEWHERE.search(clause)) or (wished != clause and bool(_ON_ITS_OWN.sub("", wished)))


def is_unplaced(words, told, changes, understood, praises):
    """Whether what is said of a plan that waits is a wish without a place beside one that is not understood: the plan
    has more than one change to go on from, and a wish for one of them is not for all."""
    if nz.spoken(words) != nz.normalize(words):
        return False
    clauses = [clause for clause, _ in rules.clauses(further.in_short(nz.normalize(words), False)) if clause.strip()]
    return _is_unplaced(clauses, told, changes, understood, praises)


def _is_unplaced(clauses, told, changes, understood, praises):
    if not any(further.is_one(clause) and not further.names_a_place(clause) for clause in clauses):
        return False
    told_where = any(map(further.is_a_place, clauses))
    placed = bool(told) and all(further.names_a_place(now) for _, now, _ in told)
    for clause in clauses:
        if placed and any(candidates.lifts(clause, 1)):  # "第1段可以动了,再大一点" is of that clip
            continue
        if place := further.denied(clause):  # "再降一点,不是第2段"
            unread = not told_where and further.may_touch(place, changes)
        else:
            unread = further.names_a_clip(clause) and not further.is_of_changes(clause, changes, all_too=True)
            unread = further.is_not_clear(clause, changes) or (unread and not _is_known(clause, understood, praises))
        if unread:
            return True
    return False


def _is_all(pattern, clause):
    return pattern.fullmatch(clause) if len(clause) <= _LONGEST else None


def _may_stay(clauses, complaints, praises):
    """Whether the last word on a complaint is that it may stay as it is, or is over: "有点大,就这样吧,谢谢"."""

    def is_fine(clause):
        better = praises(clause) and not further.names_a_place(clause)  # "太吵了,现在好多了"
        return (better or _is_all(_LETS_BE, clause)) and not agreement.WONDERS.search(clause)

    said = [clause for clause in clauses if not rules.COURTESY.fullmatch(clause) and not agreement.thanks(clause)]
    fine = [clause for clause in said if is_fine(clause)]
    return bool(complaints and fine) and said[-1] in fine and all(one in complaints or one in fine for one in said)


def _way_to_go(clause):
    """Which way a clause wants it to go: 1 for "再大声一点", -1 for "再降一点", 0 when it does not say."""
    if further.complains(clause) or not _MORE.search(clause):
        return 0
    return bool(_UP.search(clause)) - bool(_DOWN.search(clause))


def _stops(clause, before, after, praises, feels):
    found = None if rules.only_delivery(clause) else _is_all(_STOPS, clause)  # "再快一点,不用渲染"
    if not found or (before and praises(before[-1]) and further.names_a_place(before[-1])):  # "第2段可以,不用改"
        return False
    if feels:
        return True
    if _is_all(_ONE_MOMENT, clause) and any(_MORE.search(said) for said in after):  # "等等,再小一点"
        return False
    way = -1 if found.group("down") else 1 if found.group("up") else 0
    return not way or not any(_way_to_go(said) == -way for said in before + after)  # "别降了,再大声一点"


def _adds_nothing(clause, polite, praises):
    """Whether a clause beside "太吵了" leaves it at that: "谢谢", "直接改", "第2段", "再小一点", "好多了", "音乐别动"."""
    if _ASKED_BACK.search(clause):
        return False
    known = further.is_one(clause) or praises(clause) or rules.COURTESY.fullmatch(clause) or agreement.agrees(clause)
    return (
        bool(known)
        or rules.only_delivery(clause)
        or further.is_a_place(clause)
        or further.stays(clause)
        or polite(clause)
    )


def _is_known(clause, understood, praises):
    return _adds_nothing(clause, understood, praises) or (
        not _ASKED_BACK.search(clause) and further.is_of_a_place(clause)
    )
