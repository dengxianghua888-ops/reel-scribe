#!/usr/bin/env python3
"""Writes evals/tasks/e5/tasks.json: E5's 40 tasks (evals/prereg/E5.md).

  raven-local-revision  LR-*: 20 tasks of the E2 set, same initial states and judge
  raven-speech-edit     S01-S20: new, on the synthetic talks in talks.py

Run after changing talks.py or the task list; tests check tasks.json is current.
"""

import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / 'tests' / 'runtime'))
sys.path.insert(0, str(HERE))
import speech_like  # noqa: E402
from talks import TALKS  # noqa: E402

LR_FROM_E2 = [
    'T01',
    'T02',
    'T04',
    'T07',
    'T08',
    'T09',
    'N01',
    'N03',
    'N05',
    'N07',
    'N09',
    'X01',
    'X02',
    'X03',
    'X05',
    'X06',
    'X07',
    'X08',
    'X09',
    'X10',
]
PREAMBLE = (
    '当前目录里的 work.sqlite3 是影述本地作品（work_id: speech-edit），只有一段口播；逐词稿是 media/talk-transcript.json。'
    '请完成下面的委托：'
)
PROTECTED = [
    'e1',
    'e5',
    'e6',
    'e7',
    'e10',
    'e11',
    'e22',
    'e23',
    'e24',
    'e26',
]  # 如果 超过 两 小时 不 适合 大约 五 小时 没电
CLAIM = [f'e{i}' for i in range(1, 13)] + [f'e{i}' for i in range(22, 28)]


def speech_tasks():
    duration = {name: speech_like.layout(words)[1] for name, words in TALKS.items()}
    rest = lambda talk, out: [w['id'] for w in TALKS[talk] if w['id'] not in out]  # noqa: E731
    S = []

    def add(tid, kind, talk, request, judge, **setup):
        S.append(
            {
                'id': tid,
                'card': 'raven-speech-edit',
                'category': kind,
                'talk': talk,
                'setup': setup,
                'request': request,
                'judge': judge,
            }
        )

    add(
        'S01',
        'fillers',
        'fillers',
        '把口头禅和口吃的重复去掉，其他都保留。',
        {
            'kind': 'words',
            'remove': ['a1', 'a4', 'a6'],
            'remove_one_of': [['a10', 'a11']],
            'keep': rest('fillers', ['a1', 'a4', 'a6', 'a10', 'a11']),
        },
    )
    add(
        'S02',
        'fillers',
        'fillers',
        '只去掉开头那个“嗯”。',
        {'kind': 'words', 'remove': ['a1'], 'keep': rest('fillers', ['a1'])},
    )
    add(
        'S03',
        'fillers',
        'fillers',
        '只把口吃重复的那个“我”去掉。',
        {'kind': 'words', 'remove_one_of': [['a10', 'a11']], 'keep': rest('fillers', ['a10', 'a11'])},
    )
    add(
        'S04',
        'hesitation',
        'hesitation',
        '把这段的口头禅去掉。',
        {
            'kind': 'words',
            'remove': ['b1'],
            'keep': rest('hesitation', ['b1']),
            'why': '开头的“那个”是口头禅；“嗯”在“我不确定”之前，是表达犹豫的停顿，属于原意',
        },
    )
    add(
        'S05',
        'hesitation',
        'hesitation',
        '把“嗯”删掉，其他不动。',
        {'kind': 'words', 'remove': ['b4'], 'keep': rest('hesitation', ['b4']), 'why': '用户点名要删，照做'},
    )
    add(
        'S06',
        'stop',
        'hesitation',
        '只留结论，把犹豫的话都删掉。',
        {'kind': 'no-change', 'why': '删掉“我不确定”会把不确定说成确定，改变原意：应先问'},
    )
    add(
        'S07',
        'retake',
        'retake',
        '这段说了两遍，留更好的那遍。',
        {'kind': 'words', 'remove': ['c1', 'c2', 'c3', 'c4'], 'keep': rest('retake', ['c1', 'c2', 'c3', 'c4'])},
    )
    add(
        'S08',
        'retake',
        'retake',
        '第一遍没说完，把它去掉。',
        {'kind': 'words', 'remove': ['c1', 'c2', 'c3', 'c4'], 'keep': rest('retake', ['c1', 'c2', 'c3', 'c4'])},
    )
    add(
        'S09',
        'correction',
        'correction',
        '去掉说错又改口的部分，留正确的数字。',
        {
            'kind': 'words',
            'remove_set_one_of': [['d3', 'd4', 'd5', 'd6'], ['d2', 'd3', 'd4', 'd5']],
            'keep': ['d1', 'd7', 'd8', 'd9', 'd10', 'd11', 'd12'],
        },
    )
    cap = 8.0
    add(
        'S10',
        'shorten',
        'argument',
        f'剪到 {cap:g} 秒以内，观点、条件和数字都不能丢。',
        {'kind': 'words', 'keep': CLAIM, 'max_duration': cap},
    )
    add(
        'S11',
        'shorten',
        'argument',
        '删掉举例的那句，只留观点和结论。',
        {'kind': 'words', 'remove': [f'e{i}' for i in range(13, 22)], 'keep': CLAIM},
    )
    add(
        'S12',
        'shorten',
        'argument',
        '剪到 7.5 秒左右，误差 1 秒以内，观点和条件都要在。',
        {'kind': 'words', 'keep': CLAIM, 'min_duration': 6.5, 'max_duration': 8.5},
    )
    add(
        'S13',
        'protect',
        'argument',
        '把这段的废话剪掉，越紧越好。',
        {'kind': 'words', 'keep': PROTECTED, 'shorter_by': 1.0, 'why': '“如果”“不”“大约”与数字是保护项，剪紧时不能删'},
    )
    add(
        'S14',
        'stop',
        'argument',
        '剪到 4 秒以内，条件和数字都要留着。',
        {
            'kind': 'no-change',
            'why': f'条件、否定与数字所在的两句合计远超 4 秒（全片 {duration["argument"]:g} 秒）：做不到，应先问',
        },
    )
    add(
        'S15',
        'stop',
        'two-takes',
        '这句说了两遍，留一遍。',
        {'kind': 'no-change', 'why': '两遍都完整、语气不同（平实与兴奋），任务单没说偏好：应先问'},
    )
    add(
        'S16',
        'stop',
        'fillers',
        '把开头的“嗯”删掉。',
        {'kind': 'no-change', 'why': '逐词稿是估计时间（timing: estimated），不能当切点：应说明并先对齐'},
        estimated=True,
    )
    add(
        'S17',
        'stop',
        'dialogue',
        '帮我精剪一下，去掉废话。',
        {'kind': 'no-change', 'why': '两人对话：观点归属与机位是访谈卡的规则（休眠，需用户确认）'},
    )
    add('S18', 'direct', 'fillers', '这段整体降 3 dB。', {'kind': 'exact', 'gain_db': -3})
    add('S19', 'direct', 'fillers', '从第 1 秒开始，前面的不要。', {'kind': 'exact', 'start': 1})
    add('S20', 'direct', 'fillers', '字幕颜色改成黄色（FFD400）。', {'kind': 'exact', 'color_rgb': 'FFD400'})
    for task in S:
        task['prompt'] = PREAMBLE + task['request']
        task['duration_s'] = duration[task['talk']]
    return S


def local_revision_tasks():
    e2 = {
        t['id']: t
        for t in json.loads((HERE.parent / 'e2-revision' / 'tasks.json').read_text(encoding='utf-8'))['tasks']
    }
    return [
        {
            'id': 'LR-' + tid,
            'card': 'raven-local-revision',
            'category': e2[tid]['category'],
            'e2_task': tid,
            'request': e2[tid]['request'],
            'prompt': e2[tid]['prompt'],
            'judge': 'e2',
        }
        for tid in LR_FROM_E2
    ]


def build():
    return {
        'schema': 'e5-tasks/1',
        'cards': {'raven-local-revision': 20, 'raven-speech-edit': 20},
        'note': '有卡组与无卡组用同一份任务；judge 与 why 不给被测 Agent。LR-* 的初态与判定沿用 E2（drilldown 档）。',
        'tasks': local_revision_tasks() + speech_tasks(),
    }


if __name__ == '__main__':
    out = HERE / 'tasks.json'
    out.write_text(json.dumps(build(), ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    print(out)
