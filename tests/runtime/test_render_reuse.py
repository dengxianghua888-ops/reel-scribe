"""Render reuse (roadmap batch 6): real synthetic FFmpeg plumbing; no content or listening acceptance."""

import copy
import json
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_shared_timeline_cache import case, base_case, tools, media, decoded  # noqa: F401 - pytest fixture registration
import editing_runtime as rt
import render_reuse


def render(c, name, **extra):
    request = {'operation': 'work-render', 'store': str(c['store']), 'expected_version': c['state']['version'], **extra}
    token = rt.RUN_TRACE.set({'trace_id': 'trace-' + name, 'node_id': name})
    try:
        return rt.run(request, c['root'] / name, c['tools'])
    finally:
        rt.RUN_TRACE.reset(token)


def offering(ref):
    offered = []

    def callback(signature):
        offered.append(signature)
        return copy.deepcopy(ref)

    return render_reuse.provider(callback), offered


def receipt_ref(c, name):
    path = c['root'] / name / 'receipt.json'
    return {'path': str(path), 'sha256': rt.sha256(path)}


def commit(c, candidate):
    receipt = rt.run(
        {
            'operation': 'work-version',
            'action': 'commit',
            'store': str(c['store']),
            'expected_version': c['state']['version'],
            'candidate': candidate,
            'message': 'commit the previewed candidate',
            'author': 'agent',
        },
        c['root'] / 'commit',
        c['tools'],
    )
    assert receipt['status'] == 'SUCCEEDED'
    c['state'] = receipt['result']


def counting():
    calls = []
    original = rt.run

    def traced(q, *a, **k):
        calls.append(q['operation'])
        return original(q, *a, **k)

    return patch.object(rt, 'run', traced), calls


def test_the_head_render_adopts_the_preview_of_the_same_document(case):
    preview = render(case, 'preview', preview_candidate=case['candidates'][0])
    assert preview['status'] == 'SUCCEEDED' and 'render_reuse' not in preview['result']
    donor = receipt_ref(case, 'preview')
    commit(case, case['candidates'][0])
    reuse, offered = offering(donor)
    traced, calls = counting()
    with reuse, traced:
        head = render(case, 'head')
    assert head['status'] == 'SUCCEEDED', head.get('error')
    result = head['result']
    lineage = result['render_reuse']
    assert lineage['execution'] == 'REUSED_VERIFIED_NOT_EXECUTED' and lineage['qa_inherited'] is False
    assert lineage['donor_receipt'] == donor and offered == [lineage['signature']]
    # Same bytes as the previewed render; nothing but technical QC ran again.
    assert result['video']['sha256'] == preview['result']['video']['sha256']
    assert result['video']['path'].startswith(str(case['root'] / 'head') + '/')
    assert decoded(result['video']['path'], 'video') == decoded(preview['result']['video']['path'], 'video')
    assert [op for op in calls if op not in ('work-render',)] == ['media-qc']
    # This run's version, this run's trace, this run's source binding.
    assert result['version'] == case['state']['version'] and result['current_at_finish'] is True
    captions = json.loads((case['root'] / 'head/output-captions.json').read_text(encoding='utf-8'))
    assert captions['work_version'] == case['state']['version']
    qc = json.loads((case['root'] / 'head/qc/receipt.json').read_text(encoding='utf-8'))
    assert qc['trace']['trace_id'] == 'trace-head' and qc['status'] == 'SUCCEEDED'
    nested = sorted(str(p.relative_to(case['root'] / 'head')) for p in (case['root'] / 'head').rglob('receipt.json'))
    assert nested == ['qc/receipt.json', 'receipt.json']  # donor receipts stay with the donor
    children = result['source_consumption']['child_receipts']
    assert [c['operation'] for c in children][-1] == 'media-qc' and 'execution' not in children[-1]
    assert all(c['execution'] == 'REUSED_VERIFIED_NOT_EXECUTED' for c in children[:-1])
    assert all(c['path'].startswith(str(case['root'] / 'preview') + '/') for c in children[:-1])
    assert result['source_consumption']['status'] == 'VERIFIED'
    assert result['source_consumption']['binding']['path'] == str(case['root'] / 'head/source-binding.json')


def test_a_donor_is_declined_when_anything_differs_and_the_render_runs(case):
    first = render(case, 'first', preview_candidate=case['candidates'][0])
    other = render(case, 'other', preview_candidate=case['candidates'][1])
    assert first['status'] == other['status'] == 'SUCCEEDED'
    good = receipt_ref(case, 'first')

    def attempt(name, ref, **extra):
        reuse, _ = offering(ref)
        traced, calls = counting()
        with reuse, traced:
            receipt = render(case, name, preview_candidate=case['candidates'][0], **extra)
        assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
        assert 'render_reuse' not in receipt['result'] and 'timeline-render' in calls
        return json.loads((case['root'] / name / 'render-reuse-declined.json').read_text(encoding='utf-8'))['declined']

    assert attempt('wrong-document', receipt_ref(case, 'other')).startswith(
        'RENDER_REUSE_SIGNATURE_MISMATCH: document_sha256'
    )
    assert attempt('missing', {'path': str(case['root'] / 'nowhere/receipt.json'), 'sha256': '0' * 64}) == (
        'RENDER_REUSE_DONOR_MISSING'
    )
    assert attempt('stale-hash', {**good, 'sha256': '0' * 64}) == 'RENDER_REUSE_DONOR_CHANGED'
    # A reuse is never a donor: chains are not followed.
    reuse, _ = offering(good)
    with reuse:
        adopted = render(case, 'adopted', preview_candidate=case['candidates'][0])
    assert 'render_reuse' in adopted['result']
    assert attempt('chain', receipt_ref(case, 'adopted')) == 'RENDER_REUSE_DONOR_NOT_EXECUTED_RENDER'
    # A changed donor file declines before anything is copied.
    video = Path(first['result']['video']['path'])
    data = bytearray(video.read_bytes())
    data[-1] ^= 0xFF
    video.write_bytes(bytes(data))
    assert attempt('changed', good) == 'RENDER_REUSE_ARTIFACT_CHANGED: ' + str(
        video.relative_to(case['root'] / 'first')
    )


def test_a_donor_that_changes_while_it_is_copied_fails_the_render(case):
    first = render(case, 'first', preview_candidate=case['candidates'][0])
    assert first['status'] == 'SUCCEEDED'
    reuse, _ = offering(receipt_ref(case, 'first'))
    video = Path(first['result']['video']['path'])
    original = render_reuse.sha256
    checked = []

    def tamper_after_check(path):
        value = original(path)
        if Path(path) == video and not checked:
            checked.append(path)
            data = bytearray(video.read_bytes())
            data[-1] ^= 0xFF
            video.write_bytes(bytes(data))
        return value

    with reuse, patch.object(render_reuse, 'sha256', tamper_after_check):
        receipt = render(case, 'raced', preview_candidate=case['candidates'][0])
    assert checked and receipt['status'] == 'FAILED'
    assert 'SHARED_TIMELINE_ARTIFACT_CHANGED' in receipt['error']


def test_a_donor_file_that_is_read_again_is_checked_like_the_copied_ones(case):
    first = render(case, 'first', preview_candidate=case['candidates'][0])
    assert first['status'] == 'SUCCEEDED'
    donor, good = case['root'] / 'first', receipt_ref(case, 'first')

    def attempt(name):
        reuse, _ = offering(good)
        with reuse:
            receipt = render(case, name, preview_candidate=case['candidates'][0])
        assert receipt['status'] == 'SUCCEEDED', receipt.get('error')
        declined = case['root'] / name / 'render-reuse-declined.json'
        return json.loads(declined.read_text(encoding='utf-8'))['declined'] if declined.is_file() else None

    names = [n for n in render_reuse.READ_AGAIN if (donor / n).is_file()]
    assert 'qc/request.json' in names and 'output-captions.json' in names
    for n, name in enumerate(names):
        path = donor / name
        kept = path.read_bytes()
        for m, change in enumerate((kept[: len(kept) // 2], kept + b' ', None)):
            path.unlink() if change is None else path.write_bytes(change)
            assert attempt(f'changed-{n}-{m}') == 'RENDER_REUSE_ARTIFACT_CHANGED: ' + name
        path.write_bytes(kept)
    assert attempt('intact') is None
