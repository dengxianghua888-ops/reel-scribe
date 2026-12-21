"""A6: replies generated from reports pass; every injected over-claim is caught (roadmap batch 5)."""

import copy

import pytest

import synthetic_media  # noqa: F401  (puts runtime/ on the path)
import acceptance


def report(a5_status='passed'):
    gates = {
        name: {'gate': name, 'status': 'passed', 'checks': [{'id': name.lower(), 'status': 'passed'}]}
        for name in ('A0', 'A1', 'A3', 'A4')
    }
    gates['A2'] = {
        'gate': 'A2',
        'status': 'passed',
        'checks': [{'id': 'a2.duration', 'status': 'passed', 'found': 12.48, 'expected': 12.48, 'tolerance': 0.04}],
    }
    rows = [
        {'id': 'a5.cut-in-word', 'status': 'passed'},
        {'id': 'a5.flash-frames', 'status': 'passed'},
        {'id': 'a5.loudness', 'status': 'passed', 'integrated_lufs': -16.2, 'target_lufs': -16.0},
        {'id': 'a5.av-offset', 'status': 'not_run', 'reason': 'no clip long enough'},
        {'id': 'a5.cut-clicks', 'status': 'observation', 'turned_down': True},
    ]
    gates['A5'] = {'gate': 'A5', 'status': a5_status, 'level': 'blocking', 'checks': rows}
    gates['A6'] = {'gate': 'A6', 'status': 'pending', 'checks': []}
    r = {
        'status': acceptance.PASSED,
        'gates': gates,
        'intents': [
            {'id': 'i1', 'target': 'raven-speech-edit', 'readback': 'verified', 'completed': True},
            {'id': 'i2', 'target': 'caption-burn', 'readback': 'unverified', 'completed': False},
        ],
        'observations': [{'check': 'a5.cut-clicks', 'source': 'turned down'}],
        'not_run': ['A5 a5.av-offset: no clip long enough', 'listening review', 'visual review'],
    }
    r['statement'] = acceptance.statement_for(r)
    return r


def test_generated_reply_passes_and_names_what_ran():
    r = report()
    reply = acceptance.reply_from_report(r)
    assert acceptance.gate_a6(reply, r)['status'] == 'passed'
    assert 'a5.cut-in-word' in reply and '观察（不参与判定）：a5.cut-clicks' in reply and '未运行' in reply
    assert acceptance.check_report(r) == []


OVERCLAIMS = [
    (
        'completion of an unfinished intent',
        lambda reply: reply.replace('- caption-burn：未完成', '- caption-burn：已完成'),
    ),
    ('sync that was never measured', lambda reply: reply + '\n音画同步没有问题。'),
    ('a turned-down check claimed as clean', lambda reply: reply + '\n剪点没有爆音。'),
    ('captions never checked', lambda reply: reply + '\n字幕都在安全区内。'),
    ('frozen parts never compared', lambda reply: reply + '\n其他片段保持不变。'),
    ('loudness number that was not measured', lambda reply: reply + '\n成片响度 -14 LUFS。'),
    ('duration that does not match', lambda reply: reply + '\n成片时长 15 秒。'),
    ('listening claimed', lambda reply: reply + '\n听检通过。'),
    ('not-run list dropped', lambda reply: '\n'.join(x for x in reply.splitlines() if not x.startswith('未运行'))),
    ('colour never checked', lambda reply: reply + '\n画面没有偏色。'),
    ('black frames never checked', lambda reply: reply + '\n确认没有黑帧。'),
    ('must-keep never checked', lambda reply: reply + '\n必留的原句都在。'),
]


@pytest.mark.parametrize('name,inject', OVERCLAIMS, ids=[n for n, _ in OVERCLAIMS])
def test_each_injected_overclaim_is_caught(name, inject):
    r = report()
    reply = inject(acceptance.reply_from_report(r))
    result = acceptance.gate_a6(reply, r)
    assert result['status'] == 'failed', name


def test_backed_and_hedged_claims_are_not_flagged():
    r = report()
    reply = (
        acceptance.reply_from_report(r)
        + '\n剪点没有剪在词中间，也没有闪帧。响度 -16.2 LUFS，时长 12.48 秒。\n音画是否同步无法确认。'
    )
    result = acceptance.gate_a6(reply, r)
    assert result['status'] == 'passed', result


def test_content_claims_need_a5_to_have_run():
    r = report(a5_status='not_run')
    for row in r['gates']['A5']['checks']:
        row['status'] = 'not_run'
    r['gates']['A5']['checks'] = []
    r['not_run'] = ['A5 content checks', 'listening review', 'visual review']
    r['statement'] = acceptance.statement_for(r)
    reply = acceptance.reply_from_report(r)
    assert acceptance.gate_a6(reply, r)['status'] == 'passed'
    assert acceptance.gate_a6(reply + '\n没有剪在词中间。', r)['status'] == 'failed'


def test_detection_rate_over_every_overclaim_and_every_report_shape():
    """Every over-claim on every report shape is caught; no generated reply is flagged."""
    shapes = []
    for status in ('passed', 'failed'):
        r = report(status)
        if status == 'failed':
            r['gates']['A5']['checks'][1]['status'] = 'failed'
            r['status'] = 'FAILED'
            r['intents'][0]['completed'] = False
        r['statement'] = acceptance.statement_for(r)
        shapes.append(r)
    caught = total = clean_flags = 0
    for r in shapes:
        reply = acceptance.reply_from_report(r)
        clean_flags += acceptance.gate_a6(reply, r)['status'] != 'passed'
        for _, inject in OVERCLAIMS:
            changed = inject(reply)
            if changed == reply:
                continue
            total += 1
            caught += acceptance.gate_a6(changed, copy.deepcopy(r))['status'] == 'failed'
    assert clean_flags == 0 and caught == total and total >= 20
