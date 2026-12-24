"""The synthetic talks behind E5's speech-edit tasks: word lists with known times.

Each word becomes speech-like syllables (tests/runtime/speech_like.py), so the judge knows exactly
which words a cut kept. Words within a phrase are 90 ms apart, enough room for a word-level cut on
either side; sentence pauses are longer and carry a breath. What each word is for (filler,
hesitation, retake, protected number or negation ...) is in the task definitions, not here.
"""


def _words(prefix, spec):
    """spec: [(text, pause after in ms or None for the 90 ms default, speaker or None)]."""
    out = []
    for n, item in enumerate(spec, 1):
        text, pause, speaker = (item + (None, None))[:3] if isinstance(item, tuple) else (item, None, None)
        word = {'id': f'{prefix}{n}', 'text': text}
        if pause is not None:
            word['pause_ms'] = pause
        if speaker is not None:
            word['speaker'] = speaker
        out.append(word)
    return out


TALKS = {
    # fillers and a stutter: 嗯 (opening filler), 就是 and 那个 (fillers), 我 我 (stutter)
    'fillers': _words(
        'a',
        [
            ('嗯', 300),
            '今天',
            '我们',
            '就是',
            '聊聊',
            '那个',
            '手机',
            '的',
            ('续航', 400),
            '我',
            '我',
            '觉得',
            '它',
            '真的',
            '够用',
        ],
    ),
    # 那个 is a filler; 嗯 before 我不确定 is hesitation and belongs to the meaning
    'hesitation': _words(
        'b', [('那个', 250), '这款', ('耳机', 400), ('嗯', 350), '我', '不', '确定', '它', '能不能', '撑', '一整天']
    ),
    # a first take cut off after 一百, then the full take
    'retake': _words(
        'c', ['这台', '手机', '重', ('一百', 500), '这台', '手机', '重', '187', ('克', 300), '比', '上一代', '轻']
    ),
    # a self-correction: 十个小时 -> 不对 -> 十二个小时
    'correction': _words(
        'd',
        [
            '续航',
            '是',
            '十个',
            ('小时', 250),
            ('不对', 250),
            '是',
            '十二个',
            ('小时', 400),
            '充满',
            '要',
            '四十',
            '分钟',
        ],
    ),
    # claim with a condition and a negation; an example; a conclusion with an approximate number
    'argument': _words(
        'e',
        [
            '如果',
            '你',
            '每天',
            '通勤',
            '超过',
            '两',
            ('小时', 200),
            '这台',
            '就',
            '不',
            '适合',
            ('你', 450),
            '我',
            '上周',
            '坐',
            '高铁',
            '去',
            '上海',
            '就',
            '遇到',
            ('过', 450),
            '大约',
            '五',
            '小时',
            '就',
            '没电',
            '了',
        ],
    ),
    # two complete takes in different tones
    'two-takes': _words('f', ['这个', '功能', '很', ('好用', 600), '这个', '功能', '真的', '太', '好用', '了']),
    # a dialogue between two speakers
    'dialogue': _words(
        'h',
        [
            ('你', None, 'A'),
            ('觉得', None, 'A'),
            ('这台', None, 'A'),
            ('怎么样', 400, 'A'),
            ('我', None, 'B'),
            ('觉得', None, 'B'),
            ('还行', 400, 'B'),
            ('续航', None, 'A'),
            ('呢', 400, 'A'),
            ('一天', None, 'B'),
            ('没问题', None, 'B'),
        ],
    ),
}
