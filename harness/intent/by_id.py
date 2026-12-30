"""One audio track by its id is taken back or let go of: "音轨 bed 改回去" after a change, "音轨 bed 不改了" of a plan.
Only the Work tells which kind of sound it is, so a change of all the music may have been one of this track too."""

import re

from harness.intent import agreement, answers, rules, take_back
from harness.intent import normalize as nz

_LEAD = r"(?:[那就请先还是把给我,\s]|帮我|麻烦|不对)*"
_END = r"(?:吧|了|啦|就好|就行|好了?|[!\s])*"
_IT = rf"{rules.TRACK_ID.pattern}\s*(?:的?(?:音量|声音|改动|修改|调整))?"
_BACK = r"(?:(?:改|变|调|换|退|弄|恢复|还原)(?:回去|回来)|恢复|还原|(?:恢复|还原|回)(?:到|成)?(?:原样|原状|原来的?(?:样子?|音量)?))"
_OFF = r"(?:撤销掉?|撤回|撤掉|取消掉?)"
_GOES_BACK = [
    re.compile(rf"{_LEAD}{_IT}{_LEAD}(?:{_BACK}|{_OFF}){_END}"),
    re.compile(rf"{_LEAD}(?:{_OFF}|恢复|还原){_IT}{_END}"),
]
_NO_MORE = re.compile(rf"{_LEAD}{_IT}{_LEAD}(?:不要?|不用|别)再?(?:改|调|处理|降|升)了?{_END}")

WHICH_CHANGE = (
    "“音轨 {}”前面改过不止一次，或者跟别的声音一起改过，退回多少我拿不准。请连同数值一起说，比如“音轨 {} 升3dB”。"
)
NOT_CHANGED = "这次对话里没有改过“音轨 {}”。要它变成什么样，请直接说，比如“音轨 {} 升3dB”。"
END_OR_BACK = "“{}”是说就到这里，还是把刚才的改动撤回来？要撤回的话，请说“音轨 {} 改回去”。"


def _named(words, patterns):
    return next((m.group("id") for one in patterns if (m := one.fullmatch(words))), None)


def goes_back(words, turns):
    """``(request, question)`` for "音轨 bed 改回去", ``None`` for other words. ``turns`` as ``undone.asked`` has them."""
    ops = [op for rows in turns for op in rows or ()]
    if track := _named(words, [_NO_MORE]):
        return None, END_OR_BACK.format(words, track)
    if not (track := _named(words, _GOES_BACK)):
        return None
    if rules.of_a_kind({"audio_id": track}) and not any(_of(op) == track for op in ops):
        return None  # "音轨旁白改回去" after "旁白降3dB" is of all the narration
    if None in turns:
        return None, WHICH_CHANGE.format(track, track)
    mine = [op for op in ops if _of(op) == track]
    if any(_may_reach(op, track) for op in ops) or len(mine) > 1:
        return None, WHICH_CHANGE.format(track, track)
    if not mine:
        return None, NOT_CHANGED.format(track, track)
    params = mine[0]["params"]
    back = params.get("gain_db") and answers.request(dict(params, gain_db=-params["gain_db"]))
    return (back, None) if back else (None, WHICH_CHANGE.format(track, track))


def _of(op):
    return (op["params"].get("segment") or {}).get("audio_id")


def _may_reach(op, track):
    segment = op["params"].get("segment") or {}
    if "audio_id" in segment or "speed" in op["params"]:
        return False
    if segment.get("whole") and segment.get("track") == "audio":  # "整体降3dB"
        return True
    of_a_track = segment.get("track") in ("music", "voice") and segment.get("own") is not True
    return of_a_track and rules.may_be(track, segment)  # "音乐降3dB", "第2段旁白降1dB"


def of_a_plan(words, query):
    """``(what is left of the plan, the other words)`` by "音轨 bed 不改了", "" where that was all of it; ``None`` where
    the words let go of no track by its id."""
    clauses = take_back.clauses(nz.spoken(words))
    gone = {clause: track for clause in clauses if (track := _named(clause, [_NO_MORE, *_GOES_BACK]))}
    request, delivery = agreement.apart(query)
    plan = rules.apply(request or query, work_exists=True)
    ops = plan["explicit_ops"]
    left = [op for op in ops if _of(op) not in gone.values()]
    told = answers.said_again(left)
    if not gone or not answers.plain_changes(plan) or any(_may_reach(op, t) for op in ops for t in gone.values()):
        return None
    if None in told or (len(left) == len(ops) and not all(_NO_MORE.fullmatch(clause) for clause in gone)):
        return None  # "音轨 bed 改回去" beside a plan that leaves it alone is about what was done before
    now = agreement.apart(agreement.told_to_go(words))[1]
    rest = [c for c in clauses if c not in gone and not agreement.agrees(c) and not rules.only_delivery(c)]
    return ",".join([*told, *filter(None, [now or delivery])]) if left else "", ",".join(rest)
