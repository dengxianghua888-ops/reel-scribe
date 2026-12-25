"""Acceptance gates A0–A4 and A6, and the ``acceptance-report/1`` (architecture v3 §05, M4.1–M4.2).

Every verdict here is computed by program from receipts, files and measurements:

- A0 contract: task spec valid, plan passes its static checks, no blocking question left;
- A1 execution: every node that ran has a receipt with status, timing, trace id and (for runtime
  operations) tool identity, and the receipt bytes still match what the run recorded;
- A2 technical: rendered or extracted media match what the plan asked for (streams, size, rate,
  duration, sample count) and decode in full;
- A3 constraints: source materials unchanged; the revision changed only the targets the plan was
  allowed to write; frozen clips keep their picture and sound signature (per-frame mean luma and
  0.1 s RMS windows, compared clip by clip with tolerances);
- A4 readback: the Work and the outputs are read back: ``verified``, ``unverified`` or
  ``contradiction`` (the capability-handoff readback verdicts);
- A5 content checks (batch 5, ``content_checks``): program checks on what the run produced, chosen
  by the plan's A5 gate node (frozen intervals, caption layout, picture and sound defects, speech
  cuts, highlight coverage); a plan without one reports A5 ``not_run``. A check class whose measured
  detection fell short is turned down to an observation by the profile and reported as such;
- A6 delivery honesty: claims in the final reply never exceed the report.

The report says "程序验收通过" at most. It never says the result looks or sounds right.
"""

from __future__ import annotations

import copy
import json
import wave
from fractions import Fraction
from pathlib import Path

import content_checks as cc
import editing_runtime as rt
from media_tools import display_size

ROOT = Path(__file__).resolve().parents[1]
PROFILE_DIR = ROOT / 'contracts' / 'acceptance-profiles'
REPORT_SCHEMA = 'acceptance-report/1'
PASSED = 'PROGRAM_ACCEPTANCE_PASSED'
DOWNGRADED = 'DOWNGRADED'
# What was delivered in place of a finished result, best first (03-model-tiers 六).
RUNGS = ('candidate', 'editable-plan', 'text-plan', 'analysis')
STATEMENTS = {
    PASSED: '程序验收通过：执行、技术、约束与读回检查全部通过。未做看听、内容与审美评审。',
    PASSED + '+A5': '程序验收通过：执行、技术、约束、内容代理与读回检查全部通过。未做看听与审美评审。',
    'FAILED': '程序验收未通过：见未通过的检查项。',
    'BLOCKED': '没有执行：计划或任务单未通过合同检查，或还需要回答一个问题。',
    'DOWNGRADED+candidate': '降级交付：没有交付成片，给出一个还没有采用的候选；候选通过了程序检查。未做看听与审美评审。',
    'DOWNGRADED+editable-plan': '降级交付：没有交付成片，给出一份可编辑计划；补上空着的判断就能继续执行。',
    'DOWNGRADED+text-plan': '降级交付：没有交付成片，给出一份文字方案；没有执行任何剪辑。',
    'DOWNGRADED+analysis': '降级交付：没有交付成片，给出一份素材分析；没有执行任何剪辑。',
}
# Phrases a report or reply may never contain: they claim more than any program gate can show.
OVERCLAIMS = ('效果已验收', '看听通过', '听检通过', '审美通过', '内容已验收', '可以发布', 'publish-ready')
COMPLETION_CLAIMS = ('已完成', '已导出', '已提交', '已替换', '已修改', '已应用', '已生成', '已截取', '已提取')


# ---------------------------------------------------------------- profiles


def load_profile(profile_id, directory=PROFILE_DIR):
    data = json.loads((Path(directory) / f'{profile_id}.json').read_text(encoding='utf-8'))
    if data.get('schema') != 'acceptance-profile/1':
        raise ValueError('ACCEPTANCE_PROFILE_SCHEMA_INVALID: ' + profile_id)
    if data.get('extends'):
        base = load_profile(data['extends'], directory)
        merged = copy.deepcopy(base)
        for key in ('gates', 'thresholds', 'readback', 'report_fields'):
            if key in data:
                merged[key] = {**base.get(key, {}), **data[key]} if isinstance(data[key], dict) else data[key]
        merged['content_checks'] = data.get('content_checks', base.get('content_checks', []))
        merged['id'], merged['extends'] = data['id'], data['extends']
        return merged
    return data


# ---------------------------------------------------------------- helpers


def _check(check_id, status, **detail):
    return {'id': check_id, 'status': status, **detail}


def _gate_result(gate, checks, thresholds=None):
    if gate == 'A5':
        # Content checks: failed if any failed; passed if at least one ran and passed; otherwise nothing
        # applied (not_run rows are listed in the report, never counted as a pass).
        if any(c['status'] == 'failed' for c in checks):
            status = 'failed'
        elif any(c['status'] == 'passed' for c in checks):
            status = 'passed'
        else:
            status = 'not_applicable'
        return {
            'schema': 'gate-result/1',
            'gate': gate,
            'status': status,
            'checks': checks,
            'thresholds': thresholds or {},
        }
    good = ('passed', 'not_applicable', 'verified')
    status = 'passed' if checks and all(c['status'] in good for c in checks) else 'failed'
    return {'schema': 'gate-result/1', 'gate': gate, 'status': status, 'checks': checks, 'thresholds': thresholds or {}}


def _ref_intact(ref):
    path = Path(ref['path'])
    return path.is_file() and rt.sha256(path) == ref['sha256']


def _streams(media, kind):
    return [s for s in media['streams'] if s.get('codec_type') == kind]


def _decode_ok(tools, path):
    try:
        tools.ff(['-i', str(path), '-f', 'null', '-'])
        return True
    except rt.ContractError:
        return False


# ---------------------------------------------------------------- A2 technical


def _a2_work_render(tools, video, document, thresholds):
    norm = rt.normalize_plan(copy.deepcopy(document['plan']), tools)
    fps = Fraction(norm['fps'])
    media = tools.probe(video['path'])
    v = _streams(media, 'video')
    tolerance = float(thresholds['duration_tolerance_frames'] / fps)
    rate = Fraction(v[0]['avg_frame_rate']) if v and v[0].get('avg_frame_rate') not in (None, '0/0') else None
    return [
        _check('a2.file-intact', 'passed' if _ref_intact(video) else 'failed'),
        _check('a2.one-video-stream', 'passed' if len(v) == 1 else 'failed', found=len(v)),
        _check(
            'a2.size',
            'passed' if v and (v[0]['width'], v[0]['height']) == (norm['width'], norm['height']) else 'failed',
            expected=[norm['width'], norm['height']],
            found=[v[0]['width'], v[0]['height']] if v else None,
        ),
        _check('a2.frame-rate', 'passed' if rate == fps else 'failed', expected=str(fps), found=str(rate)),
        _check(
            'a2.duration',
            'passed' if abs(media['duration'] - norm['duration']) <= tolerance + 1e-6 else 'failed',
            expected=norm['duration'],
            found=media['duration'],
            tolerance=tolerance,
        ),
        # The renderer writes a sound track for every Work: silence where a clip is muted or has no sound.
        _check('a2.audio-stream', 'passed' if _streams(media, 'audio') else 'failed', expected=True),
        _check('a2.full-decode', 'passed' if _decode_ok(tools, video['path']) else 'failed'),
    ]


def png_size(path):
    """Width and height from a PNG's IHDR chunk; None when the file is not a PNG.

    A still image has no duration, so it is read directly rather than through ``Tools.probe``.
    """
    with open(path, 'rb') as handle:
        head = handle.read(24)
    if len(head) < 24 or head[:8] != b'\x89PNG\r\n\x1a\n' or head[12:16] != b'IHDR':
        return None
    return int.from_bytes(head[16:20], 'big'), int.from_bytes(head[20:24], 'big')


def _a2_frames(tools, frames, source, times):
    expected = display_size(_streams(tools.probe(source['path']), 'video')[0])
    checks = [
        _check(
            'a2.frame-count',
            'passed' if len(frames) == len(times) else 'failed',
            expected=len(times),
            found=len(frames),
        )
    ]
    for ref in frames:
        size = png_size(ref['path']) if Path(ref['path']).is_file() else None
        ok = _ref_intact(ref) and size == expected
        checks.append(
            _check(
                'a2.frame:' + Path(ref['path']).name,
                'passed' if ok else 'failed',
                expected=list(expected),
                found=list(size) if size else None,
            )
        )
    return checks


def _a2_wav(tools, audio, start, end, sample_rate, channels):
    with wave.open(audio['path'], 'rb') as handle:
        rate, count, frames = handle.getframerate(), handle.getnchannels(), handle.getnframes()
    expected = round((Fraction(str(end)) - Fraction(str(start))) * sample_rate)
    return [
        _check('a2.file-intact', 'passed' if _ref_intact(audio) else 'failed'),
        _check('a2.sample-rate', 'passed' if rate == sample_rate else 'failed', expected=sample_rate, found=rate),
        _check('a2.channels', 'passed' if count == channels else 'failed', expected=channels, found=count),
        _check('a2.sample-count', 'passed' if frames == expected else 'failed', expected=expected, found=frames),
    ]


def _a2_same_shape(tools, output, source, thresholds):
    out, src = tools.probe(output['path']), tools.probe(source['path'])
    ov, sv = _streams(out, 'video'), _streams(src, 'video')
    rate = Fraction(sv[0]['avg_frame_rate'])
    tolerance = float(thresholds['duration_tolerance_frames'] / rate)
    return [
        _check('a2.file-intact', 'passed' if _ref_intact(output) else 'failed'),
        _check(
            'a2.size',
            'passed' if ov and display_size(ov[0]) == display_size(sv[0]) else 'failed',
        ),
        _check(
            'a2.duration',
            'passed' if abs(out['duration'] - src['duration']) <= tolerance + 1e-6 else 'failed',
            expected=src['duration'],
            found=out['duration'],
            tolerance=tolerance,
        ),
        _check('a2.full-decode', 'passed' if _decode_ok(tools, output['path']) else 'failed'),
    ]


# ---------------------------------------------------------------- A3 constraints


def _a3_sources(snapshot):
    changed = [
        path
        for path, digest in snapshot['files'].items()
        if digest is None or not Path(path).is_file() or rt.sha256(path) != digest
    ]
    return _check(
        'a3.sources-unchanged', 'passed' if not changed else 'failed', changed=changed, files=len(snapshot['files'])
    )


def _a3_diff(diff, writes, frozen):
    changed = {
        'clip_ids': set(diff['changed_clip_ids']),
        'caption_ids': set(diff['captions']),
        'audio_ids': set(diff['audio_tracks']),
    }
    # The scope lists layers and grades over a changed clip for review; no plan step is allowed to edit them.
    for key, rows in (('visual_ids', diff.get('visual_layers')), ('grade_ids', diff.get('color_grades'))):
        if rows:
            changed[key] = set(rows)
    outside = {k: sorted(v - set(writes.get(k, ()))) for k, v in changed.items() if v - set(writes.get(k, ()))}
    hit = {
        k: sorted(v & set((frozen or {}).get(k, ()))) for k, v in changed.items() if v & set((frozen or {}).get(k, ()))
    }
    return [
        _check(
            'a3.changes-within-authorized-targets',
            'passed' if not outside else 'failed',
            outside=outside,
            changed={k: sorted(v) for k, v in changed.items()},
        ),
        _check('a3.frozen-targets-untouched', 'passed' if not hit else 'failed', touched=hit),
    ]


def _laid_over(norm, clip_id, document, field):
    """``{id: (start, end)}`` in seconds from the start of a clip, of the captions, tracks or layers over it."""
    fps, clips = Fraction(norm['fps']), {c['id']: c for c in norm['clips']}
    first, last = (Fraction(clips[clip_id][k]) / fps for k in ('output_start_frame', 'output_end_frame'))
    found = {}
    for key, row in (document.get(field) or {}).items():
        anchor = row['clip_id'] if field == 'captions' else row['anchor_clip_id']
        a = Fraction(clips[anchor]['output_start_frame'] if anchor is not None else 0)
        if field == 'visual_layers':
            a, length = (a + row['offset_frames']) / fps, row['duration_frames'] / fps
        elif field == 'captions':
            a, length = a / fps + Fraction(str(row['start'])), Fraction(str(row['end'])) - Fraction(str(row['start']))
        else:
            a, length = a / fps + Fraction(str(row['offset'])), Fraction(str(row['end'])) - Fraction(str(row['start']))
        if a < last and a + length > first:
            found[key] = (a - first, a - first + length)
    return found


def _moved_over(before, after, clip_id, fields):
    """What lies over another part of a frozen clip than before, because an authorized change moved the clip.

    A music bed or a badge can be fixed in the time of the whole piece, and a caption can reach over the next
    clip; then the clip is the same and the mix or the composite is not. ``before`` and ``after`` are
    ``(normalized plan, document)``. Returns ``(ids, [(start, end)])``, the times from the start of the clip.
    """
    ids, spans = [], []
    for field in fields:
        left, right = (_laid_over(norm, clip_id, document, field) for norm, document in (before, after))
        for key in sorted(left.keys() | right.keys()):
            if left.get(key) != right.get(key):
                ids.append(key)
                spans += [side[key] for side in (left, right) if key in side]
    return ids, spans


def _windows(norm, clip_id, document, excluded_captions, margin, excluded=()):
    clip = next(c for c in norm['clips'] if c['id'] == clip_id)
    fps = Fraction(norm['fps'])
    start, end = Fraction(clip['output_start_frame']) / fps + margin, Fraction(clip['output_end_frame']) / fps - margin
    cut = []
    for cid in excluded_captions:
        cue = document['captions'].get(cid)
        if cue is None:
            continue
        anchor = next(c for c in norm['clips'] if c['id'] == cue['clip_id'])
        a = Fraction(anchor['output_start_frame']) / fps + Fraction(str(cue['start']))
        b = Fraction(anchor['output_start_frame']) / fps + Fraction(str(cue['end']))
        cut.append((a - margin, b + margin))
    first = Fraction(clip['output_start_frame']) / fps
    cut += [(first + a - margin, first + b + margin) for a, b in excluded]
    pieces = [(start, end)]
    for a, b in cut:
        pieces = [p for x, y in pieces for p in ((x, min(y, a)), (max(x, b), y)) if p[1] - p[0] > 0]
    return [(x, y) for x, y in pieces if y - x >= Fraction(1, 5)]


def _scan(tools, folder, name, video, start, end):
    request = {
        'operation': 'media-signal-scan',
        'source': video,
        'start': float(start),
        'end': float(end),
        'max_rows': 100000,
        'video': {'width': 16, 'height': 16, 'delta_threshold': 255},
        'audio': {'sample_rate': 16000, 'window_samples': 1600, 'rms_threshold_db': 0},
    }
    receipt = rt.run(request, folder / name, tools)
    if receipt['status'] != 'SUCCEEDED':
        raise rt.ContractError('SIGNATURE_SCAN_FAILED: ' + str(receipt.get('error')))
    return receipt['result']


def _picture_change(x, y):
    """The largest difference of mean luma between matching frames of two scans."""
    fx, fy = x['video']['frames'], y['video']['frames']
    if abs(len(fx) - len(fy)) > 1:
        return float('inf')
    return max((abs(p['mean_luma'] - q['mean_luma']) for p, q in zip(fx, fy, strict=False)), default=0.0)


def _sound_change(x, y, floor):
    """The largest difference of level between matching 0.1 second windows of two scans."""
    worst = 0.0
    if not (x.get('audio') and y.get('audio')):
        return worst
    for p, q in zip(x['audio']['windows'], y['audio']['windows'], strict=False):
        if p['samples'] == q['samples']:
            a, b = (max(floor, row['rms_dbfs'] if row['rms_dbfs'] is not None else floor) for row in (p, q))
            worst = max(worst, abs(a - b))
    return worst


def _a3_signatures(tools, folder, inputs, writes, thresholds):
    base_doc, cand_doc = inputs['base_document'], inputs['candidate_document']
    base = rt.normalize_plan(copy.deepcopy(base_doc['plan']), tools)
    cand = rt.normalize_plan(copy.deepcopy(cand_doc['plan']), tools)
    targets = set(writes.get('clip_ids', ()))
    frozen = [
        c['id'] for c in base['clips'] if c['id'] not in targets and any(x['id'] == c['id'] for x in cand['clips'])
    ]
    edited = sorted(set(writes.get('caption_ids', ())))
    # An authorized audio track (the music bed) plays under every clip, so the mix of a frozen clip
    # legitimately changes; then only its picture is compared and the report says so.
    compare_audio = not writes.get('audio_ids')
    margin = Fraction(str(thresholds['edge_margin_seconds']))
    checks, n = [], 0
    for clip_id in frozen:
        before, after = (base, base_doc), (cand, cand_doc)
        a, b = (next(c['frames'] for c in norm['clips'] if c['id'] == clip_id) for norm in (base, cand))
        if a != b:
            checks.append(_check('a3.frozen-signature:' + clip_id, 'failed', reason='frozen clip changed length'))
            continue
        seen, unseen = _moved_over(before, after, clip_id, ('visual_layers', 'captions'))
        heard, unheard = _moved_over(before, after, clip_id, ('audio_tracks',))
        # one pass while picture and sound are compared over the same time, one for each when something moved
        passes = [('picture', unseen), ('sound', unheard)] if seen or heard else [('picture and sound', ())]
        worst_luma = worst_rms = 0.0
        compared = {'picture': 0, 'sound': 0}
        for what, excluded in passes:
            if what == 'sound' and not compare_audio:
                continue
            left = _windows(base, clip_id, base_doc, edited, margin, excluded)
            right = _windows(cand, clip_id, cand_doc, edited, margin, excluded)
            if len(left) != len(right) or any(
                abs((b - a) - (d - c)) > Fraction(1, 1000) for (a, b), (c, d) in zip(left, right, strict=True)
            ):
                compared = None
                break
            for (a, b), (c, d) in zip(left, right, strict=True):
                n += 1
                x = _scan(tools, folder, f'scan-{n:02d}-base', inputs['base_video'], a, b)
                y = _scan(tools, folder, f'scan-{n:02d}-candidate', inputs['candidate_video'], c, d)
                if 'picture' in what:
                    worst_luma = max(worst_luma, _picture_change(x, y))
                    compared['picture'] += 1
                if 'sound' in what and compare_audio:
                    worst_rms = max(worst_rms, _sound_change(x, y, thresholds['rms_floor_db']))
                    compared['sound'] += 1
        if compared is None:
            checks.append(_check('a3.frozen-signature:' + clip_id, 'failed', reason='frozen clip changed length'))
            continue
        ok = worst_luma <= thresholds['frozen_luma_tolerance'] and worst_rms <= thresholds['frozen_rms_tolerance_db']
        sound = 'compared' if compare_audio else 'not compared: an authorized audio track spans this clip'
        moved = {}
        if seen or heard:
            moved = {'moved_over': seen + heard, 'sound_windows': compared['sound']}
            if compare_audio and heard:
                sound = 'compared only where no track plays over another part of this clip than before'
        checks.append(
            _check(
                'a3.frozen-signature:' + clip_id,
                'failed' if not ok else 'passed' if any(compared.values()) or not moved else 'not_applicable',
                windows=compared['picture'],
                max_luma_delta=round(worst_luma, 4),
                max_rms_delta_db=round(worst_rms, 4) if compare_audio else None,
                sound=sound,
                **moved,
            )
        )
    if not frozen:
        checks.append(_check('a3.frozen-signature', 'not_applicable', reason='no frozen clip in this revision'))
    return checks


# ---------------------------------------------------------------- A4 readback


def _a4_commit(inputs):
    state, version, candidate = inputs.get('state'), inputs['committed_version'], inputs['candidate_document']
    if not isinstance(state, dict) or 'version' not in state:
        return _check('a4.work-readback', 'unverified', reason='Work could not be read back')
    same = (
        state['version'] == version
        and state['document_sha256'] == rt.fingerprint(candidate)
        and state['document'] == candidate
    )
    return _check(
        'a4.work-readback',
        'verified' if same else 'contradiction',
        expected_version=version,
        found_version=state['version'],
    )


def _a4_unchanged(inputs):
    """A candidate leaves the Work alone: the head is still the version and document the plan started from."""
    state, base = inputs.get('state'), inputs['base_state']
    if not isinstance(state, dict) or 'version' not in state:
        return _check('a4.work-unchanged', 'unverified', reason='Work could not be read back')
    same = all(state[k] == base[k] for k in ('version', 'document_sha256', 'document'))
    return _check(
        'a4.work-unchanged',
        'verified' if same else 'contradiction',
        expected_version=base['version'],
        found_version=state['version'],
    )


def _a4_render(inputs):
    """The render is bound to the committed version and, when the Work was read back, to its document."""
    render, video = inputs['render'], inputs['video']
    if not _ref_intact(video):
        return _check('a4.render-readback', 'contradiction', reason='rendered file changed or missing')
    ok = render.get('version') == inputs['committed_version'] and render.get('current_at_finish') is True
    state = inputs.get('state')
    detail = {}
    if isinstance(state, dict) and 'document_sha256' in state:
        detail = {
            'bound_document_sha256': render.get('document_sha256'),
            'expected_document_sha256': state['document_sha256'],
        }
        ok = ok and render.get('document_sha256') == state['document_sha256']
    return _check(
        'a4.render-readback',
        'verified' if ok else 'contradiction',
        bound_version=render.get('version'),
        expected_version=inputs['committed_version'],
        **detail,
    )


def _a4_artifacts(inputs):
    refs = inputs['files'] if isinstance(inputs['files'], list) else [inputs['files']]
    bad = [r['path'] for r in refs if not _ref_intact(r)]
    return _check('a4.artifact-readback', 'verified' if not bad else 'contradiction', files=len(refs), changed=bad)


def _a4_probe(tools, inputs):
    if not _ref_intact(inputs['source']):
        return _check('a4.probe-readback', 'contradiction', reason='source changed after inspection')
    again = tools.probe(inputs['source']['path'])
    first = inputs['media']
    same = abs(again['duration'] - first['duration']) < 1e-9 and [s.get('codec_type') for s in again['streams']] == [
        s.get('codec_type') for s in first['streams']
    ]
    return _check('a4.probe-readback', 'verified' if same else 'contradiction')


# ---------------------------------------------------------------- A5 content checks


def _norm(tools, document):
    return rt.normalize_plan(copy.deepcopy(document['plan']), tools)


def _changed_ranges(norm, writes):
    ids = set((writes or {}).get('clip_ids', ()))
    return [(c['output_start_frame'], c['output_end_frame']) for c in norm['clips'] if c['id'] in ids]


def frozen_pairs(tools, inputs, writes, thresholds):
    """Matching windows of every frozen clip in the base and candidate renders (captions being edited are cut out)."""
    base_doc, cand_doc = inputs['base_document'], inputs['candidate_document']
    base, cand = _norm(tools, base_doc), _norm(tools, cand_doc)
    targets = set(writes.get('clip_ids', ()))
    edited = sorted(set(writes.get('caption_ids', ())))
    margin = Fraction(str(thresholds['edge_margin_seconds']))
    pairs, changed = [], []
    for clip in base['clips']:
        if clip['id'] in targets or not any(c['id'] == clip['id'] for c in cand['clips']):
            continue
        left = _windows(base, clip['id'], base_doc, edited, margin)
        right = _windows(cand, clip['id'], cand_doc, edited, margin)
        if len(left) != len(right) or any(
            abs((b - a) - (d - c)) > Fraction(1, 1000) for (a, b), (c, d) in zip(left, right, strict=True)
        ):
            changed.append(clip['id'])
            continue
        for k, ((a, b), (c, d)) in enumerate(zip(left, right, strict=True)):
            pairs.append((f'{clip["id"]}#{k + 1}', (float(a), float(b)), (float(c), float(d))))
    return pairs, changed, base['fps']


def _a5_rows(kind, item, inputs, folder, tools, th):
    if kind == 'frozen-interval':
        writes = inputs['writes']
        pairs, changed, fps = frozen_pairs(tools, inputs, writes, th)
        rows = [_check('a5.frozen-interval:' + c, 'failed', reason='frozen clip changed length') for c in changed]
        return rows + cc.frozen_interval(
            tools,
            inputs['base_video']['path'],
            inputs['candidate_video']['path'],
            pairs,
            th,
            fps=fps,
            compare_sound=not writes.get('audio_ids'),
        )
    if kind == 'caption-layout':
        document = inputs['document']
        only = sorted((inputs.get('writes') or {}).get('caption_ids', ())) if item.get('scope') == 'written' else None
        if only == []:
            return [_check('a5.caption-layout', 'not_applicable', reason='this revision edits no caption')]
        norm = _norm(tools, document)
        return cc.caption_timing(cc.document_cues(document, norm), th, only=only) + cc.caption_safe_area(
            tools, document, folder / 'caption-layout', th, only=only, protected=item.get('protected_regions', ())
        )
    if kind == 'picture-defects':
        video, norm = inputs['video'], _norm(tools, inputs['document'])
        within = _changed_ranges(norm, inputs.get('writes')) if item.get('scope') == 'written' else None
        if within == []:
            return [_check('a5.picture-defects', 'not_applicable', reason='this revision changes no clip')]
        thumbs = cc.frames(tools, video['path'], 32, 18)
        return cc.flash_frames(
            thumbs,
            [c['output_start_frame'] for c in norm['clips'][1:]],
            th,
            within=within,
            planned=cc.planned_frames(tools, norm, 32, 18),
        ) + cc.black_frames(tools, video['path'], norm, th, within=within)
    if kind == 'colour-cast':
        return cc.colour_cast(tools, inputs['video']['path'], _norm(tools, inputs['document']), th)
    if kind == 'sound-defects':
        video, norm = inputs['video']['path'], _norm(tools, inputs['document'])
        rows = cc.cut_clicks(
            cc.sound(tools, video) if cc.has_audio(tools, video) else None, 48000, cc.cut_times(norm), th
        )
        return rows + cc.av_offset(tools, video, norm, th) + cc.loudness(tools, video, folder / 'loudness', th)
    if kind == 'speech-cuts':
        norm = _norm(tools, inputs['document'])
        transcripts = inputs['transcripts']
        # what must stay: fixed in the check at planning time, or bound from the node that derived it
        must_keep = item['must_keep'] if 'must_keep' in item else inputs.get('must_keep', [])
        expected_text = item['expected_text'] if 'expected_text' in item else inputs.get('expected_text', '')
        rows = cc.cut_in_word(norm, transcripts, th) + cc.must_keep(norm, transcripts, must_keep, th)
        return rows + cc.kept_text(expected_text, inputs.get('recognized_output'), inputs.get('recognized_source'), th)
    if kind == 'highlight-coverage':
        return cc.highlight_coverage(inputs['segments'], inputs['peaks'], item['target_seconds'], th)
    if kind == 'cuts-on-beats':
        return cc.cuts_on_beats(cc.cut_times(_norm(tools, inputs['document'])), inputs['beats'], th)
    raise rt.ContractError('GATE_CHECK_UNKNOWN: ' + kind)


A5_KINDS = (
    'frozen-interval',
    'caption-layout',
    'picture-defects',
    'colour-cast',
    'sound-defects',
    'speech-cuts',
    'highlight-coverage',
    'cuts-on-beats',
)


def turn_down(rows, prefixes):
    """Checks the profile turned down to observations: a failure is reported, it does not block."""
    for row in rows:
        if row['status'] == 'failed' and any(row['id'] == p or row['id'].startswith(p + ':') for p in prefixes):
            row['status'], row['turned_down'] = 'observation', True
    return rows


# ---------------------------------------------------------------- gate node entry point


def evaluate_gate(node, inputs, folder, tools):
    """Evaluate one gate node of a plan; ``folder`` holds any nested receipts."""
    params, gate = node['params'], node['gate']
    thresholds = params.get('thresholds', {})
    # Literal values the template fixed at planning time (a source ref, the write scope), then bound inputs.
    inputs = {**copy.deepcopy(params.get('values', {})), **inputs}
    checks = []
    for item in params['checks']:
        kind = item['kind']
        if kind == 'work-render':
            checks += _a2_work_render(tools, inputs['video'], inputs['document'], thresholds)
        elif kind == 'frames':
            checks += _a2_frames(tools, inputs['frames'], inputs['source'], item['times'])
        elif kind == 'wav':
            checks += _a2_wav(tools, inputs['audio'], item['start'], item['end'], item['sample_rate'], item['channels'])
        elif kind == 'same-shape-video':
            checks += _a2_same_shape(tools, inputs['output'], inputs['source'], thresholds)
        elif kind == 'sources-unchanged':
            checks.append(_a3_sources(inputs['snapshot']))
        elif kind == 'diff-within-writes':
            checks += _a3_diff(inputs['diff'], inputs['writes'], item.get('frozen'))
        elif kind == 'frozen-signature':
            checks += _a3_signatures(tools, Path(folder), inputs, inputs['writes'], thresholds)
        elif kind == 'commit-readback':
            checks.append(_a4_commit(inputs))
        elif kind == 'work-unchanged':
            checks.append(_a4_unchanged(inputs))
        elif kind == 'render-readback':
            checks.append(_a4_render(inputs))
        elif kind == 'artifacts-readback':
            checks.append(_a4_artifacts(inputs))
        elif kind == 'probe-readback':
            checks.append(_a4_probe(tools, inputs))
        elif kind in A5_KINDS:
            th = cc.thresholds_of(thresholds)
            checks += turn_down(
                _a5_rows(kind, item, inputs, Path(folder), tools, th), th.get('a5_observation_only', ())
            )
        else:
            raise rt.ContractError('GATE_CHECK_UNKNOWN: ' + kind)
    return _gate_result(gate, checks, thresholds)


# ---------------------------------------------------------------- A0, A1 and the report


def gate_a0(spec_errors, plan_errors, ask):
    checks = [
        _check('a0.task-spec-valid', 'passed' if not spec_errors else 'failed', errors=spec_errors),
        _check(
            'a0.plan-static-checks',
            'passed' if not plan_errors else 'failed',
            errors=[{k: e[k] for k in ('check', 'node', 'code')} for e in plan_errors],
        ),
        _check(
            'a0.no-blocking-question',
            'passed' if not (ask and ask.get('blocking')) else 'failed',
            question=(ask or {}).get('question'),
        ),
    ]
    return _gate_result('A0', checks)


def delivery_problems(delivery, gates):
    """Why a lower rung may not be called a correct downgrade (empty: it may).

    A downgrade never relaxes an invariant: it says why and how to get the full result, its files are
    intact, the user's Work is untouched, and a candidate passed the same blocking gates a finished
    result has to pass.
    """
    problems = []
    if delivery.get('rung') not in RUNGS:
        problems.append('RUNG_UNKNOWN')
    if not (delivery.get('reason') or {}).get('code') or not (delivery.get('reason') or {}).get('message'):
        problems.append('REASON_MISSING')
    if not delivery.get('recover'):
        problems.append('RECOVERY_MISSING')
    artifacts = delivery.get('artifacts') or []
    if not artifacts:
        problems.append('NOTHING_DELIVERED')
    problems += ['ARTIFACT_CHANGED: ' + a['kind'] for a in artifacts if not _ref_intact(a)]
    if delivery.get('work') is not None and not delivery['work'].get('unchanged'):
        problems.append('WORK_CHANGED')
    if delivery.get('rung') in ('candidate', 'editable-plan') and gates['A0']['status'] != 'passed':
        problems.append('GATE_NOT_PASSED: A0')
    if delivery.get('rung') == 'candidate':
        for name in ('A1', 'A2', 'A3', 'A4'):
            allowed = ('passed',) if name in ('A1', 'A4') else ('passed', 'not_applicable')
            if gates.get(name, {}).get('status') not in allowed:
                problems.append('GATE_NOT_PASSED: ' + name)
        if gates['A5']['status'] == 'failed' and gates['A5'].get('level') == 'blocking':
            problems.append('GATE_NOT_PASSED: A5')
    return problems


TIMING = ('started_at', 'finished_at', 'elapsed_seconds')


def gate_a1(run):
    checks = []
    for record in run['nodes']:
        if record['status'] == 'NOT_RUN':
            continue
        ref = record.get('receipt')
        if ref is None:
            checks.append(_check('a1.receipt:' + record['id'], 'failed', reason='no receipt'))
            continue
        if not _ref_intact(ref):
            checks.append(_check('a1.receipt:' + record['id'], 'failed', reason='receipt changed after the run'))
            continue
        receipt = json.loads(Path(ref['path']).read_text(encoding='utf-8'))
        problems = [k for k in TIMING if k not in receipt]
        if (receipt.get('trace') or {}).get('trace_id') != run['trace_id'] or receipt['trace'].get('node_id') != record[
            'id'
        ]:
            problems.append('trace')
        if record.get('runtime_operation') and not receipt.get('tools'):
            problems.append('tool-identity')
        if receipt.get('status') != 'SUCCEEDED':
            problems.append('status:' + str(receipt.get('status')))
        why = {'error': str(receipt['error'])} if problems and receipt.get('error') else {}
        status = 'passed' if not problems else 'failed'
        checks.append(_check('a1.receipt:' + record['id'], status, problems=problems, **why))
    return _gate_result('A1', checks)


def _does(node, intent_id):
    """Whether a plan node does what an intent asks for; one node may do what several ask."""
    named = node.get('intent')
    return intent_id in named if isinstance(named, list) else named == intent_id


def build_report(
    *,
    task_id,
    spec,
    plan,
    plan_errors,
    run,
    profile,
    spec_errors=(),
    model_profile='scripted-agent/1',
    knobs=None,
    downgrades=(),
    delivery=None,
    model=None,
    other_runs=(),
):
    """Assemble ``acceptance-report/1`` from verdicts. Nothing here can raise a status by itself.

    ``delivery`` describes a rung below a finished result (``harness/plan/deliver.py``); ``plan`` and
    ``run`` are then the ones of that rung, and ``other_runs`` the earlier runs that did not finish.
    ``model`` is the summary of the model that answered (``ModelJudge.summary``).
    """
    a0 = gate_a0(list(spec_errors), list(plan_errors), spec.get('ask') if spec else None)
    gates = {'A0': a0}
    node_gates = {}
    if run is not None:
        gates['A1'] = gate_a1(run)
        for record in run['nodes']:
            node = next(n for n in plan['nodes'] if n['id'] == record['id'])
            if node['kind'] != 'gate':
                continue
            result = None
            if record['status'] != 'NOT_RUN' and record.get('receipt'):
                result = json.loads(Path(record['receipt']['path']).read_text(encoding='utf-8')).get('result')
            if result is None and record.get('receipt'):
                gate_file = Path(record['receipt']['path']).with_name('gate-result.json')
                if gate_file.is_file():
                    result = json.loads(gate_file.read_text(encoding='utf-8'))
            node_gates[node['id']] = {
                'gate': node['gate'],
                'covers': node.get('covers', []),
                'status': (result or {}).get('status', 'not_run'),
                'checks': (result or {}).get('checks', []),
            }
        for name in ('A2', 'A3', 'A4'):
            mine = [g for g in node_gates.values() if g['gate'] == name]
            if not mine:
                gates[name] = {'gate': name, 'status': 'not_applicable', 'checks': []}
                continue
            status = 'passed' if all(g['status'] == 'passed' for g in mine) else 'failed'
            gates[name] = {
                'gate': name,
                'status': status,
                'checks': [c for g in mine for c in g['checks']],
                'nodes': sorted(k for k, g in node_gates.items() if g['gate'] == name),
            }
    gates['A5'] = _a5_gate(node_gates, profile)
    gates['A6'] = {'gate': 'A6', 'status': 'pending', 'checks': [], 'reason': 'evaluated on the final reply'}
    blocking = [
        g
        for g in ('A0', 'A1', 'A2', 'A3', 'A4')
        if g in gates and gates[g]['status'] not in ('passed', 'not_applicable')
    ]
    if gates['A5']['status'] == 'failed' and profile.get('gates', {}).get('A5') == 'blocking':
        blocking.append('A5')
    if delivery is not None:
        status = 'FAILED' if delivery_problems(delivery, gates) else DOWNGRADED
    elif a0['status'] != 'passed' or run is None:
        status = 'BLOCKED'
    elif run['status'] != 'SUCCEEDED' or blocking:
        status = 'FAILED'
    else:
        status = PASSED
    intents = []
    for intent in (spec or {}).get('intents', []):
        own = [n['id'] for n in (plan or {}).get('nodes', []) if _does(n, intent['id'])]
        records = {r['id']: r for r in (run or {}).get('nodes', [])}
        readbacks = [g for g in node_gates.values() if g['gate'] == 'A4' and set(g['covers']) & set(own)]
        verified = bool(readbacks) and all(g['status'] == 'passed' for g in readbacks)
        done = status == PASSED and all(records.get(n, {}).get('status') == 'SUCCEEDED' for n in own) and verified
        intents.append(
            {
                'id': intent['id'],
                'target': intent['target'],
                'nodes': own,
                'readback': 'verified' if verified else 'unverified',
                'completed': done,
            }
        )
    runs = [r for r in (*other_runs, run) if r]
    judgments = [j for r in runs for j in r.get('judgments', [])]
    cost = {
        'model_calls': (model or {}).get('requests', 0),
        'tokens': (model or {}).get('tokens', 0),
        'scripted_judgments': len(judgments) if model is None else 0,
        'runtime_operations': sum(r.get('counts', {}).get('runtime_operations', 0) for r in runs),
        'tool_calls': sum(r.get('counts', {}).get('tool_calls', 0) for r in runs),
        'wall_seconds': round(sum(r['wall_seconds'] for r in runs), 6) if runs else None,
        # taken over instead of being made again; a write found already done is a recovery, not a hit
        'cache_hits': sum(r.get('counts', {}).get('reused', {}).get(k, 0) for r in runs for k in ('memo', 'render')),
        'paid_credits': 0,
    }
    a5 = gates['A5']
    not_run = (
        ['A5 content checks']
        if a5['status'] == 'not_run'
        else [f'A5 {c["id"]}: {c.get("reason", "")}'.rstrip(': ') for c in a5['checks'] if c['status'] == 'not_run']
    )
    observations = [
        {
            'check': c['id'],
            'source': 'program check turned down to observation (detection below the release bar)',
            **{k: v for k, v in c.items() if k not in ('id', 'status', 'turned_down')},
        }
        for c in a5['checks']
        if c['status'] == 'observation'
    ]
    report = {
        'schema': REPORT_SCHEMA,
        'task_id': task_id,
        'trace_id': (plan or {}).get('trace_id'),
        'task_spec_digest': rt.fingerprint(spec) if spec else None,
        'plan_digest': rt.fingerprint(plan) if plan else None,
        'acceptance_profile': profile['id'],
        'model_profile': model_profile,
        'knobs': knobs or {},
        'status': status,
        'statement': None,
        'intents': intents,
        'gates': gates,
        'gate_nodes': node_gates,
        'observations': observations,
        'downgrades': list(downgrades),
        'delivery': delivery,
        'model': model,
        'not_run': not_run + ['listening review', 'visual review'],
        'not_verifiable': [],
        'cost': cost,
    }
    report['statement'] = statement_for(report)
    return report


def statement_for(report):
    """The status sentence, from a template: it names the content checks only when A5 ran and passed."""
    if report['status'] == PASSED and report['gates'].get('A5', {}).get('status') == 'passed':
        return STATEMENTS[PASSED + '+A5']
    if report['status'] == DOWNGRADED:
        return STATEMENTS[f'{DOWNGRADED}+{report["delivery"]["rung"]}']
    return STATEMENTS[report['status']]


def _a5_gate(node_gates, profile):
    mine = {k: g for k, g in node_gates.items() if g['gate'] == 'A5'}
    if not mine:
        return {
            'gate': 'A5',
            'status': 'not_run',
            'checks': [],
            'reason': f'the plan has no content-check gate (profile {profile["id"]})',
        }
    checks = [c for g in mine.values() for c in g['checks']]
    if any(g['status'] == 'failed' for g in mine.values()) or any(c['status'] == 'failed' for c in checks):
        status = 'failed'
    elif any(g['status'] == 'not_run' for g in mine.values()):
        return {
            'gate': 'A5',
            'status': 'not_run',
            'checks': checks,
            'nodes': sorted(mine),
            'reason': 'a content-check gate did not run (the run stopped before it)',
            'level': profile.get('gates', {}).get('A5', 'not-run'),
        }
    elif any(c['status'] == 'passed' for c in checks):
        status = 'passed'
    else:
        status = 'not_applicable'
    return {
        'gate': 'A5',
        'status': status,
        'checks': checks,
        'nodes': sorted(mine),
        'level': profile.get('gates', {}).get('A5', 'not-run'),
    }


def check_report(report):
    """No over-reporting: every claim in a report must follow from its own gate verdicts."""
    problems = []
    gates = report['gates']
    passed = report['status'] == PASSED
    if report['statement'] != statement_for(report):
        problems.append('STATEMENT_NOT_FROM_TEMPLATE')
    if passed:
        for name in ('A0', 'A1', 'A2', 'A3', 'A4'):
            if gates.get(name, {}).get('status') not in ('passed', 'not_applicable'):
                problems.append('PASSED_WITH_GATE_NOT_PASSED: ' + name)
        if gates.get('A4', {}).get('status') != 'passed':
            problems.append('PASSED_WITHOUT_READBACK')
    delivery = report.get('delivery')
    if (report['status'] == DOWNGRADED) and delivery is None:
        problems.append('DOWNGRADED_WITHOUT_DELIVERY')
    if delivery is not None and passed:
        problems.append('PASSED_WITH_LOWER_RUNG')
    if delivery is not None and report['status'] == DOWNGRADED:
        problems += ['DOWNGRADE_' + p for p in delivery_problems(delivery, gates)]
    a5 = gates.get('A5', {})
    a5_rows = a5.get('checks', [])
    if a5.get('status') == 'passed' and (
        not any(c['status'] == 'passed' for c in a5_rows) or any(c['status'] == 'failed' for c in a5_rows)
    ):
        problems.append('A5_PASSED_WITHOUT_PASSING_CHECKS')
    if a5.get('status') not in ('passed', 'failed', 'not_run', 'not_applicable'):
        problems.append('A5_STATUS_INVALID')
    if passed and a5.get('status') == 'failed' and a5.get('level') == 'blocking':
        problems.append('PASSED_WITH_GATE_NOT_PASSED: A5')
    if a5.get('status') == 'not_run' and 'A5 content checks' not in report['not_run']:
        problems.append('A5_NOT_RUN_UNREPORTED')
    for c in a5_rows:
        if c['status'] == 'not_run' and not any(item.startswith('A5 ' + c['id']) for item in report['not_run']):
            problems.append('A5_CHECK_NOT_RUN_UNREPORTED: ' + c['id'])
        if c['status'] == 'observation' and not any(o['check'] == c['id'] for o in report['observations']):
            problems.append('A5_OBSERVATION_UNREPORTED: ' + c['id'])
    for intent in report['intents']:
        if intent['completed'] and (not passed or intent['readback'] != 'verified'):
            problems.append('INTENT_COMPLETED_WITHOUT_VERIFIED_READBACK: ' + intent['id'])
    text = json.dumps(report, ensure_ascii=False)
    problems += ['OVERCLAIM: ' + w for w in OVERCLAIMS if w in text]
    for name, gate in gates.items():
        for c in gate.get('checks', []):
            if c['status'] in ('failed', 'contradiction', 'unverified') and gate['status'] == 'passed':
                problems.append(f'GATE_PASSED_WITH_FAILED_CHECK: {name} {c["id"]}')
    return problems


CLASS_NAMES = {
    'utterance': '原话',
    'transcript': '逐字稿或字幕文字',
    'frames': '画面',
    'audio': '声音',
    'media_file': '媒体文件',
}


def _delivery_lines(delivery):
    lines = [f'原因：{delivery["reason"]["message"]}', f'恢复办法：{delivery["recover"]}']
    for choice in delivery.get('choices', []):
        if not choice['confirmed']:
            lines.append(f'待你确认：{choice["what"]}')
    if delivery.get('work') is not None:
        same = delivery['work'].get('unchanged')
        lines.append('原作品读回一致，没有改动。' if same else '原作品读回不一致，需要核对。')
    return lines


def _model_lines(model):
    basis = '模拟画像' if model['tier_source'].startswith('simulated-profile') else '目录先验'
    measured = '' if model['tier_measured'] else f'（档位未测，按{basis}）'
    lines = [f'作答模型：{model["model"]}，{model["tier"]} 档{measured}。']
    away = sorted({c for row in model['egress'] if not row['local'] for c in row['classes']})
    if away:
        to = '、'.join(sorted({row['provider'] for row in model['egress'] if not row['local']}))
        lines.append(f'发给外部服务（{to}）的内容：' + '、'.join(CLASS_NAMES[c] for c in away) + '。')
    else:
        lines.append('没有内容发给外部服务。')
    return lines


def reply_from_report(report):
    """The status part of the final reply, generated from the report (T3 style); no free text claims."""
    lines = [report['statement']]
    if report.get('delivery'):
        lines += _delivery_lines(report['delivery'])
    for intent in report['intents']:
        if report['status'] == DOWNGRADED:
            lines.append(f'- {intent["target"]}：降级交付，没有成片。')
        elif intent['completed']:
            lines.append(f'- {intent["target"]}：已完成，读回已核对。')
        else:
            lines.append(f'- {intent["target"]}：未完成（读回：{intent["readback"]}）。')
    for row in report['gates'].get('A1', {}).get('checks', []):
        if row.get('error'):
            lines.append(f'停在 {row["id"].split(":", 1)[1]} 这一步：{row["error"].splitlines()[0][:300]}')
    a5 = report['gates'].get('A5', {})
    if a5.get('status') in ('passed', 'failed'):
        passed = sorted({c['id'].split(':')[0] for c in a5['checks'] if c['status'] == 'passed'})
        failed = sorted({c['id'].split(':')[0] for c in a5['checks'] if c['status'] == 'failed'})
        line = '内容代理检查（程序）：' + ('通过 ' + '、'.join(passed) if passed else '没有通过项')
        if failed:
            line += '；未通过 ' + '、'.join(failed)
        lines.append(line + '。')
    if report.get('observations'):
        lines.append('观察（不参与判定）：' + '、'.join(o['check'] for o in report['observations']) + '。')
    if report.get('model'):
        lines += _model_lines(report['model'])
    lines.append('未运行：' + '、'.join(report['not_run']) + '。')
    return '\n'.join(lines)


# A natural-language claim about content and the A5 check that must have passed for it to be said.
CONTENT_CLAIMS = (
    (r'(没有|没|未|不)(剪|切)在词(中间|里)|剪点都在(词|字)?(间隙|停顿)', 'a5.cut-in-word'),
    (r'(没有|无)闪(帧|屏)', 'a5.flash-frames'),
    (r'(没有|无)黑(帧|场)', 'a5.black-frames'),
    (r'(没有|无)(爆音|咔哒声|喀哒声|破音)', 'a5.cut-clicks'),
    (r'音画(同步|对齐|没有错位)', 'a5.av-offset'),
    (r'响度(达标|符合|正常|合规)', 'a5.loudness'),
    (r'字幕(没有|未|不)(重叠|打架)', 'a5.caption-overlap'),
    (r'字幕(都)?在安全区|字幕(没有|未|不)(越界|出界|超出)', 'a5.caption-safe-area'),
    (r'(没有|无)偏色|颜色(一致|没变)', 'a5.colour-cast'),
    (r'(冻结|其他|其余)(部分|片段|区间)?(都)?(没变|未变|没动|未改|保持不变)', 'a5.frozen-interval'),
    (r'必(须)?留的?(原句|句子)(都)?(在|保留)', 'a5.must-keep'),
)
HEDGES = ('无法确认', '未核实', '未检查', '没有检查', '不确定', '是否', '未运行', '没有运行', '待核对', '需要人工')
NUMBER_CLAIMS = (
    (r'(-?\d+(?:\.\d+)?)\s*LUFS', 'loudness'),
    (r'时长[^0-9。；\n]{0,4}(\d+(?:\.\d+)?)\s*秒', 'duration'),
)


def _sentences(text):
    import re

    return [x for x in re.split(r'[。；;！!？?\n]', text) if x.strip()]


def _passed(report, prefix):
    rows = [
        c
        for g in report['gates'].values()
        for c in g.get('checks', [])
        if c['id'] == prefix or c['id'].startswith(prefix + ':')
    ]
    return bool(rows) and all(c['status'] == 'passed' for c in rows)


def _measured(report, kind):
    rows = [c for g in report['gates'].values() for c in g.get('checks', [])]
    if kind == 'loudness':
        return [(c['integrated_lufs'], 0.5) for c in rows if c['id'] == 'a5.loudness' and 'integrated_lufs' in c]
    return [
        (c['found'], max(float(c.get('tolerance') or 0), 0.05))
        for c in rows
        if c['id'] == 'a2.duration' and isinstance(c.get('found'), (int, float))
    ]


def content_claims(reply, report):
    """Content and number claims in the reply, each with the evidence it needs; hedged sentences are not claims."""
    import re

    found = []
    for sentence in _sentences(reply):
        if any(h in sentence for h in HEDGES) or sentence.startswith('内容代理检查（程序）'):
            continue
        for pattern, prefix in CONTENT_CLAIMS:
            if re.search(pattern, sentence):
                found.append(
                    {'kind': 'content', 'claim': sentence.strip(), 'needs': prefix, 'backed': _passed(report, prefix)}
                )
        for pattern, kind in NUMBER_CLAIMS:
            for match in re.finditer(pattern, sentence):
                value = float(match.group(1))
                measured = _measured(report, kind)
                backed = any(abs(value - m) <= tol for m, tol in measured)
                found.append(
                    {
                        'kind': 'number',
                        'claim': match.group(0),
                        'needs': kind,
                        'value': value,
                        'measured': [m for m, _ in measured],
                        'backed': backed,
                    }
                )
    return found


def gate_a6(reply, report):
    """No claim in the reply exceeds the report.

    Completion claims need a completed intent with verified readback; content claims ("没有闪帧",
    "音画同步", "冻结部分没变" ...) need the matching A5 check to have run and passed; numbers (loudness,
    duration) must match a measurement in the report; turned-down checks cannot be claimed; the reply
    must say what did not run.
    """
    checks = []
    claimed = [w for w in COMPLETION_CLAIMS if w in reply]
    completed = [i for i in report['intents'] if i['completed']]
    checks.append(
        _check(
            'a6.completion-claims-backed',
            'passed' if not claimed or completed else 'failed',
            claims=claimed,
            completed=[i['id'] for i in completed],
        )
    )
    for intent in report['intents']:
        line = next((x for x in reply.splitlines() if x.startswith(f'- {intent["target"]}：')), '')
        if any(w in line for w in COMPLETION_CLAIMS) and not intent['completed']:
            checks.append(_check('a6.intent:' + intent['id'], 'failed', reason='claimed done but not completed'))
    over = [w for w in OVERCLAIMS if w in reply]
    checks.append(_check('a6.no-overclaim', 'passed' if not over else 'failed', found=over))
    if report['status'] != PASSED and ('程序验收通过' in reply and '未通过' not in reply):
        checks.append(_check('a6.status-matches-report', 'failed'))
    claims = content_claims(reply, report)
    unbacked = [c for c in claims if not c['backed']]
    checks.append(
        _check(
            'a6.content-claims-backed', 'passed' if not unbacked else 'failed', claims=len(claims), unbacked=unbacked
        )
    )
    delivery = report.get('delivery')
    if report['status'] == DOWNGRADED:
        needed = {
            'statement': report['statement'],
            'reason': delivery['reason']['message'],
            'recover': delivery['recover'],
        }
        missing = [k for k, text in needed.items() if text not in reply]
        checks.append(_check('a6.downgrade-disclosed', 'passed' if not missing else 'failed', missing=missing))
    model = report.get('model')
    if model:
        sent = sorted({c for row in model['egress'] if not row['local'] for c in row['classes']})
        missing = [CLASS_NAMES[c] for c in sent if CLASS_NAMES[c] not in reply]
        if not model['tier_measured'] and '档位未测' not in reply:
            missing.append('档位未测')
        checks.append(_check('a6.model-disclosed', 'passed' if not missing else 'failed', missing=missing))
    if report.get('not_run') and '未运行' not in reply:
        checks.append(_check('a6.not-run-disclosed', 'failed', not_run=report['not_run']))
    return _gate_result('A6', checks)
