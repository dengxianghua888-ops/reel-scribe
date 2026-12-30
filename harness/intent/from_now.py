"""Words after "不对" that are said of the work as it is now: "不对，再降2dB" and "不，降多了" after "第2段降3dB".

"不对，降2dB" puts 2 dB in the place of the 3, counted from what there was before that change. "再降2dB" and "降多了" can
only be meant on top of it, so they go on from the change as they do without the "不对".
"""

import re

from harness.intent import further, rules
from harness.intent import normalize as nz

GOES_ON, OPEN = "goes on", "open"
OPEN_QUESTION = (
    "“{}”是在刚才那一处的基础上接着改，还是把那一处换成这个数？"
    "接着改请只说“{}”；要换的话，请说“不对”再加上改成多少，比如“不对，降2dB”。"
)
_MORE = re.compile(r"(?:再|还要?|继续)+(?:往[下上])?(?:[降升减加提压抬调]|[大小高低快慢轻响])")
_MISSPOKE = re.compile(r"\s*(?:我|你|刚才?|刚刚|是|\s)*(?:[说讲打写记]错|口误)")
_INSTEAD = re.compile(r"\s*(?:应该)?(?:是|改成|换成)")  # "说错了,是第3段再降1dB"


def read(words, rest, told, changes, before):
    """What the ``rest`` of a correction is: ``GOES_ON`` from the changes before it, ``OPEN`` when it may as well stand for
    them, or ``None`` when it is not of the work as it is now.

    ``told`` are the clauses that ``further.in_words`` read as wishes to go on; ``before`` is what asked for the changes.
    "说错了,再降2dB" may put right what was said, and so may "不对,再降2dB" after "再降1dB".
    """
    clauses = [clause for clause, _ in rules.clauses(nz.normalize(rest)) if _MORE.search(clause)]
    wishes = [clause for clause, _, _ in told]
    if not changes or not (clauses or wishes) or _INSTEAD.match(rest) or any(map(further.only_feels, wishes)):
        return None
    if not all(further.is_of_changes(clause, changes) for clause in {*clauses, *wishes}):
        return None
    counted = any(re.search(r"\d\s*(?i:db)|倍", clause) for clause in clauses)
    return OPEN if counted and (_MISSPOKE.match(words) or _MORE.search(nz.normalize(before))) else GOES_ON
