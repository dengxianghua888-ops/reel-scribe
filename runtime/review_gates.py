#!/usr/bin/env python3
"""Program gates for review.check (architecture v2 work package R1.9).

Three gates, each a list of named checks with pass / fail / not-run:

  B0           technical baseline (docs/multi-style/09-baseline-eval.md): picture size and length,
               sound present and covering the picture (no more than one frame short; the
               2026-11-30 tail defect), constant frame rate matching the Work, SDR, decode; and the
               delivery rules for captions (reading speed, lines, line length, on-screen time,
               gaps, safe area) and loudness
  compliance   AIGC labelling and release fields (premium-short-drama chapter 11 D2): licence or
               filing number on every deliverable, explicit and implicit labels for generated
               ranges, the AI micro-drama notice, advertising-word screening, and the compliance
               owner's sign-off, the only place a waiver can come from
  typography   Chinese caption typesetting (docs/multi-style/12-open-evaluation.md §六): no
               forbidden punctuation at line start or end, no half-width punctuation inside
               Chinese, proper ellipsis and dash, no break inside a number or unit

Severity follows the purpose. Technical integrity always blocks. Caption delivery rules,
loudness, typography and compliance block a release; for a preview they are advisories.
Checks that need a rendered-pixel measurement (punctuation compression, font fallback,
label visibility) are reported not-run, never passed.
"""

import json
import re
from fractions import Fraction
from pathlib import Path

PURPOSES = ('preview', 'release')
WAIVABLE = {'ad-words'}  # filing numbers and AIGC labels are never waivable
HDR_TRANSFERS = {'smpte2084', 'arib-std-b67'}
LOUDNESS = {'streaming': (-14.0, 1.0), 'broadcast': (-23.0, 1.0)}  # target LUFS, tolerance LU
TRUE_PEAK_MAX = -1.0
HEAD_FORBIDDEN = set('。，、；：？！）」』】》〉’”…%‰,.;:?!)]}')
TAIL_FORBIDDEN = set('（「『【《〈‘“([{')
HALF_PUNCT = set(',.;:?!')
CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
PUNCT = re.compile(r'[\s\u3000-\u303f\uff00-\uff0f\uff1a-\uff20\uff3b-\uff40\uff5b-\uff65!-/:-@\[-`{-~…—‘’“”]')
# Advertising Law art. 9 screening list: multi-character phrases only, so 最后/第一次 do not trip it.
AD_WORDS = (
    '国家级',
    '最高级',
    '最佳',
    '最优',
    '最好的',
    '最强',
    '最低价',
    '全网第一',
    '销量第一',
    '行业第一',
    '第一品牌',
    '顶级',
    '极品',
    '首选',
    '唯一',
    '绝对',
    '万能',
    '100%有效',
    '史上最',
    '全球首',
    '独家',
    '无敌',
)


def check(name, ok, detail=None, severity='delivery', **measured):
    row = {'name': name, 'status': 'pass' if ok is True else 'fail' if ok is False else 'not-run', 'severity': severity}
    if detail:
        row['detail'] = detail
    if measured:
        row['measured'] = measured
    return row


def gate(name, checks, purpose):
    """PASSED unless a check that blocks for this purpose failed; ADVISORY when only non-blocking ones did."""
    blocking = {'technical'} | ({'delivery'} if purpose == 'release' else set())
    failed = [c for c in checks if c['status'] == 'fail']
    hard = [c for c in failed if c['severity'] in blocking]
    status = 'FAILED' if hard else 'ADVISORY' if failed else 'PASSED'
    return {'gate': name, 'status': status, 'checks': checks}


# ---------------------------------------------------------------- B0


def _streams(media):
    video = next((s for s in media['streams'] if s.get('codec_type') == 'video'), None)
    audio = next((s for s in media['streams'] if s.get('codec_type') == 'audio'), None)
    return video, audio


def _rate(text):
    try:
        num, _, den = str(text).partition('/')
        return Fraction(int(num), int(den or 1))
    except (ValueError, ZeroDivisionError):
        return None


def measure_loudness(tools, path):
    """Integrated loudness (LUFS) and true peak (dBTP) with FFmpeg's ebur128 filter."""
    from editing_runtime import exec_tool

    binary = tools.binary('ffmpeg')
    # A failed measurement leaves the values unknown (None) for the gate to report; it is not an error here.
    result = exec_tool(
        [
            binary,
            '-nostdin',
            '-hide_banner',
            '-nostats',
            '-i',
            str(path),
            '-vn',
            '-af',
            'ebur128=peak=true',
            '-f',
            'null',
            '-',
        ],
        timeout=600,
        check=False,
    )
    summary = result.stderr.rsplit('Summary:', 1)[-1]
    integrated = re.search(r'I:\s*(-?[\d.]+|-inf)\s*LUFS', summary)
    peak = re.search(r'True peak:\s*Peak:\s*(-?[\d.]+|-inf)\s*dBFS', summary, re.S)
    value = lambda m: None if m is None else float('-inf') if m.group(1) == '-inf' else float(m.group(1))  # noqa: E731
    return value(integrated), value(peak)


def b0_media(tools, path, expected, purpose, loudness='streaming'):
    """Checks on the rendered file. expected: duration, width, height, fps (string or Fraction)."""
    media = tools.probe(str(path))
    video, audio = _streams(media)
    fps = Fraction(str(expected['fps']))
    frame = 1 / fps
    rows = []
    duration = media['duration']
    tolerance = max(0.1, float(frame))
    rows.append(
        check(
            'duration',
            abs(duration - expected['duration']) <= tolerance,
            f'{duration:.3f} s, expected {expected["duration"]:.3f} ± {tolerance:.3f}',
            'technical',
        )
    )
    rows.append(
        check(
            'size',
            bool(video) and (video.get('width'), video.get('height')) == (expected['width'], expected['height']),
            None if not video else f'{video.get("width")}x{video.get("height")}',
            'technical',
        )
    )
    rows.append(check('audio-present', audio is not None, None, 'technical'))
    if video and audio and video.get('duration') and audio.get('duration'):
        short = float(video['duration']) - float(audio['duration'])
        rows.append(
            check(
                'audio-covers-picture',
                short <= float(frame) + 1e-6,
                f'audio ends {short * 1000:.0f} ms before the picture' if short > 0 else None,
                'technical',
                audio_s=float(audio['duration']),
                video_s=float(video['duration']),
            )
        )
    else:
        rows.append(check('audio-covers-picture', None, 'stream durations unavailable', 'technical'))
    if video:
        average, nominal = _rate(video.get('avg_frame_rate')), _rate(video.get('r_frame_rate'))
        rows.append(
            check(
                'frame-rate',
                average == fps and nominal == fps,
                f'avg {video.get("avg_frame_rate")}, nominal {video.get("r_frame_rate")}, Work {expected["fps"]}',
                'technical',
            )
        )
        transfer, primaries = video.get('color_transfer'), video.get('color_primaries')
        rows.append(
            check(
                'sdr-bt709',
                transfer not in HDR_TRANSFERS and primaries != 'bt2020',
                f'transfer {transfer}, primaries {primaries}',
                'technical',
            )
        )
    try:
        tools.ff(['-i', str(path), '-f', 'null', '-'])
        rows.append(check('decode', True, None, 'technical'))
    except Exception as exc:  # any decoder error is a failed check, reported with its text
        rows.append(check('decode', False, str(exc)[:200], 'technical'))
    if audio is not None and loudness:
        target, tol = LOUDNESS[loudness]
        integrated, peak = measure_loudness(tools, path)
        rows.append(
            check(
                'loudness',
                None if integrated is None else abs(integrated - target) <= tol,
                f'{integrated} LUFS, target {target} ± {tol} ({loudness})',
                'delivery',
                lufs=integrated,
            )
        )
        rows.append(
            check(
                'true-peak',
                None if peak is None else peak <= TRUE_PEAK_MAX,
                f'{peak} dBTP, limit {TRUE_PEAK_MAX}',
                'delivery',
                dbtp=peak,
            )
        )
    return rows


def count_chars(text):
    """Characters a viewer reads: everything but whitespace and punctuation."""
    return len(PUNCT.sub('', text))


def b0_captions(captions, style, size, fps, audience='adult'):
    """Caption delivery rules. captions: [{id, timeline_start, timeline_end, text, margin_v?}] in timeline seconds,
    with the text as presented (explicit line breaks applied) and margin_v when a cue overrides the global style."""
    width, height = size
    portrait = height > width
    per_line = 12 if portrait else 16
    speed = 7 if audience == 'children' else 9
    frame = 1 / Fraction(str(fps))
    rows, problems = [], {k: [] for k in ('reading-speed', 'lines', 'line-length', 'on-screen-time', 'gap')}
    ordered = sorted(captions, key=lambda c: c['timeline_start'])
    for cue in ordered:
        seconds = cue['timeline_end'] - cue['timeline_start']
        lines = cue['text'].split('\n')
        rate = count_chars(cue['text']) / seconds if seconds > 0 else float('inf')
        if rate > speed:
            problems['reading-speed'].append(f'{cue["id"]} {rate:.1f} 字/秒')
        if len(lines) > 2:
            problems['lines'].append(f'{cue["id"]} {len(lines)} 行')
        long_lines = [count_chars(line) for line in lines if count_chars(line) > per_line]
        if long_lines:
            problems['line-length'].append(f'{cue["id"]} {max(long_lines)} 字')
        if seconds < 5 / 6 - 1e-6 or seconds > 7 + 1e-6:
            problems['on-screen-time'].append(f'{cue["id"]} {seconds:.2f} s')
    for a, b in zip(ordered, ordered[1:], strict=False):
        if b['timeline_start'] - a['timeline_end'] < 2 * float(frame) - 1e-6:
            problems['gap'].append(f'{a["id"]}→{b["id"]} {(b["timeline_start"] - a["timeline_end"]) * 1000:.0f} ms')
    limits = {
        'reading-speed': f'≤ {speed} 字/秒（{audience}）',
        'lines': '≤ 2 行',
        'line-length': f'≤ {per_line} 字/行',
        'on-screen-time': '5/6–7 秒',
        'gap': '≥ 2 帧',
    }
    for name, found in problems.items():
        rows.append(check('caption-' + name, not found, '；'.join(found) if found else limits[name]))
    if style is not None and captions:
        floor = height * (320 / 1920 if portrait else 0.05)
        low = [
            f'{c["id"]} margin_v {c.get("margin_v", style["margin_v"])} px'
            for c in ordered
            if c.get('margin_v', style['margin_v']) < floor
        ]
        rows.append(
            check(
                'caption-safe-area',
                not low,
                ('；'.join(low) if low else f'margin_v {style["margin_v"]} px') + f', at least {floor:.0f} px',
            )
        )
    return rows


# ---------------------------------------------------------------- typography


def typography(captions, latin_spacing='space-allowed'):
    """Text-level Chinese typesetting checks on caption lines."""
    found = {
        k: []
        for k in (
            'line-start',
            'line-end',
            'half-width-punctuation',
            'ellipsis-dash',
            'unit-break',
            'manual-latin-spacing',
        )
    }
    for cue in captions:
        lines = cue['text'].split('\n')
        for line in lines:
            stripped = line.strip()
            if not stripped:
                continue
            if stripped[0] in HEAD_FORBIDDEN:
                found['line-start'].append(f'{cue["id"]}「{stripped[:6]}」')
            if stripped[-1] in TAIL_FORBIDDEN:
                found['line-end'].append(f'{cue["id"]}「{stripped[-6:]}」')
            for i, ch in enumerate(stripped):
                if ch in HALF_PUNCT and (
                    (i > 0 and CJK.match(stripped[i - 1])) or (i + 1 < len(stripped) and CJK.match(stripped[i + 1]))
                ):
                    if not (ch == '.' and i > 0 and stripped[i - 1].isdigit()):
                        found['half-width-punctuation'].append(f'{cue["id"]}「{stripped[max(0, i - 2) : i + 3]}」')
                        break
            if '...' in stripped or '。。。' in stripped or re.search(r'(?<!—)—(?!—)', stripped) or '--' in stripped:
                found['ellipsis-dash'].append(f'{cue["id"]}「{stripped[:10]}」')
            if latin_spacing == 'typesetter' and re.search(
                r'[\u4e00-\u9fff] [A-Za-z0-9]|[A-Za-z0-9] [\u4e00-\u9fff]', stripped
            ):
                found['manual-latin-spacing'].append(f'{cue["id"]}「{stripped[:10]}」')
        for upper, lower in zip(lines, lines[1:], strict=False):
            a, b = upper.rstrip()[-1:], lower.lstrip()[:1]
            if a and b and (re.match(r'[0-9A-Za-z.]', a) and re.match(r'[0-9A-Za-z%°℃‰.]', b)):
                found['unit-break'].append(f'{cue["id"]}「{upper.rstrip()[-4:]}⏎{lower.lstrip()[:4]}」')
    rules = {
        'line-start': '行首不出现句末与闭合标点',
        'line-end': '行尾不出现开启标点',
        'half-width-punctuation': '中文里用全角标点',
        'ellipsis-dash': '省略号用“……”，破折号用“——”',
        'unit-break': '数字、单位与西文词不拆行',
        'manual-latin-spacing': '中西文间距由排版完成',
    }
    rows = [
        check(name, not hits, '；'.join(hits) if hits else rules[name])
        for name, hits in found.items()
        if name != 'manual-latin-spacing' or latin_spacing == 'typesetter'
    ]
    rows.append(check('punctuation-compression', None, '要在渲染画面上量，文本层不判断'))
    rows.append(check('font-fallback', None, '要在渲染画面上量，文本层不判断'))
    rows.append(check('in-word-break', None, '中文词内折行需要分词，暂未判断；数字与单位已查'))
    return rows


# ---------------------------------------------------------------- compliance

SIGNOFF_FIELDS = {'schema', 'project', 'episode', 'confirmed_by', 'confirmed_at', 'tier', 'waivers', 'note'}


def _text(value):
    return isinstance(value, str) and bool(value.strip())


def load_signoff(path):
    """compliance-signoff/1, written by the project's compliance owner, never by the agent. The fields the schema
    requires are checked here too: a file that names no project confirms nothing."""
    document = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(document, dict) or document.get('schema') != 'compliance-signoff/1':
        raise ValueError('SIGNOFF_SCHEMA_UNSUPPORTED')
    unknown = sorted(set(document) - SIGNOFF_FIELDS)
    if unknown:
        raise ValueError('SIGNOFF_FIELD_UNKNOWN: ' + ', '.join(unknown))
    if not _text(document.get('project')):
        raise ValueError('SIGNOFF_PROJECT_REQUIRED')
    if 'episode' in document and not _text(document['episode']):
        raise ValueError('SIGNOFF_EPISODE_INVALID')
    if not _text(document.get('confirmed_by')):
        raise ValueError('SIGNOFF_CONFIRMED_BY_REQUIRED')
    if not (isinstance(document.get('confirmed_at'), str) and re.match(r'\d{4}-\d{2}-\d{2}', document['confirmed_at'])):
        raise ValueError('SIGNOFF_CONFIRMED_AT_REQUIRED')
    if not isinstance(document.get('waivers', []), list):
        raise ValueError('SIGNOFF_WAIVER_NEEDS_CHECK_AND_REASON')
    for waiver in document.get('waivers', []):
        if not (isinstance(waiver, dict) and waiver.get('check') and str(waiver.get('reason', '')).strip()):
            raise ValueError('SIGNOFF_WAIVER_NEEDS_CHECK_AND_REASON')
        if waiver['check'] not in WAIVABLE:
            raise ValueError('SIGNOFF_WAIVER_NOT_ALLOWED: ' + str(waiver['check']))
    return document


def compliance(handoff, captions, signoff=None):
    """Release checks on a drama-post-handoff/1 (or any document with aigc and deliverables)."""
    rows = []
    deliverables = handoff.get('deliverables') or []
    empty = [d.get('id', '?') for d in deliverables if not str(d.get('license_or_filing_no') or '').strip()]
    rows.append(
        check(
            'license-or-filing-no',
            bool(deliverables) and not empty,
            ('为空：' + '、'.join(empty)) if empty else (None if deliverables else '没有交付清单'),
        )
    )
    aigc = handoff.get('aigc') or {}
    ranges = aigc.get('generated_ranges') or []
    bad = [
        f'{r.get("timeline_in")}–{r.get("timeline_out")}'
        for r in ranges
        if not (
            isinstance(r.get('timeline_in'), int)
            and isinstance(r.get('timeline_out'), int)
            and 0 <= r['timeline_in'] < r['timeline_out']
        )
    ]
    rows.append(check('aigc-ranges', not bad, '区间无效：' + '、'.join(bad) if bad else f'{len(ranges)} 段生成内容'))
    if ranges:
        label = (aigc.get('explicit_label') or {}).get('status')
        rows.append(check('aigc-explicit-label', label == 'applied', f'status {label}'))
        implicit = aigc.get('implicit_label') or {}
        rows.append(
            check(
                'aigc-implicit-label',
                not implicit.get('required') or bool(implicit.get('fields')),
                '要求写入隐式标识，但没有字段' if implicit.get('required') and not implicit.get('fields') else None,
            )
        )
        if str(handoff.get('schema', '')).startswith('drama-post-handoff/'):
            rows.append(
                check('drama-notice', bool(str(aigc.get('drama_notice') or '').strip()), 'AI 微短剧每集提示标识')
            )
        rows.append(check('aigc-label-visible', None, '标识是否可见、未被遮挡要在渲染画面上看'))
    # a sign-off counts, waivers included, only for the project it names (and its episode, when it names one)
    same = (
        signoff is not None
        and _text(signoff.get('project'))
        and signoff['project'] == handoff.get('project')
        and signoff.get('episode') in (None, handoff.get('episode'))
    )
    waived = {w['check']: w for w in signoff.get('waivers', [])} if same else {}
    hits = [f'{c["id"]}「{w}」' for c in captions for w in AD_WORDS if w in c['text']]
    if hits and 'ad-words' in waived:
        rows.append(
            check(
                'ad-words',
                True,
                f'豁免：{signoff["confirmed_by"]}，{waived["ad-words"]["reason"]}；命中 ' + '、'.join(hits),
            )
        )
    else:
        rows.append(
            check(
                'ad-words',
                not hits,
                '命中（按《广告法》第九条常见用语初筛，由合规负责人判断）：' + '、'.join(hits) if hits else None,
            )
        )
    if signoff is None:
        rows.append(check('signoff', False, '合规负责人尚未确认（compliance-signoff/1）'))
    else:
        rows.append(
            check(
                'signoff',
                same,
                f'确认人 {signoff["confirmed_by"]}（文件声明，未核实身份）'
                if same
                else '确认文件没有写项目，或与交接的项目或集数不一致',
            )
        )
    return rows
