"""R1.4 entry slimming: the v2 entry's resident budget, its consistency with the tool groups,
the E3 ungated variant, and the card index that replaces reading router.md whole.
"""

import csv
import json
from pathlib import Path
import re
import sys

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'runtime'))
import card_index  # noqa: E402
import tool_groups  # noqa: E402
import write_channel  # noqa: E402

ENTRY = ROOT / 'skills-v2' / 'editing-skill-library' / 'SKILL.md'
UNGATED = ROOT / 'evals' / 'variants' / 'entry-ungated' / 'SKILL.md'
CURRENT = ROOT / 'skills' / 'editing-skill-library' / 'SKILL.md'
BUDGET = 3000  # chapter 03 §五: resident hard rules 1,500-3,000 tokens


def read(path):
    return path.read_text(encoding='utf-8')


@pytest.mark.parametrize('path', [ENTRY, UNGATED], ids=['gated', 'ungated'])
def test_resident_entry_stays_within_budget(path):
    assert card_index.estimate_tokens(read(path)) <= BUDGET
    text = read(path)
    assert 'router.md' not in text and 'skills.json' not in text, 'the v2 entry must not ask for whole-file reads'


def test_estimate_is_on_the_high_side():
    assert card_index.estimate_tokens('剪辑') == 4 and card_index.estimate_tokens('abcdefgh') == 3
    resident_now = sum(
        card_index.estimate_tokens(read(ROOT / p))
        for p in ('skills/editing-skill-library/SKILL.md', 'registry/router.md', 'registry/skills.json')
    )
    assert resident_now > 8 * card_index.estimate_tokens(read(ENTRY))


def test_entry_is_a_drop_in_replacement_and_names_real_tools():
    head = lambda text: re.search(r'^name: (.+)$', text, re.M).group(1)  # noqa: E731
    assert head(read(ENTRY)) == head(read(CURRENT))
    text = read(ENTRY)
    named = set(re.findall(r'`([a-z]+_[a-z_]+)`', text)) - {'work_id', 'edit_id'} - set(write_channel.PARAMS)
    listed = {s['name'] for s in tool_groups.listed_specs('drilldown')}
    assert named <= listed | {'run_operation'}, named - listed
    assert {'describe', 'invoke'} <= listed
    ops = re.search(r'`edit_apply` 的 `op`：(.+?)。', text).group(1)
    compiled = set(write_channel.PARAMS) - set(write_channel.NOT_YET)
    assert set(re.findall(r'`([a-z_]+)`', ops)) == compiled
    active = set(re.findall(r'`(raven-[a-z-]+)`（', text.split('当前活跃场景')[1]))
    assert active == {k for k, v in card_index.SCENARIO_STATUS.items() if v == 'active'}


def test_ungated_variant_differs_only_in_the_gate_step():
    strip = lambda text: re.sub(r'<!-- gate -->.*?<!-- /gate -->', '', text, flags=re.S)  # noqa: E731
    assert read(ENTRY) != read(UNGATED)
    assert strip(read(ENTRY)) == strip(read(UNGATED))


def test_every_entry_becomes_a_card_with_its_router_notes():
    registry = json.loads(read(ROOT / 'registry' / 'skills.json'))
    index = card_index.build(ROOT)
    assert set(index['cards']) == {row['id'] for row in registry['entries']}
    router_named = [n for c in index['cards'].values() for n in c['notes'] if n['section'].startswith('router.md')]
    assert len(router_named) >= 100
    assert index['cards']['raven-local-revision']['scenario_status'] == 'active'
    assert index['cards']['raven-interview-multicam']['scenario_status'] == 'dormant'
    # Ids written without backticks are found too.
    assert any(
        'video-reframe' in n['text']
        for n in index['cards']['video-reframe']['notes']
        if n['section'].startswith('router.md')
    )


OBVIOUS = [  # sanity only; recall is measured by E3 on the held-out test split
    ('把第 3 个片段的音量降 3 dB。', 'timeline-patch'),
    ('截一张 00:01:12.5 的画面，存成 PNG。', 'frame-extract'),
    ('看一下这个 MP4 的分辨率、帧率和时长。', 'media-inspect'),
    ('口播剪紧一点，去掉重复的句子', 'raven-speech-edit'),
    ('把最后那个拥抱换掉，音乐和前面都别动', 'raven-local-revision'),
    ('把访谈剪成 3 分钟精华，保留观点归属', 'raven-interview-multicam'),
    ('给这段视频加中英双语字幕', 'raven-localization'),
    ('把这部电影做成 5 分钟解说', 'raven-film-recap'),
    ('这个片段 0.5 倍慢放', 'timeline-patch'),
    ('苹果 Log 素材转成正常颜色', 'color-log-transform'),
    ('把竖版裁成 9:16', 'video-reframe'),
    ('字幕改成 42 号白色', 'caption-burn'),
    ('背景音乐再压低 6 dB', 'audio-mix'),
    ('把之前那次修改撤掉', 'raven-local-revision'),
    ('这条测评出三个不同风格', 'raven-reference-style'),
]


def test_obvious_requests_find_their_card_in_the_top_three():
    hits = [want in [c['id'] for c in card_index.search(query, ROOT, k=3)['candidates']] for query, want in OBVIOUS]
    assert sum(hits) >= len(OBVIOUS) - 2, [q for (q, _), h in zip(OBVIOUS, hits, strict=True) if not h]


def test_search_returns_hits_only_and_bounds_k():
    result = card_index.search('把最后那个拥抱换掉，音乐和前面都别动', ROOT, k=3)
    assert len(result['candidates']) == 3 and 'Open a card in full' in result['gate']
    for candidate in result['candidates']:
        assert len(candidate['hits']) <= 2 and all(len(h['text']) <= 241 for h in candidate['hits'])
        assert (ROOT / candidate['entry']).is_file()
    for bad in (2, 8):
        with pytest.raises(ValueError, match='K_OUT_OF_RANGE'):
            card_index.search('降 3 dB', ROOT, k=bad)
    session = tool_groups.Session(workspace=ROOT)
    found = tool_groups.call(session, 'composite', 'guide_search', {'query': '口播剪紧一点', 'k': 3})
    assert found['candidates'][0]['id'] == 'raven-speech-edit'
    with pytest.raises(tool_groups.ToolError, match='ARGUMENTS_INVALID'):
        tool_groups.call(session, 'composite', 'guide_search', {'k': 3})


def test_dev_set_evaluation_reads_annotation_sheets(tmp_path):
    cases = [json.loads(line) for line in read(ROOT / 'evals' / 'query-cases.jsonl').splitlines()][:3]
    sheet = tmp_path / 'sheet.csv'
    with open(sheet, 'w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=['id', 'scenario', 'skills'])
        writer.writeheader()
        writer.writerow({'id': cases[0]['id'], 'scenario': 'atomic-only', 'skills': 'timeline-patch'})
        writer.writerow({'id': cases[1]['id'], 'scenario': 'atomic-only', 'skills': 'frame-extract'})
        writer.writerow({'id': cases[2]['id'], 'scenario': 'none', 'skills': ''})
    result = card_index.evaluate(sheet, root=ROOT)
    assert result['cases'] == 2 and result['recall']['@3'] == 1.0
    assert set(result['by_category']) == {cases[0]['category']}


CARDS = {
    'raven-speech-edit': ROOT / 'skills-v2' / 'cards' / 'raven-speech-edit' / 'SKILL.md',
    'raven-local-revision': ROOT / 'skills-v2' / 'cards' / 'raven-local-revision' / 'SKILL.md',
}


def test_v2_cards_cover_exactly_the_active_scenarios():
    assert set(CARDS) == {k for k, v in card_index.SCENARIO_STATUS.items() if v == 'active'}


@pytest.mark.parametrize('card_id', sorted(CARDS))
def test_v2_card_shape(card_id):
    text = read(CARDS[card_id])
    body = re.sub(r'^---\n.*?\n---\n', '', text, flags=re.S)
    assert 6000 <= len(body.encode('utf-8')) <= 10000, len(body.encode('utf-8'))  # R1.5: 6-10 KB
    assert re.search(r'^name: (.+)$', text, re.M).group(1) == card_id
    current = read(ROOT / 'workflows' / card_id / 'SKILL.md')
    assert re.search(r'^name: (.+)$', current, re.M).group(1) == card_id, 'drop-in replacement'
    for heading in ('## 什么时候用，什么时候不用', '## 退出条件', '## 反例：不要这样做'):
        assert heading in body, heading
    exits = body.split('## 退出条件')[1].split('\n## ')[0]
    assert '可以说完成' in exits and '停下来问用户' in exits and '离开本卡' in exits
    assert len(re.findall(r'^- ', body.split('## 反例：不要这样做')[1].split('\n## ')[0], re.M)) >= 6
    for link in re.findall(r'\]\(([^)#]+)', text):
        assert (CARDS[card_id].parent / link).resolve().is_file(), link
    receipt_fields = {'work_id', 'edit_id', 'word_id', 'actual_diff'}
    receipt_fields |= {name for required, optional, _ in write_channel.PARAMS.values() for name in required + optional}
    tools = set(re.findall(r'`([a-z]+_[a-z_]+)`', text)) - set(write_channel.PARAMS) - receipt_fields
    tools -= {'speech-plan-compile'}
    listed = {s['name'] for s in tool_groups.listed_specs('drilldown')} | set(tool_groups.OPS)
    assert tools <= listed, tools - listed
    ops = set(re.findall(r'`([a-z_]+)`', text)) & set(write_channel.PARAMS)
    pending = ops & set(write_channel.NOT_YET)
    assert pending <= {'trim_words', 'restore_words'}, pending
    if pending:
        assert '尚未接入写入通道' in body, 'a card naming an uncompiled op must say so'
    for other in re.findall(r'`(raven-[a-z-]+)`', body):
        assert other in card_index.build(ROOT)['cards'], other
