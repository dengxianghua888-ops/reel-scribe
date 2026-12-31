"""Words that agree and ask for nothing new: "可以", "没问题", "就这么改", "行，就用这一版", "looks good".

After a plan they mean "do it"; once the change is made, that the piece may stay as it is. They name no scenario,
whatever a search over the scenarios makes of "没问题".
"""

import re

from harness.intent import normalize as nz
from harness.intent import rules

KEPT_QUESTION = "好，作品保持现在这一版。还要改什么，直接说就行。"
_THIS = r"(?:这(?:个|[1一]?[版份条]|样|么)?|你说的|你的|上面的?|刚才的?|刚刚的?)"
_FINE = r"(?:可以|没问题|没毛病|不错|满意|完美|漂亮|好[看听]|到位|[行好赞棒])"
_AT_ONCE = r"(?:马上|立刻|立即|赶紧|现在)就?(?:[做改]|执行|开始|动手)(?=[吧了啊]?\s*(?:,|$))"
GO = "直接出片"
_NO_ASKING = r"(?:(?:不[用必]|无需|不需要|别)再?(?:问|请示)我?|(?:不[用必]|无需|不需要)再?(?:跟我|找我|让我)?确认)"
# beside a change only: "不要方案了" alone may call the plan off
_NO_PLAN = re.compile(rf"{rules.NO_PLAN.pattern}了?[吧啊]?")
_DROPS = r"(?:(?P<maybe{0}>不要|不用)|放弃|取消|撤销|撤回|撤掉|作废|丢掉|丢开|扔掉|推翻)"
_THE_PLAN = (
    r"(?P<this{0}>(?:这|那|刚才|刚刚|上面|之前|前面|原来|整)+(?:[1一]?[个份套版])?的?)?(?:剪辑|修改)?(?:方案|计划)"
)
_NOT_THE_PLAN = re.compile(
    rf"(?:那么?|就|还是|先|我|把|[,\s])*(?:{_DROPS.format(1)}了?掉?{_THE_PLAN.format(1)}"
    rf"|{_THE_PLAN.format(2)}(?:就|都|先|还是|我|也)*(?:{_DROPS.format(2)}|算))[了吧啊呀啦\s!.]*"
)
_UNITS = re.compile(
    rf"(?:就|先|直接)?[按照]{_THIS}?(?:方案|思路|计划|建议)?(?:[做改来办]|执行)?"
    rf"|{_THIS}?(?:方案|思路|计划|建议){_FINE}"
    rf"|(?:用|要|定|选|就)+这[1一]?(?:版|个)|这[1一]?(?:版|个)(?=[就也都很挺]*{_FINE})"
    rf"|这[样么](?:[做改来办]|{_FINE})?|(?:执行|开始|动手)(?:[做改])?|(?:直接|(?<![\u4e00-\u9fff]))[做改](?=[吧了])|直接[做改](?=\s*(?:,|$))"
    rf"|{_AT_ONCE}|{_NO_ASKING}"
    rf"|{_FINE}|嗯+|对|是的|同意|确认|辛苦|谢谢你?|多谢|感谢"
    r"|(?i:\b(?:ok|okay|yes|yep|sure|great|good|nice|perfect|fine|thanks|thank\s+you|go\s+ahead|do\s+it|love\s+it"
    r"|(?:that\s+|it\s+)?(?:looks|sounds)\s+(?:good|great|fine)|lgtm)\b)"
)
_MANY_THANKS = re.compile("麻烦[你您]?了")
_FILLER = re.compile(
    rf"{_MANY_THANKS.pattern}|[吧啊呀哦呢了的就那很挺真太先也都我你]|非常|直接|觉得|感觉|(?i:\b(?:please|then|now)\b)|[\s,.!~]"
)
_THANKS = re.compile(
    r"(?:(?:多谢|谢谢|感谢)[你您]?|辛苦[你您]?|麻烦[你您]?(?=了)|(?i:thanks|thank\s+you))[了啦啊\s!~.]*"
)
NO = re.compile(r"\s*不了?[吧啊\s]*")
_NO_NEED = re.compile(r"\s*(?:那|就|先)*不(?:用|需要|必)了?[吧啊\s]*")
_OUT_AT_ONCE = re.compile(r"^\s*(?:那|就|你|请)*直接(?:出片|导出|渲染|输出|生成)")
_AS_IT_IS = re.compile(r"\s*就这样[吧啊了\s]*")
_NOT_YET = re.compile(  # "先别执行", "先不要改", "暂时别动"; "先别动手" is known as a way to deliver
    r"\s*(?:你|就|可以|请|也|都)*(?:先|暂时|暂|现在)+(?:别|不(?:要|用|必)?)(?:急着|着急|真的?)?(?:执行|实施|动|[改做剪弄])(?:它|[1一]下|[吧了啊哦哈呀,.!\s])*"
)
WONDERS = re.compile(r"(?:怎么样|如何|行不行|好不好|可不可以|(?:可以|行|好|合适)吗)\s*\??$")


def agrees(words):
    """Whether the words agree and say nothing else."""
    said = nz.spoken(words).strip()
    if not said or len(said) > 30:
        return False
    left = _UNITS.sub("", said)
    return left != said and not _FILLER.sub("", left)


def no_and_yes(words):
    """Whether the words say both, "不,可以" or "不,直接出片"; "不,谢谢", "不,就这样" and "不,导出吧" are a no."""
    parts = [clause for clause, _ in rules.clauses(nz.spoken(words))]
    yes = (agrees(clause) and not thanks(clause) and not _AS_IT_IS.fullmatch(clause) for clause in parts)
    return any(map(NO.fullmatch, parts)) and (any(yes) or any(map(_OUT_AT_ONCE.search, parts)))


def no_need_but_go(words):
    """Whether "不用了" is of the plan and not of the change: "不用了,直接做", with or without thanks."""
    parts = [clause for clause, _ in rules.clauses(nz.spoken(words)) if clause.strip() and not thanks(clause)]
    at_once = [clause for clause in parts if (agrees(clause) and goes_ahead(clause)) or _OUT_AT_ONCE.search(clause)]
    fits = (_NO_NEED.fullmatch(clause) or (agrees(clause) and not _AS_IT_IS.fullmatch(clause)) for clause in parts)
    return len(at_once) > 0 and all(fit or clause in at_once for fit, clause in zip(fits, parts, strict=True))


def thanks(words):
    """Whether words are thanks, which are no yes beside an answer: "第2段不改了,谢谢"."""
    return bool(_THANKS.fullmatch(nz.spoken(words).strip()))


def goes_ahead(words):
    """Whether words that agree also say to do it: "就这么改", and not only "好的"."""
    return bool(re.search(rf"[改做办]|执行|开始|动手|{_NO_ASKING}|(?i:\b(?:go\s+ahead|do\s+it)\b)", nz.spoken(words)))


def without_the_plan(words):
    """Words with "不要这个方案了" as "算了", which calls off a plan that waits; "不用给方案" asks for no plan."""
    said = nz.spoken(words)
    if said != nz.normalize(words):  # with a quoted text it may be what a caption says
        return words
    parts = [clause for clause, _ in rules.clauses(said) if clause.strip()]

    def is_off(clause):
        """Whether it calls off the plan: beside something else "不要方案" may only be for no more of them."""
        found = _NOT_THE_PLAN.fullmatch(clause)
        maybe = found and (found["maybe1"] or found["maybe2"]) and not (found["this1"] or found["this2"])
        return bool(found) and (not maybe or len(parts) == 1)

    out = ["算了" if is_off(clause) else clause for clause in parts]
    return words if out == parts else ",".join(out)


def told_to_go(words):
    """Words with "直接改" as "直接出片", which says of a request how to deliver it: "降5dB,直接改"."""
    said = nz.spoken(words)
    parts = [clause for clause, _ in rules.clauses(said) if clause.strip()]
    if said != nz.normalize(words) or len(parts) < 2:  # with a quoted text it may be what a caption says
        return words
    out = [
        GO if (agrees(clause) and goes_ahead(clause)) or _NO_PLAN.fullmatch(clause.strip()) else clause
        for clause in parts
    ]
    if out == parts:
        return words
    return ",".join(clause for n, clause in enumerate(out) if clause != GO or GO not in out[:n])


def wants_it_out(words):
    """Whether the words only ask for the finished piece: "导出吧", "就这样，出片"."""
    said = _MANY_THANKS.sub("", _UNITS.sub("", nz.spoken(words)))
    return rules.only_delivery(said) and rules.delivery_said(said) == "PRODUCE"


def _waits(clauses):
    """The clauses that hold off what a plan is asked for: "先别执行" beside "先给方案" is not to be done before the yes."""
    how = ",".join(clause for clause in clauses if rules.only_delivery(clause))
    return [clause for clause in clauses if _NOT_YET.fullmatch(clause)] if rules.delivery_said(how) == "PLAN" else []


def only_waits(clauses):
    """Whether the last clause of a request for a plan only holds it off."""
    return bool(clauses) and clauses[-1] in _waits(clauses)


def apart(query):
    """``(the request, its words for how to deliver it)``: "第2段降3dB", "先给方案"; ``(None, "")`` with a quoted text."""
    said = nz.spoken(query)
    if said != nz.normalize(query):
        return None, ""
    clauses = [clause for clause, _ in rules.clauses(said) if clause.strip()]
    waits = _waits(clauses)
    asked = [WONDERS.sub("", clause) for clause in clauses if not rules.only_delivery(clause) and clause not in waits]
    return ",".join(asked) or None, ",".join(clause for clause in clauses if rules.only_delivery(clause))
